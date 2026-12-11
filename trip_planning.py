"""Turning one route into a driven trip: fuel, incidents, detours, recalculation.

This is the orchestration layer. It reads no widgets and owns no markup — it
takes values, calls :mod:`trip_data`, and writes to ``st.session_state`` (or the
route dict) so the page can render an answer.
"""

import contextlib
import time

import requests
import streamlit as st

import alternatives
import fuel_planner
import geo
import incidents
import incident_merge
import routing
import trip_data
from incident_text import recent_incidents
from incidents import place_incidents
from shell import bump_route_revision, clear_stop_selection
from station_view import unreachable_point_message

# Live traffic incidents.
#
# 1 km, not 10: an incident off this road is not on this drive, and drawing it as
# a line would paint a closure onto a road the driver is not using. This is the
# distance from the route at which an incident counts as being on it — the road
# plus its shoulders, which also absorbs a point reported at the middle of a
# junction rather than on the carriageway itself.
INCIDENT_CORRIDOR_KM = 1.0
INCIDENT_FRESH_MINUTES = 120

# How far off the line a fuel stop may sit before routing through it is worth a
# second round trip to the router. 150 m is a forecourt driveway, not a detour.
STOP_ON_LINE_KM = 0.15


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
    return incident_merge.merge_incidents(placed)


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


