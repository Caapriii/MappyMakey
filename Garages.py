import math
import os
import time

import requests
from dotenv import load_dotenv

try:
    import numpy as np
except ImportError:  # numpy ships with the venv; keep a scalar path regardless
    np = None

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
EARTH_RADIUS_KM = 6371.0
RANGE_TOLERANCE_KM = 5.0
# Kept equal to the Google Maps waypoint ceiling so every plan can be handed
# over as a single directions link.
MAX_FUEL_STOPS = 9
# How much earlier than the ideal target the planner may stop to stay near
# the route (fraction of the usable range), and what counts as "near".
PLANNER_EARLY_TOLERANCE_FRACTION = 0.15
PLANNER_PREFERRED_OFFSET_KM = 1.0
# Never detour this far off the corridor, and never stop again this soon after
# a stop (that only burns credits and time without adding range).
PLANNER_MAX_OFFSET_KM = 5.0
MIN_STOP_GAP_KM = 50.0
# The corridor search is split into chunks this long so one request never has
# to cover a whole long route (which used to truncate the station list).
CORRIDOR_CHUNK_KM = 250.0
FALLBACK_STATION_LIMIT = 10
# OSM often maps one forecourt several times (a node plus the canopy way).
# Merge records this close when they agree on the brand, and only when very
# close if neither carries a brand at all.
STATION_MERGE_RADIUS_M = 75.0
STATION_MERGE_UNNAMED_RADIUS_M = 40.0
STATION_DETAILS_RADIUS_M = 200
# A survey/check date is the cheapest signal that a fuel station was verified
# by a human; stations with none are kept only as a last resort.
CHECK_DATE_TAGS = (
    "check_date",
    "check_date:fuel",
    "check_date:opening_hours",
    "survey:date",
)
# SA sells 93 and 95 RON; "98" in the data is the same premium grade under
# American numbering.
UNLEADED_OCTANE_ALIASES = {"98": "95"}
FUEL_TYPE_ORDER = (
    "Unleaded 93",
    "Unleaded 95",
    "Unleaded",
    "Diesel",
    "HGV diesel",
    "AdBlue",
    "LPG",
    "CNG",
    "LNG",
    "E85",
)
STATION_DETAILS_CATEGORIES = [
    "service.vehicle.fuel",
    "service.vehicle.car_wash",
    "catering.restaurant",
    "catering.fast_food",
    "catering.cafe",
    "amenity.toilet",
    "commercial.convenience",
]


def haversine_km(a, b):
    """Straight-line distance in km between two (lat, lon) points."""
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(h))


def cumulative_km(points):
    """For each route point, how far along the route it is, in km."""
    total = [0.0]
    for i in range(1, len(points)):
        total.append(total[-1] + haversine_km(points[i - 1], points[i]))
    return total


def encode_polyline6(points):
    """Encode (lat, lon) points as a precision-6 polyline."""
    encoded = []
    previous_lat = previous_lon = 0

    for lat, lon in points:
        latitude = round(lat * 1_000_000)
        longitude = round(lon * 1_000_000)

        for coordinate, previous in (
            (latitude, previous_lat),
            (longitude, previous_lon),
        ):
            value = coordinate - previous
            value = ~(value << 1) if value < 0 else value << 1
            while value >= 0x20:
                encoded.append(chr((0x20 | (value & 0x1F)) + 63))
                value >>= 5
            encoded.append(chr(value + 63))

        previous_lat = latitude
        previous_lon = longitude

    return "".join(encoded)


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


