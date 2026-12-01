import math
import os

import requests
from dotenv import load_dotenv

load_dotenv()

GEOAPIFY_PLACES_URL = "https://api.geoapify.com/v2/places"
GEOAPIFY_API_KEY = os.getenv("GEOAPI_API_KEY")
PLACES_PAGE_SIZE = 500
PLACES_MAX_PAGES = 10
RANGE_TOLERANCE_KM = 2.0


def haversine_km(a, b):
    """Straight-line distance in km between two (lat, lon) points."""
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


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


def _station_from_feature(feature):
    properties = feature.get("properties", {})
    station_lat = properties.get("lat")
    station_lon = properties.get("lon")
    if station_lat is None or station_lon is None:
        station_lon, station_lat = feature["geometry"]["coordinates"]

    return {
        "name": properties.get("name") or properties.get("brand") or "Fuel station",
        "lat": station_lat,
        "lon": station_lon,
        "place_id": properties.get("place_id"),
    }


def fuel_along_route(points, buffer_m=5000):
    """Find fuel stations inside a corridor around the selected route."""
    if not GEOAPIFY_API_KEY:
        raise ValueError("GEOAPI_API_KEY is missing from .env.")

    stations = []
    seen = set()

    encoded_geometry = encode_polyline6(points)
    for page in range(PLACES_MAX_PAGES):
        response = requests.post(
            GEOAPIFY_PLACES_URL,
            headers={"x-api-key": GEOAPIFY_API_KEY},
            json={
                "categories": ["service.vehicle.fuel"],
                "filter": {
                    "type": "polyline",
                    "geometry": encoded_geometry,
                    "encoding": "polyline6",
                    "buffer": buffer_m,
                },
                "limit": PLACES_PAGE_SIZE,
                "offset": page * PLACES_PAGE_SIZE,
            },
            timeout=20,
        )
        response.raise_for_status()
        features = response.json().get("features", [])

        for feature in features:
            station = _station_from_feature(feature)
            dedupe_key = station["place_id"] or (station["lat"], station["lon"])
            if dedupe_key not in seen:
                seen.add(dedupe_key)
                stations.append(station)

        if len(features) < PLACES_PAGE_SIZE:
            return stations

    raise ValueError(
        "Fuel-station search reached 5,000 results and may be incomplete. "
        "Try a shorter route."
    )


def nearest_fuel_stations(point, limit=3):
    """Find the nearest fuel stations to a (lat, lon) point."""
    if not GEOAPIFY_API_KEY:
        raise ValueError("GEOAPI_API_KEY is missing from .env.")

    response = requests.post(
        GEOAPIFY_PLACES_URL,
        headers={"x-api-key": GEOAPIFY_API_KEY},
        json={
            "categories": ["service.vehicle.fuel"],
            "bias": {
                "type": "proximity",
                "lon": point[1],
                "lat": point[0],
            },
            "limit": limit,
        },
        timeout=20,
    )
    response.raise_for_status()

    stations = []
    for feature in response.json().get("features", []):
        station = _station_from_feature(feature)
        station["distance_km"] = haversine_km(
            point,
            (station["lat"], station["lon"]),
        )
        stations.append(station)
    return sorted(stations, key=lambda station: station["distance_km"])[:limit]


def _rank_nearest_stations(point, stations, limit=3):
    unique_stations = {}
    for station in stations:
        station = {
            **station,
            "distance_km": haversine_km(
                point,
                (station["lat"], station["lon"]),
            ),
        }
        location = station.get("place_id") or (
            round(station["lat"], 6),
            round(station["lon"], 6),
        )
        current = unique_stations.get(location)
        if current is None or station["distance_km"] < current["distance_km"]:
            unique_stations[location] = station

    return sorted(
        unique_stations.values(),
        key=lambda station: station["distance_km"],
    )[:limit]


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


def plan_fuel_stops(points, range_km, reserve=0.2):
    """Plan reachable fuel stops and report any fuel-range gap."""
    if range_km <= 0:
        raise ValueError("Fuel range must be greater than zero.")

    cum = cumulative_km(points)
    total_km = cum[-1]
    usable_range_km = range_km * (1 - reserve)
    max_leg_km = min(usable_range_km + RANGE_TOLERANCE_KM, range_km)

    if usable_range_km <= 0:
        raise ValueError("Fuel reserve leaves no usable tank range.")

    result = {"stops": [], "failure": None}

    if total_km <= usable_range_km:
        return result

    if total_km / usable_range_km > 15:
        raise ValueError("Current route would require over 15 fuel stops. Please plan a shorter route or check fuel economy.")

    stations = fuel_along_route(points)
    current_km = 0.0

    while total_km - current_km > usable_range_km:
        target_km = min(current_km + usable_range_km, total_km)
        reachable = []
        for station in stations:
            station_point = (station["lat"], station["lon"])
            route_km, route_offset_km = nearest_route_position(
                station_point,
                points,
                cum,
            )
            if (
                route_km > current_km + 0.5
                and route_km - current_km <= max_leg_km
                and route_offset_km <= 5.0
            ):
                reachable.append({
                    **station,
                    "km": route_km,
                    "route_offset_km": route_offset_km,
                })

        if not reachable:
            range_limit_km = min(current_km + usable_range_km, total_km)
            reachable_points = route_prefix(points, cum, range_limit_km)
            range_limit_point = reachable_points[-1]
            proximity_stations = nearest_fuel_stations(range_limit_point)
            nearest_stations = _rank_nearest_stations(
                range_limit_point,
                [*proximity_stations, *stations],
            )
            for station in proximity_stations:
                route_km, route_offset_km = nearest_route_position(
                    (station["lat"], station["lon"]),
                    points,
                    cum,
                )
                if (
                    route_km > current_km + 0.5
                    and route_km - current_km <= max_leg_km
                    and route_offset_km <= 5.0
                ):
                    reachable.append({
                        **station,
                        "km": route_km,
                        "route_offset_km": route_offset_km,
                    })

            if not reachable:
                result["failure"] = {
                    "current_km": current_km,
                    "range_limit_km": range_limit_km,
                    "point": range_limit_point,
                    "reachable_points": reachable_points,
                    "nearest_stations": nearest_stations,
                }
                return result

        best = min(
            reachable,
            key=lambda station: (
                abs(station["km"] - target_km),
                station["route_offset_km"],
            ),
        )
        if best["km"] - current_km > max_leg_km:
            raise ValueError("The next fuel stop exceeds the vehicle's usable tank range.")

        result["stops"].append(best)
        current_km = best["km"]

    return result