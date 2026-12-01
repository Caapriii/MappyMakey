from unittest.mock import Mock, patch

from Garages import _station_from_feature, get_fuel_station_details


def _place_feature(lat, lon, categories, tags=None, name=None):
    properties = {
        "lat": lat,
        "lon": lon,
        "categories": categories,
        "datasource": {
            "sourcename": "openstreetmap",
            "raw": tags or {},
        },
    }
    if name:
        properties["name"] = name
    return {"type": "Feature", "properties": properties}


def test_fuel_station_keeps_raw_osm_tags():
    raw_tags = {
        "amenity": "fuel",
        "fuel:diesel": "yes",
        "toilets": "yes",
    }
    station = _station_from_feature(
        _place_feature(-25.0, 28.0, ["service.vehicle.fuel"], raw_tags)
    )

    assert station["osm_tags"] == raw_tags


def test_station_tags_and_nearby_features_are_kept_distinct():
    station = {
        "name": "Fuel station",
        "lat": -25.0,
        "lon": 28.0,
        "osm_tags": {
            "amenity": "fuel",
            "fuel:diesel": "yes",
            "fuel:octane_95": "yes",
            "toilets": "yes",
            "toilets:fee": "no",
            "car_wash": "yes",
            "shop": "convenience",
        },
    }
    response = Mock()
    response.json.return_value = {
        "features": [
            _place_feature(
                -25.0005,
                28.0,
                ["catering", "catering.restaurant"],
                {"amenity": "restaurant"},
                "Nearby Cafe",
            ),
            _place_feature(
                -25.001,
                28.0,
                ["amenity", "amenity.toilet"],
                {"amenity": "toilets", "fee": "yes"},
            ),
            _place_feature(
                -25.0015,
                28.0,
                ["service", "service.vehicle.car_wash"],
                {"amenity": "car_wash"},
            ),
        ]
    }

    with (
        patch("Garages.GEOAPIFY_API_KEY", "test-key"),
        patch("Garages.requests.post", return_value=response) as post,
    ):
        details = get_fuel_station_details([station])[0]

    assert details["station_found"] is True
    assert details["fuel_types"] == [
        {"name": "Diesel", "value": "yes"},
        {"name": "Petrol 95", "value": "yes"},
    ]
    assert details["toilets"] == "yes"
    assert details["toilets_fee"] == "no"
    assert details["car_wash"] == "yes"
    assert details["shop"] == "convenience"
    assert details["nearby_food"][0]["name"] == "Nearby Cafe"
    assert details["nearby_food"][0]["category"] == "Restaurant"
    assert details["nearby_toilets"][0]["fee"] == "yes"
    assert details["nearby_car_washes"][0]["category"] == "Car wash"
    assert post.call_args.kwargs["headers"] == {"x-api-key": "test-key"}
    assert post.call_args.kwargs["json"]["filter"] == {
        "type": "circle",
        "lon": 28.0,
        "lat": -25.0,
        "radius": 200,
    }
    assert "apiKey" not in post.call_args.kwargs


def test_missing_osm_tags_remain_unmapped():
    station = {"name": "Fuel station", "lat": -25.0, "lon": 28.0}
    response = Mock()
    response.json.return_value = {
        "features": [
            _place_feature(
                -25.0005,
                28.0,
                ["amenity", "amenity.toilet"],
                {"amenity": "toilets"},
            )
        ]
    }

    with (
        patch("Garages.GEOAPIFY_API_KEY", "test-key"),
        patch("Garages.requests.post", return_value=response),
    ):
        details = get_fuel_station_details([station])[0]

    assert details["station_found"] is False
    assert details["fuel_types"] == []
    assert details["toilets"] is None
    assert details["toilets_fee"] is None
    assert details["car_wash"] is None
    assert details["nearby_toilets"][0]["fee"] is None


def test_geoapify_fuel_feature_can_supply_missing_station_tags():
    station = {"name": "Fuel station", "lat": -25.0, "lon": 28.0}
    response = Mock()
    response.json.return_value = {
        "features": [
            _place_feature(
                -25.0001,
                28.0,
                ["service", "service.vehicle.fuel"],
                {"amenity": "fuel", "fuel:diesel": "yes"},
            )
        ]
    }

    with (
        patch("Garages.GEOAPIFY_API_KEY", "test-key"),
        patch("Garages.requests.post", return_value=response),
    ):
        details = get_fuel_station_details([station])[0]

    assert details["station_found"] is True
    assert details["fuel_types"] == [{"name": "Diesel", "value": "yes"}]


def test_empty_station_list_does_not_call_geoapify():
    with patch("Garages.requests.post") as post:
        assert get_fuel_station_details([]) == []

    post.assert_not_called()
