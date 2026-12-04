"""The engine asks the configured provider, never a hard-coded vendor.

These are the tests that would have caught `core/providers` being fully
written, fully tested and completely unused — the state before ADR 0005 was
wired into code.
"""

import requests
import pytest

import incidents
import routing

ROUTE = {
    "points": [(0.0, 0.0), (0.0, 1.0)],
    "distance_km": 1.0,
    "duration_h": 0.1,
    "steps": [],
}


@pytest.fixture(autouse=True)
def isolated_usage(tmp_path, monkeypatch):
    monkeypatch.setenv("MAPPYMAKEY_USAGE_DB", str(tmp_path / "usage.db"))


def test_route_uses_the_configured_routing_provider(monkeypatch):
    monkeypatch.setenv("ROUTING_PROVIDER", "tomtom")
    monkeypatch.setenv("TOMTOM_API_KEY", "test-key")
    monkeypatch.setattr(
        "core.providers.tomtom.TomTomRoutingProvider.route",
        lambda self, *args, **kwargs: ROUTE,
    )

    assert routing.get_route((0.0, 0.0), (0.0, 1.0)) == ROUTE


def test_geocode_uses_the_configured_places_provider(monkeypatch):
    monkeypatch.setenv("PLACES_PROVIDER", "tomtom")
    monkeypatch.setenv("TOMTOM_API_KEY", "test-key")
    monkeypatch.setattr(
        "core.providers.tomtom.TomTomPlacesProvider.geocode",
        lambda self, text, plan_id=None: (-26.0, 28.0),
    )

    assert routing.geocode("Sandton") == (-26.0, 28.0)


def test_default_routing_reaches_the_raw_ors_call_exactly_once(monkeypatch):
    """The facade must not call itself back through the provider."""
    calls = []

    def fake_route(*args, **kwargs):
        calls.append((args, kwargs))
        return ROUTE

    monkeypatch.delenv("ROUTING_PROVIDER", raising=False)
    monkeypatch.setattr("core.providers.ors._ors_route", fake_route)

    routing.get_route((0.0, 0.0), (0.0, 1.0), waypoints=[(0.5, 0.5)])

    assert len(calls) == 1
    _, kwargs = calls[0]
    assert kwargs["waypoints"] == [(0.5, 0.5)]


def test_traffic_incidents_uses_the_configured_traffic_provider(monkeypatch):
    monkeypatch.setenv("TRAFFIC_PROVIDER", "tomtom")
    monkeypatch.setenv("TOMTOM_API_KEY", "test-key")
    monkeypatch.setattr(
        "core.providers.tomtom.TomTomTrafficProvider.incidents",
        lambda self, route_points=None, plan_id=None: [{"id": "vendor"}],
    )

    assert incidents.traffic_incidents([(0.0, 0.0)]) == [{"id": "vendor"}]


def test_community_feed_still_reads_its_own_source(monkeypatch):
    """ADR 0005 decision 4 is merge, not replace: the feed must survive."""
    monkeypatch.setenv("TRAFFIC_PROVIDER", "tomtom")
    monkeypatch.setattr(
        "core.providers.tomtom.TomTomTrafficProvider.incidents",
        lambda self, route_points=None, plan_id=None: pytest.fail(
            "fetch_incidents must not be routed through the traffic provider"
        ),
    )

    def explode(*args, **kwargs):
        raise requests.RequestException("feed down")

    monkeypatch.setattr("incidents.requests.get", explode)

    with pytest.raises(requests.RequestException):
        incidents.fetch_incidents()


def _unreachable(*args, **kwargs):
    raise requests.ConnectionError("connection refused")


def test_a_connection_failure_falls_back_to_geoapify(monkeypatch):
    """HeiGIT outages take geocoding and routing down together; the app must not."""
    monkeypatch.delenv("ROUTING_PROVIDER", raising=False)
    monkeypatch.delenv("ROUTING_FALLBACK", raising=False)
    monkeypatch.setattr("core.providers.ors._ors_route", _unreachable)
    monkeypatch.setattr(
        "core.providers.geoapify.GeoapifyRoutingProvider.route",
        lambda self, *args, **kwargs: ROUTE,
    )

    assert routing.get_route((0.0, 0.0), (0.0, 1.0)) == ROUTE


def test_geocoding_falls_back_to_geoapify(monkeypatch):
    monkeypatch.delenv("PLACES_PROVIDER", raising=False)
    monkeypatch.delenv("PLACES_FALLBACK", raising=False)
    monkeypatch.setattr("core.providers.ors._ors_geocode", _unreachable)
    monkeypatch.setattr(
        "core.providers.geoapify.GeoapifyPlacesProvider.geocode",
        lambda self, text, plan_id=None: (-25.67, 28.21),
    )

    assert routing.geocode("Sinoville") == (-25.67, 28.21)


