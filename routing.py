import os
import requests
from dotenv import load_dotenv

load_dotenv()  # reads the .env file
API_KEY = os.getenv("ORS_API_KEY")

GEOCODE_URL = "https://api.heigit.org/pelias/v1/search"
DIRECTIONS_URL = "https://api.heigit.org/openrouteservice/v2/directions/driving-car/geojson"


def geocode(place):
    """Turn a place name into (lat, lon), or None if not found."""
    r = requests.get(
        GEOCODE_URL,
        params={"api_key": API_KEY, "text": place, "boundary.country": "ZA", "size": 1},
        timeout=15,
    )
    r.raise_for_status()
    features = r.json()["features"]
    if not features:
        return None
    lon, lat = features[0]["geometry"]["coordinates"]  # the API gives lon first
    return lat, lon


def get_route(start, end, waypoints=None):
    """Get a driving route through ordered (lat, lon) waypoints."""
    locations = [start, *(waypoints or []), end]
    body = {
        "coordinates": [[lon, lat] for lat, lon in locations],
    }
    r = requests.post(
        DIRECTIONS_URL,
        json=body,
        headers={"Authorization": API_KEY},
        timeout=30,
    )
    r.raise_for_status()
    feature = r.json()["features"][0]
    points = [(lat, lon) for lon, lat in feature["geometry"]["coordinates"]]  # flip for folium
    summary = feature["properties"]["summary"]
    return {
        "points": points,
        "distance_km": summary["distance"] / 1000,
        "duration_h": summary["duration"] / 3600,
    }