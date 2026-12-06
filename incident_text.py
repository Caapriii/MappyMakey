"""What the traffic feed says: tiers, categories, and the parsing that turns
a feed row into a normalised incident.

Deliberately app-free — stdlib only — because `incidents.py` is imported by
`core/providers` and this module must never take part in an import cycle."""

import re
from datetime import datetime, timedelta, timezone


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
