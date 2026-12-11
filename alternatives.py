"""Pick alternative fuel stops for a planned route and reroute through them."""

import requests

from fuel_planner import RANGE_TOLERANCE_KM
from geo import cumulative_km, haversine_km, nearest_route_position, route_prefix
from station_details import get_fuel_station_details
from stations import fuel_stations_within_radius
from routing import get_route, redact_secrets

ALT_RADIUS_KM = 5.0
ALT_RADIUS_CHOICES = (2.0, 5.0, 10.0)
ALT_MIN_SEPARATION_KM = 0.05
# Extra out-and-back driving a replacement may add over the station it replaces.
ALT_MAX_DETOUR_KM = 6.0
ALT_LIMIT = 6
# A stop this close behind the driver counts as passed, not pending: GPS jitter
# and a stop just pulled out of must not send the route back for it.
RECALC_STOP_MARGIN_KM = 1.0


def station_key(station):
    """Stable identity for a fuel station, used for UI selection tracking."""
    place_id = station.get("place_id")
    if place_id:
        return f"place:{place_id}"
    return f"coords:{float(station['lat']):.6f}:{float(station['lon']):.6f}"


def max_fuel_leg_km(route):
    """Longest single leg the vehicle can drive on a full tank."""
    full_range_km = route["tank_size"] * route["economy"]
    usable_range_km = full_range_km * 0.8
    return min(usable_range_km + RANGE_TOLERANCE_KM, full_range_km)


def route_legs(stops, route_distance_km):
    """Every leg of a plan as (from_km, to_km, length_km)."""
    bounds = [0.0, *(stop["km"] for stop in stops), route_distance_km]
    return [
        (bounds[index - 1], bounds[index], bounds[index] - bounds[index - 1])
        for index in range(1, len(bounds))
    ]


def neighbour_km(stops, stop_index, route_distance_km):
    """The km either side of a stop: 0 at the start, the route end at the finish."""
    previous_km = stops[stop_index - 1]["km"] if stop_index > 0 else 0.0
    next_km = (
        stops[stop_index + 1]["km"]
        if stop_index + 1 < len(stops)
        else route_distance_km
    )
    return previous_km, next_km


def replacement_fits(previous_km, candidate_km, next_km, max_leg_km):
    """Whether swapping one stop in keeps its own two legs inside range."""
    return (
        candidate_km >= previous_km
        and next_km >= candidate_km
        and candidate_km - previous_km <= max_leg_km
        and next_km - candidate_km <= max_leg_km
    )


def _count_rejection(rejected, reason):
    if rejected is not None:
        rejected[reason] = rejected.get(reason, 0) + 1


def nearby_alternatives(
    route,
    stop_index,
    selected_station,
    radius_km=ALT_RADIUS_KM,
    rejected=None,
):
    """Stations near a stop whose swap keeps both adjacent legs inside range.

    Pass a dict as ``rejected`` to receive per-reason exclusion counts.
    """
    if rejected is not None:
        for reason in ("duplicate", "detour", "leg"):
            rejected[reason] = 0

    selected_point = (selected_station["lat"], selected_station["lon"])
    route_distances = cumulative_km(route["points"])
    max_leg_km = max_fuel_leg_km(route)
    previous_km, next_km = neighbour_km(
        route["stops"],
        stop_index,
        route["distance_km"],
    )
    _, selected_offset_km = nearest_route_position(
        selected_point,
        route["points"],
        route_distances,
    )
    alternatives = []
    seen = {station_key(selected_station)}

    for candidate in fuel_stations_within_radius(
        selected_point,
        radius_km=radius_km,
    ):
        candidate_key = station_key(candidate)
        if candidate_key in seen:
            _count_rejection(rejected, "duplicate")
            continue
        if (
            haversine_km(selected_point, (candidate["lat"], candidate["lon"]))
            < ALT_MIN_SEPARATION_KM
        ):
            _count_rejection(rejected, "duplicate")
            continue
        seen.add(candidate_key)

        candidate_km, route_offset_km = nearest_route_position(
            (candidate["lat"], candidate["lon"]),
            route["points"],
            route_distances,
        )
        detour_km = 2 * max(0.0, route_offset_km - selected_offset_km)
        if detour_km > ALT_MAX_DETOUR_KM:
            _count_rejection(rejected, "detour")
            continue

        if not replacement_fits(previous_km, candidate_km, next_km, max_leg_km):
            _count_rejection(rejected, "leg")
            continue

        candidate["km"] = candidate_km
        candidate["route_offset_km"] = route_offset_km
        candidate["detour_km"] = detour_km
        alternatives.append(candidate)
        if len(alternatives) == ALT_LIMIT:
            break

    return alternatives


def snap_stops_to_route(points, stops):
    """Points on the route nearest each stop, for routable waypoints."""
    cum = cumulative_km(points)
    return [route_prefix(points, cum, stop["km"])[-1] for stop in stops]


