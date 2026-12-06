import json
import os
import re
from urllib.parse import quote, quote_plus

import requests

from dotenv import load_dotenv

load_dotenv()  # reads the .env file
API_KEY = os.getenv("ORS_API_KEY")

SECRET_ENV_VARS = ("ORS_API_KEY", "GEOAPI_API_KEY", "TOMTOM_API_KEY")

GEOCODE_URL = "https://api.heigit.org/pelias/v1/search"
DIRECTIONS_URL = "https://api.heigit.org/openrouteservice/v2/directions/driving-car/geojson"

# ORS refuses to move a coordinate more than 350 m onto the road graph by
# default, which hard-fails rural destinations and off-road stations.
SNAP_RADIUS_M = 2000
# Hosted ORS rejects avoid-area requests longer than this (error 2004:
# "with avoid areas, the approximated route distance must not be greater than
# 150000.0 meters"). A self-hosted backend (ADR 0002) has no such ceiling, so
# set this to None when running one.
AVOID_MAX_ROUTE_KM = 150.0
# Street-level matches beat administrative centroids, which can land in a field.
PREFERRED_GEOCODE_LAYERS = (
    "address",
    "street",
    "venue",
    "locality",
    "neighbourhood",
)


class RoutePointUnreachable(requests.RequestException):
    """ORS could not snap one of the requested points onto a drivable road."""

    def __init__(self, message, coordinate_index=None):
        super().__init__(message)
        self.coordinate_index = coordinate_index


def redact_secrets(text):
    """Strip configured API keys (raw and URL-encoded) out of a message."""
    values = {API_KEY, *(os.getenv(name) for name in SECRET_ENV_VARS)}
    for value in values:
        if not value:
            continue
        for form in {value, quote(value, safe=""), quote_plus(value)}:
            text = text.replace(form, "[redacted]")
    return text


def _provider_error(response):
    """(error code, coordinate index) from an ORS error body, if present."""
    try:
        payload = json.loads(response.text)
    except ValueError:
        return None, None
    if not isinstance(payload, dict):
        return None, None
    error = payload.get("error")
    if not isinstance(error, dict):
        return None, None
    message = str(error.get("message") or "")
    match = re.search(r"coordinate (\d+)", message)
    return error.get("code"), int(match.group(1)) if match else None


def _raise_for_provider_error(response, service):
    try:
        response.raise_for_status()
    except requests.HTTPError:
        code, coordinate_index = _provider_error(response)
        detail = redact_secrets(response.text.strip())
        if not detail:
            detail = "No response details returned."
        if len(detail) > 500:
            detail = f"{detail[:497]}..."
        if code == 2010:
            raise RoutePointUnreachable(
                f"{service} could not find a drivable road near one of the "
                f"requested points: {detail}",
                coordinate_index=coordinate_index,
            ) from None
        raise requests.HTTPError(
            f"{service} returned HTTP {response.status_code}: {detail}"
        ) from None


def _preferred_feature(features):
    """Prefer street-level matches over administrative centroids."""
    for feature in features:
        layer = (feature.get("properties") or {}).get("layer")
        if layer in PREFERRED_GEOCODE_LAYERS:
            return feature
    return features[0]


def _ors_geocode(place):
    """Raw ORS geocode. Only ``core.providers.ors`` may call this."""
    from core import http  # deferred: see core/__init__'s re-exports

    r = http.get(
        GEOCODE_URL,
        params={
            "text": place,
            "boundary.country": "ZA",
            "size": 5,
        },
        headers={"Authorization": API_KEY},
        timeout=15,
    )
    _raise_for_provider_error(r, "OpenRouteService geocoding")
    features = r.json()["features"]
    if not features:
        return None
    lon, lat = _preferred_feature(features)["geometry"]["coordinates"]
    return lat, lon


def _ors_route(start, end, waypoints=None, avoid_polygons=None):
    """Raw ORS directions. Only ``core.providers.ors`` may call this.

    ``avoid_polygons`` is a GeoJSON Polygon/MultiPolygon (e.g. around live
    road closures) that ORS must route around. Per-step road names are
    returned so highway-only incidents can be placed on this route.
    """
    locations = [start, *(waypoints or []), end]
    body = {
        "coordinates": [[lon, lat] for lat, lon in locations],
        "radiuses": [SNAP_RADIUS_M] * len(locations),
        "instructions": True,
    }
    if avoid_polygons:
        body["options"] = {"avoid_polygons": avoid_polygons}
    from core import http  # deferred: see core/__init__'s re-exports

    r = http.post(
        DIRECTIONS_URL,
        json=body,
        headers={"Authorization": API_KEY},
        timeout=30,
    )
    _raise_for_provider_error(r, "OpenRouteService directions")
    feature = r.json()["features"][0]
    points = [(lat, lon) for lon, lat in feature["geometry"]["coordinates"]]  # flip for folium
    summary = feature["properties"]["summary"]
    steps = []
    for segment in feature["properties"].get("segments") or []:
        for step in segment.get("steps") or []:
            name = str(step.get("name") or "").strip()
            way_points = step.get("way_points")
            if name and isinstance(way_points, list) and len(way_points) == 2:
                steps.append(
                    {
                        "name": name,
                        "start": way_points[0],
                        "end": way_points[1],
                        # ORS returns a full sentence per manoeuvre too; the
                        # `instructions: True` below pays for it either way.
                        "instruction": str(
                            step.get("instruction") or ""
                        ).strip(),
                        # ORS types are numeric and 0 means "turn left", so it
                        # must not be collapsed by a truthiness check.
                        "maneuver": (
                            ""
                            if step.get("type") is None
                            else str(step.get("type")).strip()
                        ),
                    }
                )
    return {
        "points": points,
        "distance_km": summary["distance"] / 1000,
        "duration_h": summary["duration"] / 3600,
        "steps": steps,
    }


