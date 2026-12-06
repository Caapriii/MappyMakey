"""Fuel stations from Geoapify: search along a corridor, near a point, merge.

The station dict built by ``_station_from_feature`` is the shape everything else
in the app passes around: ``name``, ``lat``, ``lon``, ``place_id``, ``check_date``
plus whatever OSM tags the feature carried.
"""

import math
import os
import time

import requests

from dotenv import load_dotenv

from geo import encode_polyline6, haversine_km, _with_route_positions

load_dotenv()


GEOAPIFY_PLACES_URL = "https://api.geoapify.com/v2/places"


GEOAPIFY_API_KEY = os.getenv("GEOAPI_API_KEY")


PLACES_PAGE_SIZE = 500


PLACES_MAX_PAGES = 10
# A corridor page is up to ~900 KB of JSON (every place carries its full OSM
# tag bag) and routinely takes 5-15 s server-side, so the connect timeout stays
# short while the read gets room. A single slow answer must not lose the plan.


GEOAPIFY_TIMEOUT = (10, 45)


GEOAPIFY_MAX_ATTEMPTS = 3


GEOAPIFY_RETRY_BACKOFF_S = 1.5


GEOAPIFY_RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
# Stop hammering a struggling provider: past this budget the remaining chunks
# are skipped and the plan works with the parts of the corridor that answered.


CORRIDOR_TIME_BUDGET_S = 120.0


CORRIDOR_CHUNK_KM = 250.0


FALLBACK_STATION_LIMIT = 10
# OSM often maps one forecourt several times (a node plus the canopy way).
# Merge records this close when they agree on the brand, and only when very
# close if neither carries a brand at all.


STATION_MERGE_RADIUS_M = 75.0


STATION_MERGE_UNNAMED_RADIUS_M = 40.0


CHECK_DATE_TAGS = (
    "check_date",
    "check_date:fuel",
    "check_date:opening_hours",
    "survey:date",
)
# SA sells 93 and 95 RON; "98" in the data is the same premium grade under
# American numbering.


def _station_check_date(osm_tags):
    """The best survey/check date recorded for a station, if any."""
    for key in CHECK_DATE_TAGS:
        value = osm_tags.get(key)
        if value:
            return str(value)
    return None


def _station_from_feature(feature):
    properties = feature.get("properties", {})
    station_lat = properties.get("lat")
    station_lon = properties.get("lon")
    if station_lat is None or station_lon is None:
        station_lon, station_lat = feature["geometry"]["coordinates"]
    datasource = properties.get("datasource") or {}
    osm_tags = (
        datasource.get("raw", {})
        if datasource.get("sourcename") == "openstreetmap"
        else {}
    )
    if not isinstance(osm_tags, dict):
        osm_tags = {}

    return {
        "name": properties.get("name") or properties.get("brand") or "Fuel station",
        "lat": station_lat,
        "lon": station_lon,
        "place_id": properties.get("place_id"),
        "osm_tags": osm_tags,
        "check_date": _station_check_date(osm_tags),
    }


def _brand_key(tags):
    """Identity of a forecourt: brand wikidata beats brand/operator names."""
    wikidata = str(tags.get("brand:wikidata") or "").strip().casefold()
    if wikidata:
        return ("wikidata", wikidata)
    for name in ("brand", "operator"):
        value = str(tags.get(name) or "").strip().casefold()
        if value:
            return (name, value)
    return None


def _station_evidence(station):
    """How much a record tells us, used to pick the merge representative."""
    tags = station.get("osm_tags") or {}
    score = sum(1 for key in tags if key.startswith("fuel:"))
    for key in (
        "brand",
        "brand:wikidata",
        "operator",
        "branch",
        "opening_hours",
        "phone",
        "website",
        "check_date",
        "survey:date",
        "toilets",
    ):
        if tags.get(key):
            score += 1
    return score


def _latest_date(*values):
    dates = [str(value) for value in values if value]
    return max(dates) if dates else None


def _absorb_duplicate(cluster, station, key):
    """Fold a duplicate record into the cluster's representative."""
    keeper = cluster["station"]
    merged_tags = dict(keeper.get("osm_tags") or {})
    for name, value in (station.get("osm_tags") or {}).items():
        merged_tags.setdefault(name, value)
    keeper["osm_tags"] = merged_tags
    keeper["check_date"] = _latest_date(
        keeper.get("check_date"),
        station.get("check_date"),
    )
    keeper["merged_count"] = keeper.get("merged_count", 1) + 1

    name = str(station.get("name") or "").strip()
    if name and name.casefold() != str(keeper.get("name") or "").casefold():
        aliases = keeper.setdefault("merged_names", [])
        if name not in aliases:
            aliases.append(name)
    if key:
        cluster["keys"].add(key)


