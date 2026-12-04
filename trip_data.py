"""Cached access to everything a plan fetches: places, routes, stations, incidents.

Two rules here, both load-bearing:

* with one exception, the domain call is resolved at call time
  (``routing.geocode(...)`` rather than a bound ``geocode``), so
  ``patch("routing.geocode")`` still intercepts it from the tests;
* TTLs are short unless the data is effectively static, because a driver
  replanning mid-trip must not be served yesterday's answer.

The exception is :func:`corridor_stations`, which calls ``Garages`` by attribute
for the same reason and additionally clears its own cache when the corridor was
only partly searched.
"""

import streamlit as st

import Garages
import incidents
import routing

DAY_SECONDS = 24 * 3600
INCIDENT_TTL_S = 2 * 60


@st.cache_data(ttl=7 * DAY_SECONDS, max_entries=512, show_spinner=False)
def cached_geocode(place):
    """Place names resolve to the same point; reuse across runs and sessions."""
    return routing.geocode(place)


@st.cache_data(ttl=DAY_SECONDS, max_entries=256, show_spinner=False)
def cached_route(start, end, waypoints=(), avoid=None):
    """Directions are keyed by the ordered waypoint list and avoid polygons."""
    return routing.get_route(
        start,
        end,
        waypoints=list(waypoints),
        avoid_polygons=avoid,
    )


@st.cache_data(ttl=DAY_SECONDS, max_entries=16, show_spinner=False)
def _cached_stations(points):
    """Corridor station list per route, so tank/economy tweaks cost nothing.

    Returns the stations plus whether the corridor search had to skip a chunk.
    """
    debug = {}
    stations = Garages.stations_along_route(points, debug=debug)
    return stations, bool(debug.get("chunk_errors"))


def corridor_stations(points):
    """Corridor stations, retrying on the next run when the search was thin."""
    stations, incomplete = _cached_stations(points)
    if incomplete:
        # Never serve a half-searched corridor from cache for a whole day.
        _cached_stations.clear()
    return stations, incomplete


@st.cache_data(ttl=DAY_SECONDS, max_entries=1024, show_spinner=False)
def cached_station_details(station):
    """Tags and amenities are per station, so reuse them across plans."""
    return Garages.get_fuel_station_details([station])[0]


@st.cache_data(ttl=INCIDENT_TTL_S, max_entries=4, show_spinner=False)
def cached_incidents():
    """Incidents change by the minute, so this cache is deliberately short."""
    return incidents.fetch_incidents()


@st.cache_data(ttl=INCIDENT_TTL_S, max_entries=16, show_spinner=False)
def cached_vendor_incidents(sample):
    """Corridor incidents from the commercial provider, cached just as briefly.

    The route arrives as a thin sample (every tenth point): the provider keeps
    at most eight corridor boxes anyway, and hashing 13 000 tuples per rerun is
    pointless work.
    """
    return incidents.extra_traffic_incidents(list(sample))
