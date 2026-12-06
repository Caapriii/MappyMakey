from unittest.mock import patch

import pytest

from alternatives import (
    ALT_LIMIT,
    ALT_MAX_DETOUR_KM,
    ALT_RADIUS_KM,
    max_fuel_leg_km,
    nearby_alternatives,
    reroute_with_replacement,
    snap_stops_to_route,
    station_key,
)

from fuel_planner import RANGE_TOLERANCE_KM

KM_PER_DEGREE_LON = 111.19492664455873


def _route(points, stops, distance_km):
    return {
        "points": points,
        "stops": stops,
        "distance_km": distance_km,
        "start": (0.0, 0.0),
        "end": (0.0, 2.0),
        "tank_size": 10,
        "economy": 10.0,
    }


def _straight_route(distance_km, stop_km_values):
    """Equator route; 10 L at 10 km/L gives an 80 km cap plus the tolerance."""
    points = [(0.0, index * 0.005) for index in range(480)]
    stops = [
        {
            "name": f"Stop {index}",
            "lat": 0.0,
            "lon": km / KM_PER_DEGREE_LON,
            "place_id": f"stop-{index}",
            "km": km,
        }
        for index, km in enumerate(stop_km_values)
    ]
    return _route(points, stops, distance_km)


def _station(name, km, distance_km, offset_km=0.0):
    return {
        "name": name,
        "lat": offset_km / KM_PER_DEGREE_LON,
        "lon": km / KM_PER_DEGREE_LON,
        "place_id": name.lower().replace(" ", "-"),
        "distance_km": distance_km,
    }


def test_alternatives_skip_the_selected_station_and_near_duplicates():
    route = _straight_route(240.0, [80.0, 160.0])
    selected = route["stops"][0]
    candidates = [
        {**selected, "distance_km": 0.0},
        _station("Twin", 80.0, 0.01),
        _station("Safe", 80.5, 0.5),
    ]

    with patch(
        "alternatives.fuel_stations_within_radius",
        return_value=candidates,
    ) as search:
        alternatives = nearby_alternatives(route, 0, selected)

    assert [station["name"] for station in alternatives] == ["Safe"]
    assert search.call_args.args[0] == (selected["lat"], selected["lon"])
    assert search.call_args.kwargs["radius_km"] == ALT_RADIUS_KM
    assert alternatives[0]["km"] == pytest.approx(80.5, abs=0.6)


def test_station_that_would_break_a_fuel_leg_is_rejected():
    route = _straight_route(240.0, [80.0, 160.0])
    selected = route["stops"][0]
    candidates = [_station("Too early", 60.0, 0.6)]

    with patch(
        "alternatives.fuel_stations_within_radius",
        return_value=candidates,
    ):
        alternatives = nearby_alternatives(route, 0, selected)

    assert alternatives == []


def test_alternatives_are_capped_and_keep_distance_order():
    route = _straight_route(240.0, [80.0, 160.0])
    selected = route["stops"][0]
    candidates = [
        _station(f"Station {index}", 80.0 + index * 0.1, 0.2 * index)
        for index in range(1, 9)
    ]

    with patch(
        "alternatives.fuel_stations_within_radius",
        return_value=candidates,
    ):
        alternatives = nearby_alternatives(route, 0, selected)

    assert len(alternatives) == ALT_LIMIT
    assert [station["name"] for station in alternatives] == [
        f"Station {index}" for index in range(1, ALT_LIMIT + 1)
    ]
    distances = [station["distance_km"] for station in alternatives]
    assert distances == sorted(distances)


def test_reroute_with_replacement_rebuilds_the_route_through_the_new_stop():
    route = _straight_route(240.0, [80.0, 160.0])
    alternative = _station("New stop", 80.5, 0.5)
    trip = {"points": route["points"], "distance_km": 240.0, "duration_h": 3.0}

    with (
        patch("alternatives.get_route", return_value=trip) as get_route_mock,
        patch(
            "alternatives.get_fuel_station_details",
            return_value=[{"station_found": True}],
        ),
    ):
        updated = reroute_with_replacement(route, 0, alternative)

    waypoints = get_route_mock.call_args.kwargs["waypoints"]
    assert waypoints[0] == (alternative["lat"], alternative["lon"])
    assert [stop["name"] for stop in updated["stops"]] == ["New stop", "Stop 1"]
    assert updated["stops"][0]["km"] == pytest.approx(80.5, abs=0.6)
    assert updated["stops"][1]["km"] == pytest.approx(160.0, abs=0.6)
    assert "distance_km" not in updated["stops"][0]
    assert updated["stops"][0]["osm"] == {"station_found": True}
    assert updated["distance_km"] == 240.0
    assert updated["duration_h"] == 3.0
    assert route["stops"][0]["name"] == "Stop 0"


def test_reroute_with_replacement_refuses_a_route_that_breaks_the_plan():
    route = _straight_route(240.0, [80.0, 160.0])
    alternative = _station("Too early", 60.0, 0.6)
    trip = {"points": route["points"], "distance_km": 240.0, "duration_h": 3.0}

    with patch("alternatives.get_route", return_value=trip):
        with pytest.raises(ValueError) as error:
            reroute_with_replacement(route, 0, alternative)

    assert "exceed the planned range" in str(error.value)


