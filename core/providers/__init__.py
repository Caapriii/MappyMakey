"""Provider boundary: pick a vendor by config, never by editing the engine.

`ROUTING_PROVIDER`, `PLACES_PROVIDER` and `TRAFFIC_PROVIDER` select the
implementation (ADR 0005). Instances are stateless and cheap, so callers ask
for one per request; anything stateful (connection pools, caches) belongs in
the implementation, not here.
"""

import os

from .base import ProviderUnavailable, PlacesProvider, RoutingProvider
from .base import TrafficProvider, timed
from .geoapify import GeoapifyPlacesProvider, GeoapifyRoutingProvider
from .local import LocalTrafficProvider
from .ors import ORSPlacesProvider, ORSRoutingProvider
from .tomtom import (
    TomTomPlacesProvider,
    TomTomRoutingProvider,
    TomTomTrafficProvider,
)

ROUTING_PROVIDERS = {
    "ors": ORSRoutingProvider,
    "tomtom": TomTomRoutingProvider,
    "geoapify": GeoapifyRoutingProvider,
}
PLACES_PROVIDERS = {
    "ors": ORSPlacesProvider,
    "tomtom": TomTomPlacesProvider,
    "geoapify": GeoapifyPlacesProvider,
}
TRAFFIC_PROVIDERS = {
    "local": LocalTrafficProvider,
    "tomtom": TomTomTrafficProvider,
}


def _pick(env_name, default, registry):
    choice = (os.getenv(env_name) or default).strip().lower()
    provider = registry.get(choice)
    if provider is None:
        raise ProviderUnavailable(
            f"Unknown {env_name}={choice!r}; known providers: "
            f"{', '.join(sorted(registry))}"
        )
    return provider()


def get_routing_provider(name=None):
    """The configured `RoutingProvider` (default: ors)."""
    if name:
        return _pick("ROUTING_PROVIDER", name, ROUTING_PROVIDERS)
    return _pick("ROUTING_PROVIDER", "ors", ROUTING_PROVIDERS)


def get_places_provider(name=None):
    """The configured `PlacesProvider` (default: ors)."""
    if name:
        return _pick("PLACES_PROVIDER", name, PLACES_PROVIDERS)
    return _pick("PLACES_PROVIDER", "ors", PLACES_PROVIDERS)


def get_traffic_provider(name=None):
    """The configured `TrafficProvider` (default: local feed)."""
    if name:
        return _pick("TRAFFIC_PROVIDER", name, TRAFFIC_PROVIDERS)
    return _pick("TRAFFIC_PROVIDER", "local", TRAFFIC_PROVIDERS)


__all__ = [
    "PlacesProvider",
    "ProviderUnavailable",
    "RoutingProvider",
    "TrafficProvider",
    "get_places_provider",
    "get_routing_provider",
    "get_traffic_provider",
    "timed",
]
