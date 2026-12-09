"""Cached access to everything a plan fetches: places, routes, stations, incidents.

Three rules here, all load-bearing:

* the domain call is resolved at call time (``routing.geocode(...)`` rather than
  a bound ``geocode``), so ``patch("routing.geocode")`` still intercepts it;
* every cache key carries ``routing.provider_fingerprint()``, because a cache keys
  on arguments only — without it a route fetched from the fallback during an outage
  would be served for the rest of the TTL after the primary recovered, and switching
  ``ROUTING_PROVIDER`` would appear to do nothing;
* TTLs are short unless the data is effectively static, because a driver
  replanning mid-trip must not be served yesterday's answer.

The cache is ``core.cache.ttl_cache``, not ``st.cache_data``: same semantics
(process-wide, argument-keyed, per-entry TTL, bounded), but it belongs to the
backend rather than to Streamlit, which is what lets an HTTP server or an APK use
this module unchanged (ADR 0033).

The public names take no fingerprint: they read it and pass it, so callers (and
tests) never have to know about it.
"""

import incidents
import routing
import station_details
import stations
from core.cache import ttl_cache

DAY_SECONDS = 24 * 3600
INCIDENT_TTL_S = 2 * 60


@ttl_cache(seconds=7 * DAY_SECONDS, maxsize=512)
def _geocode(place, providers):
    return routing.geocode(place)


def cached_geocode(place):
    """Place names resolve to the same point; reuse across runs and sessions."""
    return _geocode(place, routing.provider_fingerprint())


@ttl_cache(seconds=DAY_SECONDS, maxsize=256)
def _route(start, end, waypoints, avoid, providers):
    return routing.get_route(
        start,
        end,
        waypoints=list(waypoints),
        avoid_polygons=avoid,
    )


def cached_route(start, end, waypoints=(), avoid=None):
    """Directions are keyed by the ordered waypoint list and avoid polygons."""
    return _route(
        start,
        end,
        tuple(waypoints),
        avoid,
        routing.provider_fingerprint(),
    )


@ttl_cache(seconds=DAY_SECONDS, maxsize=64)
def _cached_chunk(chunk, buffer_m, providers):
    """One corridor chunk, keyed on its own geometry.

    The whole-route cache below is worthless as soon as the line moves by a
    point — a recalculation, a detour, or a stop pulled into the route all threw
    away twelve seconds of searching. Chunks are ~250 km, so most of them survive
    a change and are fetched once a day instead of once a plan (ADR 0019).
    """
    return stations.fuel_along_route(chunk, buffer_m=buffer_m)


def corridor_chunk_search(buffer_m=5000):
    """The per-chunk lookup ``stations_along_route`` should use."""
    providers = routing.provider_fingerprint()

    def search(chunk):
        return _cached_chunk(tuple(chunk), buffer_m, providers)

    return search


@ttl_cache(seconds=DAY_SECONDS, maxsize=16)
def _cached_stations(points, providers):
    """Corridor station list per route, so tank/economy tweaks cost nothing.

    Returns the stations plus whether the corridor search had to skip a chunk.
    """
    debug = {}
    found = stations.stations_along_route(
        points,
        debug=debug,
        search=corridor_chunk_search(),
    )
    return found, bool(debug.get("chunk_errors"))


def corridor_stations(points):
    """Corridor stations, retrying on the next run when the search was thin."""
    stations, incomplete = _cached_stations(
        points,
        routing.provider_fingerprint(),
    )
    if incomplete:
        # Never serve a half-searched corridor from cache for a whole day.
        _cached_stations.clear()
    return stations, incomplete


@ttl_cache(seconds=DAY_SECONDS, maxsize=1024)
def _station_details(station, providers):
    return station_details.get_fuel_station_details([station])[0]


def cached_station_details(station):
    """Tags and amenities are per station, so reuse them across plans."""
    return _station_details(station, routing.provider_fingerprint())


@ttl_cache(seconds=INCIDENT_TTL_S, maxsize=4)
def cached_incidents():
    """Incidents change by the minute, so this cache is deliberately short.

    No provider in the key: the community feed is not configurable, and if it
    ever becomes one, ``traffic_source_name()`` is the token to pass.
    """
    return incidents.fetch_incidents()


@ttl_cache(seconds=INCIDENT_TTL_S, maxsize=16)
def _vendor_incidents(sample, source):
    return incidents.extra_traffic_incidents(list(sample))


def cached_vendor_incidents(sample):
    """Corridor incidents from the commercial provider, cached just as briefly.

    The route arrives as a thin sample (every tenth point): the provider keeps
    at most eight corridor boxes anyway, and hashing 13 000 tuples per rerun is
    pointless work. The provider name is in the key so switching
    ``TRAFFIC_PROVIDER`` takes effect immediately.
    """
    return _vendor_incidents(tuple(sample), incidents.traffic_source_name())

