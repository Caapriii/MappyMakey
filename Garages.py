import math
import os

import requests
from dotenv import load_dotenv

load_dotenv()

GEOAPIFY_PLACES_URL = "https://api.geoapify.com/v2/places"
GEOAPIFY_API_KEY = os.getenv("GEOAPI_API_KEY")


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


def fuel_along_route(points, buffer_m=5000):
    """Find fuel stations inside a corridor around the selected route."""
    if not GEOAPIFY_API_KEY:
        raise ValueError("GEOAPI_API_KEY is missing from .env.")

    route_geometry = {
        "type": "LineString",
        "coordinates": [[lon, lat] for lat, lon in points],
    }
    response = requests.post(
        GEOAPIFY_PLACES_URL,
        params={
            "apiKey": GEOAPIFY_API_KEY,
        },
        json={
            "categories": ["service.vehicle.fuel"],
            "filter": {
                "type": "polyline",
                "geometry": route_geometry,
                "buffer": buffer_m,
            },
            "limit": 500,
        },
        timeout=20,
    )
    response.raise_for_status()

    stations = []
    for feature in response.json().get("features", []):
        properties = feature.get("properties", {})
        name = properties.get("name") or properties.get("brand") or "Fuel station"
        station_lat = properties.get("lat")
        station_lon = properties.get("lon")
        if station_lat is None or station_lon is None:
            station_lon, station_lat = feature["geometry"]["coordinates"]
        stations.append({
            "name": name,
            "lat": station_lat,
            "lon": station_lon,
        })
    return stations


def nearest_route_position(point, points, cum):
    """Return route distance and distance from the route for a point."""
    best_index = min(
        range(len(points)),
        key=lambda index: haversine_km(point, points[index]),
    )
    return cum[best_index], haversine_km(point, points[best_index])


def plan_fuel_stops(points, range_km, reserve=0.2):
    """Plan only reachable, route-relevant fuel stops."""
    if range_km <= 0:
        raise ValueError("Fuel range must be greater than zero.")

    cum = cumulative_km(points)
    total_km = cum[-1]
    usable_range_km = range_km * (1 - reserve)

    if usable_range_km <= 0:
        raise ValueError("Fuel reserve leaves no usable tank range.")

    if total_km <= usable_range_km:
        return []

    if total_km / usable_range_km > 15:
        raise ValueError("Current route would require over 15 fuel stops. Please plan a shorter route or check fuel economy.")

    stations = fuel_along_route(points)
    stops = []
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
                and route_km - current_km <= usable_range_km
                and route_offset_km <= 5.0
            ):
                reachable.append({
                    **station,
                    "km": route_km,
                    "route_offset_km": route_offset_km,
                })

        if not reachable:
            raise ValueError(
                f"No route-relevant fuel station is reachable within "
                f"{usable_range_km:.0f} km of route kilometre {current_km:.0f}."
            )

        best = min(
            reachable,
            key=lambda station: (
                abs(station["km"] - target_km),
                station["route_offset_km"],
            ),
        )
        if best["km"] - current_km > usable_range_km:
            raise ValueError("The next fuel stop exceeds the vehicle's usable tank range.")

        stops.append(best)
        current_km = best["km"]

    return stops