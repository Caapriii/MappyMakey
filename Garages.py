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
STATION_DETAILS_RADIUS_M = 200
STATION_DETAILS_CATEGORIES = [
    "service.vehicle.fuel",
    "service.vehicle.car_wash",
    "catering.restaurant",
    "catering.fast_food",
    "catering.cafe",
    "amenity.toilet",
    "commercial.convenience",
]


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
    datasource = properties.get("datasource") or {}
    osm_tags = (
        datasource.get("raw", {})
        if datasource.get("sourcename") == "openstreetmap"
        else {}
    )
    if not isinstance(osm_tags, dict):
        osm_tags = {}

    return {
        "name": properties.get("name") or properties.get("brand") or "Fuel station",
        "lat": station_lat,
        "lon": station_lon,
        "place_id": properties.get("place_id"),
        "osm_tags": osm_tags,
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


def _station_point(station):
    lat = float(station["lat"])
    lon = float(station["lon"])
    if (
        not math.isfinite(lat)
        or not math.isfinite(lon)
        or not -90 <= lat <= 90
        or not -180 <= lon <= 180
    ):
        raise ValueError("Fuel station coordinates are invalid.")
    return lat, lon


def _feature_point(feature):
    properties = feature.get("properties", {})
    lat = properties.get("lat")
    lon = properties.get("lon")
    if lat is not None and lon is not None:
        return float(lat), float(lon)

    coordinates = feature.get("geometry", {}).get("coordinates")
    if coordinates:
        return float(coordinates[1]), float(coordinates[0])

    return None


def _fuel_type_label(key):
    labels = {
        "octane_93": "Petrol 93",
        "octane_95": "Petrol 95",
        "octane_98": "Petrol 98",
        "diesel": "Diesel",
        "lpg": "LPG",
        "cng": "CNG",
        "lng": "LNG",
        "adblue": "AdBlue",
        "e85": "E85",
    }
    return labels.get(key, key.replace("_", " ").title())


def _geoapify_nearby_features(point):
    features = []
    for page in range(PLACES_MAX_PAGES):
        response = requests.post(
            GEOAPIFY_PLACES_URL,
            headers={"x-api-key": GEOAPIFY_API_KEY},
            json={
                "categories": STATION_DETAILS_CATEGORIES,
                "filter": {
                    "type": "circle",
                    "lon": point[1],
                    "lat": point[0],
                    "radius": STATION_DETAILS_RADIUS_M,
                },
                "limit": PLACES_PAGE_SIZE,
                "offset": page * PLACES_PAGE_SIZE,
            },
            timeout=20,
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or not isinstance(
            payload.get("features", []), list
        ):
            raise ValueError("Geoapify returned an invalid nearby-place response.")
        page_features = payload.get("features", [])
        features.extend(page_features)
        if len(page_features) < PLACES_PAGE_SIZE:
            return features

    raise ValueError(
        "Nearby-place search reached 5,000 results and may be incomplete."
    )


def _nearby_feature(feature, category, distance_m):
    properties = feature.get("properties", {})
    datasource = properties.get("datasource") or {}
    raw_tags = (
        datasource.get("raw", {})
        if datasource.get("sourcename") == "openstreetmap"
        else {}
    )
    if not isinstance(raw_tags, dict):
        raw_tags = {}

    return {
        "name": properties.get("name") or properties.get("brand") or category,
        "category": category,
        "distance_m": round(distance_m),
        "fee": raw_tags.get("fee") if category == "Public toilets" else None,
    }


def _nearby_category(categories):
    if "amenity.toilet" in categories:
        return "Public toilets"
    if "service.vehicle.car_wash" in categories:
        return "Car wash"
    if "commercial.convenience" in categories:
        return "Convenience shop"
    if any(category.startswith("catering.restaurant") for category in categories):
        return "Restaurant"
    if any(category.startswith("catering.fast_food") for category in categories):
        return "Fast food"
    if any(category.startswith("catering.cafe") for category in categories):
        return "Cafe"
    if "catering.food_court" in categories:
        return "Food court"
    return "Nearby place"


def _station_details(station, features):
    point = _station_point(station)
    tags = station.get("osm_tags", {})
    if not isinstance(tags, dict):
        tags = {}
    station_found = tags.get("amenity") == "fuel"
    nearby = []
    fuel_candidates = []

    for feature in features:
        feature_point = _feature_point(feature)
        if feature_point is None:
            continue

        distance_m = haversine_km(point, feature_point) * 1000
        if distance_m > STATION_DETAILS_RADIUS_M:
            continue

        properties = feature.get("properties", {})
        categories = properties.get("categories", [])
        if not isinstance(categories, list):
            continue
        datasource = properties.get("datasource") or {}
        if datasource.get("sourcename") != "openstreetmap":
            continue
        if "service.vehicle.fuel" in categories:
            if distance_m <= 100:
                raw_tags = datasource.get("raw", {})
                if isinstance(raw_tags, dict) and raw_tags.get("amenity") == "fuel":
                    fuel_candidates.append((distance_m, raw_tags))
            continue

        nearby.append((distance_m, feature, categories))

    if not station_found and fuel_candidates:
        _, tags = min(fuel_candidates, key=lambda candidate: candidate[0])
        station_found = True

    def features_for(categories):
        matches = []
        for distance_m, feature, feature_categories in nearby:
            if any(
                category == expected or category.startswith(f"{expected}.")
                for category in feature_categories
                for expected in categories
            ):
                matches.append(
                    _nearby_feature(
                        feature,
                        _nearby_category(feature_categories),
                        distance_m,
                    )
                )
        return sorted(matches, key=lambda item: item["distance_m"])

    return {
        "station_found": station_found,
        "fuel_types": [
            {"name": _fuel_type_label(key.removeprefix("fuel:")), "value": value}
            for key, value in tags.items()
            if key.startswith("fuel:")
            and key != "fuel:discount"
            and not key.startswith("fuel:discount:")
        ],
        "toilets": tags.get("toilets"),
        "toilets_fee": tags.get("toilets:fee"),
        "car_wash": tags.get("car_wash"),
        "shop": tags.get("shop"),
        "nearby_food": features_for(
            {
                "catering.restaurant",
                "catering.fast_food",
                "catering.cafe",
                "catering.food_court",
                "commercial.convenience",
            }
        ),
        "nearby_toilets": features_for({"amenity.toilet"}),
        "nearby_car_washes": features_for({"service.vehicle.car_wash"}),
    }


def get_fuel_station_details(stations):
    """Fetch OSM tags and nearby amenities through Geoapify Places."""
    if not stations:
        return []
    if not GEOAPIFY_API_KEY:
        raise ValueError("GEOAPI_API_KEY is missing from .env.")

    details = []
    for station in stations:
        details.append(
            _station_details(
                station,
                _geoapify_nearby_features(_station_point(station)),
            )
        )
    return details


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