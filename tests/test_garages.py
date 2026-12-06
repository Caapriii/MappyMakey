from unittest.mock import Mock, patch

import pytest
import requests

from fuel_planner import MIN_STOP_GAP_KM, plan_fuel_stops
from geo import cumulative_km, nearest_route_position, nearest_route_positions
from station_details import get_fuel_station_details
from stations import (
    CORRIDOR_CHUNK_KM,
    CORRIDOR_TIME_BUDGET_S,
    FALLBACK_STATION_LIMIT,
    GEOAPIFY_MAX_ATTEMPTS,
    _chunk_points,
    _station_from_feature,
    fuel_along_route,
    fuel_stations_within_radius,
    merge_duplicate_stations,
    nearest_fuel_stations,
    stations_along_route,
)


def test_short_route_needs_no_fuel_stop():
    points = [(0.0, 0.0), (0.0, 0.5)]

    with patch("stations.fuel_along_route") as fuel_search:
        plan = plan_fuel_stops(points, range_km=100.0)

    assert plan == {
        "stops": [],
        "failure": None,
        "unverified_stations": False,
    }
    fuel_search.assert_not_called()


def test_only_reachable_route_stations_are_selected():
    points = [(0.0, lon / 10) for lon in range(29)]
    stations = [
        {"name": "Target", "lat": 0.0, "lon": 0.7},
        {"name": "Middle", "lat": 0.0, "lon": 1.4},
        {"name": "Off route", "lat": 0.1, "lon": 1.6},
        {"name": "Late", "lat": 0.0, "lon": 2.1},
    ]

    with patch("stations.fuel_along_route", return_value=stations):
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
        patch("stations.fuel_along_route", return_value=stations),
        patch("stations.nearest_fuel_stations", return_value=nearby) as nearest,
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
    nearest.assert_called_once_with(
        failure["point"],
        limit=FALLBACK_STATION_LIMIT,
    )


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
        patch("stations.fuel_along_route", return_value=stations),
        patch("stations.nearest_fuel_stations", return_value=nearby) as nearest,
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
        patch("stations.fuel_along_route", return_value=stations),
        patch("stations.nearest_fuel_stations", return_value=nearby),
    ):
        plan = plan_fuel_stops(points, range_km=100.0, reserve=0.0)

    assert [stop["name"] for stop in plan["stops"]] == ["First stop"]
    assert plan["failure"] is not None


@patch("core.http.post")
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

    with patch("stations.GEOAPIFY_API_KEY", "test-key"):
        stations = fuel_along_route([(0.0, 0.0), (0.0, 1.0)])

    assert len(stations) == 501
    assert [
        call.kwargs["json"]["offset"] for call in mock_post.call_args_list
    ] == [0, 500]


@patch("core.http.post")
def test_geoapify_request_retries_after_a_read_timeout(mock_post, monkeypatch):
    monkeypatch.setattr("stations.GEOAPIFY_RETRY_BACKOFF_S", 0)
    response = Mock()
    response.json.return_value = {"features": []}
    mock_post.side_effect = [requests.Timeout("read timed out"), response]

    with patch("stations.GEOAPIFY_API_KEY", "test-key"):
        stations = fuel_along_route([(0.0, 0.0), (0.0, 1.0)])

    assert stations == []
    assert mock_post.call_count == 2


@patch("core.http.post")
def test_geoapify_request_retries_a_server_error(mock_post, monkeypatch):
    monkeypatch.setattr("stations.GEOAPIFY_RETRY_BACKOFF_S", 0)
    healthy = Mock()
    healthy.json.return_value = {"features": []}
    mock_post.side_effect = [Mock(status_code=503), healthy]

    with patch("stations.GEOAPIFY_API_KEY", "test-key"):
        stations = fuel_along_route([(0.0, 0.0), (0.0, 1.0)])

    assert stations == []
    assert mock_post.call_count == 2


@patch("core.http.post")
def test_geoapify_request_does_not_retry_a_client_error(mock_post, monkeypatch):
    monkeypatch.setattr("stations.GEOAPIFY_RETRY_BACKOFF_S", 0)
    rejected = Mock()
    rejected.raise_for_status.side_effect = requests.HTTPError("400 Client Error")
    mock_post.return_value = rejected

    with patch("stations.GEOAPIFY_API_KEY", "test-key"):
        with pytest.raises(requests.HTTPError):
            fuel_along_route([(0.0, 0.0), (0.0, 1.0)])

    assert mock_post.call_count == 1