def reroute_with_replacement(route, stop_index, alternative):
    """Rebuild the route through a replacement stop, keeping the plan valid."""
    stops = [dict(stop) for stop in route["stops"]]
    replacement = dict(alternative)
    replacement.pop("distance_km", None)
    replacement.pop("km", None)
    replacement.pop("osm", None)
    replacement.pop("route_offset_km", None)
    replacement.pop("detour_km", None)
    stops[stop_index] = replacement

    rerouted_trip = get_route(
        route["start"],
        route["end"],
        waypoints=[
            (stop["lat"], stop["lon"])
            for stop in stops
        ],
    )
    route_distances = cumulative_km(rerouted_trip["points"])
    for stop in stops:
        stop["km"], _ = nearest_route_position(
            (stop["lat"], stop["lon"]),
            rerouted_trip["points"],
            route_distances,
        )
    previous_km, next_km = neighbour_km(
        stops,
        stop_index,
        rerouted_trip["distance_km"],
    )
    if not replacement_fits(
        previous_km,
        stops[stop_index]["km"],
        next_km,
        max_fuel_leg_km(route),
    ):
        raise ValueError(
            "This alternative would make at least one fuel leg exceed the "
            "planned range, so the original route was kept."
        )

    updated_route = {**route, **rerouted_trip, "stops": stops}
    max_leg_km = max_fuel_leg_km(route)
    updated_route["leg_warnings"] = [
        leg
        for leg in route_legs(stops, rerouted_trip["distance_km"])
        if leg[2] > max_leg_km
    ]
    try:
        replacement["osm"] = get_fuel_station_details([replacement])[0]
    except (requests.RequestException, ValueError) as error:
        updated_route["station_details_error"] = redact_secrets(str(error))

    return updated_route


def stops_ahead(stops, current_km, margin_km=RECALC_STOP_MARGIN_KM):
    """The planned stops still in front of the driver.

    A stop at or behind the current position is dropped rather than visited:
    turning a driver back down the road they just covered is worse than
    skipping a fuel stop, because the next planned stop is still reachable on
    the same tank by construction.
    """
    ahead = []
    for stop in stops or ():
        try:
            km = float(stop.get("km") or 0.0)
        except (TypeError, ValueError):
            continue
        if km > float(current_km) + margin_km:
            ahead.append(stop)
    return ahead


def recalc_from_position(
    route,
    position,
    current_km,
    route_fn,
    margin_km=RECALC_STOP_MARGIN_KM,
):
    """Re-route from where the driver actually is, through the stops ahead.

    ``route_fn(start, end, waypoints, avoid_polygons)`` performs the provider
    call, so this stays unit-testable. The fuel-failure overlay is deliberately
    dropped: it described the old geometry, and redrawing its reachable prefix
    over the new line would put the fuel-range limit on a road the driver is
    not on. The plan's own settings and any live-detour polygons are carried
    over, so a recalculation cannot quietly undo an avoidance already made.
    """
    remaining = stops_ahead(route.get("stops"), current_km, margin_km)
    # The driver's own stops count as well: a recalculation that quietly drops the
    # stop they asked for is not the same trip. Both kinds are merged by distance
    # along the route, so a fuel stop and a stop of the driver's own come out in the
    # order they are actually reached.
    ahead = [(float(stop["km"]), stop["lat"], stop["lon"]) for stop in remaining]
    for entry in route.get("waypoints") or ():
        try:
            at = float(entry["km"])
        except (KeyError, TypeError, ValueError):
            continue
        if at > current_km + margin_km:
            ahead.append((at, entry["lat"], entry["lon"]))
    ahead.sort()
    waypoints = [(lat, lon) for _km, lat, lon in ahead]
    refreshed = route_fn(
        position,
        route["end"],
        waypoints,
        route.get("avoid_polygons"),
    )
    if not refreshed or len(refreshed.get("points") or []) < 2:
        raise ValueError("The router returned no route from your position.")

    stops = [dict(stop) for stop in remaining]
    refreshed["start"] = position
    refreshed["end"] = route["end"]
    refreshed["stops"] = stops
    for field in (
        "tank_size",
        "economy",
        "fuel_corridor_incomplete",
        "fuel_plan_unverified",
        "avoid_polygons",
        # The stops the driver asked for survive a detour, and a second detour after
        # that still knows about them.
        "waypoints",
        "waypoint_names",
    ):
        if field in route:
            refreshed[field] = route[field]

    distances = cumulative_km(refreshed["points"])
    for stop in stops:
        stop["km"], _ = nearest_route_position(
            (stop["lat"], stop["lon"]),
            refreshed["points"],
            distances,
        )
    if "tank_size" in refreshed and "economy" in refreshed:
        max_leg_km = max_fuel_leg_km(refreshed)
        refreshed["leg_warnings"] = [
            leg
            for leg in route_legs(stops, refreshed["distance_km"])
            if leg[2] > max_leg_km
        ]
    return refreshed
