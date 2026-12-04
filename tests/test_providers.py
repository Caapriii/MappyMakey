"""The provider boundary: one vendor swap by config, every call accounted."""

import requests

import pytest

from core import providers, usage
from core.providers import ProviderUnavailable
from core.providers.base import timed


@pytest.fixture(autouse=True)
def usage_db(tmp_path, monkeypatch):
    path = tmp_path / "usage.db"
    monkeypatch.setenv(usage.DB_ENV, str(path))
    return path


def _recorded(path):
    with usage.connect(path) as connection:
        return connection.execute(
            "SELECT provider, endpoint, unit_kind, status FROM usage_events"
            " ORDER BY endpoint"
        ).fetchall()


def test_default_providers_are_the_free_ones():
    assert providers.get_routing_provider().name == "ors"
    assert providers.get_places_provider().name == "ors"
    assert providers.get_traffic_provider().name == "local"


def test_routing_is_selectable_by_environment(monkeypatch):
    monkeypatch.setenv("ROUTING_PROVIDER", "tomtom")

    assert providers.get_routing_provider().name == "tomtom"


def test_unknown_provider_name_names_the_alternatives():
    with pytest.raises(ProviderUnavailable) as error:
        providers.get_routing_provider("google")

    assert "tomtom" in str(error.value)
    assert "ors" in str(error.value)


def test_tomtom_without_a_key_says_so(monkeypatch):
    monkeypatch.delenv("TOMTOM_API_KEY", raising=False)

    with pytest.raises(ProviderUnavailable) as error:
        providers.get_routing_provider("tomtom").route((0, 0), (0, 1))

    assert "TOMTOM_API_KEY" in str(error.value)


def test_tomtom_traffic_without_route_points_is_a_no_op(monkeypatch):
    """No corridor means no bbox, so no request: never fetch a whole country."""
    monkeypatch.setenv("TOMTOM_API_KEY", "test-key")
    monkeypatch.setattr(
        "core.providers.tomtom.requests.get",
        lambda *a, **k: pytest.fail("must not call the API without a corridor"),
    )

    assert providers.get_traffic_provider("tomtom").incidents() == []


def test_ors_routing_records_one_billable_call(monkeypatch, usage_db):
    monkeypatch.setattr(
        "core.providers.ors._ors_route",
        lambda start, end, waypoints, avoid_polygons: {
            "points": [start, end],
            "distance_km": 12.0,
            "duration_h": 0.2,
            "steps": [],
        },
    )

    route = providers.get_routing_provider().route((0.0, 0.0), (0.0, 1.0))

    assert route["distance_km"] == 12.0
    assert _recorded(usage_db) == [("ors", "routing", "route", 200)]


def test_ors_refuses_traffic_routing_instead_of_pretending():
    with pytest.raises(ProviderUnavailable) as error:
        providers.get_routing_provider().route((0, 0), (0, 1), use_traffic=True)

    assert "not traffic-aware" in str(error.value)


def test_ors_places_geocodes_and_records(monkeypatch, usage_db):
    monkeypatch.setattr(
        "core.providers.ors._ors_geocode", lambda text: (-26.2, 28.0)
    )

    point = providers.get_places_provider().geocode("Sandton")

    assert point == (-26.2, 28.0)
    assert _recorded(usage_db) == [("ors", "geocode", "geocode", 200)]


def test_ors_places_has_no_suggestions():
    assert providers.get_places_provider().suggest("Sand") == []


def test_local_traffic_feed_is_recorded_as_its_own_provider(
    monkeypatch, usage_db
):
    monkeypatch.setattr(
        "core.providers.local.fetch_incidents", lambda: [{"id": "a"}]
    )

    assert providers.get_traffic_provider().incidents() == [{"id": "a"}]
    assert _recorded(usage_db) == [("trafficlive", "feed", "feed", 200)]


def test_failed_calls_are_recorded_with_their_status(monkeypatch, usage_db):
    error = requests.HTTPError("upstream said no")
    error.response = type("R", (), {"status_code": 503})()

    def boom():
        raise error

    with pytest.raises(requests.HTTPError):
        timed("tomtom", "routing", boom, unit_kind="route")

    assert _recorded(usage_db) == [("tomtom", "routing", "route", 503)]
