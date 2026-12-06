"""Live incidents: fetch the feed, place what it says on the route, and route
around what blocks it.

The vocabulary lives in `incident_text`, the merge rules in `incident_merge`;
this module is the orchestration the page and `core/providers` call."""

import json
import math

import requests

from geo import haversine_km

from incident_text import (
    BLOCKING_CATEGORIES,
    LANDMARK_AVOIDABLE,
    MAX_LANDMARK_GEOCODES,
    TIER_CORRIDOR,
    TIER_EXACT,
    TIER_LANDMARK,
    _dedupe_key,
    _in_sa,
    _landmark_query,
    _road_code,
    normalize_item,
)


FEED_URL = "https://trafficlive.co.za/live/api/feed.json"
REQUEST_TIMEOUT_S = 20
USER_AGENT = "MappyMakey/1.0 (+https://github.com/Caapriii/MappyMakey)"
DEFAULT_BUFFER_M = 250.0
MAX_AVOID_POLYGONS = 12

# A live detour is only worth taking while it stays short: anything that adds
# more driving than this is refused and the direct route is kept instead. The
# allowance grows with trip length but is always capped.
INCIDENT_AVOID_PASSES = 2
INCIDENT_AVOID_MAX_EXTRA_KM = 25.0
INCIDENT_AVOID_MIN_EXTRA_KM = 5.0
INCIDENT_AVOID_EXTRA_FRACTION = 0.15

def fetch_incidents():
    """Fetch and normalise the live feed. Raises on transport/format errors."""
    from core import http  # deferred: see core/__init__'s re-exports

    response = http.get(
        FEED_URL,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        timeout=REQUEST_TIMEOUT_S,
    )
    response.raise_for_status()
    payload = response.json()
    raw_items = (
        payload.get("feed")
        or payload.get("feedItems")
        or payload.get("events")
        or []
    )
    if not isinstance(raw_items, list):
        raise ValueError("Traffic feed did not contain an incident list.")
    incidents = []
    seen = set()
    for raw in raw_items:
        if not isinstance(raw, dict) or not raw.get("id"):
            continue
        item = normalize_item(raw)
        key = _dedupe_key(item)
        if key in seen:
            continue
        seen.add(key)
        incidents.append(item)
    return incidents


def resolve_landmarks(items, geocoder=None, max_items=MAX_LANDMARK_GEOCODES):
    """Give landmark-tier items coordinates; downgrade the ones that fail.

    Up to twelve geocodes, each ~0.6 s, were 7 s of a plan in the worst case; they
    are independent, so they go out together (ADR 0019). The cap still applies —
    an incident beyond it is downgraded rather than silently dropped.
    """
    from core import parallel

    if geocoder is None:
        from routing import geocode as geocoder

    pending = [
        item
        for item in items
        if item.get("tier") == TIER_LANDMARK and item.get("lat") is None
    ]
    for item in pending[max_items:]:
        item["tier"] = TIER_CORRIDOR
    attempted = pending[:max_items]
    if not attempted:
        return items

    def lookup(item):
        point = geocoder(_landmark_query(item))
        if point is None:
            return None
        lat, lon = float(point[0]), float(point[1])
        # Outside the country the feed serves: not usable, not worth keeping.
        return (lat, lon) if _in_sa(lat, lon) else None

    for item, result in zip(attempted, parallel.pmap(lookup, attempted)):
        if isinstance(result, BaseException) or result is None:
            item["tier"] = TIER_CORRIDOR
            continue
        item["lat"], item["lon"] = result
        item["approx"] = True
    return items


def snap_corridor(items, route_points, steps):
    """Place highway-only items on the route's matching road segment."""
    if not route_points or not steps:
        return items
    for item in items:
        if item.get("tier") != TIER_CORRIDOR or item.get("lat") is not None:
            continue
        code = _road_code(item.get("road")) or _road_code(item.get("content"))
        if not code:
            continue
        best_index = None
        best_span = 0
        for step in steps:
            if _road_code(step.get("name")) != code:
                continue
            start, end = step.get("start"), step.get("end")
            if start is None or end is None:
                continue
            span = end - start
            if span > best_span:
                best_span = span
                best_index = (start + end) // 2
        if best_index is None or not (0 <= best_index < len(route_points)):
            continue
        lat, lon = route_points[best_index]
        item["lat"], item["lon"] = float(lat), float(lon)
        item["approx"] = True
    return items