@patch("core.http.post")
def test_geoapify_request_gives_up_after_the_last_attempt(mock_post, monkeypatch):
    monkeypatch.setattr("stations.GEOAPIFY_RETRY_BACKOFF_S", 0)
    mock_post.side_effect = requests.Timeout("read timed out")

    with patch("stations.GEOAPIFY_API_KEY", "test-key"):
        with pytest.raises(requests.Timeout) as error:
            fuel_along_route([(0.0, 0.0), (0.0, 1.0)])

    assert mock_post.call_count == GEOAPIFY_MAX_ATTEMPTS
    assert "did not answer" in str(error.value)


@patch("core.http.post")
def test_nearest_fuel_search_uses_proximity_bias(mock_post):
    mock_post.return_value.json.return_value = {"features": []}

    with patch("stations.GEOAPIFY_API_KEY", "test-key"):
        stations = nearest_fuel_stations((2.0, 3.0))

    assert stations == []
    assert mock_post.call_args.kwargs["headers"] == {"x-api-key": "test-key"}
    assert mock_post.call_args.kwargs["json"] == {
        "categories": ["service.vehicle.fuel"],
        "bias": {"type": "proximity", "lon": 3.0, "lat": 2.0},
        "limit": 3,
    }


@patch("core.http.post")
def test_fuel_search_returns_all_stations_inside_the_radius(mock_post):
    mock_post.return_value.json.return_value = {
        "features": [
            {
                "properties": {
                    "name": "Inside",
                    "lat": 0.0,
                    "lon": 0.01,
                    "place_id": "inside",
                }
            },
            {
                "properties": {
                    "name": "Outside",
                    "lat": 0.0,
                    "lon": 0.03,
                    "place_id": "outside",
                }
            },
        ]
    }

    with patch("stations.GEOAPIFY_API_KEY", "test-key"):
        stations = fuel_stations_within_radius((0.0, 0.0))

    assert [station["name"] for station in stations] == ["Inside"]
    assert stations[0]["distance_km"] < 2.0
    assert mock_post.call_args.kwargs["headers"] == {"x-api-key": "test-key"}
    assert mock_post.call_args.kwargs["json"] == {
        "categories": ["service.vehicle.fuel"],
        "filter": {
            "type": "circle",
            "lon": 0.0,
            "lat": 0.0,
            "radius": 2000.0,
        },
        "limit": 500,
        "offset": 0,
    }


@patch("core.http.post")
def test_radius_search_paginates_until_all_results_are_loaded(mock_post):
    first_page = [
        {
            "properties": {
                "name": f"Station {index}",
                "lat": 0.0,
                "lon": index / 1_000_000,
                "place_id": str(index),
                "datasource": {
                    "sourcename": "openstreetmap",
                    "raw": {"amenity": "fuel", "brand": f"Brand {index}"},
                },
            }
        }
        for index in range(500)
    ]
    second_page = [
        {
            "properties": {
                "name": "Station 500",
                "lat": 0.0,
                "lon": 0.001,
                "place_id": "500",
                "datasource": {
                    "sourcename": "openstreetmap",
                    "raw": {"amenity": "fuel", "brand": "Brand 500"},
                },
            }
        }
    ]
    responses = []
    for features in (first_page, second_page):
        response = Mock()
        response.json.return_value = {"features": features}
        responses.append(response)
    mock_post.side_effect = responses

    with patch("stations.GEOAPIFY_API_KEY", "test-key"):
        stations = fuel_stations_within_radius((0.0, 0.0))

    assert len(stations) == 501
    assert [
        call.kwargs["json"]["offset"] for call in mock_post.call_args_list
    ] == [0, 500]


@patch("core.http.post")
def test_fuel_search_uses_encoded_polyline6(mock_post):
    points = [(38.5, -120.2), (40.7, -120.95), (43.252, -126.453)]
    mock_post.return_value.json.return_value = {"features": []}

    with patch("stations.GEOAPIFY_API_KEY", "test-key"):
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


def _place_feature(lat, lon, categories, tags=None, name=None):
    properties = {
        "lat": lat,
        "lon": lon,
        "categories": categories,
        "datasource": {
            "sourcename": "openstreetmap",
            "raw": tags or {},
        },
    }
    if name:
        properties["name"] = name
    return {"type": "Feature", "properties": properties}


