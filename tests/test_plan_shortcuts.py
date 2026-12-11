"""The two places where a plan avoids work it has already done.

Both are invisible in the output — that is the point — so they need pinning
directly: a stop the line already passes must not buy a second route, and the
corridor must ask the caller's (cached) lookup rather than the network.
"""

import pytest

import stations
import trip_planning


def _route_with_stop(lat):
    return {
        "points": [(0.0, 0.0), (0.0, 0.5), (0.0, 1.0)],
        "stops": [{"name": "Stop", "lat": lat, "lon": 0.5, "km": 55.0}],
        "distance_km": 111.0,
        "duration_h": 1.5,
        "steps": [],
        "tank_size": 60,
        "economy": 12.0,
    }


def test_a_stop_on_the_line_costs_no_second_route():
    """The forecourt is 0 m off the road: the line already goes there."""
    route = _route_with_stop(lat=0.0)

    with pytest.MonkeyPatch.context() as patch:
        routed = patch.setattr(
            trip_planning.trip_data, "cached_route", _fail_if_called
        )
        trip_planning._route_through_stops(route, (0.0, 0.0), (0.0, 1.0))

    assert routed is None


def test_a_stop_well_off_the_line_is_routed_through():
    """4 km off the road is a detour the line has to show."""
    route = _route_with_stop(lat=0.04)
    calls = []

    def fake_route(start, end, waypoints=(), avoid=None):
        calls.append(list(waypoints))
        return {
            "points": [(0.0, 0.0), (0.04, 0.5), (0.0, 1.0)],
            "distance_km": 120.0,
            "duration_h": 1.7,
            "steps": [],
            "tank_size": 60,
            "economy": 12.0,
        }

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(trip_planning.trip_data, "cached_route", fake_route)
        trip_planning._route_through_stops(route, (0.0, 0.0), (0.0, 1.0))

    assert calls, "the router should have been asked to pass through the stop"
    assert route["distance_km"] == 120.0


def test_a_route_with_no_stops_is_not_routed_again():
    route = {"points": [(0.0, 0.0), (0.0, 1.0)], "stops": []}

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(trip_planning.trip_data, "cached_route", _fail_if_called)
        trip_planning._route_through_stops(route, (0.0, 0.0), (0.0, 1.0))


def test_the_corridor_uses_the_lookup_it_is_given():
    """This is what makes the per-chunk cache reachable from the page."""
    points = [(0.0, index * 0.005) for index in range(1000)]
    asked = []

    def search(chunk):
        asked.append((chunk[0], chunk[-1]))
        return []

    stations.stations_along_route(points, search=search)

    assert asked, "the injected lookup was never called"


def test_the_corridor_falls_back_to_the_provider_without_a_lookup(monkeypatch):
    points = [(0.0, index * 0.005) for index in range(1000)]
    calls = []

    monkeypatch.setattr(
        stations, "fuel_along_route", lambda chunk, buffer_m=0: calls.append(1) or []
    )

    stations.stations_along_route(points)

    assert calls


def test_a_route_can_be_planned_before_its_fuel_plan(monkeypatch):
    """The first stage must be drawable on its own: a line, and nothing missing."""
    route = {
        "points": [(0.0, 0.0), (0.0, 1.0)],
        "distance_km": 111.0,
        "duration_h": 1.5,
        "steps": [],
        "end": (0.0, 1.0),
    }
    monkeypatch.setattr(trip_planning.trip_data, "cached_geocode", lambda place: (0.0, 0.0))
    monkeypatch.setattr(
        trip_planning.trip_data, "cached_route", lambda *args, **kwargs: dict(route)
    )

    planned = trip_planning._planned_route(
        "a",
        "b",
        60,
        12.0,
        True,
        True,
        stop_after_route=True,
    )

    assert planned["plan_pending"] == trip_planning.PLAN_PENDING_FUEL
    assert planned["stops"] == []
    # The sheet reads these before the fuel plan exists.
    assert planned["incidents"] == []
    assert planned["economy"] == 12.0
    # And the second stage is told what the first was asked for.
    assert planned["show_incidents"] is True