def test_the_fallback_can_be_switched_off(monkeypatch):
    monkeypatch.setenv("ROUTING_FALLBACK", "none")
    monkeypatch.setattr("core.providers.ors._ors_route", _unreachable)

    with pytest.raises(requests.ConnectionError):
        routing.get_route((0.0, 0.0), (0.0, 1.0))


def test_route_errors_that_are_not_connectivity_are_not_hidden(monkeypatch):
    """A 400 must surface: only unreachability earns a silent vendor swap."""
    monkeypatch.delenv("ROUTING_FALLBACK", raising=False)

    def bad_request(*args, **kwargs):
        raise requests.HTTPError("400 Bad Request")

    monkeypatch.setattr("core.providers.ors._ors_route", bad_request)
    monkeypatch.setattr(
        "core.providers.geoapify.GeoapifyRoutingProvider.route",
        lambda self, *args, **kwargs: pytest.fail("must not fall back on a 400"),
    )

    with pytest.raises(requests.HTTPError):
        routing.get_route((0.0, 0.0), (0.0, 1.0))


def test_traffic_is_requested_only_from_providers_that_support_it(monkeypatch):
    seen = {}

    def capture(self, *args, **kwargs):
        seen.update(kwargs)
        return ROUTE

    monkeypatch.setenv("ROUTING_PROVIDER", "tomtom")
    monkeypatch.setenv("TOMTOM_API_KEY", "test-key")
    monkeypatch.setattr(
        "core.providers.tomtom.TomTomRoutingProvider.route", capture
    )

    routing.get_route((0.0, 0.0), (0.0, 1.0))

    assert seen["use_traffic"] is True


def test_a_provider_without_traffic_is_not_asked_for_it(monkeypatch):
    seen = {}

    def capture(self, *args, **kwargs):
        seen.update(kwargs)
        return ROUTE

    monkeypatch.delenv("ROUTING_PROVIDER", raising=False)
    monkeypatch.setattr("core.providers.ors.ORSRoutingProvider.route", capture)

    routing.get_route((0.0, 0.0), (0.0, 1.0))

    assert seen["use_traffic"] is False


def test_extra_incidents_are_empty_while_the_feed_is_the_traffic_source(
    monkeypatch,
):
    """The community feed is already fetched; asking for it again would double it."""
    monkeypatch.delenv("TRAFFIC_PROVIDER", raising=False)

    assert incidents.extra_traffic_incidents([(0.0, 0.0)]) == []


def test_extra_incidents_come_from_the_configured_vendor(monkeypatch):
    monkeypatch.setenv("TRAFFIC_PROVIDER", "tomtom")
    monkeypatch.setenv("TOMTOM_API_KEY", "test-key")
    monkeypatch.setattr(
        "core.providers.tomtom.TomTomTrafficProvider.incidents",
        lambda self, route_points=None, plan_id=None: [{"id": "vendor"}],
    )

    assert incidents.extra_traffic_incidents([(0.0, 0.0)]) == [{"id": "vendor"}]


def test_a_provider_refusal_reads_as_a_failed_call():
    """Otherwise a refused detour escapes the handler and drops the incidents."""
    from core.providers import ProviderUnavailable

    assert issubclass(ProviderUnavailable, requests.RequestException)


def test_a_refused_detour_keeps_the_plain_route_and_the_incidents(monkeypatch):
    from core.providers import ProviderUnavailable

    closure = {
        "id": "c1",
        "category": "closure",
        "road": "N1",
        "content": "Closed",
        # On the route's first point: place_incidents samples route_points[::5],
        # so a sparse fixture must put the event on a sampled point.
        "lat": -25.9,
        "lon": 27.9,
        "tier": "exact",
        "approx": False,
        "trusted": True,
        "verified": True,
        "cleared": False,
        "blocking": True,
        "sources": ["tomtom"],
    }
    plain = {
        "points": [(-25.9, 27.9), (-26.0, 28.0), (-26.1, 28.1)],
        "steps": [{"name": "N1", "start": 0, "end": 2}],
        "distance_km": 40.0,
        "duration_h": 0.5,
    }

    def refuse(polygons):
        raise ProviderUnavailable("cannot avoid polygons")

    route, shown, result = incidents.avoid_blockages(plain, [closure], refuse)

    assert route is plain
    assert result["error"] is not None
    assert shown and shown[0]["id"] == "c1"


