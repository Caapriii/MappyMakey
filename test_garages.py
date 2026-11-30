from unittest.mock import patch

import pytest

from Garages import plan_fuel_stops


def test_short_route_needs_no_fuel_stop():
    points = [(0.0, 0.0), (0.0, 0.5)]

    with patch("Garages.fuel_along_route") as fuel_search:
        stops = plan_fuel_stops(points, range_km=100.0)

    assert stops == []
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
        stops = plan_fuel_stops(points, range_km=100.0)

    assert [stop["name"] for stop in stops] == ["Target", "Middle", "Late"]
    assert all(stop["km"] > 0 for stop in stops)


def test_missing_reachable_station_raises():
    points = [(0.0, 0.0), (0.0, 0.5), (0.0, 1.0), (0.0, 1.5)]

    with patch("Garages.fuel_along_route", return_value=[]):
        with pytest.raises(ValueError, match="No route-relevant fuel station"):
            plan_fuel_stops(points, range_km=100.0)
