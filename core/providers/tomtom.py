"""TomTom Orbis adapters, coded against payloads verified live on 2026-12-01.

Evidence lives in `var/spike/` (route.json, incidents.json, suggest.json,
details.json) and in the gate table of ADR 0005. Four constraints came out of
that spike and shape this module:

* ``Attributes`` is a mandatory header and accepts top-level names only;
* instruction guidance is opt-in (`guidance` + `instructionPhonetics`);
* incidents bboxes are capped at 10,000 km², so the route is sampled as a
  corridor of small boxes rather than one rectangle;
* Orbis v3 cannot avoid polygons, so those requests fall through to ORS
  (the dual-router decision in ADR 0005).
"""

import math
import os

import requests

from incidents import BLOCKING_CATEGORIES
from .. import http
from .. import parallel
from .base import ProviderUnavailable, timed
from .ors import ORSRoutingProvider

API_KEY_ENV = "TOMTOM_API_KEY"
ROUTING_URL = "https://api.tomtom.com/maps/orbis/routing/routes/calculate"
SUGGEST_URL = "https://api.tomtom.com/maps/orbis/places/suggest"
DETAILS_URL = "https://api.tomtom.com/maps/orbis/places/details"
INCIDENTS_URL = "https://api.tomtom.com/traffic/services/5/incidentDetails"
TIMEOUT_S = (10, 45)
API_VERSION = "3"
# ±0.05° is ~110 km², far under the 10,000 km² bbox ceiling, so sampling the
# corridor is always legal and never wasteful.
CORRIDOR_PAD_DEG = 0.05
MAX_CORRIDOR_BOXES = 8

# TomTom iconCategory -> engine category. 8 (road closed) and 1 (accident) are
# the blocking ones; everything else informs the map without moving the route.
ICON_CATEGORIES = {
    0: "traffic",
    1: "accident",
    2: "hazard",
    3: "hazard",
    4: "hazard",
    5: "hazard",
    6: "traffic",
    7: "hazard",
    8: "closure",
    9: "roadworks",
    10: "hazard",
    11: "hazard",
    14: "hazard",
}


def api_key():
    """The key, or a clear error naming the missing environment variable."""
    key = (os.getenv(API_KEY_ENV) or "").strip()
    if not key:
        raise ProviderUnavailable(f"{API_KEY_ENV} is missing from .env")
    return key


def _headers(attributes):
    return {
        "TomTom-Api-Key": api_key(),
        "TomTom-Api-Version": API_VERSION,
        "Attributes": attributes,
    }


def _raise(response, service):
    """Turn TomTom's error envelope into a message worth logging."""
    if response.ok:
        return
    try:
        detail = (response.json().get("detailedError") or {}).get("message")
    except ValueError:
        detail = response.text[:200]
    raise requests.HTTPError(
        f"{service} returned HTTP {response.status_code}: "
        f"{detail or 'no details'}"
    )


def _point(lat, lon):
    return {"type": "Point", "coordinates": [lon, lat]}


def _nearest_index(points, lat, lon):
    best, best_distance = 0, float("inf")
    for index, (point_lat, point_lon) in enumerate(points):
        distance = (point_lat - lat) ** 2 + (point_lon - lon) ** 2
        if distance < best_distance:
            best, best_distance = index, distance
    return best


def _road_label(instruction):
    """Best road name for corridor snapping: shield first ('M45'), then name."""
    info = instruction.get("nextRoadInformation") or {}
    for shield in info.get("roadShields") or []:
        text = (shield.get("roadNumber") or {}).get("text")
        if text:
            return str(text)
    for name in info.get("roadNames") or []:
        text = (name.get("identifier") or {}).get("text")
        if text:
            return str(text)
    return str(instruction.get("message") or "")


