from unittest.mock import Mock, patch

import pytest
import requests

import routing
from routing import DIRECTIONS_URL, get_route


@patch("routing.requests.post")
def test_get_route_passes_ordered_waypoints(mock_post):
    response = Mock()
    response.json.return_value = {
        "features": [
            {
                "geometry": {
                    "coordinates": [
                        [28.0, -25.0],
                        [29.0, -26.0],
                        [30.0, -27.0],
                        [31.0, -28.0],
                    ]
                },
                "properties": {
                    "summary": {"distance": 3000, "duration": 600},
                },
            }
        ]
    }
    mock_post.return_value = response

    route = get_route(
        (-25.0, 28.0),
        (-28.0, 31.0),
        waypoints=[(-26.0, 29.0), (-27.0, 30.0)],
    )

    assert mock_post.call_args.kwargs["json"] == {
        "coordinates": [
            [28.0, -25.0],
            [29.0, -26.0],
            [30.0, -27.0],
            [31.0, -28.0],
        ],
        "radiuses": [routing.SNAP_RADIUS_M] * 4,
        "instructions": True,
    }
    assert mock_post.call_args.args[0] == DIRECTIONS_URL
    assert route["points"] == [
        (-25.0, 28.0),
        (-26.0, 29.0),
        (-27.0, 30.0),
        (-28.0, 31.0),
    ]


@patch("routing.requests.post")
def test_get_route_passes_avoid_polygons_and_reads_step_names(mock_post):
    response = Mock()
    response.json.return_value = {
        "features": [
            {
                "geometry": {
                    "coordinates": [[28.0, -25.0], [28.5, -25.5], [29.0, -26.0]]
                },
                "properties": {
                    "summary": {"distance": 2000, "duration": 900},
                    "segments": [
                        {
                            "steps": [
                                {"name": "N1", "way_points": [0, 1]},
                                {"name": "", "way_points": [1, 2]},
                                {"name": "M1", "way_points": [1, 2]},
                            ]
                        }
                    ],
                },
            }
        ]
    }
    mock_post.return_value = response
    polygons = {
        "type": "MultiPolygon",
        "coordinates": [[[[28.0, -25.0], [28.1, -25.0], [28.1, -25.1], [28.0, -25.0]]]],
    }

    route = get_route((-25.0, 28.0), (-26.0, 29.0), avoid_polygons=polygons)

    body = mock_post.call_args.kwargs["json"]
    assert body["options"] == {"avoid_polygons": polygons}
    assert route["steps"] == [
        {
            "name": "N1",
            "start": 0,
            "end": 1,
            "instruction": "",
            "maneuver": "",
        },
        {
            "name": "M1",
            "start": 1,
            "end": 2,
            "instruction": "",
            "maneuver": "",
        },
    ]


@patch("routing.requests.post")
def test_get_route_error_shows_provider_detail_without_request_url(mock_post):
    response = Mock()
    response.status_code = 404
    response.text = '{"message":"directions endpoint unavailable"}'
    response.raise_for_status.side_effect = requests.HTTPError(
        "404 Client Error for url: https://api.heigit.org/private"
    )
    mock_post.return_value = response

    with pytest.raises(requests.HTTPError) as error:
        get_route((-25.0, 28.0), (-28.0, 31.0))

    assert str(error.value) == (
        "OpenRouteService directions returned HTTP 404: "
        '{"message":"directions endpoint unavailable"}'
    )
    assert "https://" not in str(error.value)


@patch("routing.requests.get")
def test_geocode_sends_key_in_auth_header_not_url(mock_get, monkeypatch):
    monkeypatch.setattr(routing, "API_KEY", "private/test+key")
    response = Mock()
    response.json.return_value = {
        "features": [
            {
                "properties": {"layer": "locality"},
                "geometry": {"coordinates": [28.0, -25.0]},
            }
        ]
    }
    mock_get.return_value = response

    routing.geocode("Sinoville")

    kwargs = mock_get.call_args.kwargs
    assert kwargs["headers"] == {"Authorization": "private/test+key"}
    assert "api_key" not in kwargs["params"]
    assert kwargs["params"]["text"] == "Sinoville"


