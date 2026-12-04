"""Turning one route into a driven trip: fuel, incidents, detours, recalculation.

This is the orchestration layer. It reads no widgets and owns no markup — it
takes values, calls :mod:`trip_data`, and writes to ``st.session_state`` (or the
route dict) so the page can render an answer.
"""

import requests
import streamlit as st

import Garages
import alternatives
import incidents
import routing
import trip_data
from incidents import place_incidents, recent_incidents
from shell import bump_route_revision, clear_stop_selection
from station_view import unreachable_point_message

# Live traffic incidents.
INCIDENT_CORRIDOR_KM = 10.0
INCIDENT_FRESH_MINUTES = 120


def stop_positions(stops):
    """The stops as router waypoints, in plan order."""
    return tuple((stop["lat"], stop["lon"]) for stop in stops)


def placed_incidents(route, groups):
    """Place each source separately, then merge so one event is one marker."""
    placed = []
    for source, items in groups:
        if not items:
            continue
        try:
            placed.append(
                (
                    source,
                    place_incidents(
                        items,
                        route["points"],
                        route.get("steps") or [],
                        corridor_km=INCIDENT_CORRIDOR_KM,
                        geocoder=trip_data.cached_geocode,
                    ),
                )
            )
        except Exception:
            # One source failing to place must not lose the other's incidents.
            route["incidents_error"] = "Live incidents could not be placed."
    return incidents.merge_incidents(placed)


def with_live_incidents(route, start, end, show, avoid, waypoints=()):
    """Attach live incidents to the route and, if asked, route around them.

    Two sources are combined: the community feed (everything it hears about) and
    the configured commercial provider, which is corridor-scoped and only asked
    for when it is not the feed itself. They are placed separately, then merged,
    so a closure both of them know about is one marker carrying both
    descriptions rather than two dots on top of each other.

    With ``avoid`` the route is rebuilt around the blockages on the road it
    actually takes, keeping the detour only when it stays inside the detour
    budget, so traffic can improve the plan but never blow it up.
    ``waypoints`` are the fuel stops the detour must keep visiting; a
    recalculation passes them so a live detour cannot drop the rest of the plan.
    """
    route["incidents"] = []
    if not (show or avoid):
        return route

    community = []
    try:
        community = recent_incidents(
            trip_data.cached_incidents(),
            minutes=INCIDENT_FRESH_MINUTES,
        )
    except (requests.RequestException, ValueError):
        route["incidents_error"] = "Live traffic feed is unavailable right now."

    vendor = []
    points = route.get("points") or []
    if points:
        try:
            vendor = trip_data.cached_vendor_incidents(tuple(points[::10] or points))
        except Exception:
            # A vendor outage must not take the community feed down with it.
            route["vendor_incidents_error"] = (
                "Commercial traffic provider is unavailable right now."
            )

    if not (community or vendor):
        return route

    combined = placed_incidents(
        route,
        (
            (incidents.traffic_source_name(), vendor),
            ("trafficlive", community),
        ),
    )
    if not combined:
        return route

    if not avoid:
        route["incidents"] = combined
        return route

    try:
        planned, blocked, result = incidents.avoid_blockages(
            route,
            combined,
            lambda polygons: trip_data.cached_route(
                start,
                end,
                waypoints,
                avoid=polygons,
            ),
            corridor_km=INCIDENT_CORRIDOR_KM,
            geocoder=trip_data.cached_geocode,
            max_route_km=routing.AVOID_MAX_ROUTE_KM,
        )
    except Exception:
        route["incidents_error"] = "Live incidents could not be placed."
        return route

    planned["incidents"] = blocked
    if result is None:
        return planned
    planned["incident_detour"] = result
    if result["polygons"]:
        planned["avoid_polygons"] = result["polygons"]
    if result["error"]:
        planned["incidents_avoid_error"] = routing.redact_secrets(
            str(result["error"])
        )
    if planned is not route:
        planned["start"] = start
        planned["end"] = end
    return planned


def handle_recalc(request, route, show_incidents, avoid_blocked):
    """Re-plan from the driver's position after they leave the route.

    The island only calls this on a discrete off-route event, never per GPS
    fix, so one deviation costs one routing call however long the drive is.
    Returns whether a new route was stored.
    """
    try:
        position = (float(request["lat"]), float(request["lon"]))
    except (KeyError, TypeError, ValueError):
        return False
    if not (-90.0 <= position[0] <= 90.0 and -180.0 <= position[1] <= 180.0):
        return False
    points = route.get("points") or []
    if len(points) < 2:
        return False

    current_km, offset_km = Garages.nearest_route_position(
        position,
        points,
        Garages.cumulative_km(points),
    )
    try:
        with st.spinner("Recalculating from your position..."):
            refreshed = alternatives.recalc_from_position(
                route,
                position,
                current_km,
                trip_data.cached_route,
            )
            remaining_stops = refreshed["stops"]
            planned = with_live_incidents(
                refreshed,
                position,
                route["end"],
                show_incidents,
                avoid_blocked,
                stop_positions(remaining_stops),
            )
    except (requests.RequestException, ValueError) as error:
        st.error(
            "Could not recalculate from your position: "
            f"{routing.redact_secrets(str(error))}"
        )
        return False

    # A live detour replaces the line, not the fuel plan: the stops are the
    # plan, so they go back on whatever geometry the router returned.
    planned["stops"] = remaining_stops
    if remaining_stops:
        distances = Garages.cumulative_km(planned["points"])
        for stop in remaining_stops:
            stop["km"], _ = Garages.nearest_route_position(
                (stop["lat"], stop["lon"]),
                planned["points"],
                distances,
            )
        if "tank_size" in planned and "economy" in planned:
            max_leg_km = alternatives.max_fuel_leg_km(planned)
            planned["leg_warnings"] = [
                leg
                for leg in alternatives.route_legs(
                    remaining_stops,
                    planned["distance_km"],
                )
                if leg[2] > max_leg_km
            ]

    planned["recalced_km"] = round(current_km, 1)
    planned["recalced_offset_km"] = round(offset_km, 1)
    st.session_state["route"] = planned
    bump_route_revision()
    clear_stop_selection()
    return True