def test_fuel_station_keeps_raw_osm_tags():
    raw_tags = {
        "amenity": "fuel",
        "fuel:diesel": "yes",
        "toilets": "yes",
    }
    station = _station_from_feature(
        _place_feature(-25.0, 28.0, ["service.vehicle.fuel"], raw_tags)
    )

    assert station["osm_tags"] == raw_tags


def test_station_tags_and_nearby_features_are_kept_distinct():
    station = {
        "name": "Fuel station",
        "lat": -25.0,
        "lon": 28.0,
        "osm_tags": {
            "amenity": "fuel",
            "fuel:diesel": "yes",
            "fuel:octane_95": "yes",
            "toilets": "yes",
            "toilets:fee": "no",
            "car_wash": "yes",
            "shop": "convenience",
        },
    }
    response = Mock()
    response.json.return_value = {
        "features": [
            _place_feature(
                -25.0005,
                28.0,
                ["catering", "catering.restaurant"],
                {"amenity": "restaurant"},
                "Nearby Cafe",
            ),
            _place_feature(
                -25.001,
                28.0,
                ["amenity", "amenity.toilet"],
                {"amenity": "toilets", "fee": "yes"},
            ),
            _place_feature(
                -25.0015,
                28.0,
                ["service", "service.vehicle.car_wash"],
                {"amenity": "car_wash"},
            ),
        ]
    }

    with (
        patch("stations.GEOAPIFY_API_KEY", "test-key"),
        patch("core.http.post", return_value=response) as post,
    ):
        details = get_fuel_station_details([station])[0]

    assert details["station_found"] is True
    assert details["fuel_types"] == [
        {"name": "Unleaded 95", "value": "yes"},
        {"name": "Diesel", "value": "yes"},
    ]
    assert details["toilets"] == "yes"
    assert details["toilets_fee"] == "no"
    assert details["car_wash"] == "yes"
    assert details["shop"] == "convenience"
    assert details["nearby_food"][0]["name"] == "Nearby Cafe"
    assert details["nearby_food"][0]["category"] == "Restaurant"
    assert details["nearby_toilets"][0]["fee"] == "yes"
    assert details["nearby_car_washes"][0]["category"] == "Car wash"
    assert post.call_args.kwargs["headers"] == {"x-api-key": "test-key"}
    assert post.call_args.kwargs["json"]["filter"] == {
        "type": "circle",
        "lon": 28.0,
        "lat": -25.0,
        "radius": 200,
    }
    assert "apiKey" not in post.call_args.kwargs


def test_missing_osm_tags_remain_unmapped():
    station = {"name": "Fuel station", "lat": -25.0, "lon": 28.0}
    response = Mock()
    response.json.return_value = {
        "features": [
            _place_feature(
                -25.0005,
                28.0,
                ["amenity", "amenity.toilet"],
                {"amenity": "toilets"},
            )
        ]
    }

    with (
        patch("stations.GEOAPIFY_API_KEY", "test-key"),
        patch("core.http.post", return_value=response),
    ):
        details = get_fuel_station_details([station])[0]

    assert details["station_found"] is False
    assert details["fuel_types"] == []
    assert details["toilets"] is None
    assert details["toilets_fee"] is None
    assert details["car_wash"] is None
    assert details["nearby_toilets"][0]["fee"] is None


def test_geoapify_fuel_feature_can_supply_missing_station_tags():
    station = {"name": "Fuel station", "lat": -25.0, "lon": 28.0}
    response = Mock()
    response.json.return_value = {
        "features": [
            _place_feature(
                -25.0001,
                28.0,
                ["service", "service.vehicle.fuel"],
                {"amenity": "fuel", "fuel:diesel": "yes"},
            )
        ]
    }

    with (
        patch("stations.GEOAPIFY_API_KEY", "test-key"),
        patch("core.http.post", return_value=response),
    ):
        details = get_fuel_station_details([station])[0]

    assert details["station_found"] is True
    assert details["fuel_types"] == [{"name": "Diesel", "value": "yes"}]


def test_empty_station_list_does_not_call_geoapify():
    with patch("core.http.post") as post:
        assert get_fuel_station_details([]) == []

    post.assert_not_called()


KM_PER_DEGREE = 111.19492664455873


