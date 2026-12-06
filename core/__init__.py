"""Framework-free engine behind MappyMakey.

This package is the importable core: routing, fuel planning, live incidents,
safety scoring and provider accounting. It deliberately has **no Streamlit
dependency**, so the same code can serve the Streamlit console, a FastAPI
backend, or plain scripts.

Import from ``core`` rather than the legacy top-level modules once the backend
lands; the top-level modules remain the implementation while the move is
gradual.
"""

from alternatives import (
    ALT_MAX_DETOUR_KM,
    ALT_RADIUS_CHOICES,
    ALT_RADIUS_KM,
    max_fuel_leg_km,
    nearby_alternatives,
    reroute_with_replacement,
    route_legs,
    snap_stops_to_route,
    station_key,
)
from fuel_planner import plan_fuel_stops
from geo import cumulative_km, haversine_km, nearest_route_position
from station_details import get_fuel_station_details
from stations import stations_along_route
from incident_text import (
    BLOCKING_CATEGORIES,
    KNOWN_CATEGORIES,
    TIER_CORRIDOR,
    TIER_EXACT,
    TIER_LANDMARK,
    TIER_REGION,
    normalize_item,
    recent_incidents,
)
from incidents import (
    INCIDENT_AVOID_PASSES,
    avoid_blockages,
    avoid_polygons,
    detour_budget_km,
    fetch_incidents,
    incidents_near_route,
    place_incidents,
    resolve_landmarks,
    snap_corridor,
)
from routing import (
    AVOID_MAX_ROUTE_KM,
    RoutePointUnreachable,
    geocode,
    get_route,
    redact_secrets,
)
from . import providers, usage
from .providers import (
    ProviderUnavailable,
    get_places_provider,
    get_routing_provider,
    get_traffic_provider,
)
from .safety_data import (
    SafetyCell,
    SafetyProvider,
    get_provider,
    rank_stops_by_safety,
    reset_provider,
    safety_band,
    set_provider,
)

__all__ = [
    # routing
    "RoutePointUnreachable",
    "geocode",
    "get_route",
    "redact_secrets",
    # fuel
    "plan_fuel_stops",
    "stations_along_route",
    "get_fuel_station_details",
    "cumulative_km",
    "haversine_km",
    "nearest_route_position",
    "ALT_MAX_DETOUR_KM",
    "ALT_RADIUS_CHOICES",
    "ALT_RADIUS_KM",
    "max_fuel_leg_km",
    "nearby_alternatives",
    "reroute_with_replacement",
    "route_legs",
    "snap_stops_to_route",
    "station_key",
    # incidents
    "TIER_EXACT",
    "TIER_LANDMARK",
    "TIER_CORRIDOR",
    "TIER_REGION",
    "BLOCKING_CATEGORIES",
    "KNOWN_CATEGORIES",
    "INCIDENT_AVOID_PASSES",
    "avoid_blockages",
    "avoid_polygons",
    "detour_budget_km",
    "fetch_incidents",
    "incidents_near_route",
    "normalize_item",
    "place_incidents",
    "recent_incidents",
    "resolve_landmarks",
    "snap_corridor",
    "AVOID_MAX_ROUTE_KM",
    # providers and accounting
    "providers",
    "usage",
    "ProviderUnavailable",
    "get_routing_provider",
    "get_places_provider",
    "get_traffic_provider",
    # links: deliberately nothing. The trip is navigated in the app now, so
    # there is no external directions URL to build (ADR 0015).
    # safety
    "SafetyCell",
    "SafetyProvider",
    "get_provider",
    "set_provider",
    "reset_provider",
    "safety_band",
    "rank_stops_by_safety",
]
