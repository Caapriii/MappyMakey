"""Deciding where to stop for fuel: the planner, and its budget of failures.

Calls ``stations`` by attribute rather than importing the functions, so a test
that patches ``stations.stations_along_route`` still intercepts the planner.
"""

import stations as station_search
from geo import cumulative_km, route_prefix, _with_route_positions


RANGE_TOLERANCE_KM = 5.0
# How many fuel stops a plan may carry. Nine is the number a driver will
# actually use on a long South African leg; more than that is a spreadsheet, not
# a route.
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
        stations = station_search.stations_along_route(points)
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
            proximity_stations = station_search.nearest_fuel_stations(
                range_limit_point,
                limit=station_search.FALLBACK_STATION_LIMIT,
            )
            nearest_stations = station_search._rank_nearest_stations(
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