def _fuel_station(name, km, offset_km=0.0, check_date="2026-01-01"):
    station = {
        "name": name,
        "lat": offset_km / KM_PER_DEGREE,
        "lon": km / KM_PER_DEGREE,
        "place_id": name.lower().replace(" ", "-"),
    }
    if check_date:
        station["check_date"] = check_date
    return station


def _planner_points(distance_km=150.0):
    return [(0.0, index * 0.005) for index in range(int(distance_km / 0.556) + 1)]


def test_planner_prefers_a_station_that_hugs_the_route():
    stations = [
        _fuel_station("On target but far off", 79.0, offset_km=4.5),
        _fuel_station("Hugs the route", 72.0, offset_km=0.3),
    ]

    with patch("stations.fuel_along_route", return_value=stations):
        plan = plan_fuel_stops(_planner_points(), range_km=100.0)

    assert [stop["name"] for stop in plan["stops"]] == ["Hugs the route"]
    assert plan["failure"] is None


def test_planner_prefers_the_station_closest_to_target_when_both_hug_the_route():
    stations = [
        _fuel_station("Early hugger", 70.0, offset_km=0.2),
        _fuel_station("Late hugger", 79.0, offset_km=0.5),
    ]

    with patch("stations.fuel_along_route", return_value=stations):
        plan = plan_fuel_stops(_planner_points(), range_km=100.0)

    assert [stop["name"] for stop in plan["stops"]] == ["Late hugger"]


def test_planner_still_uses_an_off_corridor_station_when_none_hug_the_route():
    stations = [_fuel_station("Off corridor", 79.0, offset_km=4.5)]

    with patch("stations.fuel_along_route", return_value=stations):
        plan = plan_fuel_stops(_planner_points(), range_km=100.0)

    assert [stop["name"] for stop in plan["stops"]] == ["Off corridor"]


def test_stations_along_route_searches_in_chunks_and_dedupes():
    points = [(0.0, index * 0.005) for index in range(480)]
    first = [_fuel_station("Border", 240.0)]
    second = [_fuel_station("Border", 240.0), _fuel_station("Late", 260.0)]

    with patch(
        "stations.fuel_along_route",
        side_effect=[first, second],
    ) as search:
        stations = stations_along_route(points)

    assert search.call_count == 2
    assert [station["name"] for station in stations] == ["Border", "Late"]


def test_station_search_reports_per_chunk_counts_when_asked():
    points = [(0.0, index * 0.005) for index in range(480)]
    debug = {}
    chunks = _chunk_points(points, CORRIDOR_CHUNK_KM)

    with patch(
        "stations.fuel_along_route",
        # Keyed on the chunk, not on call order: the chunks are searched at once
        # (core.parallel), so "the second call" is not a meaningful thing.
        side_effect=lambda chunk, **kwargs: (
            [_fuel_station("Border", 240.0)] if chunk[0] == chunks[0][0] else []
        ),
    ):
        stations_along_route(points, debug=debug)

    assert debug["chunks"] == [1, 0]


def test_station_search_keeps_the_chunks_that_answered():
    """One dead chunk must cost that chunk, not the plan."""
    points = [(0.0, index * 0.005) for index in range(1000)]
    chunks = _chunk_points(points, CORRIDOR_CHUNK_KM)
    failing = chunks[1][0]
    debug = {}

    def search(chunk, **kwargs):
        # Identified by its own geometry: with the chunks in flight together
        # there is no call order left to key a side_effect off.
        if chunk[0] == failing:
            raise requests.Timeout("read timed out")
        # Distinct positions, or the merge collapses them into one station.
        start_km = 240.0 + chunk[0][1] * 111.0
        return [_fuel_station(f"Stop {chunk[0][1]:.1f}", start_km)]

    with patch("stations.fuel_along_route", side_effect=search):
        stations = stations_along_route(points, debug=debug)

    assert len(stations) == len(chunks) - 1
    assert debug["chunks"].count(0) == 1
    assert len(debug["chunk_errors"]) == 1
    assert "read timed out" in debug["chunk_errors"][0]


def test_station_search_fails_only_when_no_chunk_answered():
    points = [(0.0, index * 0.005) for index in range(1000)]

    with patch(
        "stations.fuel_along_route",
        side_effect=requests.Timeout("read timed out"),
    ):
        with pytest.raises(requests.Timeout) as error:
            stations_along_route(points)

    assert "No part of the fuel-station corridor" in str(error.value)


