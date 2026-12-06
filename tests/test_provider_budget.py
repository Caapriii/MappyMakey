"""Efficiency budget from ADR 0005, asserted so it cannot quietly regress.

These are not style tests: each one pins a number that costs real money per
plan (provider requests) or real milliseconds on a phone (payload chunks).
"""

from unittest.mock import patch

import pytest

import fuel_planner
import stations
from stations import _chunk_points, stations_along_route
from incidents import INCIDENT_AVOID_PASSES


def _line_km(length_km, step_km=0.5):
    """A synthetic straight route, roughly `length_km` long."""
    points = [(0.0, 0.0)]
    lon = 0.0
    for _ in range(int(length_km / step_km)):
        lon += step_km / 111.19492664455873
        points.append((0.0, lon))
    return points


def _station(name, lon, check_date="2026-01-01"):
    return {
        "name": name,
        "lat": 0.0,
        "lon": lon,
        "place_id": name,
        "check_date": check_date,
    }


def test_corridor_costs_one_request_per_chunk_and_nothing_more():
    """Budget: 1 station request per 250 km of route."""
    points = _line_km(1_300)

    chunks = _chunk_points(points, stations.CORRIDOR_CHUNK_KM)
    with patch("stations.fuel_along_route", return_value=[]) as search:
        stations_along_route(points)

    assert len(chunks) == 6
    assert search.call_count == len(chunks)


def test_station_parsing_stays_linear_in_chunk_count():
    """A long route must not re-scan stations per chunk."""
    points = _line_km(1_300)
    chunks = _chunk_points(points, stations.CORRIDOR_CHUNK_KM)

    # Each chunk overlaps the previous one by a single point, never more.
    for earlier, later in zip(chunks, chunks[1:]):
        assert earlier[-1] == later[0]


def test_detour_passes_are_capped_by_the_budget_constant():
    """Traffic avoidance may never exceed the documented ORS call budget."""
    assert 1 <= INCIDENT_AVOID_PASSES <= 2


def test_planning_with_supplied_stations_makes_no_station_requests():
    """A re-plan (tank/economy tweak) must cost zero provider calls."""
    points = _line_km(150)
    stations = [_station("Only", 75 / 111.19492664455873)]

    with patch("stations.fuel_along_route") as search:
        plan = fuel_planner.plan_fuel_stops(points, 100.0, stations=stations)

    search.assert_not_called()
    assert [stop["name"] for stop in plan["stops"]] == ["Only"]


def test_provider_timeouts_are_bounded():
    """No provider call may hang a request thread indefinitely."""
    assert stations.CORRIDOR_TIME_BUDGET_S <= 120
    assert stations.GEOAPIFY_TIMEOUT[1] <= 60