@patch("routing.requests.get")
def test_geocode_error_redacts_api_key_and_request_url(mock_get, monkeypatch):
    monkeypatch.setattr(routing, "API_KEY", "private/test+key")
    response = Mock()
    response.status_code = 403
    response.text = '{"error":"private%2Ftest%2Bkey is not authorized"}'
    response.raise_for_status.side_effect = requests.HTTPError(
        "403 Client Error for url: "
        "https://api.heigit.org/search?api_key=private%2Ftest%2Bkey"
    )
    mock_get.return_value = response

    with pytest.raises(requests.HTTPError) as error:
        routing.geocode("Sinoville")

    assert str(error.value) == (
        "OpenRouteService geocoding returned HTTP 403: "
        '{"error":"[redacted] is not authorized"}'
    )
    assert "private/test+key" not in str(error.value)
    assert "https://" not in str(error.value)


def test_redact_secrets_scrubs_every_configured_key(monkeypatch):
    monkeypatch.setattr(routing, "API_KEY", "ors/secret+key")
    monkeypatch.setenv("GEOAPI_API_KEY", "geoapify-fake-key-for-tests")
    message = (
        "Max retries exceeded with url: /pelias/v1/search?"
        "api_key=ors%2Fsecret%2Bkey while reading key "
        "geoapify-fake-key-for-tests and ors/secret+key"
    )

    redacted = routing.redact_secrets(message)

    assert "ors/secret+key" not in redacted
    assert "ors%2Fsecret%2Bkey" not in redacted
    assert "geoapify-fake-key-for-tests" not in redacted
    assert redacted.count("[redacted]") == 3


def test_provider_error_detail_uses_shared_redaction(monkeypatch):
    monkeypatch.setattr(routing, "API_KEY", "ors/secret+key")
    monkeypatch.setenv("GEOAPI_API_KEY", "geoapify-fake-key-for-tests")
    response = Mock()
    response.status_code = 500
    response.text = "upstream failed for ors/secret+key"
    response.raise_for_status.side_effect = requests.HTTPError("500 boom")

    with pytest.raises(requests.HTTPError) as error:
        routing._raise_for_provider_error(response, "OpenRouteService directions")

    assert str(error.value) == (
        "OpenRouteService directions returned HTTP 500: "
        "upstream failed for [redacted]"
    )


@patch("routing.requests.post")
def test_get_route_sends_a_snap_radius_for_each_point(mock_post):
    response = Mock()
    response.json.return_value = {
        "features": [
            {
                "geometry": {
                    "coordinates": [[28.0, -25.0], [31.0, -28.0]],
                },
                "properties": {"summary": {"distance": 1000, "duration": 100}},
            }
        ]
    }
    mock_post.return_value = response

    get_route((-25.0, 28.0), (-28.0, 31.0), waypoints=[(-26.0, 29.0)])

    assert mock_post.call_args.kwargs["json"]["radiuses"] == [
        routing.SNAP_RADIUS_M
    ] * 3


def test_unreachable_point_error_carries_the_coordinate_index():
    response = Mock()
    response.status_code = 404
    response.text = (
        '{"error":{"code":2010,"message":"Could not find routable point '
        'within a radius of 350.0 meters of specified coordinate 1: '
        '18.1761300 -33.0101800."}}'
    )
    response.raise_for_status.side_effect = requests.HTTPError("404 boom")

    with pytest.raises(routing.RoutePointUnreachable) as error:
        routing._raise_for_provider_error(response, "OpenRouteService directions")

    assert error.value.coordinate_index == 1
    assert "drivable road" in str(error.value)


@patch("routing.requests.get")
def test_geocode_prefers_a_layer_over_an_administrative_centroid(mock_get):
    response = Mock()
    response.json.return_value = {
        "features": [
            {
                "properties": {"layer": "localadmin", "name": "Saldanha Bay"},
                "geometry": {"coordinates": [18.17, -33.01]},
            },
            {
                "properties": {"layer": "locality", "name": "Saldanha"},
                "geometry": {"coordinates": [17.94, -33.01]},
            },
        ]
    }
    mock_get.return_value = response

    assert routing.geocode("Saldanha Bay") == (-33.01, 17.94)
    assert mock_get.call_args.kwargs["params"]["size"] == 5


@patch("routing.requests.get")
def test_geocode_falls_back_to_the_top_match_without_a_preferred_layer(
    mock_get,
):
    response = Mock()
    response.json.return_value = {
        "features": [
            {
                "properties": {"layer": "region", "name": "Western Cape"},
                "geometry": {"coordinates": [20.0, -33.5]},
            }
        ]
    }
    mock_get.return_value = response

    assert routing.geocode("nowhere in particular") == (-33.5, 20.0)