def merge_duplicate_stations(stations, radius_m=STATION_MERGE_RADIUS_M):
    """Collapse the records that describe one forecourt into a single station."""
    clusters = []
    for station in sorted(stations, key=_station_evidence, reverse=True):
        tags = station.get("osm_tags") or {}
        key = _brand_key(tags)
        for cluster in clusters:
            same_brand = key is not None and key in cluster["keys"]
            if key and cluster["keys"] and not same_brand:
                continue
            keeper = cluster["station"]
            limit_m = (
                radius_m if same_brand else STATION_MERGE_UNNAMED_RADIUS_M
            )
            distance_m = (
                haversine_km(
                    (station["lat"], station["lon"]),
                    (keeper["lat"], keeper["lon"]),
                )
                * 1000
            )
            if distance_m > limit_m:
                continue
            _absorb_duplicate(cluster, station, key)
            break
        else:
            clusters.append(
                {
                    "station": {
                        **station,
                        "merged_count": station.get("merged_count", 1),
                    },
                    "keys": {key} if key else set(),
                }
            )
    return [cluster["station"] for cluster in clusters]


def _geoapify_post(payload, endpoint="places_search"):
    """POST to Geoapify Places, retrying only transient failures.

    A corridor page can take 5-15 s to come back, so one slow response used to
    abort a whole fuel plan. Timeouts, dropped connections, rate limits and
    server errors are retried with exponential backoff; client errors still
    surface immediately because retrying them cannot help.

    Recorded like every other provider call: the corridor search is the slowest
    phase of a plan, and it was the one thing the usage table could not see, so
    no speed-up could be attributed to it (ADR 0019).
    """
    if not GEOAPIFY_API_KEY:
        raise ValueError("GEOAPI_API_KEY is missing from .env.")

    from core import http  # deferred: see core/__init__'s re-exports

    started = time.perf_counter()
    last_error = None
    for attempt in range(GEOAPIFY_MAX_ATTEMPTS):
        try:
            response = http.post(
                GEOAPIFY_PLACES_URL,
                headers={"x-api-key": GEOAPIFY_API_KEY},
                json=payload,
                timeout=GEOAPIFY_TIMEOUT,
            )
        except (requests.Timeout, requests.ConnectionError) as error:
            last_error = error
        else:
            status = getattr(response, "status_code", None)
            if isinstance(status, int) and status in GEOAPIFY_RETRY_STATUSES:
                last_error = requests.HTTPError(
                    f"Geoapify returned HTTP {status}."
                )
            else:
                response.raise_for_status()
                _record_places(attempt + 1, status, started, endpoint)
                return response
        if attempt + 1 < GEOAPIFY_MAX_ATTEMPTS:
            time.sleep(GEOAPIFY_RETRY_BACKOFF_S * (2**attempt))

    _record_places(GEOAPIFY_MAX_ATTEMPTS, None, started, endpoint)
    raise requests.Timeout(
        "Geoapify did not answer the fuel-station search in time after "
        f"{GEOAPIFY_MAX_ATTEMPTS} attempts ({last_error})."
    ) from last_error


def _record_places(attempts, status, started, endpoint):
    """One event per logical search, however many attempts it took."""
    # Imported here, not at module scope: `core` re-exports the app's own
    # modules, and one of them (`alternatives`) imports this file. A top-level
    # import closes that loop and breaks the import of the whole app.
    from core import usage

    usage.record_call(
        "geoapify",
        endpoint,
        units=attempts,
        unit_kind="request",
        status=status,
        latency_ms=(time.perf_counter() - started) * 1000,
    )


def fuel_along_route(points, buffer_m=5000):
    """Find fuel stations inside a corridor around the selected route."""
    stations = []
    seen = set()

    encoded_geometry = encode_polyline6(points)
    for page in range(PLACES_MAX_PAGES):
        response = _geoapify_post(
            {
                "categories": ["service.vehicle.fuel"],
                "filter": {
                    "type": "polyline",
                    "geometry": encoded_geometry,
                    "encoding": "polyline6",
                    "buffer": buffer_m,
                },
                "limit": PLACES_PAGE_SIZE,
                "offset": page * PLACES_PAGE_SIZE,
            }
        )
        features = response.json().get("features", [])

        for feature in features:
            station = _station_from_feature(feature)
            dedupe_key = station["place_id"] or (station["lat"], station["lon"])
            if dedupe_key not in seen:
                seen.add(dedupe_key)
                stations.append(station)

        if len(features) < PLACES_PAGE_SIZE:
            return merge_duplicate_stations(stations)

    raise ValueError(
        "Fuel-station search reached 5,000 results and may be incomplete. "
        "Try a shorter route."
    )


def _chunk_points(points, chunk_km):
    """Split a route into overlapping chunks of at most chunk_km."""
    if len(points) < 2:
        return [list(points)]

    chunks = []
    start = 0
    distance = 0.0
    for index in range(1, len(points)):
        distance += haversine_km(points[index - 1], points[index])
        if distance >= chunk_km:
            chunks.append(points[start : index + 1])
            start = index
            distance = 0.0
    if start < len(points) - 1:
        chunks.append(points[start:])
    return chunks or [list(points)]


