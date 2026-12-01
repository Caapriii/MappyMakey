import pytest

from links import station_url, trip_url


def test_station_url_points_google_maps_at_the_coordinates():
    url = station_url({"lat": -28.3995658, "lon": 27.0359907})

    assert url.startswith("https://www.google.com/maps/search/?api=1&query=")
    assert "query=-28.399566%2C27.035991" in url


def test_station_url_carries_the_documented_tracking_parameters():
    url = station_url({"lat": -25.0, "lon": 28.0})

    assert "utm_source=MappyMakey" in url
    assert "utm_campaign=place_details_search" in url


def test_station_url_handles_positive_and_negative_coordinates():
    assert "query=51.507400%2C-0.127800" in station_url(
        {"lat": 51.5074, "lon": -0.1278}
    )


def test_station_url_rounds_to_six_decimals_and_ignores_extra_fields():
    url = station_url(
        {
            "name": "Engen Colesberg",
            "lat": -25.1234567,
            "lon": 28.7654321,
            "km": 695.1,
        }
    )

    assert "query=-25.123457%2C28.765432" in url
    assert "Engen" not in url


def test_trip_url_links_origin_stops_and_destination_in_order():
    url = trip_url(
        (0.0, 0.0),
        [{"lat": -1.0, "lon": 1.0}, {"lat": -2.0, "lon": 2.0}],
        (0.0, 3.0),
    )

    assert url.startswith("https://www.google.com/maps/dir/?api=1")
    assert "origin=0.000000%2C0.000000" in url
    assert "destination=0.000000%2C3.000000" in url
    assert "waypoints=-1.000000%2C1.000000%7C-2.000000%2C2.000000" in url
    assert "travelmode=driving" in url
    assert "utm_source=MappyMakey" in url
    assert "utm_campaign=directions_request" in url


def test_trip_url_without_stops_omits_the_waypoints_parameter():
    url = trip_url((0.0, 0.0), [], (1.0, 1.0))

    assert "waypoints" not in url
    assert "origin=0.000000%2C0.000000" in url


def test_trip_url_keeps_all_nine_stops():
    stops = [
        {"lat": index / 10, "lon": index / 10}
        for index in range(1, 10)
    ]

    url = trip_url((0.0, 0.0), stops, (1.0, 1.0))
    waypoints = url.split("waypoints=")[1].split("&")[0]

    assert len(waypoints.split("%7C")) == 9


def test_trip_url_refuses_more_than_nine_stops():
    stops = [{"lat": 0.0, "lon": index / 10} for index in range(10)]

    with pytest.raises(ValueError) as error:
        trip_url((0.0, 0.0), stops, (1.0, 1.0))

    assert "9 waypoints" in str(error.value)