class TomTomRoutingProvider:
    """Traffic-aware routing with guidance, falling back to ORS for avoid areas.

    Dual-router (ADR 0005, amended): Orbis v3 has no polygon avoidance, so that
    case is handed to ORS rather than failing. Waypoints *are* supported — as a
    GeoJSON ``MultiPoint`` under ``routePlanningLocations.waypoints`` (verified
    2026-12-02; a ``LineString`` is rejected with "GeoJSON type must be
    MultiPoint", and any other shape is rejected on the value). Routing through
    the fuel stops therefore keeps live traffic and turn instructions, which it
    lost while every waypointed trip was delegated to ORS.
    """

    name = "tomtom"
    supports_traffic = True

    def route(
        self,
        start,
        end,
        waypoints=(),
        avoid_polygons=None,
        use_traffic=True,
        plan_id=None,
    ):
        if avoid_polygons:
            return self._via_ors(start, end, waypoints, avoid_polygons, plan_id)
        try:
            return self._request(
                start, end, waypoints, use_traffic, plan_id
            )
        except requests.HTTPError:
            if not waypoints:
                raise
            # Orbis will not snap a stop that sits off the drivable network the
            # way ORS does (2 km radius), so a single bad waypoint would fail
            # the whole plan. Fall back instead of losing the route.
            return self._via_ors(start, end, waypoints, None, plan_id)

    def _via_ors(self, start, end, waypoints, avoid_polygons, plan_id):
        return ORSRoutingProvider().route(
            start,
            end,
            waypoints=waypoints,
            avoid_polygons=avoid_polygons,
            use_traffic=False,
            plan_id=plan_id,
        )

    def _request(self, start, end, waypoints, use_traffic, plan_id):
        body = self._body(start, end, use_traffic, waypoints)
        response = timed(
            self.name,
            "routing",
            lambda: http.post(
                ROUTING_URL,
                headers=_headers("routes"),
                json=body,
                timeout=TIMEOUT_S,
            ),
            unit_kind="route",
            plan_id=plan_id,
        )
        _raise(response, "TomTom routing")
        return self._parse(response.json())

    @staticmethod
    def _body(start, end, use_traffic, waypoints=()):
        locations = {
            "origin": _point(*start),
            "destination": _point(*end),
        }
        if waypoints:
            # MultiPoint is the only accepted shape; see the class docstring.
            locations["waypoints"] = {
                "type": "MultiPoint",
                "coordinates": [
                    [float(lon), float(lat)] for lat, lon in waypoints
                ],
            }
        body = {
            "routePlanningLocations": locations,
            "travelMode": "car",
            "guidance": "instructions",
            # Mandatory whenever guidance is requested.
            "instructionPhonetics": "ipa",
        }
        if not use_traffic:
            body["traffic"] = False
        return body

    @staticmethod
    def _parse(payload):
        routes = payload.get("routes") or []
        if not routes:
            raise ValueError("TomTom routing returned no routes")
        route = routes[0]
        points = []
        for leg in route.get("legs") or []:
            for lon, lat in (leg.get("path") or {}).get("coordinates") or []:
                points.append((float(lat), float(lon)))
        if len(points) < 2:
            raise ValueError("TomTom routing returned no usable geometry")
        instructions = route.get("instructions") or []
        summary = route.get("summary") or {}
        duration = float(summary.get("travelDurationInSeconds") or 0.0)
        return {
            "points": points,
            "distance_km": float(summary.get("lengthInMeters") or 0.0) / 1000,
            "duration_h": duration / 3600,
            "steps": _steps(points, instructions),
            "instructions": instructions,
            "traffic_delay_s": float(
                summary.get("trafficDelayDurationInSeconds") or 0.0
            ),
        }


def _steps(points, instructions):
    """Spans between consecutive maneuvers, so corridor snapping still works.

    Each step also carries the guidance the driver should be given: TomTom
    already returns a human sentence per maneuver (`message`) together with its
    road type, which is what turns "N1 · 12 km in" into "Turn left onto the
    N1". Dropping it here was throwing away data the request had paid for.
    """
    stops = []
    for instruction in instructions:
        coordinates = (instruction.get("maneuverPoint") or {}).get(
            "coordinates"
        )
        if not coordinates:
            continue
        index = _nearest_index(points, coordinates[1], coordinates[0])
        stops.append(
            {
                "index": index,
                "name": _road_label(instruction),
                "instruction": str(instruction.get("message") or "").strip(),
                "maneuver": str(instruction.get("maneuver") or "").strip(),
            }
        )
    steps = []
    for start, end in zip(stops, stops[1:]):
        if end["index"] > start["index"]:
            steps.append(
                {
                    "name": start["name"],
                    "start": start["index"],
                    "end": end["index"],
                    "instruction": start["instruction"],
                    "maneuver": start["maneuver"],
                }
            )
    return steps


class TomTomPlacesProvider:
    """Suggest for as-you-type, Details for coordinates (Suggest has none)."""

    name = "tomtom"

    def suggest(self, text, limit=5, plan_id=None):
        response = timed(
            self.name,
            "places_suggest",
            lambda: http.post(
                SUGGEST_URL,
                headers=_headers("results"),
                json={"query": str(text)},
                timeout=TIMEOUT_S,
            ),
            unit_kind="geocode",
            plan_id=plan_id,
        )
        _raise(response, "TomTom places suggest")
        return [
            {
                "name": str(result.get("title") or ""),
                "type": str(result.get("type") or ""),
                "area_type": str(result.get("areaType") or ""),
                "id": str(result.get("id") or ""),
                "more": result.get("more") or {},
            }
            for result in (response.json().get("results") or [])[:limit]
        ]

    def geocode(self, text, plan_id=None):
        suggestions = self.suggest(text, limit=1, plan_id=plan_id)
        if not suggestions:
            return None
        position = self._details(suggestions[0], plan_id=plan_id)
        if not position:
            return None
        return (position[1], position[0])  # the engine stores (lat, lon)

    def _details(self, suggestion, plan_id=None):
        arguments = {
            item.get("parameter"): item.get("argument")
            for item in (suggestion.get("more") or {}).get("pathParameters")
            or []
        }
        kind, identifier = arguments.get("type"), arguments.get("id")
        if not kind or not identifier:
            return None
        response = timed(
            self.name,
            "places_details",
            lambda: http.get(
                f"{DETAILS_URL}/{kind}/{identifier}",
                headers=_headers("position"),
                timeout=TIMEOUT_S,
            ),
            unit_kind="geocode",
            plan_id=plan_id,
        )
        _raise(response, "TomTom places details")
        coordinates = (response.json().get("position") or {}).get("coordinates")
        return coordinates or None


