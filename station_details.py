"""What a station has: fuel types, toilets, and what is nearby.

Separate from the search because it is a different question, asked once per stop
the driver will actually see, rather than for every station in a corridor.
"""

import stations as station_search
from geo import haversine_km
from stations import _geoapify_post, _station_point


STATION_DETAILS_RADIUS_M = 200
# A survey/check date is the cheapest signal that a fuel station was verified
# by a human; stations with none are kept only as a last resort.


UNLEADED_OCTANE_ALIASES = {"98": "95"}


FUEL_TYPE_ORDER = (
    "Unleaded 93",
    "Unleaded 95",
    "Unleaded",
    "Diesel",
    "HGV diesel",
    "AdBlue",
    "LPG",
    "CNG",
    "LNG",
    "E85",
)


STATION_DETAILS_CATEGORIES = [
    "service.vehicle.fuel",
    "service.vehicle.car_wash",
    "catering.restaurant",
    "catering.fast_food",
    "catering.cafe",
    "amenity.toilet",
    "commercial.convenience",
]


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
    """South African pump grade for an OSM `fuel:*` key."""
    normalized = str(key).lower()
    if normalized.startswith("octane_"):
        octane = normalized.removeprefix("octane_")
        # SA sells 93 and 95 RON. A "98" tag is the same premium grade written
        # with American numbering, so it must not surface as a local grade.
        octane = UNLEADED_OCTANE_ALIASES.get(octane, octane)
        return f"Unleaded {octane}"
    labels = {
        "petrol": "Unleaded",
        "diesel": "Diesel",
        "hgv_diesel": "HGV diesel",
        "lpg": "LPG",
        "cng": "CNG",
        "lng": "LNG",
        "adblue": "AdBlue",
        "e85": "E85",
    }
    return labels.get(normalized, key.replace("_", " ").title())


def _fuel_type_sort_key(fuel_type):
    name = fuel_type["name"]
    if name in FUEL_TYPE_ORDER:
        return (FUEL_TYPE_ORDER.index(name), "")
    return (len(FUEL_TYPE_ORDER), name)


def _fuel_types(tags):
    """Local fuel grades for a station, deduped by grade and ordered."""
    fuel_types = []
    seen = set()
    for key, value in tags.items():
        if not key.startswith("fuel:") or key.startswith("fuel:discount"):
            continue
        if str(value).strip().lower() in {"no", "none", ""}:
            continue
        name = _fuel_type_label(key.removeprefix("fuel:"))
        if name in seen:
            continue
        seen.add(name)
        fuel_types.append({"name": name, "value": value})
    if any(fuel["name"].startswith("Unleaded ") for fuel in fuel_types):
        fuel_types = [
            fuel for fuel in fuel_types if fuel["name"] != "Unleaded"
        ]
    fuel_types.sort(key=_fuel_type_sort_key)
    return fuel_types


def _geoapify_nearby_features(point):
    features = []
    for page in range(station_search.PLACES_MAX_PAGES):
        response = _geoapify_post(
            {
                "categories": STATION_DETAILS_CATEGORIES,
                "filter": {
                    "type": "circle",
                    "lon": point[1],
                    "lat": point[0],
                    "radius": STATION_DETAILS_RADIUS_M,
                },
                "limit": station_search.PLACES_PAGE_SIZE,
                "offset": page * station_search.PLACES_PAGE_SIZE,
            },
            # Details and the corridor are different products at Geoapify, and
            # they are billed and timed separately; recording them as one hid
            # both (ADR 0019).
            endpoint="places_details",
        )
        payload = response.json()
        if not isinstance(payload, dict) or not isinstance(
            payload.get("features", []), list
        ):
            raise ValueError("Geoapify returned an invalid nearby-place response.")
        page_features = payload.get("features", [])
        features.extend(page_features)
        if len(page_features) < station_search.PLACES_PAGE_SIZE:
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
        "fuel_types": _fuel_types(tags),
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
    from core import parallel

    if not stations:
        return []
    if not station_search.GEOAPIFY_API_KEY:
        raise ValueError("GEOAPI_API_KEY is missing from .env.")

    def details(station):
        return _station_details(
            station,
            _geoapify_nearby_features(_station_point(station)),
        )

    # One or two stops, but each is a paginated search: worth doing together.
    results = parallel.pmap(details, list(stations))
    for result in results:
        if isinstance(result, BaseException):
            raise result
    return results
