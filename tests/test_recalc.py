"""Tests for recalculating a route from the driver's live position.

The island owns *when* to recalculate, because it owns the GPS stream and the
off-route threshold. Python owns *what* the new route is, and that half is kept
pure so it can be checked without a browser or a routing provider.
"""

import pytest

from alternatives import (
    recalc_from_position,
    stops_ahead,
)

# A straight run down a meridian: 0.1 degrees of latitude is 11.13 km, so
# MERIDIAN_POINTS[2] sits 22.26 km along and MERIDIAN_POINTS[6] at 66.79 km.
MERIDIAN_POINTS = [(-25.0 - 0.1 * step, 28.0) for step in range(11)]
EARLY_STOP = {
    "name": "Early",
    "lat": -25.2,
    "lon": 28.0,
    "km": 22.26,
    "place_id": "early",
}
LATE_STOP = {
    "name": "Late",
    "lat": -25.6,
    "lon": 28.0,
    "km": 66.79,
    "place_id": "late",
}


def _route(**overrides):
    route = {
        "points": MERIDIAN_POINTS,
        "start": (-25.0, 28.0),
        "end": (-26.0, 28.0),
        "stops": [dict(EARLY_STOP), dict(LATE_STOP)],
        "distance_km": 111.3,
        "duration_h": 1.5,
        "steps": [{"name": "N1", "start": 0, "end": 10}],
        "tank_size": 60,
        "economy": 12.0,
        "fuel_failure": {
            "point": (-25.5, 28.0),
            "reachable_points": [(-25.0, 28.0), (-25.5, 28.0)],
        },
        "avoid_polygons": {"type": "Polygon", "coordinates": []},
    }
    route.update(overrides)
    return route


def _recorder(points=None, distance_km=5.0):
    """A router stand-in that records its arguments and returns a fixed route."""
    calls = []

    def route_fn(start, end, waypoints, avoid):
        calls.append(
            {
                "start": start,
                "end": end,
                "waypoints": waypoints,
                "avoid": avoid,
            }
        )
        return {
            # `points` may legitimately be empty here: that is how a router
            # refusing the request is simulated.
            "points": [start, end] if points is None else points,
            "distance_km": distance_km,
            "duration_h": 0.2,
            "steps": [],
        }

    return route_fn, calls


def test_stops_ahead_drops_a_stop_already_passed():
    ahead = stops_ahead([EARLY_STOP, LATE_STOP], 33.4)
    assert [stop["name"] for stop in ahead] == ["Late"]


def test_stops_ahead_keeps_a_stop_still_up_the_road():
    ahead = stops_ahead([EARLY_STOP, LATE_STOP], 20.0)
    assert [stop["name"] for stop in ahead] == ["Early", "Late"]


def test_stops_ahead_treats_the_margin_as_passed():
    """Just pulling out of a station must not re-route back to it."""
    assert stops_ahead([EARLY_STOP], EARLY_STOP["km"] - 0.5) == []


def test_stops_ahead_ignores_a_stop_with_no_distance():
    assert stops_ahead([{"name": "Nowhere"}], 0.0) == []


def test_recalc_routes_from_the_driver_through_the_stops_ahead():
    route_fn, calls = _recorder()
    route = _route()

    refreshed = recalc_from_position(route, (-25.3, 28.02), 33.4, route_fn)

    assert calls[0]["start"] == (-25.3, 28.02)
    assert calls[0]["end"] == (-26.0, 28.0)
    assert calls[0]["waypoints"] == [(-25.6, 28.0)]
    assert calls[0]["avoid"] == route["avoid_polygons"]
    assert [stop["name"] for stop in refreshed["stops"]] == ["Late"]


def test_recalc_keeps_the_plan_settings_and_drops_the_old_overlay():
    route_fn, _ = _recorder()

    refreshed = recalc_from_position(_route(), (-25.3, 28.0), 33.4, route_fn)

    assert refreshed["tank_size"] == 60
    assert refreshed["economy"] == 12.0
    assert refreshed["avoid_polygons"] == {
        "type": "Polygon",
        "coordinates": [],
    }
    # The reachable prefix described the old geometry, so it must not survive
    # to be drawn over the new line.
    assert "fuel_failure" not in refreshed


def test_recalc_remeasures_the_stops_against_the_new_line():
    """A stop keeps its identity but its km follows the new geometry."""
    route_fn, _ = _recorder(
        points=[(-25.5, 28.0), (-25.6, 28.0)],
        distance_km=11.13,
    )

    refreshed = recalc_from_position(_route(), (-25.5, 28.0), 55.6, route_fn)

    assert [stop["name"] for stop in refreshed["stops"]] == ["Late"]
    assert refreshed["stops"][0]["km"] == pytest.approx(11.13, abs=0.1)


def test_recalc_goes_straight_to_the_destination_with_no_stops_ahead():
    route_fn, calls = _recorder()

    recalc_from_position(_route(), (-25.95, 28.0), 106.0, route_fn)

    assert calls[0]["waypoints"] == []


def test_recalc_refuses_a_route_with_no_geometry():
    route_fn, _ = _recorder(points=[])

    with pytest.raises(ValueError):
        recalc_from_position(_route(), (-25.3, 28.0), 33.4, route_fn)


def test_recalc_flags_a_leg_longer_than_the_tank():
    route_fn, _ = _recorder(distance_km=900.0)

    refreshed = recalc_from_position(
        _route(stops=[]),
        (-25.0, 28.0),
        0.0,
        route_fn,
    )

    assert refreshed["leg_warnings"] == [(0.0, 900.0, 900.0)]


def test_recalc_does_not_mutate_the_route_it_replaces():
    route_fn, _ = _recorder()
    route = _route()

    recalc_from_position(route, (-25.3, 28.0), 33.4, route_fn)

    assert [stop["km"] for stop in route["stops"]] == [
        EARLY_STOP["km"],
        LATE_STOP["km"],
    ]


def test_a_detour_keeps_the_stops_the_driver_asked_for():
    """A recalculation that dropped the stop they typed is a different trip.

    Both kinds of stop are merged by distance along the route, so a fuel stop and a
    stop of the driver's own come out in the order they are actually reached — not
    all the fuel stops first, which is what a concatenated list would do.
    """
    route = _route()
    route["waypoints"] = [
        {"name": "Passed", "lat": -25.1, "lon": 28.0, "km": 11.0},
        {"name": "Mine", "lat": -25.45, "lon": 28.0, "km": 50.0},
    ]
    route["waypoint_names"] = ["Passed", "Mine"]
    calls = []

    def route_fn(start, end, waypoints, avoid):
        calls.append(list(waypoints))
        return {
            "points": [start, end],
            "distance_km": 1.0,
            "duration_h": 0.1,
            "steps": [],
        }

    refreshed = recalc_from_position(route, (-25.3, 28.0), 33.0, route_fn)

    # The passed stop is gone; the driver's own at km 50 comes before the fuel stop at
    # km 66.79, because that is the order they are reached.
    assert calls == [[(-25.45, 28.0), (LATE_STOP["lat"], LATE_STOP["lon"])]]
    assert refreshed["waypoint_names"] == ["Passed", "Mine"]
    assert refreshed["waypoints"] == route["waypoints"]
