import json
import os
import re
from urllib.parse import quote, quote_plus

import requests
from dotenv import load_dotenv

load_dotenv()  # reads the .env file
API_KEY = os.getenv("ORS_API_KEY")

SECRET_ENV_VARS = ("ORS_API_KEY", "GEOAPI_API_KEY")

GEOCODE_URL = "https://api.heigit.org/pelias/v1/search"
DIRECTIONS_URL = "https://api.heigit.org/openrouteservice/v2/directions/driving-car/geojson"

# ORS refuses to move a coordinate more than 350 m onto the road graph by
# default, which hard-fails rural destinations and off-road stations.
SNAP_RADIUS_M = 2000
# Street-level matches beat administrative centroids, which can land in a field.
PREFERRED_GEOCODE_LAYERS = (
    "address",
    "street",
    "venue",
    "locality",
    "neighbourhood",
)


class RoutePointUnreachable(requests.RequestException):
    """ORS could not snap one of the requested points onto a drivable road."""

    def __init__(self, message, coordinate_index=None):
        super().__init__(message)
        self.coordinate_index = coordinate_index


def redact_secrets(text):
    """Strip configured API keys (raw and URL-encoded) out of a message."""
    values = {API_KEY, *(os.getenv(name) for name in SECRET_ENV_VARS)}
    for value in values:
        if not value:
            continue
        for form in {value, quote(value, safe=""), quote_plus(value)}:
            text = text.replace(form, "[redacted]")
    return text


def _provider_error(response):
    """(error code, coordinate index) from an ORS error body, if present."""
    try:
        payload = json.loads(response.text)
    except ValueError:
        return None, None
    if not isinstance(payload, dict):
        return None, None
    error = payload.get("error")
    if not isinstance(error, dict):
        return None, None
    message = str(error.get("message") or "")
    match = re.search(r"coordinate (\d+)", message)
    return error.get("code"), int(match.group(1)) if match else None


def _raise_for_provider_error(response, service):
    try:
        response.raise_for_status()
    except requests.HTTPError:
        code, coordinate_index = _provider_error(response)
        detail = redact_secrets(response.text.strip())
        if not detail:
            detail = "No response details returned."
        if len(detail) > 500:
            detail = f"{detail[:497]}..."
        if code == 2010:
            raise RoutePointUnreachable(
                f"{service} could not find a drivable road near one of the "
                f"requested points: {detail}",
                coordinate_index=coordinate_index,
            ) from None
        raise requests.HTTPError(
            f"{service} returned HTTP {response.status_code}: {detail}"
        ) from None


def _preferred_feature(features):
    """Prefer street-level matches over administrative centroids."""
    for feature in features:
        layer = (feature.get("properties") or {}).get("layer")
        if layer in PREFERRED_GEOCODE_LAYERS:
            return feature
    return features[0]


def geocode(place):
    """Turn a place name into (lat, lon), or None if not found."""
    r = requests.get(
        GEOCODE_URL,
        params={
            "text": place,
            "boundary.country": "ZA",
            "size": 5,
        },
        headers={"Authorization": API_KEY},
        timeout=15,
    )
    _raise_for_provider_error(r, "OpenRouteService geocoding")
    features = r.json()["features"]
    if not features:
        return None
    lon, lat = _preferred_feature(features)["geometry"]["coordinates"]
    return lat, lon


def get_route(start, end, waypoints=None):
    """Get a driving route through ordered (lat, lon) waypoints."""
    locations = [start, *(waypoints or []), end]
    body = {
        "coordinates": [[lon, lat] for lat, lon in locations],
        "radiuses": [SNAP_RADIUS_M] * len(locations),
    }
    r = requests.post(
        DIRECTIONS_URL,
        json=body,
        headers={"Authorization": API_KEY},
        timeout=30,
    )
    _raise_for_provider_error(r, "OpenRouteService directions")
    feature = r.json()["features"][0]
    points = [(lat, lon) for lon, lat in feature["geometry"]["coordinates"]]  # flip for folium
    summary = feature["properties"]["summary"]
    return {
        "points": points,
        "distance_km": summary["distance"] / 1000,
        "duration_h": summary["duration"] / 3600,
    }