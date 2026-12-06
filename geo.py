"""Straight-line and along-route geometry: no HTTP, no provider.

Distances here are haversine (good to ~0.5 % at these scales, which is far
inside the tolerance of "is there a garage before the tank empties"), and the
route projections are the ones the fuel planner and the map agree on.
"""

import math
import re

try:
    import numpy as np
except ImportError:  # numpy ships with the venv; keep a scalar path regardless
    np = None


EARTH_RADIUS_KM = 6371.0

# "lat, lon", as the island's start field writes it (ui/map_math.coordinateText).
_COORDS = re.compile(r"^\s*(-?\d{1,3}(?:\.\d+)?)\s*,\s*(-?\d{1,3}(?:\.\d+)?)\s*$")


def parse_coords(text):
    """A ``"lat, lon"`` string as a ``(lat, lon)`` point, or ``None``.

    The island sends the driver's own position this way, so a trip can start
    where the car is without a geocode round trip — and without inventing a
    street address for a lay-by.

    Everything else is a *place name* and belongs at the geocoder, so this is
    deliberately strict: two numbers, comma-separated, inside the planet's
    bounds. ``"100, 28"`` is a typo, not a position, and returning it would put
    the start of the trip in space.
    """
    match = _COORDS.match(str(text if text is not None else ""))
    if not match:
        return None
    lat, lon = float(match.group(1)), float(match.group(2))
    if abs(lat) > 90 or abs(lon) > 180:
        return None
    return (lat, lon)


def haversine_km(a, b):
    """Straight-line distance in km between two (lat, lon) points."""
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(h))


def cumulative_km(points):
    """For each route point, how far along the route it is, in km."""
    total = [0.0]
    for i in range(1, len(points)):
        total.append(total[-1] + haversine_km(points[i - 1], points[i]))
    return total


def encode_polyline6(points):
    """Encode (lat, lon) points as a precision-6 polyline."""
    encoded = []
    previous_lat = previous_lon = 0

    for lat, lon in points:
        latitude = round(lat * 1_000_000)
        longitude = round(lon * 1_000_000)

        for coordinate, previous in (
            (latitude, previous_lat),
            (longitude, previous_lon),
        ):
            value = coordinate - previous
            value = ~(value << 1) if value < 0 else value << 1
            while value >= 0x20:
                encoded.append(chr((0x20 | (value & 0x1F)) + 63))
                value >>= 5
            encoded.append(chr(value + 63))

        previous_lat = latitude
        previous_lon = longitude

    return "".join(encoded)


def nearest_route_positions(targets, points, cum):
    """Vectorised `nearest_route_position` for many targets at once.

    Returns a list of (route_km, offset_km) aligned with `targets`.
    """
    if np is None or not targets:
        return [nearest_route_position(target, points, cum) for target in targets]

    route = np.asarray(points, dtype=float)
    route_lat = np.radians(route[:, 0])
    route_lon = np.radians(route[:, 1])
    cos_route_lat = np.cos(route_lat)
    route_cum = np.asarray(cum, dtype=float)
    target_array = np.asarray(targets, dtype=float).reshape(-1, 2)

    # Keep each block to roughly 2M cells so memory stays flat on long routes.
    block = max(1, 2_000_000 // max(len(route_lat), 1))
    positions = []
    for start in range(0, len(target_array), block):
        chunk = target_array[start : start + block]
        target_lat = np.radians(chunk[:, 0])[:, None]
        target_lon = np.radians(chunk[:, 1])[:, None]
        h = (
            np.sin((route_lat - target_lat) / 2) ** 2
            + np.cos(target_lat)
            * cos_route_lat
            * np.sin((route_lon - target_lon) / 2) ** 2
        )
        distance = (
            2
            * EARTH_RADIUS_KM
            * np.arcsin(np.sqrt(np.clip(h, 0.0, 1.0)))
        )
        closest = distance.argmin(axis=1)
        positions.extend(
            (float(route_cum[index]), float(distance[row, index]))
            for row, index in enumerate(closest)
        )
    return positions


def route_prefix(points, cumulative_distances, distance_km):
    """Return route points up to a distance, interpolating the final point."""
    if distance_km <= 0:
        return [points[0]]

    for index in range(1, len(points)):
        if cumulative_distances[index] >= distance_km:
            segment_distance = (
                cumulative_distances[index] - cumulative_distances[index - 1]
            )
            fraction = (
                (distance_km - cumulative_distances[index - 1])
                / segment_distance
                if segment_distance
                else 0
            )
            lat = points[index - 1][0] + fraction * (
                points[index][0] - points[index - 1][0]
            )
            lon = points[index - 1][1] + fraction * (
                points[index][1] - points[index - 1][1]
            )
            return [*points[:index], (lat, lon)]

    return list(points)


def nearest_route_position(point, points, cum):
    """Return route distance and distance from the route for a point."""
    best_index = min(
        range(len(points)),
        key=lambda index: haversine_km(point, points[index]),
    )
    return cum[best_index], haversine_km(point, points[best_index])


def _with_route_positions(stations, points, cum):
    """Attach distance along the route and distance off it to each station."""
    positions = nearest_route_positions(
        [(station["lat"], station["lon"]) for station in stations],
        points,
        cum,
    )
    return [
        {**station, "km": route_km, "route_offset_km": route_offset_km}
        for station, (route_km, route_offset_km) in zip(stations, positions)
    ]
