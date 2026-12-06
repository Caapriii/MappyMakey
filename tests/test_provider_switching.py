"""Switching providers takes effect, and an outage does not switch silently.

Two behaviours here, both easy to get subtly wrong:

* ``st.cache_data`` keys on arguments, so the cache has to carry which provider
  would answer — otherwise switching ``ROUTING_PROVIDER`` appears to do nothing
  until the TTL expires;
* a *timeout* is not a refusal. The provider may have served and charged for the
  request, and replanning elsewhere would hand back a route from a provider that
  never saw the same traffic data or waypoints.
"""

import pytest
import requests

import routing

ROUTE = {
    "points": [(0.0, 0.0), (0.0, 1.0)],
    "distance_km": 1.0,
    "duration_h": 0.1,
    "steps": [],
}


@pytest.fixture(autouse=True)
def keys_and_usage(tmp_path, monkeypatch):
    monkeypatch.setenv("ORS_API_KEY", "test-key")
    monkeypatch.setenv("GEOAPI_API_KEY", "test-key")
    monkeypatch.setenv("TOMTOM_API_KEY", "test-key")
    monkeypatch.setenv("MAPPYMAKEY_USAGE_DB", str(tmp_path / "usage.db"))


def test_the_fingerprint_follows_the_configured_providers(monkeypatch):
    monkeypatch.setenv("ROUTING_PROVIDER", "tomtom")
    monkeypatch.setenv("PLACES_PROVIDER", "tomtom")

    assert routing.provider_fingerprint() == "route=tomtom|places=tomtom"

    monkeypatch.setenv("ROUTING_PROVIDER", "geoapify")

    # Same places, different route source: the key must differ, or a route
    # fetched by the old provider would be served for the rest of the TTL.
    assert "route=geoapify" in routing.provider_fingerprint()
    assert "places=tomtom" in routing.provider_fingerprint()


def test_the_fingerprint_never_raises_on_a_broken_provider(monkeypatch):
    monkeypatch.setenv("ROUTING_PROVIDER", "not-a-provider")

    assert "unavailable" in routing.provider_fingerprint()


def test_asking_for_a_named_provider_beats_the_environment(monkeypatch):
    """The fallback asks for a *named* provider; config must not override it.

    When it did, ``_fallback`` received the primary back, saw the names matched
    and re-raised — so the outage fallback silently never fired.
    """
    from core.providers import get_routing_provider

    monkeypatch.setenv("ROUTING_PROVIDER", "ors")

    assert get_routing_provider("geoapify").name == "geoapify"
    assert get_routing_provider().name == "ors"


def test_a_timed_out_route_is_not_handed_to_another_provider(monkeypatch):
    """A timeout may have been served already; a retry would silently replan."""
    monkeypatch.setenv("ROUTING_PROVIDER", "ors")
    monkeypatch.setenv("ROUTING_FALLBACK", "geoapify")

    def slow(self, *args, **kwargs):
        raise requests.Timeout("read timed out")

    def must_not_run(self, *args, **kwargs):
        raise AssertionError("a timed-out route must not be replanned elsewhere")

    monkeypatch.setattr(
        "core.providers.ors.ORSRoutingProvider.route",
        slow,
    )
    monkeypatch.setattr(
        "core.providers.geoapify.GeoapifyRoutingProvider.route",
        must_not_run,
    )

    with pytest.raises(requests.Timeout):
        routing.get_route((0.0, 0.0), (0.0, 1.0))


def test_a_refused_route_still_falls_back(monkeypatch):
    """Nothing was spent on a refused connection, so the fallback is free."""
    monkeypatch.setenv("ROUTING_PROVIDER", "ors")
    monkeypatch.setenv("ROUTING_FALLBACK", "geoapify")

    def refused(self, *args, **kwargs):
        raise requests.ConnectionError("connection refused")

    monkeypatch.setattr("core.providers.ors.ORSRoutingProvider.route", refused)
    monkeypatch.setattr(
        "core.providers.geoapify.GeoapifyRoutingProvider.route",
        lambda self, *args, **kwargs: ROUTE,
    )

    assert routing.get_route((0.0, 0.0), (0.0, 1.0)) == ROUTE


def test_a_timed_out_geocode_falls_through(monkeypatch):
    """Geocoding is cheap and side-effect free, so a slow one is retried."""
    monkeypatch.setenv("PLACES_PROVIDER", "ors")
    monkeypatch.setenv("PLACES_FALLBACK", "geoapify")

    def slow(self, text, plan_id=None):
        raise requests.Timeout("read timed out")

    monkeypatch.setattr("core.providers.ors.ORSPlacesProvider.geocode", slow)
    monkeypatch.setattr(
        "core.providers.geoapify.GeoapifyPlacesProvider.geocode",
        lambda self, text, plan_id=None: (-26.0, 28.0),
    )

    assert routing.geocode("Sandton") == (-26.0, 28.0)