def test_station_search_starts_nothing_once_the_time_budget_is_spent(monkeypatch):
    """Past the budget, chunks are refused at the start and reported.

    A spent budget used to `break` out of a loop of three; now the chunks are in
    flight together, so what the budget can still do is stop each chunk from
    *starting*. That is the behaviour worth pinning, and it is deterministic:
    a budget of zero is already spent before the first chunk asks.
    """
    monkeypatch.setattr("stations.CORRIDOR_TIME_BUDGET_S", 0.0)
    calls = {"count": 0}

    def clock():
        calls["count"] += 1
        # `started` is read first; every chunk's look afterwards is past it.
        return 0.0 if calls["count"] == 1 else 5.0

    monkeypatch.setattr("stations.time.monotonic", clock)
    points = [(0.0, index * 0.005) for index in range(1000)]
    debug = {}

    with patch("stations.fuel_along_route") as search:
        with pytest.raises(requests.Timeout):
            stations_along_route(points, debug=debug)

    assert search.call_count == 0
    assert "longer than" in debug["chunk_errors"][0]


def test_planner_ignores_stations_that_would_stop_too_soon():
    stations = [
        _fuel_station("Too soon", 40.0),
        _fuel_station("Near target", 330.0),
    ]

    with patch("stations.fuel_along_route", return_value=stations):
        plan = plan_fuel_stops(_planner_points(400.0), range_km=450.0)

    assert [stop["name"] for stop in plan["stops"]] == ["Near target"]


def test_fallback_ignores_stations_that_would_stop_too_soon():
    proximity = [
        _fuel_station("Just past start", 60.0),
        _fuel_station("Near target", 350.0),
    ]

    with (
        patch("stations.fuel_along_route", return_value=[]),
        patch("stations.nearest_fuel_stations", return_value=proximity),
    ):
        plan = plan_fuel_stops(_planner_points(400.0), range_km=450.0)

    assert [stop["name"] for stop in plan["stops"]] == ["Near target"]


def test_planner_debug_reports_spacing_and_fallback_usage():
    stations = [_fuel_station("Early", 300.0), _fuel_station("Later", 330.0)]
    debug = {}

    with patch("stations.fuel_along_route", return_value=stations):
        plan = plan_fuel_stops(
            _planner_points(400.0),
            range_km=450.0,
            debug=debug,
        )

    assert debug["stations"] == 2
    assert debug["iterations"][0]["used_fallback"] is False
    assert debug["iterations"][0]["chosen"] == "Later"

    previous_km = 0.0
    for stop in plan["stops"]:
        assert stop["km"] - previous_km >= MIN_STOP_GAP_KM
        previous_km = stop["km"]


def test_bulk_route_positions_match_the_scalar_version():
    points = [(0.0, index * 0.005) for index in range(60)]
    cum = cumulative_km(points)
    targets = [(0.01, 0.05), (0.0, 0.15), (-0.02, 0.2)]

    bulk = nearest_route_positions(targets, points, cum)

    assert len(bulk) == len(targets)
    for target, (route_km, offset_km) in zip(targets, bulk):
        expected_km, expected_offset = nearest_route_position(
            target,
            points,
            cum,
        )
        assert route_km == pytest.approx(expected_km)
        assert offset_km == pytest.approx(expected_offset)


def test_the_scalar_fallback_agrees_when_numpy_is_absent(monkeypatch):
    """numpy is declared now, so this path would otherwise never run in CI.

    `geo` keeps a scalar fallback for an environment without numpy; the two must
    not disagree about where a stop sits on the route, or a fresh install would
    plan differently from this machine.
    """
    points = [(0.0, index * 0.005) for index in range(60)]
    cum = cumulative_km(points)
    targets = [(0.01, 0.05), (0.0, 0.15), (-0.02, 0.2)]

    vectorised = nearest_route_positions(targets, points, cum)
    monkeypatch.setattr("geo.np", None)
    fallback = nearest_route_positions(targets, points, cum)

    # Flattened: pytest.approx compares sequences of numbers, not tuples of them.
    def flat(pairs):
        return [value for pair in pairs for value in pair]

    assert flat(fallback) == pytest.approx(flat(vectorised))


def test_planning_accepts_a_precomputed_station_list():
    stations = [_fuel_station("Provided", 79.0)]

    with patch("stations.stations_along_route") as search:
        plan = plan_fuel_stops(
            _planner_points(),
            range_km=100.0,
            stations=stations,
        )

    search.assert_not_called()
    assert [stop["name"] for stop in plan["stops"]] == ["Provided"]


