"""Two feeds describing the same closure.

The community feed gives prose and a landmark; a commercial vendor gives a
surveyed point and a category. Merging has to be conservative in both
directions: two dots on one closure look like a bug, and folding two real
closures into one hides a road user's report."""

from geo import haversine_km

from incident_text import (
    BLOCKING_CATEGORIES,
    TIER_CORRIDOR,
    TIER_EXACT,
    TIER_LANDMARK,
    TIER_REGION,
    _road_code,
)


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
