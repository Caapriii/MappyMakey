"""Geoapify adapters: the continuity option when HeiGIT is unreachable.

Geoapify is already in this project for fuel stations and OSM amenity details,
so the same key can carry geocoding and routing when OpenRouteService is down.
Everything here was verified live on 2026-12-04 against the real API:

* routing is ``GET /v1/routing`` — ``POST`` answers 404 "is not supported";
* the geometry is a ``MultiLineString``, one line per leg;
* each step's ``from_index``/``to_index`` are **relative to its own leg**, so
  they must be offset by the points of the preceding legs before they mean
  anything on the flattened route (a 2-leg trip reported 0..2144 then
  0..10959, on 2145 + 10960 points);
* steps carry full instruction text ("Keep left to take R101."), where ORS
  only gives a road name.
"""

import os

import requests

from .. import http
from .base import ProviderUnavailable, timed

API_KEY_ENV = "GEOAPI_API_KEY"
GEOCODE_URL = "https://api.geoapify.com/v1/geocode/search"
# Autocomplete is a different endpoint from search: it is built for prefixes ("durb")
# and bills as its own product, which is why it is only used where the driver is
# typing and only after they have stopped.
AUTOCOMPLETE_URL = "https://api.geoapify.com/v1/geocode/autocomplete"
ROUTING_URL = "https://api.geoapify.com/v1/routing"
TIMEOUT_S = (10, 45)
COUNTRY_FILTER = "countrycode:za"


def api_key():
    """The key, or a clear error naming the missing environment variable."""
    key = (os.getenv(API_KEY_ENV) or "").strip()
    if not key:
        raise ProviderUnavailable(f"{API_KEY_ENV} is missing from .env")
    return key


def _raise(response, service):
    if response.ok:
        return
    raise requests.HTTPError(
        f"{service} returned HTTP {response.status_code}: "
        f"{response.text[:200]}"
    )


class GeoapifyPlacesProvider:
    """Geocoding restricted to South Africa, which is the only market we serve."""

    name = "geoapify"

    def geocode(self, text, plan_id=None):
        response = timed(
            self.name,
            "geocode",
            lambda: http.get(
                GEOCODE_URL,
                params={
                    "text": text,
                    "filter": COUNTRY_FILTER,
                    "limit": 1,
                    "apiKey": api_key(),
                },
                timeout=TIMEOUT_S,
            ),
            unit_kind="geocode",
            plan_id=plan_id,
        )
        _raise(response, "Geoapify geocoding")
        features = response.json().get("features") or []
        if not features:
            return None
        lon, lat = features[0]["geometry"]["coordinates"]
        return float(lat), float(lon)

    def suggest(self, text, limit=5, plan_id=None):
        """Autocomplete candidates for a half-typed place.

        ``format=json`` rather than the default GeoJSON: the flat form already names
        the place and carries its coordinates, so there is no geometry to unpick.
        A blank or one-letter query returns [] without spending a call — the caller
        is a keystroke handler, and "d" is not a search.
        """
        query = str(text or "").strip()
        if len(query) < 2:
            return []
        response = timed(
            self.name,
            "suggest",
            lambda: http.get(
                AUTOCOMPLETE_URL,
                params={
                    "text": query,
                    "filter": COUNTRY_FILTER,
                    "limit": max(1, min(10, int(limit))),
                    "format": "json",
                    "apiKey": api_key(),
                },
                timeout=TIMEOUT_S,
            ),
            unit_kind="geocode",
            plan_id=plan_id,
        )
        _raise(response, "Geoapify autocomplete")
        found = []
        for result in (response.json().get("results") or [])[:limit]:
            name = str(result.get("formatted") or "").strip()
            try:
                lat = float(result["lat"])
                lon = float(result["lon"])
            except (KeyError, TypeError, ValueError):
                continue
            if not name:
                continue
            found.append({"name": name, "lat": lat, "lon": lon})
        return found


class GeoapifyRoutingProvider:
    """Driving routes without live traffic and without polygon avoidance."""

    name = "geoapify"
    supports_traffic = False

    def route(
        self,
        start,
        end,
        waypoints=(),
        avoid_polygons=None,
        use_traffic=False,
        plan_id=None,
    ):
        if avoid_polygons:
            raise ProviderUnavailable(
                "Geoapify routing cannot avoid polygons; keep polygon "
                "avoidance on OpenRouteService."
            )

        places = [start, *(waypoints or ()), end]
        response = timed(
            self.name,
            "routing",
            lambda: http.get(
                ROUTING_URL,
                params={
                    "apiKey": api_key(),
                    "mode": "drive",
                    "waypoints": "|".join(
                        f"{float(lat)},{float(lon)}" for lat, lon in places
                    ),
                },
                timeout=TIMEOUT_S,
            ),
            unit_kind="route",
            plan_id=plan_id,
        )
        _raise(response, "Geoapify routing")
        return parse_route(response.json())


def parse_route(payload):
    """The engine's route dict from a Geoapify routing response.

    Steps are numbered per leg, so their indices are rebased onto the flattened
    geometry here. Skipping that rebase is the subtle failure: the first leg
    looks right and every later leg points at the wrong stretch of road, which
    shows up as nonsense manoeuvres and misplaced incidents.
    """
    features = payload.get("features") or []
    if not features:
        raise ValueError("Geoapify returned no route")

    feature = features[0]
    properties = feature.get("properties") or {}
    geometry = feature.get("geometry") or {}

    raw_lines = geometry.get("coordinates") or []
    if geometry.get("type") == "LineString":
        raw_lines = [raw_lines]

    legs = properties.get("legs") or []
    points = []
    steps = []
    offset = 0

    for index, line in enumerate(raw_lines):
        for lon, lat in line:
            points.append((float(lat), float(lon)))

        leg = legs[index] if index < len(legs) else {}
        for step in leg.get("steps") or ():
            instruction = step.get("instruction") or {}
            steps.append(
                {
                    "name": str(instruction.get("text") or "").strip(),
                    "start": offset + int(step.get("from_index") or 0),
                    "end": offset + int(step.get("to_index") or 0),
                }
            )
        offset += len(line)

    return {
        "points": points,
        "distance_km": float(properties.get("distance") or 0.0) / 1000,
        "duration_h": float(properties.get("time") or 0.0) / 3600,
        "steps": steps,
    }
