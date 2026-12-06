"""Live traffic incidents from trafficlive.co.za, placed as best we can.

The public feed publishes coordinates for only about half its events. The rest
name a road and often a cross-street or interchange, so every incident is given
a confidence tier:

``exact``    the feed supplied coordinates.
``landmark`` no coordinates, but a named cross-street/interchange that can be
             geocoded to an approximate point.
``corridor`` only a highway reference; snapped onto the driven route.
``region``   neither coordinates nor a usable landmark; never shown.

Approximate positions may inform the map, but only a genuine blockage on a
confident point is ever allowed to force a detour — and only while it is
trusted (verified, or not a user post) and still active (the body has not
reported the road cleared or reopened).
"""

import json
import math
import re
from datetime import datetime, timedelta, timezone

import requests


from geo import haversine_km

FEED_URL = "https://trafficlive.co.za/live/api/feed.json"
REQUEST_TIMEOUT_S = 20
USER_AGENT = "MappyMakey/1.0 (+https://github.com/Caapriii/MappyMakey)"
DEFAULT_FRESH_MINUTES = 120
MAX_LANDMARK_GEOCODES = 12

TIER_EXACT = "exact"
TIER_LANDMARK = "landmark"
TIER_CORRIDOR = "corridor"
TIER_REGION = "region"

# Categories worth routing around at all; the rest are informational only.
# Every category the live feed published on 2026-12-01 is listed, so a category
# that appears out of nowhere stays informational until someone opts it in.
BLOCKING_CATEGORIES = frozenset(
    {"closure", "crash", "fatal_crash", "accident", "protest"}
)
INFORMATIONAL_CATEGORIES = frozenset({"hazard", "roadworks", "traffic"})
KNOWN_CATEGORIES = BLOCKING_CATEGORIES | INFORMATIONAL_CATEGORIES
# An approximate position may only force a detour for a real blockage.
LANDMARK_AVOIDABLE = frozenset({"closure"})
# The feed announces openings in the body, not in the category: a crash that is
# "now clear" keeps its crash category, so the text has to override it.
CLEARED_MARKERS = (
    "\u2705",  # the feed's "resolved" tick
    "now clear",
    "is clear",
    "has cleared",
    "been cleared",
    "cleared",
    "reopened",
    "re-opened",
    "open to traffic",
    "all lanes open",
    "lanes reopened",
)
# i-traffic timestamps ("1/12/26, 18:53") carry no zone; the feed is South
# African, so they are read as SAST. The ISO ``timestamp`` field wins when both
# are present.
ITRAFFIC_TIME_FORMAT = "%d/%m/%y, %H:%M"
ITRAFFIC_TIMEZONE = timezone(timedelta(hours=2))

SA_LAT_RANGE = (-35.5, -21.5)
SA_LON_RANGE = (15.5, 33.5)

DEFAULT_BUFFER_M = 250.0
MAX_AVOID_POLYGONS = 12

# A live detour is only worth taking while it stays short: anything that adds
# more driving than this is refused and the direct route is kept instead. The
# allowance grows with trip length but is always capped.
INCIDENT_AVOID_PASSES = 2
INCIDENT_AVOID_MAX_EXTRA_KM = 25.0
INCIDENT_AVOID_MIN_EXTRA_KM = 5.0
INCIDENT_AVOID_EXTRA_FRACTION = 0.15

SECTION_SPLIT = "\u2022"  # the "road • direction • ramp" separator in the feed
_HIGHWAY_CODE = re.compile(r"\b([NMR]\d{1,3})\b", re.IGNORECASE)
_LANDMARK = re.compile(
    r"\b(?:at|before|after)\s+"
    r"((?:the\s+)?[A-Z][A-Za-z0-9'&/()\-]*"
    r"(?:\s+[A-Za-z0-9'&/()\-]+){0,5})"
)
_DIRECTION_WORDS = frozenset(
    {
        "northbound",
        "southbound",
        "eastbound",
        "westbound",
        "inbound",
        "outbound",
        "north",
        "south",
        "east",
        "west",
        "unknown",
    }
)