def test_planner_refuses_trips_needing_more_than_nine_stops():
    with pytest.raises(ValueError) as error:
        plan_fuel_stops(_planner_points(1200.0), range_km=100.0)

    assert "more than 9 fuel stops" in str(error.value)


def test_station_records_the_osm_check_date():
    cases = [
        ({"amenity": "fuel", "check_date": "2024-10-22"}, "2024-10-22"),
        ({"amenity": "fuel", "check_date:fuel": "2014-01-11"}, "2014-01-11"),
        ({"amenity": "fuel", "survey:date": "2023-05-01"}, "2023-05-01"),
        ({"amenity": "fuel", "name": "Jakkalsdrift"}, None),
    ]

    for tags, expected in cases:
        station = _station_from_feature(
            _place_feature(-25.0, 28.0, ["service.vehicle.fuel"], tags)
        )
        assert station["check_date"] == expected


def test_planner_drops_stations_without_a_check_date():
    stations = [
        _fuel_station("Unverified", 79.0, check_date=None),
        _fuel_station("Verified", 70.0),
    ]

    with patch("stations.fuel_along_route", return_value=stations):
        plan = plan_fuel_stops(_planner_points(150.0), range_km=100.0)

    assert [stop["name"] for stop in plan["stops"]] == ["Verified"]
    assert plan["unverified_stations"] is False


def test_planner_falls_back_when_no_station_has_a_check_date():
    stations = [_fuel_station("Unverified", 79.0, check_date=None)]

    with patch("stations.fuel_along_route", return_value=stations):
        plan = plan_fuel_stops(_planner_points(150.0), range_km=100.0)

    assert [stop["name"] for stop in plan["stops"]] == ["Unverified"]
    assert plan["unverified_stations"] is True


def _station_record(name, lat, lon, tags, check_date=None):
    return {
        "name": name,
        "lat": lat,
        "lon": lon,
        "place_id": name.lower().replace(" ", "-"),
        "osm_tags": tags,
        "check_date": check_date,
    }


def test_duplicate_records_for_one_forecourt_are_merged():
    node = _station_record(
        "Engen",
        -30.7268248,
        25.0844722,
        {
            "amenity": "fuel",
            "brand": "Engen",
            "brand:wikidata": "Q3054251",
            "phone": "+27 51 753 0219",
            "fuel:diesel": "yes",
            "fuel:octane_95": "yes",
        },
        "2024-10-22",
    )
    canopy = _station_record(
        "Colesberg 1-Stop",
        -30.7264640,
        25.0841350,
        {
            "amenity": "fuel",
            "brand": "Engen",
            "brand:wikidata": "Q3054251",
            "operator": "Engen",
            "building": "roof",
            "fuel:HGV_diesel": "yes",
        },
        "2014-01-11",
    )

    merged = merge_duplicate_stations([canopy, node])

    assert len(merged) == 1
    station = merged[0]
    assert station["name"] == "Engen"
    assert station["merged_count"] == 2
    assert station["merged_names"] == ["Colesberg 1-Stop"]
    assert station["check_date"] == "2024-10-22"
    assert station["osm_tags"]["fuel:HGV_diesel"] == "yes"
    assert station["osm_tags"]["fuel:diesel"] == "yes"
    assert station["osm_tags"]["operator"] == "Engen"


def test_forecourts_with_different_brands_are_not_merged():
    engens = _station_record(
        "Engen",
        -30.7268248,
        25.0844722,
        {"amenity": "fuel", "brand": "Engen", "brand:wikidata": "Q3054251"},
    )
    shells = _station_record(
        "Shell",
        -30.7268248,
        25.0850000,
        {"amenity": "fuel", "brand": "Shell", "brand:wikidata": "Q110716465"},
    )

    assert len(merge_duplicate_stations([engens, shells])) == 2


def test_same_brand_far_apart_is_not_merged():
    first = _station_record(
        "Engen", -30.7268, 25.0845, {"amenity": "fuel", "brand": "Engen"}
    )
    second = _station_record(
        "Engen", -30.7313, 25.0845, {"amenity": "fuel", "brand": "Engen"}
    )

    assert len(merge_duplicate_stations([first, second])) == 2