def plan_trip(
    *,
    start,
    destination,
    tank_size,
    economy_km_per_l,
    show_incidents,
    avoid_blocked,
):
    """Plan one trip from the form's inputs and store it for the next rerun.

    Failures are reported in place and leave any previous route untouched, so a
    driver mid-trip keeps the plan they were following.
    """
    if not (start and destination):
        st.error("Please enter both a start and a destination.")
        return
    try:
        planned = _planned_route(
            start,
            destination,
            tank_size,
            economy_km_per_l,
            show_incidents,
            avoid_blocked,
        )
    except routing.RoutePointUnreachable as error:
        st.error(unreachable_point_message(error, [start, destination]))
        return
    except Exception as error:
        st.error(f"Something went wrong: {routing.redact_secrets(str(error))}")
        return
    if planned is None:
        return
    st.session_state["route"] = planned
    bump_route_revision()
    clear_stop_selection()


def _planned_route(
    start,
    destination,
    tank_size,
    economy_km_per_l,
    show_incidents,
    avoid_blocked,
):
    """Geocode, route, attach traffic, then fuel. ``None`` when a place is unknown."""
    a = trip_data.cached_geocode(start)
    b = trip_data.cached_geocode(destination)
    if a is None or b is None:
        st.error("Couldn't find one of those places. Try a simpler name.")
        return None

    route = trip_data.cached_route(a, b)
    route["start"] = a
    route["end"] = b
    route = with_live_incidents(route, a, b, show_incidents, avoid_blocked)
    route["tank_size"] = tank_size
    route["economy"] = economy_km_per_l
    route["fuel_corridor_incomplete"] = False

    _plan_fuel(route, tank_size * economy_km_per_l)
    if route["stops"]:
        _route_through_stops(route, a, b)
    _attach_station_details(route)
    return route


def _plan_fuel(route, range_km):
    """Corridor stations and the fuel plan; failures explain themselves."""
    try:
        stations, corridor_incomplete = trip_data.corridor_stations(route["points"])
        fuel_plan = Garages.plan_fuel_stops(
            route["points"],
            range_km,
            stations=stations,
        )
    except requests.Timeout:
        # Retries and partial corridors live in Garages, so this only fires
        # when Geoapify never answered at all.
        route["stops"] = []
        route["fuel_plan_error"] = (
            "Geoapify did not respond in time while searching for "
            "fuel stations along this route. The route itself is "
            "fine — plan again to retry."
        )
    except (requests.RequestException, ValueError) as error:
        route["stops"] = []
        route["fuel_plan_error"] = routing.redact_secrets(str(error))
    else:
        route["stops"] = fuel_plan["stops"]
        route["fuel_failure"] = fuel_plan["failure"]
        route["fuel_plan_unverified"] = fuel_plan.get(
            "unverified_stations",
            False,
        )
        route["fuel_corridor_incomplete"] = corridor_incomplete


def _route_through_stops(route, start, end):
    """Rebuild the line through the planned stops, snapping if a stop is off-road."""
    snapped_stops = False
    try:
        routed_trip = trip_data.cached_route(
            start,
            end,
            stop_positions(route["stops"]),
            avoid=route.get("avoid_polygons"),
        )
    except routing.RoutePointUnreachable:
        try:
            routed_trip = trip_data.cached_route(
                start,
                end,
                tuple(
                    alternatives.snap_stops_to_route(
                        route["points"],
                        route["stops"],
                    )
                ),
                avoid=route.get("avoid_polygons"),
            )
        except (requests.RequestException, ValueError) as error:
            route["stop_route_error"] = routing.redact_secrets(str(error))
            return
        snapped_stops = True
    except (requests.RequestException, ValueError) as error:
        route["stop_route_error"] = routing.redact_secrets(str(error))
        return

    route.update(routed_trip)
    route["start"] = start
    route["end"] = end
    if snapped_stops:
        route["stops_snapped_for_directions"] = True

    distances = Garages.cumulative_km(route["points"])
    for stop in route["stops"]:
        stop["km"], _ = Garages.nearest_route_position(
            (stop["lat"], stop["lon"]),
            route["points"],
            distances,
        )
    max_leg_km = alternatives.max_fuel_leg_km(route)
    route["leg_warnings"] = [
        leg
        for leg in alternatives.route_legs(route["stops"], route["distance_km"])
        if leg[2] > max_leg_km
    ]


def _attach_station_details(route):
    """OSM tags for every station shown, fetched once each.

    One station failing no longer blanks the rest: the error is reported and the
    loop carries on, because these are the popups a driver reads at the pump.
    """
    failure = route.get("fuel_failure") or {}
    stations = [*route["stops"], *(failure.get("nearest_stations") or [])]
    for station in stations:
        if station.get("osm"):
            continue
        try:
            station["osm"] = trip_data.cached_station_details(station)
        except (requests.RequestException, ValueError) as error:
            route["station_details_error"] = routing.redact_secrets(str(error))