def _geoapify_post(payload):
    """POST to Geoapify Places, retrying only transient failures.

    A corridor page can take 5-15 s to come back, so one slow response used to
    abort a whole fuel plan. Timeouts, dropped connections, rate limits and
    server errors are retried with exponential backoff; client errors still
    surface immediately because retrying them cannot help.
    """
    if not GEOAPIFY_API_KEY:
        raise ValueError("GEOAPI_API_KEY is missing from .env.")

    last_error = None
    for attempt in range(GEOAPIFY_MAX_ATTEMPTS):
        try:
            response = requests.post(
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
                return response
        if attempt + 1 < GEOAPIFY_MAX_ATTEMPTS:
            time.sleep(GEOAPIFY_RETRY_BACKOFF_S * (2**attempt))

    raise requests.Timeout(
        "Geoapify did not answer the fuel-station search in time after "
        f"{GEOAPIFY_MAX_ATTEMPTS} attempts ({last_error})."
    ) from last_error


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


def stations_along_route(points, buffer_m=5000, debug=None):
    """Every fuel station in the corridor, searched in bounded chunks.

    A chunk that keeps failing is skipped instead of discarding the whole
    search: a thin corridor still plans better than no corridor at all. Only an
    empty corridor is an error. ``debug["chunk_errors"]`` reports what was lost.
    """
    stations = []
    seen = set()
    failures = []
    started = time.monotonic()
    if debug is not None:
        debug["chunks"] = []
        debug["chunk_errors"] = []
    for chunk in _chunk_points(points, CORRIDOR_CHUNK_KM):
        if time.monotonic() - started > CORRIDOR_TIME_BUDGET_S:
            message = (
                "the corridor search took longer than "
                f"{CORRIDOR_TIME_BUDGET_S:.0f} s"
            )
            failures.append(message)
            if debug is not None:
                debug["chunk_errors"].append(message)
            break
        try:
            found = fuel_along_route(chunk, buffer_m=buffer_m)
        except (requests.RequestException, ValueError) as error:
            failures.append(str(error))
            if debug is not None:
                debug["chunks"].append(0)
                debug["chunk_errors"].append(str(error))
            continue
        if debug is not None:
            debug["chunks"].append(len(found))
        for station in found:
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


def _feature_point(feature):
    properties = feature.get("properties", {})
    lat = properties.get("lat")
    lon = properties.get("lon")
    if lat is not None and lon is not None:
        return float(lat), float(lon)

    coordinates = feature.get("geometry", {}).get("coordinates")
    if coordinates:
        return float(coordinates[1]), float(coordinates[0])

    return None


def _fuel_type_label(key):
    """South African pump grade for an OSM `fuel:*` key."""
    normalized = str(key).lower()
    if normalized.startswith("octane_"):
        octane = normalized.removeprefix("octane_")
        # SA sells 93 and 95 RON. A "98" tag is the same premium grade written
        # with American numbering, so it must not surface as a local grade.
        octane = UNLEADED_OCTANE_ALIASES.get(octane, octane)
        return f"Unleaded {octane}"
    labels = {
        "petrol": "Unleaded",
        "diesel": "Diesel",
        "hgv_diesel": "HGV diesel",
        "lpg": "LPG",
        "cng": "CNG",
        "lng": "LNG",
        "adblue": "AdBlue",
        "e85": "E85",
    }
    return labels.get(normalized, key.replace("_", " ").title())


def _fuel_type_sort_key(fuel_type):
    name = fuel_type["name"]
    if name in FUEL_TYPE_ORDER:
        return (FUEL_TYPE_ORDER.index(name), "")
    return (len(FUEL_TYPE_ORDER), name)


def _fuel_types(tags):
    """Local fuel grades for a station, deduped by grade and ordered."""
    fuel_types = []
    seen = set()
    for key, value in tags.items():
        if not key.startswith("fuel:") or key.startswith("fuel:discount"):
            continue
        if str(value).strip().lower() in {"no", "none", ""}:
            continue
        name = _fuel_type_label(key.removeprefix("fuel:"))
        if name in seen:
            continue
        seen.add(name)
        fuel_types.append({"name": name, "value": value})
    if any(fuel["name"].startswith("Unleaded ") for fuel in fuel_types):
        fuel_types = [
            fuel for fuel in fuel_types if fuel["name"] != "Unleaded"
        ]
    fuel_types.sort(key=_fuel_type_sort_key)
    return fuel_types


def _geoapify_nearby_features(point):
    features = []
    for page in range(PLACES_MAX_PAGES):
        response = _geoapify_post(
            {
                "categories": STATION_DETAILS_CATEGORIES,
                "filter": {
                    "type": "circle",
                    "lon": point[1],
                    "lat": point[0],
                    "radius": STATION_DETAILS_RADIUS_M,
                },
                "limit": PLACES_PAGE_SIZE,
                "offset": page * PLACES_PAGE_SIZE,
            }
        )
        payload = response.json()
        if not isinstance(payload, dict) or not isinstance(
            payload.get("features", []), list
        ):
            raise ValueError("Geoapify returned an invalid nearby-place response.")
        page_features = payload.get("features", [])
        features.extend(page_features)
        if len(page_features) < PLACES_PAGE_SIZE:
            return features

    raise ValueError(
        "Nearby-place search reached 5,000 results and may be incomplete."
    )


def _nearby_feature(feature, category, distance_m):
    properties = feature.get("properties", {})
    datasource = properties.get("datasource") or {}
    raw_tags = (
        datasource.get("raw", {})
        if datasource.get("sourcename") == "openstreetmap"
        else {}
    )
    if not isinstance(raw_tags, dict):
        raw_tags = {}

    return {
        "name": properties.get("name") or properties.get("brand") or category,
        "category": category,
        "distance_m": round(distance_m),
        "fee": raw_tags.get("fee") if category == "Public toilets" else None,
    }


def _nearby_category(categories):
    if "amenity.toilet" in categories:
        return "Public toilets"
    if "service.vehicle.car_wash" in categories:
        return "Car wash"
    if "commercial.convenience" in categories:
        return "Convenience shop"
    if any(category.startswith("catering.restaurant") for category in categories):
        return "Restaurant"
    if any(category.startswith("catering.fast_food") for category in categories):
        return "Fast food"
    if any(category.startswith("catering.cafe") for category in categories):
        return "Cafe"
    if "catering.food_court" in categories:
        return "Food court"
    return "Nearby place"


def _station_details(station, features):
    point = _station_point(station)
    tags = station.get("osm_tags", {})
    if not isinstance(tags, dict):
        tags = {}
    station_found = tags.get("amenity") == "fuel"
    nearby = []
    fuel_candidates = []

    for feature in features:
        feature_point = _feature_point(feature)
        if feature_point is None:
            continue

        distance_m = haversine_km(point, feature_point) * 1000
        if distance_m > STATION_DETAILS_RADIUS_M:
            continue

        properties = feature.get("properties", {})
        categories = properties.get("categories", [])
        if not isinstance(categories, list):
            continue
        datasource = properties.get("datasource") or {}
        if datasource.get("sourcename") != "openstreetmap":
            continue
        if "service.vehicle.fuel" in categories:
            if distance_m <= 100:
                raw_tags = datasource.get("raw", {})
                if isinstance(raw_tags, dict) and raw_tags.get("amenity") == "fuel":
                    fuel_candidates.append((distance_m, raw_tags))
            continue

        nearby.append((distance_m, feature, categories))

    if not station_found and fuel_candidates:
        _, tags = min(fuel_candidates, key=lambda candidate: candidate[0])
        station_found = True

    def features_for(categories):
        matches = []
        for distance_m, feature, feature_categories in nearby:
            if any(
                category == expected or category.startswith(f"{expected}.")
                for category in feature_categories
                for expected in categories
            ):
                matches.append(
                    _nearby_feature(
                        feature,
                        _nearby_category(feature_categories),
                        distance_m,
                    )
                )
        return sorted(matches, key=lambda item: item["distance_m"])

    return {
        "station_found": station_found,
        "fuel_types": _fuel_types(tags),
        "toilets": tags.get("toilets"),
        "toilets_fee": tags.get("toilets:fee"),
        "car_wash": tags.get("car_wash"),
        "shop": tags.get("shop"),
        "nearby_food": features_for(
            {
                "catering.restaurant",
                "catering.fast_food",
                "catering.cafe",
                "catering.food_court",
                "commercial.convenience",
            }
        ),
        "nearby_toilets": features_for({"amenity.toilet"}),
        "nearby_car_washes": features_for({"service.vehicle.car_wash"}),
    }


def get_fuel_station_details(stations):
    """Fetch OSM tags and nearby amenities through Geoapify Places."""
    if not stations:
        return []
    if not GEOAPIFY_API_KEY:
        raise ValueError("GEOAPI_API_KEY is missing from .env.")

    details = []
    for station in stations:
        details.append(
            _station_details(
                station,
                _geoapify_nearby_features(_station_point(station)),
            )
        )
    return details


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


def nearest_route_positions(targets, points, cum):
    """Vectorised `nearest_route_position` for many targets at once.

    Returns a list of (route_km, offset_km) aligned with `targets`.
    """
    if np is None or not targets:
        return [nearest_route_position(target, points, cum) for target in targets]

    route = np.asarray(points, dtype=float)
    route_lat = np.radians(route[:, 0])
    route_lon = np.radians(route[:, 1])
    cos_route_lat = np.cos(route_lat)
    route_cum = np.asarray(cum, dtype=float)
    target_array = np.asarray(targets, dtype=float).reshape(-1, 2)

    # Keep each block to roughly 2M cells so memory stays flat on long routes.
    block = max(1, 2_000_000 // max(len(route_lat), 1))
    positions = []
    for start in range(0, len(target_array), block):
        chunk = target_array[start : start + block]
        target_lat = np.radians(chunk[:, 0])[:, None]
        target_lon = np.radians(chunk[:, 1])[:, None]
        h = (
            np.sin((route_lat - target_lat) / 2) ** 2
            + np.cos(target_lat)
            * cos_route_lat
            * np.sin((route_lon - target_lon) / 2) ** 2
        )
        distance = (
            2
            * EARTH_RADIUS_KM
            * np.arcsin(np.sqrt(np.clip(h, 0.0, 1.0)))
        )
        closest = distance.argmin(axis=1)
        positions.extend(
            (float(route_cum[index]), float(distance[row, index]))
            for row, index in enumerate(closest)
        )
    return positions


def route_prefix(points, cumulative_distances, distance_km):
    """Return route points up to a distance, interpolating the final point."""
    if distance_km <= 0:
        return [points[0]]

    for index in range(1, len(points)):
        if cumulative_distances[index] >= distance_km:
            segment_distance = (
                cumulative_distances[index] - cumulative_distances[index - 1]
            )
            fraction = (
                (distance_km - cumulative_distances[index - 1])
                / segment_distance
                if segment_distance
                else 0
            )
            lat = points[index - 1][0] + fraction * (
                points[index][0] - points[index - 1][0]
            )
            lon = points[index - 1][1] + fraction * (
                points[index][1] - points[index - 1][1]
            )
            return [*points[:index], (lat, lon)]

    return list(points)


def nearest_route_position(point, points, cum):
    """Return route distance and distance from the route for a point."""
    best_index = min(
        range(len(points)),
        key=lambda index: haversine_km(point, points[index]),
    )
    return cum[best_index], haversine_km(point, points[best_index])


def _with_route_positions(stations, points, cum):
    """Attach distance along the route and distance off it to each station."""
    positions = nearest_route_positions(
        [(station["lat"], station["lon"]) for station in stations],
        points,
        cum,
    )
    return [
        {**station, "km": route_km, "route_offset_km": route_offset_km}
        for station, (route_km, route_offset_km) in zip(stations, positions)
    ]


def plan_fuel_stops(points, range_km, reserve=0.2, debug=None, stations=None):
    """Plan reachable fuel stops and report any fuel-range gap."""
    if range_km <= 0:
        raise ValueError("Fuel range must be greater than zero.")

    cum = cumulative_km(points)
    total_km = cum[-1]
    usable_range_km = range_km * (1 - reserve)
    max_leg_km = min(usable_range_km + RANGE_TOLERANCE_KM, range_km)

    if usable_range_km <= 0:
        raise ValueError("Fuel reserve leaves no usable tank range.")

    result = {"stops": [], "failure": None, "unverified_stations": False}

    if total_km <= usable_range_km:
        return result

    if total_km / usable_range_km > MAX_FUEL_STOPS:
        raise ValueError(
            f"This trip would need more than {MAX_FUEL_STOPS} fuel stops. "
            "Please plan a shorter route or check fuel economy."
        )

    if stations is None:
        stations = stations_along_route(points)
    total_before_filter = len(stations)
    checked = [
        station for station in stations if station.get("check_date")
    ]
    result["unverified_stations"] = not checked
    if checked:
        stations = checked
    else:
        stations = list(stations)
    if debug is not None:
        debug["stations"] = len(stations)
        debug["stations_unchecked_dropped"] = (
            total_before_filter - len(checked) if checked else 0
        )
        debug["iterations"] = []
    stations = _with_route_positions(stations, points, cum)
    current_km = 0.0

    def leg_fits(station):
        leg_km = station["km"] - current_km
        return (
            leg_km >= MIN_STOP_GAP_KM
            and leg_km <= max_leg_km
            and station["route_offset_km"] <= PLANNER_MAX_OFFSET_KM
        )

    while total_km - current_km > usable_range_km:
        target_km = min(current_km + usable_range_km, total_km)
        reachable = [station for station in stations if leg_fits(station)]
        used_fallback = not reachable

        if used_fallback:
            range_limit_km = min(current_km + usable_range_km, total_km)
            reachable_points = route_prefix(points, cum, range_limit_km)
            range_limit_point = reachable_points[-1]
            proximity_stations = nearest_fuel_stations(
                range_limit_point,
                limit=FALLBACK_STATION_LIMIT,
            )
            nearest_stations = _rank_nearest_stations(
                range_limit_point,
                [*proximity_stations, *stations],
            )
            known = {
                station.get("place_id") or (station["lat"], station["lon"])
                for station in stations
            }
            for station in _with_route_positions(
                proximity_stations,
                points,
                cum,
            ):
                key = station.get("place_id") or (
                    station["lat"],
                    station["lon"],
                )
                if key in known:
                    continue
                known.add(key)
                stations.append(station)
            reachable = [station for station in stations if leg_fits(station)]

            if not reachable:
                result["failure"] = {
                    "current_km": current_km,
                    "range_limit_km": range_limit_km,
                    "point": range_limit_point,
                    "reachable_points": reachable_points,
                    "nearest_stations": nearest_stations,
                }
                return result

        early_window_km = usable_range_km * PLANNER_EARLY_TOLERANCE_FRACTION
        near_target = [
            station
            for station in reachable
            if station["km"] >= target_km - early_window_km
        ] or reachable
        hugging_route = [
            station
            for station in near_target
            if station["route_offset_km"] <= PLANNER_PREFERRED_OFFSET_KM
        ]
        best = min(
            hugging_route or near_target,
            key=lambda station: (
                abs(station["km"] - target_km),
                station["route_offset_km"],
            ),
        )

        if debug is not None:
            debug["iterations"].append(
                {
                    "current_km": current_km,
                    "target_km": target_km,
                    "reachable": len(reachable),
                    "used_fallback": used_fallback,
                    "chosen_km": best["km"],
                    "chosen": best.get("name"),
                }
            )

        result["stops"].append(best)
        current_km = best["km"]

    return result