def stations_along_route(points, buffer_m=5000, debug=None, search=None):
    """Every fuel station in the corridor, searched in bounded chunks.

    The chunks are independent, so they run at once (core.parallel): six chunks
    over 1 400 km were 12.7 s in series and are ~2 s in one wave. A chunk that
    keeps failing is skipped instead of discarding the whole search: a thin
    corridor still plans better than no corridor at all. Only an empty corridor
    is an error. ``debug["chunk_errors"]`` reports what was lost.

    ``search`` lets the caller supply the per-chunk lookup — the page passes a
    cached one, so the engine keeps no cache and no Streamlit import of its own.
    """
    from core import parallel

    if search is None:

        def search(chunk):
            return fuel_along_route(chunk, buffer_m=buffer_m)

    chunks = list(_chunk_points(points, CORRIDOR_CHUNK_KM))
    started = time.monotonic()
    if debug is not None:
        debug["chunks"] = []
        debug["chunk_errors"] = []

    def fetch(chunk):
        # The budget is checked per chunk, at the moment it starts, so a slow
        # provider past the budget is still reported the way it always was.
        if time.monotonic() - started > CORRIDOR_TIME_BUDGET_S:
            raise requests.Timeout(
                "the corridor search took longer than "
                f"{CORRIDOR_TIME_BUDGET_S:.0f} s"
            )
        return search(chunk)

    results = parallel.pmap(fetch, chunks)
    stations = []
    seen = set()
    failures = []
    for result in results:
        if isinstance(result, BaseException):
            message = str(result) if isinstance(result, requests.RequestException) else (
                f"corridor chunk failed: {result}"
            )
            failures.append(message)
            if debug is not None:
                debug["chunks"].append(0)
                debug["chunk_errors"].append(message)
            continue
        if debug is not None:
            debug["chunks"].append(len(result))
        for station in result:
            key = station.get("place_id") or (station["lat"], station["lon"])
            if key in seen:
                continue
            seen.add(key)
            stations.append(station)

    if failures and not stations:
        raise requests.Timeout(
            "No part of the fuel-station corridor could be searched: "
            f"{failures[0]}"
        )

    return merge_duplicate_stations(stations)


def nearest_fuel_stations(point, limit=3):
    """Find the nearest fuel stations to a (lat, lon) point."""
    response = _geoapify_post(
        {
            "categories": ["service.vehicle.fuel"],
            "bias": {
                "type": "proximity",
                "lon": point[1],
                "lat": point[0],
            },
            "limit": limit,
        }
    )

    stations = []
    for feature in response.json().get("features", []):
        station = _station_from_feature(feature)
        station["distance_km"] = haversine_km(
            point,
            (station["lat"], station["lon"]),
        )
        stations.append(station)
    return sorted(
        merge_duplicate_stations(stations),
        key=lambda station: station["distance_km"],
    )[:limit]


def fuel_stations_within_radius(point, radius_km=2.0):
    """Find all fuel stations within a radius of a (lat, lon) point."""
    if not math.isfinite(radius_km) or radius_km <= 0:
        raise ValueError("Fuel-station search radius must be positive.")

    radius_m = radius_km * 1000
    stations = []
    seen = set()

    for page in range(PLACES_MAX_PAGES):
        response = _geoapify_post(
            {
                "categories": ["service.vehicle.fuel"],
                "filter": {
                    "type": "circle",
                    "lon": point[1],
                    "lat": point[0],
                    "radius": radius_m,
                },
                "limit": PLACES_PAGE_SIZE,
                "offset": page * PLACES_PAGE_SIZE,
            }
        )
        features = response.json().get("features", [])

        for feature in features:
            station = _station_from_feature(feature)
            station_key = station["place_id"] or (
                station["lat"],
                station["lon"],
            )
            if station_key in seen:
                continue
            seen.add(station_key)
            station["distance_km"] = haversine_km(
                point,
                (station["lat"], station["lon"]),
            )
            if station["distance_km"] <= radius_km:
                stations.append(station)

        if len(features) < PLACES_PAGE_SIZE:
            return sorted(
                merge_duplicate_stations(stations),
                key=lambda station: station["distance_km"],
            )

    raise ValueError(
        "Fuel-station search reached 5,000 results and may be incomplete."
    )


def _station_point(station):
    lat = float(station["lat"])
    lon = float(station["lon"])
    if (
        not math.isfinite(lat)
        or not math.isfinite(lon)
        or not -90 <= lat <= 90
        or not -180 <= lon <= 180
    ):
        raise ValueError("Fuel station coordinates are invalid.")
    return lat, lon


def _rank_nearest_stations(point, stations, limit=3):
    unique_stations = {}
    for station in stations:
        station = {
            **station,
            "distance_km": haversine_km(
                point,
                (station["lat"], station["lon"]),
            ),
        }
        location = station.get("place_id") or (
            round(station["lat"], 6),
            round(station["lon"], 6),
        )
        current = unique_stations.get(location)
        if current is None or station["distance_km"] < current["distance_km"]:
            unique_stations[location] = station

    return sorted(
        unique_stations.values(),
        key=lambda station: station["distance_km"],
    )[:limit]
