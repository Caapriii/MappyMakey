from unittest.mock import Mock, patch

import pytest

from Garages import fuel_along_route, nearest_fuel_stations, plan_fuel_stops


def test_short_route_needs_no_fuel_stop():
    points = [(0.0, 0.0), (0.0, 0.5)]

    with patch("Garages.fuel_along_route") as fuel_search:
        plan = plan_fuel_stops(points, range_km=100.0)

    assert plan == {"stops": [], "failure": None}
    fuel_search.assert_not_called()


def test_only_reachable_route_stations_are_selected():
    points = [(0.0, lon / 10) for lon in range(29)]
    stations = [
        {"name": "Target", "lat": 0.0, "lon": 0.7},
        {"name": "Middle", "lat": 0.0, "lon": 1.4},
        {"name": "Off route", "lat": 0.1, "lon": 1.6},
        {"name": "Late", "lat": 0.0, "lon": 2.1},
    ]

    with patch("Garages.fuel_along_route", return_value=stations):
        plan = plan_fuel_stops(points, range_km=100.0)

    assert [stop["name"] for stop in plan["stops"]] == [
        "Target",
        "Middle",
        "Late",
    ]
    assert all(stop["km"] > 0 for stop in plan["stops"])
    assert plan["failure"] is None


def test_fuel_gap_returns_reachable_prefix_and_nearest_stations():
    points = [(0.0, lon / 10) for lon in range(51)]
    stations = [{"name": "First stop", "lat": 0.0, "lon": 0.5}]
    nearby = [
        {"name": f"Nearby {index}", "lat": 0.1, "lon": index, "distance_km": index}
        for index in range(1, 4)
    ]

    with (
        patch("Garages.fuel_along_route", return_value=stations),
        patch("Garages.nearest_fuel_stations", return_value=nearby) as nearest,
    ):
        plan = plan_fuel_stops(points, range_km=100.0)

    failure = plan["failure"]
    assert [stop["name"] for stop in plan["stops"]] == ["First stop"]
    assert failure["current_km"] == pytest.approx(55.6, abs=0.2)
    assert failure["range_limit_km"] == pytest.approx(135.6, abs=0.2)
    assert failure["reachable_points"][-1] == pytest.approx((0.0, 1.22), abs=0.01)
    assert [station["name"] for station in failure["nearest_stations"]] == [
        "Nearby 1",
        "First stop",
        "Nearby 2",
    ]
    assert len(failure["nearest_stations"]) == 3
    nearest.assert_called_once_with(failure["point"])


def test_nearest_route_station_fills_gap_when_corridor_search_misses_it():
    points = [(0.0, lon / 100) for lon in range(181)]
    stations = [{"name": "First stop", "lat": 0.0, "lon": 0.5}]
    nearby = [
        {
            "name": "Engen",
            "lat": 0.0,
            "lon": 1.23,
            "distance_km": 0.2,
        }
    ]

    with (
        patch("Garages.fuel_along_route", return_value=stations),
        patch("Garages.nearest_fuel_stations", return_value=nearby) as nearest,
    ):
        plan = plan_fuel_stops(points, range_km=100.0)

    assert [stop["name"] for stop in plan["stops"]] == ["First stop", "Engen"]
    assert plan["failure"] is None
    nearest.assert_called_once()


def test_boundary_tolerance_never_exceeds_full_tank_range():
    points = [(0.0, lon * 0.005) for lon in range(401)]
    stations = [{"name": "First stop", "lat": 0.0, "lon": 0.5}]
    nearby = [
        {
            "name": "Beyond full range",
            "lat": 0.0,
            "lon": 1.405,
            "distance_km": 0.6,
        }
    ]

    with (
        patch("Garages.fuel_along_route", return_value=stations),
        patch("Garages.nearest_fuel_stations", return_value=nearby),
    ):
        plan = plan_fuel_stops(points, range_km=100.0, reserve=0.0)

    assert [stop["name"] for stop in plan["stops"]] == ["First stop"]
    assert plan["failure"] is not None


@patch("Garages.requests.post")
def test_fuel_search_paginates_beyond_first_500_results(mock_post):
    first_page = [
        {
            "properties": {
                "name": f"Station {index}",
                "lat": 0.0,
                "lon": index / 1000,
                "place_id": str(index),
            },
            "geometry": {"coordinates": [index / 1000, 0.0]},
        }
        for index in range(500)
    ]
    second_page = [
        {
            "properties": {
                "name": "Station 500",
                "lat": 0.0,
                "lon": 0.5,
                "place_id": "500",
            },
            "geometry": {"coordinates": [0.5, 0.0]},
        }
    ]
    responses = []
    for features in (first_page, second_page):
        response = Mock()
        response.json.return_value = {"features": features}
        responses.append(response)
    mock_post.side_effect = responses

    with patch("Garages.GEOAPIFY_API_KEY", "test-key"):
        stations = fuel_along_route([(0.0, 0.0), (0.0, 1.0)])

    assert len(stations) == 501
    assert [
        call.kwargs["json"]["offset"] for call in mock_post.call_args_list
    ] == [0, 500]


@patch("Garages.requests.post")
def test_nearest_fuel_search_uses_proximity_bias(mock_post):
    mock_post.return_value.json.return_value = {"features": []}

    with patch("Garages.GEOAPIFY_API_KEY", "test-key"):
        stations = nearest_fuel_stations((2.0, 3.0))

    assert stations == []
    assert mock_post.call_args.kwargs["headers"] == {"x-api-key": "test-key"}
    assert mock_post.call_args.kwargs["json"] == {
        "categories": ["service.vehicle.fuel"],
        "bias": {"type": "proximity", "lon": 3.0, "lat": 2.0},
        "limit": 3,
    }


@patch("Garages.requests.post")
def test_fuel_search_uses_encoded_polyline6(mock_post):
    points = [(38.5, -120.2), (40.7, -120.95), (43.252, -126.453)]
    mock_post.return_value.json.return_value = {"features": []}

    with patch("Garages.GEOAPIFY_API_KEY", "test-key"):
        assert fuel_along_route(points) == []

    assert mock_post.call_args.kwargs["headers"] == {"x-api-key": "test-key"}
    assert "params" not in mock_post.call_args.kwargs
    request_body = mock_post.call_args.kwargs["json"]
    assert request_body["filter"] == {
        "type": "polyline",
        "geometry": "_izlhA~rlgdF_{geC~ywl@_kwzCn`{nI",
        "encoding": "polyline6",
        "buffer": 5000,
    }
