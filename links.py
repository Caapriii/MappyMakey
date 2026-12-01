"""Builders for external map links. None of these need an API key."""

from urllib.parse import quote

GOOGLE_MAPS_SEARCH_URL = "https://www.google.com/maps/search/"
GOOGLE_MAPS_DIRECTIONS_URL = "https://www.google.com/maps/dir/"
MAX_TRIP_WAYPOINTS = 9


def _coordinate(point):
    """URL-encoded `lat,lon`, accepting a (lat, lon) tuple or a station dict."""
    if isinstance(point, dict):
        lat, lon = point["lat"], point["lon"]
    else:
        lat, lon = point
    return quote(f"{float(lat):.6f},{float(lon):.6f}", safe="")


def station_url(station):
    """Cross-platform Google Maps pin for a station (opens the app or web)."""
    return (
        f"{GOOGLE_MAPS_SEARCH_URL}?api=1&query={_coordinate(station)}"
        "&utm_source=MappyMakey&utm_campaign=place_details_search"
    )


def trip_url(start, stops, end, travel_mode="driving"):
    """Google Maps directions link for the whole trip, stops kept in order."""
    if len(stops) > MAX_TRIP_WAYPOINTS:
        raise ValueError(
            f"Google Maps accepts at most {MAX_TRIP_WAYPOINTS} waypoints."
        )

    parameters = [
        f"{GOOGLE_MAPS_DIRECTIONS_URL}?api=1",
        f"origin={_coordinate(start)}",
        f"destination={_coordinate(end)}",
    ]
    if stops:
        waypoints = "%7C".join(_coordinate(stop) for stop in stops)
        parameters.append(f"waypoints={waypoints}")
    parameters.append(f"travelmode={travel_mode}")
    parameters.append("utm_source=MappyMakey&utm_campaign=directions_request")
    return "&".join(parameters)