def _truthy(value):
    """Feed booleans arrive as real booleans now, but tolerate strings too."""
    if isinstance(value, str):
        return value.strip().casefold() in {"1", "true", "yes", "y"}
    return bool(value)


def _is_cleared(content):
    """True when the body says the road has reopened or the event is over."""
    text = str(content or "").casefold()
    return any(marker in text for marker in CLEARED_MARKERS)


def _in_sa(lat, lon):
    return (
        SA_LAT_RANGE[0] <= lat <= SA_LAT_RANGE[1]
        and SA_LON_RANGE[0] <= lon <= SA_LON_RANGE[1]
    )


def _coords(raw):
    """(lat, lon) as floats when the feed supplied a usable pair, else None."""
    lat, lon = raw.get("latitude"), raw.get("longitude")
    if lat in (None, "") or lon in (None, ""):
        return None
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return None
    return (lat, lon) if _in_sa(lat, lon) else None


def _road_code(text):
    """First highway code in a string ('N1 (Pretoria Main Rd)' -> 'N1')."""
    match = _HIGHWAY_CODE.search(text or "")
    return match.group(1).upper() if match else None


def _looks_like_highway(text):
    """True when the text names only a highway and/or a direction."""
    words = [word for word in re.split(r"[\s/]+", (text or "").strip()) if word]
    if not words:
        return False
    for word in words:
        token = word.strip(",().").casefold()
        if not token or token in _DIRECTION_WORDS:
            continue
        if _HIGHWAY_CODE.fullmatch(word.strip(",().")):
            continue
        return False
    return True


def _clean_landmark(text):
    text = re.sub(r"\s+", " ", (text or "")).strip(" .,-")
    text = re.sub(r"^Ramp\s+(?:to|from)\s+", "", text, flags=re.IGNORECASE)
    # Drop the sentence that follows the place name ("... is now clear",
    # "... 1 lane(s) of 3 closed", "... shoulder closed").
    text = re.split(
        r"\s+(?:is|was|has|have|causing|because|due|expect"
        r"|closed|blocked|cleared|lane|shoulder|roadwork)\b",
        text,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    return re.sub(r"\s+\d+\s*$", "", text).strip(" .,-")


def _accept_landmark(candidate):
    candidate = _clean_landmark(candidate)
    if len(candidate) < 3 or not re.search(r"[A-Za-z]", candidate):
        return None
    if _looks_like_highway(candidate):
        return None
    if candidate.casefold() in {"reported location", "active road corridor"}:
        return None
    return candidate


def _landmark_from_location(raw):
    """The interchange/ramp segment of an i-traffic 'road • dir • ramp' string."""
    parts = [part.strip() for part in (raw.get("location") or "").split(SECTION_SPLIT)]
    if len(parts) < 3:
        return None
    candidate = re.sub(r"^Ramp\s+(?:to|from)\s+", "", parts[2], flags=re.IGNORECASE)
    return _accept_landmark(candidate)


def _landmark_from_content(raw):
    """A named cross-street mentioned in the free-text body."""
    for match in _LANDMARK.finditer(raw.get("content") or ""):
        candidate = _accept_landmark(match.group(1))
        if candidate:
            return candidate
    return None


def landmark_text(raw):
    """Bare landmark name, or None when the item names no usable place."""
    return _landmark_from_location(raw) or _landmark_from_content(raw)


def normalize_item(raw):
    """Turn one feed record into the flat shape the app consumes."""
    point = _coords(raw)
    category = str(raw.get("category") or "traffic").strip().lower()
    road = str(raw.get("roadwayName") or raw.get("location") or "").strip()
    item = {
        "id": str(raw.get("id") or ""),
        "category": category,
        "road": road,
        "region": str(raw.get("region") or "").strip(),
        "direction": str(raw.get("direction") or "").strip(),
        "content": str(raw.get("content") or "").strip(),
        "timestamp": str(
            raw.get("timestamp") or raw.get("lastUpdated") or ""
        ).strip(),
        "verified": _truthy(raw.get("verified")),
        "user_post": _truthy(raw.get("isUserPost")),
        "lat": point[0] if point else None,
        "lon": point[1] if point else None,
        "landmark": None,
        "tier": TIER_EXACT if point else TIER_REGION,
        "approx": False,
        # This feed publishes prose and a point, never a road stretch; only a
        # vendor incident carries the surveyed geometry to draw a line from.
        "line": None,
    }
    # Only a trusted, still-active blockage may ever move the route: an
    # unverified community post, or an event the body reports as cleared, is
    # shown on the map but must never force a detour.
    item["cleared"] = _is_cleared(item["content"])
    item["trusted"] = item["verified"] or not item["user_post"]
    item["blocking"] = (
        category in BLOCKING_CATEGORIES
        and item["trusted"]
        and not item["cleared"]
    )
    if point:
        return item
    item["landmark"] = landmark_text(raw)
    if item["landmark"]:
        item["tier"] = TIER_LANDMARK
    elif _road_code(road) or _road_code(item["content"]):
        item["tier"] = TIER_CORRIDOR
    return item


def _dedupe_key(item):
    """Identity of one event: two sources publish the same closure verbatim."""
    if item.get("lat") is not None and item.get("lon") is not None:
        where = (round(float(item["lat"]), 3), round(float(item["lon"]), 3))
    else:
        where = (item.get("road"), item.get("landmark"))
    return (item.get("category"), where, item.get("content"))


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


def _parse_timestamp(value):
    if not value:
        return None
    text = str(value).strip()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = datetime.strptime(text, ITRAFFIC_TIME_FORMAT)
        except ValueError:
            return None
        return parsed.replace(tzinfo=ITRAFFIC_TIMEZONE)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def recent_incidents(items, minutes=DEFAULT_FRESH_MINUTES, now=None):
    """Keep incidents newer than ``minutes`` (unparseable dates are kept)."""
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=minutes)
    kept = []
    for item in items:
        stamp = _parse_timestamp(item.get("timestamp"))
        if stamp is None or stamp >= cutoff:
            kept.append(item)
    return kept


