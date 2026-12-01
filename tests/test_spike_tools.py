"""The spike harness's pure helpers, so its assumptions stay pinned."""

from tools.spike_orbis import _pt, _route_body, _route_points


def test_points_are_sent_in_geojson_order():
    """Orbis reads [lon, lat]; sending [lat, lon] was our first live bug."""
    assert _pt((-26.0, 28.0)) == {
        "type": "Point",
        "coordinates": [28.0, -26.0],
    }


def test_route_body_requests_guidance_when_asked():
    body = _route_body((-26.0, 28.0), (-33.0, 18.0), guidance=True)

    assert body["travelMode"] == "car"
    assert body["guidance"] == "instructions"
    assert body["instructionPhonetics"] == "ipa"
    assert "avoidAreas" not in body


def test_route_body_omits_guidance_by_default():
    body = _route_body((-26.0, 28.0), (-33.0, 18.0))

    assert "guidance" not in body


def test_route_points_read_leg_paths_in_lon_lat_order():
    route = {
        "legs": [
            {
                "path": {
                    "type": "LineString",
                    "coordinates": [[28.0, -26.0], [28.1, -26.1]],
                }
            }
        ]
    }

    assert _route_points(route) == [(-26.0, 28.0), (-26.1, 28.1)]


def test_route_points_fall_back_to_maneuver_points():
    route = {
        "instructions": [
            {"maneuverPoint": {"coordinates": [28.0, -26.0]}},
            {"maneuverPoint": {"coordinates": [28.5, -26.5]}},
        ]
    }

    assert _route_points(route) == [(-26.0, 28.0), (-26.5, 28.5)]


def test_route_points_tolerates_an_empty_route():
    assert _route_points({}) == []
