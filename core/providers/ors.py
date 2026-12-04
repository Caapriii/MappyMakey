"""OpenRouteService adapters: hosted today, self-hosted later (ADR 0002)."""

from routing import AVOID_MAX_ROUTE_KM, _ors_geocode, _ors_route

from .base import ProviderUnavailable, timed


class ORSRoutingProvider:
    """Polygon-accurate routing, but no live traffic and a 150 km avoid cap."""

    name = "ors"
    supports_traffic = False

    def route(
        self,
        start,
        end,
        waypoints=(),
        avoid_polygons=None,
        use_traffic=False,
        plan_id=None,
    ):
        if use_traffic:
            raise ProviderUnavailable(
                "The ORS driving-car profile is not traffic-aware. Use the "
                "traffic provider for incidents and delays, or switch "
                "ROUTING_PROVIDER to a traffic-aware provider."
            )
        return timed(
            self.name,
            "routing",
            lambda: _ors_route(
                start,
                end,
                waypoints=list(waypoints),
                avoid_polygons=avoid_polygons,
            ),
            unit_kind="route",
            plan_id=plan_id,
        )

    def max_avoid_route_km(self):
        """None when self-hosted, so callers know whether to pre-check."""
        return AVOID_MAX_ROUTE_KM


class ORSPlacesProvider:
    """Pelias geocoding via ORS: solid for towns and streets, no autocomplete."""

    name = "ors"

    def geocode(self, text, plan_id=None):
        return timed(
            self.name,
            "geocode",
            lambda: _ors_geocode(text),
            unit_kind="geocode",
            plan_id=plan_id,
        )

    def suggest(self, text, limit=5, plan_id=None):
        """ORS exposes no suggestion endpoint we use; submit-to-geocode instead."""
        return []