# An upstream outage should degrade, not fail. If the configured provider cannot
# be reached at all, retry once on a fallback vendor. This is not hypothetical:
# api.heigit.org and api.openrouteservice.org resolve to one host (129.206.5.53)
# and both refused connections on 2026-12-04, taking geocoding and routing down
# together. Set ROUTING_FALLBACK=none / PLACES_FALLBACK=none to opt out.
#
# A refused connection means the provider is unreachable and nothing was spent, so
# trying another one is free. A *timeout* is not the same thing: the provider may
# have done the work and charged for it, and the retry would plan a route without
# the traffic data or the waypoints the first request was given — a route from a
# different provider, silently. So a timed-out route is reported as a failure,
# while a timed-out geocode (cheap, side-effect free) does fall through.
UNREACHABLE = (requests.ConnectionError,)
UNREACHABLE_OR_SLOW = (requests.ConnectionError, requests.Timeout)
DEFAULT_FALLBACK = "geoapify"


def _provider_name(getter):
    """A provider's name, or why there is none. Never raises."""
    try:
        return getter().name
    except Exception as error:  # missing key, unknown name, bad config
        return f"unavailable:{type(error).__name__}"


def provider_fingerprint():
    """Which providers a cached answer came from.

    ``st.cache_data`` keys on arguments alone, so without this a route fetched
    from the fallback during an outage is served for the rest of the TTL after
    the primary recovers — switching ``ROUTING_PROVIDER`` would appear to do
    nothing. Callers pass this as a cache argument.
    """
    from core.providers import get_places_provider, get_routing_provider

    return (
        f"route={_provider_name(get_routing_provider)}"
        f"|places={_provider_name(get_places_provider)}"
    )


def _fallback(getter, env_name):
    """The fallback provider, or None when disabled or unusable.

    The broad except is deliberate: a fallback that cannot be constructed
    (unknown name, missing key) must not mask the original outage error, so it
    simply returns None and the caller re-raises.
    """
    name = (os.getenv(env_name) or DEFAULT_FALLBACK).strip().lower()
    if name in {"", "none", "off", "disabled"}:
        return None
    try:
        return getter(name)
    except Exception:
        return None


def geocode(place, *, plan_id=None):
    """Geocode through the configured ``PlacesProvider`` (ADR 0005)."""
    from core.providers import get_places_provider

    provider = get_places_provider()
    try:
        return provider.geocode(place, plan_id=plan_id)
    except UNREACHABLE_OR_SLOW:
        fallback = _fallback(get_places_provider, "PLACES_FALLBACK")
        if fallback is None or fallback.name == provider.name:
            raise
        return fallback.geocode(place, plan_id=plan_id)


def get_route(
    start,
    end,
    waypoints=None,
    avoid_polygons=None,
    *,
    use_traffic=None,
    plan_id=None,
):
    """Route through the configured ``RoutingProvider`` (ADR 0005).

    ``use_traffic=None`` means "ask the provider": TomTom advertises
    ``supports_traffic`` and gets live traffic, ORS and Geoapify do not and are
    called without it (ORS raises rather than pretending otherwise).

    The import is deliberately local: ``core.providers.ors`` imports the raw
    ORS functions above, so a module-level import here would be a cycle. Every
    existing caller keeps calling this and automatically gets whatever
    ``ROUTING_PROVIDER`` names.
    """
    from core.providers import get_routing_provider

    provider = get_routing_provider()
    traffic = (
        getattr(provider, "supports_traffic", False)
        if use_traffic is None
        else bool(use_traffic)
    )
    try:
        return provider.route(
            start,
            end,
            waypoints=tuple(waypoints or ()),
            avoid_polygons=avoid_polygons,
            use_traffic=traffic,
            plan_id=plan_id,
        )
    except UNREACHABLE:
        fallback = _fallback(get_routing_provider, "ROUTING_FALLBACK")
        if fallback is None or fallback.name == provider.name:
            raise
        return fallback.route(
            start,
            end,
            waypoints=tuple(waypoints or ()),
            avoid_polygons=avoid_polygons,
            use_traffic=getattr(fallback, "supports_traffic", False),
            plan_id=plan_id,
        )