def test_unbranded_duplicates_merge_only_when_very_close():
    close_twin = _station_record(
        "Fuel station", -30.7268, 25.0848, {"amenity": "fuel"}
    )
    further_twin = _station_record(
        "Fuel station", -30.7268, 25.08515, {"amenity": "fuel"}
    )
    anchor = _station_record("Fuel station", -30.7268, 25.0845, {"amenity": "fuel"})

    assert len(merge_duplicate_stations([anchor, close_twin])) == 1
    assert len(merge_duplicate_stations([anchor, further_twin])) == 2


def test_station_search_merges_duplicate_records():
    points = [(0.0, index * 0.005) for index in range(480)]
    pair = [
        _station_record(
            "Engen", -30.7268248, 25.0844722,
            {"amenity": "fuel", "brand": "Engen"},
        ),
        _station_record(
            "Colesberg 1-Stop", -30.7264640, 25.0841350,
            {"amenity": "fuel", "brand": "Engen"},
        ),
    ]

    with patch("stations.fuel_along_route", return_value=pair):
        stations = stations_along_route(points)

    assert len(stations) == 1
    assert stations[0]["merged_count"] == 2


def test_merged_count_survives_a_second_merge_pass():
    first = _station_record(
        "Engen", -30.7268248, 25.0844722, {"amenity": "fuel", "brand": "Engen"}
    )
    second = _station_record(
        "Colesberg 1-Stop", -30.7264640, 25.0841350,
        {"amenity": "fuel", "brand": "Engen"},
    )

    once = merge_duplicate_stations([first, second])
    twice = merge_duplicate_stations(once)

    assert len(twice) == 1
    assert twice[0]["merged_count"] == 2
    assert twice[0]["merged_names"] == ["Colesberg 1-Stop"]


def _fuel_details(tags):
    """The fuel_types list for a station carrying these OSM tags."""
    station = {"name": "Engen", "lat": -25.0, "lon": 28.0, "osm_tags": tags}
    response = Mock()
    response.json.return_value = {"features": []}

    with (
        patch("stations.GEOAPIFY_API_KEY", "test-key"),
        patch("core.http.post", return_value=response),
    ):
        return get_fuel_station_details([station])[0]["fuel_types"]


def test_hgv_diesel_fuel_type_is_labelled():
    assert _fuel_details({"amenity": "fuel", "fuel:HGV_diesel": "yes"}) == [
        {"name": "HGV diesel", "value": "yes"}
    ]


def test_american_98_octane_is_reported_as_local_95():
    assert _fuel_details({"amenity": "fuel", "fuel:octane_98": "yes"}) == [
        {"name": "Unleaded 95", "value": "yes"}
    ]


def test_95_and_98_together_collapse_to_one_grade():
    details = _fuel_details(
        {
            "amenity": "fuel",
            "fuel:octane_95": "yes",
            "fuel:octane_98": "yes",
            "fuel:diesel": "yes",
        }
    )

    assert [fuel["name"] for fuel in details] == ["Unleaded 95", "Diesel"]


def test_unleaded_grades_are_listed_before_diesel():
    details = _fuel_details(
        {
            "amenity": "fuel",
            "fuel:diesel": "yes",
            "fuel:octane_93": "yes",
            "fuel:octane_95": "yes",
            "fuel:HGV_diesel": "yes",
        }
    )

    assert [fuel["name"] for fuel in details] == [
        "Unleaded 93",
        "Unleaded 95",
        "Diesel",
        "HGV diesel",
    ]


def test_generic_petrol_tag_reads_as_unleaded():
    assert _fuel_details({"amenity": "fuel", "fuel:petrol": "yes"}) == [
        {"name": "Unleaded", "value": "yes"}
    ]


def test_generic_petrol_is_dropped_when_grades_are_known():
    details = _fuel_details(
        {
            "amenity": "fuel",
            "fuel:petrol": "yes",
            "fuel:octane_93": "yes",
            "fuel:octane_95": "yes",
            "fuel:diesel": "yes",
        }
    )

    assert [fuel["name"] for fuel in details] == [
        "Unleaded 93",
        "Unleaded 95",
        "Diesel",
    ]


def test_grades_marked_unavailable_are_not_listed():
    details = _fuel_details(
        {
            "amenity": "fuel",
            "fuel:octane_98": "no",
            "fuel:diesel": "yes",
        }
    )

    assert [fuel["name"] for fuel in details] == ["Diesel"]