def recalc_route(request, route, show_incidents, avoid_blocked):
    """Re-plan from the driver's position, without the page: ``(route, error)``.

    The island only calls this on a discrete off-route event, never per GPS fix, so
    one deviation costs one routing call however long the drive is. The page wrapper
    (`handle_recalc`, below) is this plus session state, a spinner and a banner; the
    HTTP API calls this one directly (ADR 0033).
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

    current_km, offset_km = geo.nearest_route_position(
        position,
        points,
        geo.cumulative_km(points),
    )
    try:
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
        return None, (
            "Could not recalculate from your position: "
            f"{routing.redact_secrets(str(error))}"
        )

    # A live detour replaces the line, not the fuel plan: the stops are the
    # plan, so they go back on whatever geometry the router returned.
    planned["stops"] = remaining_stops
    if remaining_stops:
        distances = geo.cumulative_km(planned["points"])
        for stop in remaining_stops:
            stop["km"], _ = geo.nearest_route_position(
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
    return planned, None


def handle_recalc(request, route, show_incidents, avoid_blocked):
    """The page's recalculation: run it, store it, report a failure in the banner.

    Returns whether a new route was stored, which is what the island's trigger
    means.
    """
    with st.spinner("Recalculating from your position..."):
        planned, error = recalc_route(request, route, show_incidents, avoid_blocked)
    if error:
        st.error(error)
        return False
    st.session_state["route"] = planned
    bump_route_revision()
    clear_stop_selection()
    return True


class PlanRejected(Exception):
    """A plan the app refuses, carrying the sentence the sheet should show.

    Planning used to report failures with ``st.error`` in the page above the map.
    The sheet is the only surface now (ADR 0013 phase 3), so the message travels
    as a value and Python decides nothing about how it looks.
    """


# A route is shown as soon as it has a line, and its fuel plan arrives a moment
# later: `plan_pending` says which half is still running. A 12-second plan that
# draws the road at two seconds feels like a two-second plan (ADR 0019).
PLAN_PENDING_FUEL = "fuel"


def plan_route(
    *,
    start,
    destination,
    waypoints=(),
    tank_size,
    economy_km_per_l,
    show_incidents,
    avoid_blocked,
):
    """The planning half, with no Streamlit in it: returns ``(route, error)``.

    ``plan_trip`` is this plus the page's bookkeeping — writing the route into
    session state, bumping the revision, clearing the open stop. Splitting them is
    what lets an HTTP caller (``tools/api_spike.py``) or an APK get the same plan
    without a session at all (ADR 0033), and it is the only thing the spike had to
    change to call the real planner.
    """
    if not (start and destination):
        return None, "Please enter both a start and a destination."
    try:
        planned = _planned_route(
            start,
            destination,
            tank_size,
            economy_km_per_l,
            show_incidents,
            avoid_blocked,
            waypoints=tuple(waypoints or ()),
            stop_after_route=True,
        )
    except PlanRejected as error:
        return None, str(error)
    except routing.RoutePointUnreachable as error:
        return None, unreachable_point_message(error, [start, destination])
    except Exception as error:
        return None, f"Something went wrong: {routing.redact_secrets(str(error))}"
    return planned, None


def plan_trip(
    *,
    start,
    destination,
    waypoints=(),
    tank_size,
    economy_km_per_l,
    show_incidents,
    avoid_blocked,
):
    """Plan the route and its traffic, and show it before the fuel plan is ready.

    Returns ``None`` when there is a route to draw (with ``plan_pending`` set when
    the fuel half is still to come — see :func:`finish_plan`), or the sentence to
    show in the sheet when nothing could be planned. A failure leaves any previous
    route untouched, so a driver mid-trip keeps the plan they were following.
    """
    planned, error = plan_route(
        start=start,
        destination=destination,
        waypoints=waypoints,
        tank_size=tank_size,
        economy_km_per_l=economy_km_per_l,
        show_incidents=show_incidents,
        avoid_blocked=avoid_blocked,
    )
    if error:
        return error
    st.session_state["route"] = planned
    bump_route_revision()
    clear_stop_selection()
    return None


def finish_plan(route):
    """The second half: live traffic, fuel stops, the line through them, details.

    Called by the page on the rerun *after* the road was drawn, so the driver is
    looking at their route while this runs. Returns the finished route — a **new**
    dict when a live detour came back from the router, which is why returning it
    matters — or None when there was nothing pending.

    It returns instead of storing because the API calls it too, and an API has no
    `st.session_state` to write into. The two writes that used to be here were the
    reason `GET /plan/<token>` raised `KeyError: 'route_revision'` and closed the
    socket: every APK plan arrived with no fuel stops at all (ADR 0034).
    """
    if not route or route.get("plan_pending") != PLAN_PENDING_FUEL:
        return None

    tank_size = route.get("tank_size") or 60
    economy = route.get("economy") or 12.0
    route = with_live_incidents(
        route,
        route["start"],
        route["end"],
        route.get("show_incidents", True),
        route.get("avoid_blocked", True),
    )
    # A live detour comes back as a fresh route from the router, so the trip's
    # own figures have to be put back on it — the sheet reads them.
    route["tank_size"] = tank_size
    route["economy"] = economy
    route["fuel_corridor_incomplete"] = False
    _plan_fuel(route, tank_size * economy)
    if route["stops"]:
        _route_through_stops(route, route["start"], route["end"])
    _attach_station_details(route)
    route.pop("plan_pending", None)
    return route


def _planned_route(
    start,
    destination,
    tank_size,
    economy_km_per_l,
    show_incidents,
    avoid_blocked,
    timings=None,
    waypoints=(),
    stop_after_route=False,
):
    """Geocode, route, attach traffic, then fuel.

    Raises :class:`PlanRejected` when a place name cannot be resolved — the one
    failure a driver can fix from the sheet without retrying.

    ``timings`` is an optional dict that each phase adds its wall-clock
    milliseconds to, so `tools/plan_timing.py` can say where a cold plan spends
    its thirty seconds without guessing (ADR 0019). It costs one dict write per
    phase and is free when nobody passes it.
    """
    timings = timings if timings is not None else {}
    phase = _stopwatch(timings)

    with phase("geocode"):
        # A start that is really a position ("-26.2, 28.04") needs no geocode: the
        # island sends the driver's own fix that way, and a router takes a point
        # as happily as a name.
        a = geo.parse_coords(start) or trip_data.cached_geocode(start)
        b = geo.parse_coords(destination) or trip_data.cached_geocode(destination)
        # The stops between them, in the order they were entered. Named in the error
        # because "couldn't find one of those places" is useless with five fields.
        via = []
        for position, place in enumerate(waypoints, start=1):
            point = geo.parse_coords(place) or trip_data.cached_geocode(place)
            if point is None:
                raise PlanRejected(
                    f"Couldn't find stop {position} ({place}). Try a simpler name."
                )
            via.append(point)
    if a is None or b is None:
        raise PlanRejected("Couldn't find one of those places. Try a simpler name.")

    with phase("route"):
        route = trip_data.cached_route(a, b, waypoints=via)
    route["start"] = a
    route["end"] = b
    # The stops the driver asked for, with the distance along the route at which each
    # sits: a recalculation keeps the ones not yet reached, and the sheet's rows are
    # rebuilt from the names.
    named = []
    if via:
        cumulative = geo.cumulative_km(route["points"])
        for place, point in zip(waypoints, via):
            km, _offset = geo.nearest_route_position(point, route["points"], cumulative)
            named.append(
                {
                    "name": str(place),
                    "lat": point[0],
                    "lon": point[1],
                    "km": round(km, 1),
                }
            )
    route["waypoints"] = named
    route["waypoint_names"] = [entry["name"] for entry in named]
    route["tank_size"] = tank_size
    route["economy"] = economy_km_per_l
    route["fuel_corridor_incomplete"] = False
    route["incidents"] = []

    if stop_after_route:
        # The road goes on screen now: traffic and fuel are two more seconds each
        # and neither changes where the road is. `finish_plan` does the rest on
        # the next rerun, while the driver is looking at the route.
        route["stops"] = []
        route["fuel_failure"] = None
        route["plan_pending"] = PLAN_PENDING_FUEL
        # What `finish_plan` needs to finish from, without the page re-sending it.
        route["show_incidents"] = bool(show_incidents)
        route["avoid_blocked"] = bool(avoid_blocked)
        return route

    with phase("incidents"):
        route = with_live_incidents(route, a, b, show_incidents, avoid_blocked)
    with phase("fuel"):
        _plan_fuel(route, tank_size * economy_km_per_l)
    if route["stops"]:
        with phase("route_through_stops"):
            _route_through_stops(route, a, b)
    with phase("station_details"):
        _attach_station_details(route)
    return route


def _stopwatch(timings):
    """``with phase("name"):`` — adds one elapsed entry to ``timings``."""

    @contextlib.contextmanager
    def phase(name):
        started = time.perf_counter()
        try:
            yield
        finally:
            elapsed = (time.perf_counter() - started) * 1000
            timings[name] = round(timings.get(name, 0) + elapsed, 1)

    return phase


def _plan_fuel(route, range_km):
    """Corridor stations and the fuel plan; failures explain themselves."""
    try:
        stations, corridor_incomplete = trip_data.corridor_stations(route["points"])
        fuel_plan = fuel_planner.plan_fuel_stops(
            route["points"],
            range_km,
            stations=stations,
        )
    except requests.Timeout:
        # Retries and partial corridors live in stations.py, so this only fires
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


def _stops_are_on_the_line(route):
    """True when every fuel stop already sits on the route, within a forecourt.

    A station 150 m off the carriageway is "on the way": routing through it comes
    back with the same road. Beyond that the stop is somewhere a driver has to
    turn off for, and the line should say so.
    """
    points = route.get("points") or []
    if not points or not route.get("stops"):
        return False
    distances = geo.cumulative_km(points)
    for stop in route["stops"]:
        _, offset_km = geo.nearest_route_position(
            (stop["lat"], stop["lon"]),
            points,
            distances,
        )
        if offset_km > STOP_ON_LINE_KM:
            return False
    return True


def _route_through_stops(route, start, end):
    """Rebuild the line through the planned stops, snapping if a stop is off-road."""
    if not route.get("stops") or _stops_are_on_the_line(route):
        # Nothing to route through, or the line already passes every stop: asking
        # the router again returns the same geometry and costs 1.3 s of a plan
        # (ADR 0019). The stops keep the positions the fuel planner gave them.
        return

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

    distances = geo.cumulative_km(route["points"])
    for stop in route["stops"]:
        stop["km"], _ = geo.nearest_route_position(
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