class TomTomTrafficProvider:
    """Incidents along a corridor of small boxes (the API caps bbox area)."""

    name = "tomtom"

    def incidents(self, route_points=None, plan_id=None):
        boxes = _corridor_boxes(route_points or [])
        if not boxes:
            return []
        fields = (
            "{incidents{type,geometry{type,coordinates},"
            "properties{id,iconCategory,magnitudeOfDelay,delay,from,to}}}"
        )

        def fetch(bbox):
            response = timed(
                self.name,
                "traffic_incidents",
                lambda: http.get(
                    INCIDENTS_URL,
                    headers={"TomTom-Api-Key": api_key()},
                    params={
                        "bbox": bbox,
                        "fields": fields,
                        "timeValidityFilter": "present",
                        "language": "en-GB",
                    },
                    timeout=TIMEOUT_S,
                ),
                plan_id=plan_id,
            )
            _raise(response, "TomTom traffic incidents")
            return response.json().get("incidents") or []

        # One box per ~180 km of corridor, eight of them; in series that was
        # 4.6 s of a 21 s plan (ADR 0019).
        results = parallel.pmap(fetch, boxes)
        found, seen = [], set()
        for result in results:
            if isinstance(result, BaseException):
                # Same contract as before: a refused box loses the incident
                # layer, which the caller already reports and carries on from.
                raise result
            for incident in result:
                item = _incident(incident)
                if item and item["id"] not in seen:
                    seen.add(item["id"])
                    found.append(item)
        return found


def _corridor_boxes(points, limit=MAX_CORRIDOR_BOXES):
    """Small bboxes spread along the route, never one giant rectangle."""
    if not points:
        return []
    step = max(1, len(points) // limit)
    boxes = []
    for lat, lon in points[::step][:limit]:
        boxes.append(
            "{:.5f},{:.5f},{:.5f},{:.5f}".format(
                lon - CORRIDOR_PAD_DEG,
                lat - CORRIDOR_PAD_DEG,
                lon + CORRIDOR_PAD_DEG,
                lat + CORRIDOR_PAD_DEG,
            )
        )
    return boxes


def _incident(incident):
    """Map one TomTom incident into the engine's normalised shape.

    ``geometry`` is usually a ``LineString`` of the stretch of road affected, and
    the request has already paid for it, so it is kept: the client draws it as a
    line. ``lat``/``lon`` stay the midpoint, because that is what anchors the
    popup and what the merge and the corridor filter measure.
    """
    properties = incident.get("properties") or {}
    geometry = incident.get("geometry") or {}
    coordinates = geometry.get("coordinates") or []
    if not coordinates:
        return None
    line = None
    if geometry.get("type") == "LineString":
        # TomTom sends [lon, lat]; the engine stores (lat, lon) everywhere.
        line = [(float(lat), float(lon)) for lon, lat in coordinates]
        lon, lat = coordinates[len(coordinates) // 2]
    else:  # a Point geometry is the pair itself, not a list of pairs
        lon, lat = coordinates
    category = ICON_CATEGORIES.get(
        properties.get("iconCategory"), "traffic"
    )
    description = str(properties.get("from") or properties.get("to") or "")
    return {
        "id": str(properties.get("id") or incident.get("id") or ""),
        "category": category,
        "road": description,
        "region": "",
        "direction": "",
        "content": description,
        "timestamp": "",
        "verified": True,
        "user_post": False,
        "lat": float(lat),
        "lon": float(lon),
        "landmark": None,
        "tier": "exact",
        "approx": False,
        "cleared": False,
        "trusted": True,
        "blocking": category in BLOCKING_CATEGORIES,
        # Kept because the request pays for it: the remaining delay is what
        # turns "roadworks" into "roadworks, +12 min" (ADR 0004 territory).
        "delay_s": float(properties.get("delay") or 0.0),
        "magnitude": properties.get("magnitudeOfDelay"),
        # The surveyed road stretch, or None for a point-only incident.
        "line": line,
    }