def test_station_details_failure_keeps_the_rerouted_trip():
    route = _straight_route(240.0, [80.0, 160.0])
    alternative = _station("New stop", 80.5, 0.5)
    trip = {"points": route["points"], "distance_km": 240.0, "duration_h": 3.0}

    with (
        patch("alternatives.get_route", return_value=trip),
        patch(
            "alternatives.get_fuel_station_details",
            side_effect=ValueError("Geoapify unavailable"),
        ),
    ):
        updated = reroute_with_replacement(route, 0, alternative)

    assert updated["stops"][0]["name"] == "New stop"
    assert updated["station_details_error"] == "Geoapify unavailable"


def test_max_fuel_leg_km_adds_tolerance_but_never_exceeds_a_full_tank():
    big_tank = {"tank_size": 10, "economy": 10.0}
    assert max_fuel_leg_km(big_tank) == pytest.approx(
        10 * 10.0 * 0.8 + RANGE_TOLERANCE_KM
    )

    small_tank = {"tank_size": 10, "economy": 2.0}
    assert max_fuel_leg_km(small_tank) == pytest.approx(20.0)


def test_station_key_prefers_place_id_then_falls_back_to_coordinates():
    assert station_key({"place_id": "abc", "lat": 1.0, "lon": 2.0}) == "place:abc"
    assert (
        station_key({"lat": -25.1234567, "lon": 28.7654321})
        == "coords:-25.123457:28.765432"
    )


def test_station_far_off_the_corridor_is_rejected():
    route = _straight_route(240.0, [80.0, 160.0])
    selected = route["stops"][0]
    candidates = [_station("Long detour", 80.5, 0.5, offset_km=10.0)]

    with patch(
        "alternatives.fuel_stations_within_radius",
        return_value=candidates,
    ):
        alternatives = nearby_alternatives(route, 0, selected)

    assert alternatives == []
    assert 2 * 10.0 > ALT_MAX_DETOUR_KM


def test_station_closer_to_the_corridor_than_the_selected_stop_is_kept():
    route = _straight_route(240.0, [80.0, 160.0])
    route["stops"][0] = {
        **route["stops"][0],
        "lat": 4.0 / KM_PER_DEGREE_LON,
    }
    selected = route["stops"][0]
    candidates = [_station("Back on route", 80.5, 0.5)]

    with patch(
        "alternatives.fuel_stations_within_radius",
        return_value=candidates,
    ):
        alternatives = nearby_alternatives(route, 0, selected)

    assert [station["name"] for station in alternatives] == ["Back on route"]
    assert alternatives[0]["detour_km"] == 0.0


def test_snap_stops_to_route_returns_points_along_the_route():
    route = _straight_route(240.0, [80.0, 160.0])

    snapped = snap_stops_to_route(route["points"], route["stops"])

    assert [point[0] for point in snapped] == pytest.approx([0.0, 0.0])
    assert snapped[0][1] == pytest.approx(
        80.0 / KM_PER_DEGREE_LON,
        abs=0.006,
    )
    assert snapped[1][1] == pytest.approx(
        160.0 / KM_PER_DEGREE_LON,
        abs=0.006,
    )


def test_radius_argument_overrides_the_default():
    route = _straight_route(240.0, [80.0, 160.0])
    selected = route["stops"][0]

    with patch(
        "alternatives.fuel_stations_within_radius",
        return_value=[],
    ) as search:
        nearby_alternatives(route, 0, selected, radius_km=10.0)

    assert search.call_args.kwargs["radius_km"] == 10.0


def test_reroute_refreshes_the_leg_warnings():
    route = _straight_route(240.0, [80.0, 160.0])
    route["leg_warnings"] = [(0.0, 80.0, 80.0)]
    alternative = _station("New stop", 80.5, 0.5)
    trip = {"points": route["points"], "distance_km": 240.0, "duration_h": 3.0}

    with (
        patch("alternatives.get_route", return_value=trip),
        patch(
            "alternatives.get_fuel_station_details",
            return_value=[{"station_found": True}],
        ),
    ):
        updated = reroute_with_replacement(route, 0, alternative)

    assert updated["leg_warnings"] == []


def test_swap_is_offered_even_when_an_unrelated_leg_is_already_too_long():
    route = _straight_route(300.0, [70.0, 160.0, 240.0])
    selected = route["stops"][2]
    candidates = [_station("Safe swap", 244.0, 4.0)]

    with patch(
        "alternatives.fuel_stations_within_radius",
        return_value=candidates,
    ):
        alternatives = nearby_alternatives(route, 2, selected)

    assert [station["name"] for station in alternatives] == ["Safe swap"]


def test_swap_that_breaks_its_own_leg_is_rejected():
    route = _straight_route(300.0, [70.0, 160.0, 240.0])
    selected = route["stops"][2]
    candidates = [_station("Too early", 200.0, 40.0)]

    with patch(
        "alternatives.fuel_stations_within_radius",
        return_value=candidates,
    ):
        rejected = {}
        alternatives = nearby_alternatives(route, 2, selected, rejected=rejected)

    assert alternatives == []
    assert rejected["leg"] == 1


def test_rejected_counts_explain_why_nothing_was_offered():
    route = _straight_route(300.0, [70.0, 160.0, 240.0])
    selected = route["stops"][1]
    candidates = [
        _station("Same place", 160.0, 0.0),
        _station("Far out", 160.0, 4.5, offset_km=4.5),
        _station("Leg breaker", 100.0, 60.0),
    ]

    with patch(
        "alternatives.fuel_stations_within_radius",
        return_value=candidates,
    ):
        rejected = {}
        alternatives = nearby_alternatives(route, 1, selected, rejected=rejected)

    assert alternatives == []
    assert rejected == {"duplicate": 1, "detour": 1, "leg": 1}