def test_a_trip_can_start_where_the_phone_is(monkeypatch):
    """The start field carries a position when it reads "Current location".

    Geocoding the driver's own coordinates would be a wasted round trip and a
    worse answer than the fix itself: the provider would snap it to the nearest
    street, which is not where the car is.
    """
    asked = []

    def geocode(place):
        asked.append(place)
        return (0.0, 1.0)

    route = {
        "points": [(0.0, 0.0), (0.0, 1.0)],
        "distance_km": 111.0,
        "duration_h": 1.5,
        "steps": [],
        "end": (0.0, 1.0),
    }
    monkeypatch.setattr(trip_planning.trip_data, "cached_geocode", geocode)
    monkeypatch.setattr(
        trip_planning.trip_data, "cached_route", lambda *args, **kwargs: dict(route)
    )

    planned = trip_planning._planned_route(
        "-26.20410, 28.04730",
        "Saldanha",
        60,
        12.0,
        True,
        True,
        stop_after_route=True,
    )

    # Only the destination went to the geocoder...
    assert asked == ["Saldanha"]
    # ...and the trip starts exactly where the phone said.
    assert planned["start"] == (-26.2041, 28.0473)


def test_finishing_a_route_that_is_already_finished_does_nothing():
    assert trip_planning.finish_plan({"points": []}) is None
    assert trip_planning.finish_plan(None) is None


def _fail_if_called(*args, **kwargs):
    raise AssertionError("the router was asked for a route it did not need")


# ---------------------------------------------------------------------------
# Stops between start and destination.
# ---------------------------------------------------------------------------

PLACES = {
    "Durban": (-29.85, 31.02),
    "Pretoria": (-25.75, 28.19),
    "Airport": (-26.13, 28.24),
}


def test_stops_are_routed_through_in_the_order_they_were_entered():
    """The router takes them in order, and the route remembers the names.

    A via that arrives in the wrong order is a different road, so this asserts the
    exact sequence rather than a set.
    """
    routed = {}

    def fake_route(start, end, waypoints=(), avoid=None):
        routed["waypoints"] = list(waypoints)
        routed["start"], routed["end"] = start, end
        return {
            "points": [start, end],
            "distance_km": 10.0,
            "duration_h": 0.2,
            "steps": [],
            "stops": [],
        }

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(trip_planning.trip_data, "cached_geocode", PLACES.get)
        patch.setattr(trip_planning.trip_data, "cached_route", fake_route)
        route, error = trip_planning.plan_route(
            start="-26.2041, 28.0473",
            destination="Durban",
            waypoints=["Pretoria", "Airport"],
            tank_size=60,
            economy_km_per_l=12.0,
            show_incidents=True,
            avoid_blocked=True,
        )

    assert error is None
    assert routed["waypoints"] == [PLACES["Pretoria"], PLACES["Airport"]]
    assert route["waypoint_names"] == ["Pretoria", "Airport"]
    # Each stop keeps the distance along the route at which it is reached, which is
    # what lets a recalculation keep the ones still ahead.
    assert [(entry["name"], entry["lat"], entry["lon"]) for entry in route["waypoints"]] == [
        ("Pretoria", *PLACES["Pretoria"]),
        ("Airport", *PLACES["Airport"]),
    ]
    assert all(entry["km"] >= 0 for entry in route["waypoints"])


def test_a_stop_nobody_can_find_is_named_in_the_error():
    """With five fields, "couldn't find one of those places" is not an answer."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(trip_planning.trip_data, "cached_geocode", PLACES.get)
        patch.setattr(trip_planning.trip_data, "cached_route", _fail_if_called)
        route, error = trip_planning.plan_route(
            start="-26.2041, 28.0473",
            destination="Durban",
            waypoints=["Pretoria", "Nowhere"],
            tank_size=60,
            economy_km_per_l=12.0,
            show_incidents=True,
            avoid_blocked=True,
        )

    assert route is None
    assert "stop 2" in error
    assert "Nowhere" in error