def incidents_near_route(items, route_points, corridor_km=10.0):
    """Keep placed incidents near the route, plus unplaced corridor items."""
    if not route_points:
        return []
    sample = route_points[::5] or route_points
    kept = []
    for item in items:
        if item.get("lat") is None or item.get("lon") is None:
            if item.get("tier") == TIER_CORRIDOR:
                kept.append(item)
            continue
        point = (item["lat"], item["lon"])
        if min(haversine_km(point, ref) for ref in sample) <= corridor_km:
            kept.append(item)
    return kept


def _square_ring(lat, lon, buffer_m):
    """A small closed GeoJSON ring (lon, lat order) around a point."""
    dlat = buffer_m / 111_320.0
    dlon = buffer_m / (111_320.0 * max(math.cos(math.radians(lat)), 0.01))
    return [
        [lon - dlon, lat - dlat],
        [lon + dlon, lat - dlat],
        [lon + dlon, lat + dlat],
        [lon - dlon, lat + dlat],
        [lon - dlon, lat - dlat],
    ]


def avoid_polygons(items, buffer_m=DEFAULT_BUFFER_M, max_polygons=MAX_AVOID_POLYGONS):
    """GeoJSON MultiPolygon of blockages ORS should route around, or None.

    Only confident points may avoid anything; an approximate (landmark) point
    may avoid only a genuine closure. Corridor/region items never qualify, and
    neither does an event that is cleared or unverified (``blocking``).
    """
    rings = []
    for item in items:
        if item.get("lat") is None or item.get("lon") is None:
            continue
        tier = item.get("tier")
        if tier not in (TIER_EXACT, TIER_LANDMARK):
            continue
        category = item.get("category")
        blocking = item.get("blocking")
        if blocking is None:  # hand-built items predate the derived flag
            blocking = category in BLOCKING_CATEGORIES
        if not blocking:
            continue
        if tier == TIER_LANDMARK and category not in LANDMARK_AVOIDABLE:
            continue
        rings.append([_square_ring(item["lat"], item["lon"], buffer_m)])
        if len(rings) >= max_polygons:
            break
    if not rings:
        return None
    return {"type": "MultiPolygon", "coordinates": rings}


def _polygon_count(polygons):
    return len((polygons or {}).get("coordinates") or [])


def _polygon_key(polygons):
    """Stable identity of a MultiPolygon, so one detour is never retried."""
    return json.dumps(polygons, sort_keys=True, default=float)


def detour_budget_km(distance_km):
    """Extra kilometres a live detour may cost before the direct route wins."""
    try:
        distance = max(0.0, float(distance_km))
    except (TypeError, ValueError):
        distance = 0.0
    return min(
        INCIDENT_AVOID_MAX_EXTRA_KM,
        max(INCIDENT_AVOID_MIN_EXTRA_KM, distance * INCIDENT_AVOID_EXTRA_FRACTION),
    )


def traffic_incidents(route_points=None, plan_id=None):
    """Live incidents through the configured ``TrafficProvider`` (ADR 0005).

    ``fetch_incidents`` above is the community feed (trafficlive): it publishes
    everything and needs no corridor, so it stays as it was. A commercial
    provider is corridor-scoped, which is why this one takes the route.

    Merging the two — community items deduped against vendor items — is
    ADR 0005 decision 4 and is not implemented yet. Until it is, the app reads
    the community feed and this function is the seam for the other source.
    """
    from core.providers import get_traffic_provider

    return get_traffic_provider().incidents(
        route_points=route_points,
        plan_id=plan_id,
    )


def traffic_source_name():
    """Name of the configured traffic provider, for provenance labels."""
    from core.providers import get_traffic_provider

    try:
        return get_traffic_provider().name
    except Exception:
        return "vendor"