def _landmark_query(item):
    landmark = item.get("landmark")
    if not landmark:
        return ""
    region = item.get("region")
    if region:
        return f"{landmark}, {region}, South Africa"
    return f"{landmark}, South Africa"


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


# Two feeds describe the same closure differently: TomTom gives a surveyed point
# and a category, the community feed gives prose and a landmark. Merging has to
# be conservative in both directions — two dots on one closure look like a bug,
# and folding two real closures into one hides a road user's report.
MERGE_RADIUS_KM = 1.0
# At this distance two markers are visually the same dot, so they merge even when
# their categories differ — a jam and roadworks at one junction are one thing on
# screen, and the merge keeps both descriptions and the more severe category.
SAME_PLACE_KM = 0.15
GENERIC_CATEGORIES = frozenset({"traffic", "hazard"})
_CATEGORY_RANK = {
    "closure": 4,
    "fatal_crash": 4,
    "crash": 3,
    "accident": 3,
    "protest": 3,
    "roadworks": 2,
    "hazard": 1,
    "traffic": 0,
}
_TIER_RANK = {TIER_EXACT: 3, TIER_LANDMARK: 2, TIER_CORRIDOR: 1, TIER_REGION: 0}


def merge_incidents(groups, radius_km=MERGE_RADIUS_KM):
    """One item per real event across sources, with the details combined.

    ``groups`` is ``[(source_name, items), ...]`` in priority order: earlier
    sources win ties, because a vendor's surveyed point beats one geocoded from
    prose.

    Location decides first: two items within ``SAME_PLACE_KM`` are one dot on
    screen whatever their categories or road names say — a junction roadworks
    reported once per road is the same hole in the ground. Beyond that, items
    merge only when their categories are compatible, their named roads do not
    conflict, and they are within ``radius_km``.

    Nothing is thrown away: distinct descriptions are joined, the most precise
    coordinates win, and every contributing source is listed on the result.
    """
    clusters = []

    for source, items in groups:
        for item in items or ():
            match = next(
                (
                    cluster
                    for cluster in clusters
                    if _should_merge(cluster["item"], item, radius_km)
                ),
                None,
            )
            if match is None:
                clusters.append({"item": dict(item), "sources": {source}})
            else:
                match["item"] = _combine(match["item"], item)
                match["sources"].add(source)

    merged = []
    for cluster in clusters:
        item = cluster["item"]
        item["sources"] = sorted(cluster["sources"])
        merged.append(item)
    return merged


