"""Provider protocols, and the one place every paid call is measured.

The engine never talks to a vendor directly: `core.providers` implementations
are the only code that may. That keeps two promises from ADR 0005 — a vendor
can be swapped by config, and usage/cost is recorded once, centrally.
"""

import time
from typing import Protocol, runtime_checkable

import requests

from .. import usage


class ProviderUnavailable(requests.RequestException):
    """The provider cannot serve this request (no key, unsupported option).

    Deliberately a ``RequestException``: callers already treat that as "this one
    call failed, degrade gracefully" — `avoid_blockages` keeps the plain route
    when a provider refuses polygon avoidance, rather than losing the whole
    incident layer.
    """


def _status_of(error):
    response = getattr(error, "response", None)
    return getattr(response, "status_code", None)


def timed(provider, endpoint, call, *, unit_kind="request", units=1, **fields):
    """Run one provider call, recording it whether it succeeds or not.

    Recording is fail-open (`core.usage.record` swallows its own errors), so a
    broken metrics store can never break a route plan.
    """
    started = time.perf_counter()
    try:
        result = call()
    except (requests.RequestException, ValueError) as error:
        usage.record_call(
            provider,
            endpoint,
            units=units,
            unit_kind=unit_kind,
            status=_status_of(error),
            latency_ms=(time.perf_counter() - started) * 1000,
            **fields,
        )
        raise
    usage.record_call(
        provider,
        endpoint,
        units=units,
        unit_kind=unit_kind,
        status=200,
        latency_ms=(time.perf_counter() - started) * 1000,
        **fields,
    )
    return result


@runtime_checkable
class RoutingProvider(Protocol):
    """Turns ordered points into a road route."""

    name: str
    supports_traffic: bool

    def route(
        self,
        start,
        end,
        waypoints=(),
        avoid_polygons=None,
        use_traffic=False,
        plan_id=None,
    ):
        """Return {points, distance_km, duration_h, steps} for the journey."""


@runtime_checkable
class PlacesProvider(Protocol):
    """Town/street/address lookup (POI browsing is out of scope)."""

    name: str

    def geocode(self, text, plan_id=None):
        """(lat, lon) for a place name, or None."""

    def suggest(self, text, limit=5, plan_id=None):
        """Autocomplete candidates; [] when the provider has none."""


@runtime_checkable
class TrafficProvider(Protocol):
    """Live incidents as the engine's normalised items."""

    name: str

    def incidents(self, route_points=None, plan_id=None):
        """Current incidents; providers that need an area take the route."""