def extra_traffic_incidents(route_points=None, plan_id=None):
    """Vendor incidents for the route corridor, or [] when none is configured.

    ``traffic_incidents`` would happily call the *local* provider too, which is
    the community feed — and the app already holds that from ``fetch_incidents``.
    Asking for it twice would double every one of its items before the merge ever
    saw them, so this returns nothing while the traffic provider is the feed.
    """
    from core.providers import get_traffic_provider

    provider = get_traffic_provider()
    if provider.name == "local":
        return []
    return provider.incidents(route_points=route_points, plan_id=plan_id)


def place_incidents(items, route_points, steps, corridor_km=10.0, geocoder=None):
    """Resolve, snap and keep only the incidents that can be drawn on the map."""
    resolve_landmarks(items, geocoder=geocoder)
    near = incidents_near_route(items, route_points, corridor_km=corridor_km)
    snap_corridor(near, route_points, steps)
    return [item for item in near if item.get("lat") is not None]


def _is_avoid_limit_error(error):
    """True for the hosted-ORS "avoid areas" length ceiling (error 2004)."""
    return "avoid area" in str(error).casefold()


def avoid_blockages(
    plain,
    items,
    reroute,
    corridor_km=10.0,
    geocoder=None,
    max_passes=INCIDENT_AVOID_PASSES,
    budget_km=None,
    max_route_km=None,
):
    """Route around live blockages, then re-check the detour it produced.

    ``reroute(polygons)`` returns a fresh route for the same journey. The plain
    route is kept whenever nothing is left to avoid, a detour costs more than
    the budget, the road is longer than the router can avoid on, or the
    provider refuses one — so trying can only ever help.

    Returns ``(route, incidents, result)``. ``result`` is ``None`` when the
    route carried no blockage at all; otherwise it records the trade-off and
    the polygons that produced the accepted route.
    """
    plain_distance = float(plain.get("distance_km") or 0.0)
    incidents = place_incidents(
        items,
        plain.get("points") or [],
        plain.get("steps") or [],
        corridor_km,
        geocoder,
    )
    blockages = _polygon_count(avoid_polygons(incidents))
    if not blockages:
        return plain, incidents, None

    budget = (
        detour_budget_km(plain_distance) if budget_km is None else budget_km
    )
    best, best_incidents, best_polygons = plain, incidents, None
    remaining = blockages
    skipped_extra_km, refused, error = None, None, None
    tried = set()

    if max_route_km is not None and plain_distance > float(max_route_km):
        refused = "too-long"

    for _ in range(0 if refused else max(1, max_passes)):
        polygons = avoid_polygons(best_incidents)
        key = _polygon_key(polygons)
        if not polygons or key in tried:
            break
        tried.add(key)
        try:
            candidate = reroute(polygons)
        except (requests.RequestException, ValueError) as failure:
            if _is_avoid_limit_error(failure):
                refused = "too-long"
            else:
                error = failure
            break
        extra_km = float(candidate.get("distance_km") or 0.0) - plain_distance
        if extra_km > budget:
            skipped_extra_km = extra_km
            refused = "budget"
            break
        # A detour opens new road, so what blocks *that* road has to be found
        # before the swap is judged: trading three closures for four is worse
        # than driving through the ones we started with.
        candidate_incidents = place_incidents(
            items,
            candidate.get("points") or [],
            candidate.get("steps") or [],
            corridor_km,
            geocoder,
        )
        cleared = _polygon_count(avoid_polygons(candidate_incidents))
        if cleared >= remaining:
            refused = "no-gain"
            break
        best, best_incidents, best_polygons = candidate, candidate_incidents, polygons
        remaining = cleared
        if not remaining:
            break

    extra_km = float(best.get("distance_km") or 0.0) - plain_distance
    extra_h = float(best.get("duration_h") or 0.0) - float(
        plain.get("duration_h") or 0.0
    )
    result = {
        "blockages_before": blockages,
        "blockages_after": remaining,
        "extra_km": round(max(0.0, extra_km), 1),
        "extra_minutes": round(max(0.0, extra_h) * 60),
        "budget_km": round(float(budget), 1),
        "skipped_extra_km": (
            None if skipped_extra_km is None else round(skipped_extra_km, 1)
        ),
        "refused": refused,
        "polygons": best_polygons,
        "error": error,
    }
    return best, best_incidents, result