def _should_merge(first, second, radius_km):
    """Same dot wins outright; otherwise location plus compatible descriptions."""
    if _within_radius(first, second, SAME_PLACE_KM):
        return True
    return (
        _merge_compatible(first, second)
        and _road_compatible(first, second)
        and _within_radius(first, second, radius_km)
    )


def _merge_compatible(first, second):
    category = first.get("category")
    other = second.get("category")
    if category == other:
        return True
    return category in GENERIC_CATEGORIES or other in GENERIC_CATEGORIES


def _road_compatible(first, second):
    """Different named roads are different events, however close they are."""
    code_a = _road_code(first.get("road")) or _road_code(first.get("content"))
    code_b = _road_code(second.get("road")) or _road_code(second.get("content"))
    return not (code_a and code_b and code_a != code_b)


def _within_radius(first, second, radius_km):
    if None in (first.get("lat"), first.get("lon"), second.get("lat"), second.get("lon")):
        return False
    return (
        haversine_km(
            (first["lat"], first["lon"]),
            (second["lat"], second["lon"]),
        )
        <= radius_km
    )


def _combine(base, other):
    """Fold ``other`` into ``base``, keeping the better of every field."""
    merged = dict(base)

    if _CATEGORY_RANK.get(other.get("category"), 1) > _CATEGORY_RANK.get(
        merged.get("category"), 1
    ):
        merged["category"] = other.get("category")

    # Coordinates and geometry come from the more precise tier; ties keep the
    # base's, so a merge never stacks two copies of the same road stretch.
    if _TIER_RANK.get(other.get("tier"), 0) > _TIER_RANK.get(merged.get("tier"), 0):
        merged["lat"] = other.get("lat")
        merged["lon"] = other.get("lon")
        merged["tier"] = other.get("tier")
        merged["approx"] = other.get("approx", False)
        merged["line"] = other.get("line")
    elif not merged.get("line") and other.get("line"):
        # Same precision, but only one of them surveyed the road: keep it.
        merged["line"] = other["line"]

    descriptions = [
        text for text in (merged.get("content"), other.get("content")) if text
    ]
    # A merge can span two road names (a junction reported once per road); the
    # second one would otherwise vanish, so it joins the description.
    other_road = str(other.get("road") or "").strip()
    if (
        other_road
        and other_road != merged.get("road")
        and other_road not in descriptions
    ):
        descriptions.append(other_road)
    merged["content"] = " · ".join(dict.fromkeys(descriptions))

    for field in ("road", "region", "direction", "timestamp", "landmark"):
        if not merged.get(field) and other.get(field):
            merged[field] = other[field]

    merged["delay_s"] = max(
        float(merged.get("delay_s") or 0.0),
        float(other.get("delay_s") or 0.0),
    )
    # One source vouching for it is enough to trust it; both must agree it
    # cleared before it stops blocking, because a stale feed can lag a reopening.
    merged["verified"] = bool(merged.get("verified")) or bool(other.get("verified"))
    merged["trusted"] = bool(merged.get("trusted")) or bool(other.get("trusted"))
    merged["cleared"] = bool(merged.get("cleared")) and bool(other.get("cleared"))
    merged["blocking"] = (
        merged.get("category") in BLOCKING_CATEGORIES
        and merged["trusted"]
        and not merged["cleared"]
    )
    merged["merged"] = True
    return merged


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


