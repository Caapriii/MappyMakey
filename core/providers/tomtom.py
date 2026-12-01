"""TomTom Orbis adapters — scaffolded, deliberately not wired yet.

ADR 0005 gates this code on the spike (tools/spike_orbis.py):

* **G1** Orbis routing returns guidance instructions and delay sections.
* **G2** `avoidAreas` (box shape) is accepted, with documented caps. If it is
  not, arbitrary-polygon avoidance stays on ORS and TomTom serves traffic only.
* **G3** Incidents bbox query returns SA incidents with `iconCategory`.
* **G4** Places Suggest/Discover resolves SA town/street/address queries.

Until those pass, every method raises instead of shipping unverified HTTP: a
clear failure beats a silently wrong route. Endpoints below are the Orbis
generation only, because the legacy family is being deprecated.

Request shapes to implement once G1–G4 pass (from the Orbis v3 docs):

    POST https://api.tomtom.com/maps/orbis/routing/routes/calculate?apiVersion=3
    Headers: TomTom-Api-Version: 3, TomTom-Api-Key, Attributes: routes
    Body: {routePlanningLocations: {origin, destination}, legs: [...],
           routeType: "fastest", avoid: {tollRoads, motorways, ferries}}
"""

import os

from .base import ProviderUnavailable

API_KEY_ENV = "TOMTOM_API_KEY"
ROUTING_URL = "https://api.tomtom.com/maps/orbis/routing/routes/calculate"
PLACES_SUGGEST_URL = "https://api.tomtom.com/maps/orbis/places/suggest"
PLACES_DISCOVER_URL = "https://api.tomtom.com/maps/orbis/places/discover"
PLACES_GEOCODE_URL = "https://api.tomtom.com/maps/orbis/geocoding/geocode"
TRAFFIC_INCIDENTS_URL = (
    "https://api.tomtom.com/traffic/services/5/incidentDetails"
)

SPIKE_GATE_MESSAGE = (
    "TomTom adapter is gated on spike gates G1-G4 (ADR 0005). Run "
    "tools/spike_orbis.py with TOMTOM_API_KEY set, record the gate results, "
    "then implement the adapter against the verified payloads."
)


def api_key():
    """The key, or a clear error naming the missing environment variable."""
    key = (os.getenv(API_KEY_ENV) or "").strip()
    if not key:
        raise ProviderUnavailable(f"{API_KEY_ENV} is missing from .env")
    return key


class TomTomRoutingProvider:
    """Traffic-aware routing with structured delay sections."""

    name = "tomtom"
    supports_traffic = True

    def route(
        self,
        start,
        end,
        waypoints=(),
        avoid_polygons=None,
        use_traffic=True,
        plan_id=None,
    ):
        api_key()
        raise ProviderUnavailable(SPIKE_GATE_MESSAGE)


class TomTomPlacesProvider:
    """Suggest/Discover/Geocode for town, street and address queries."""

    name = "tomtom"

    def geocode(self, text, plan_id=None):
        api_key()
        raise ProviderUnavailable(SPIKE_GATE_MESSAGE)

    def suggest(self, text, limit=5, plan_id=None):
        api_key()
        raise ProviderUnavailable(SPIKE_GATE_MESSAGE)


class TomTomTrafficProvider:
    """Flow-backed incidents (South Africa is covered for flow and incidents)."""

    name = "tomtom"

    def incidents(self, plan_id=None):
        api_key()
        raise ProviderUnavailable(SPIKE_GATE_MESSAGE)
