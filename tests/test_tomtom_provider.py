"""TomTom Orbis adapters, pinned to the payloads the spike captured."""

import json

import pytest
import requests

from core import providers, usage
from core.providers.tomtom import (
    ICON_CATEGORIES,
    TomTomPlacesProvider,
    TomTomRoutingProvider,
    TomTomTrafficProvider,
)
from incidents import BLOCKING_CATEGORIES

ROUTE_PAYLOAD = {
    "routes": [
        {
            "summary": {
                "lengthInMeters": 1_530_941,
                "travelDurationInSeconds": 55_650,
                "trafficDelayDurationInSeconds": 202,
            },
            "legs": [
                {
                    "path": {
                        "type": "LineString",
                        "coordinates": [
                            [28.2205, -25.6809],
                            [28.2300, -25.6900],
                            [28.2400, -25.7000],
                        ],
                    }
                }
            ],
            "instructions": [
                {
                    "maneuver": "depart",
                    "maneuverPoint": {
                        "type": "Point",
                        "coordinates": [28.2205, -25.6809],
                    },
                    "message": "Start driving on the N1.",
                    "nextRoadInformation": {
                        "roadShields": [
                            {
                                "roadNumber": {"text": "N1"},
                                "countryCodeIso2": "ZA",
                            }
                        ]
                    },
                },
                {
                    "maneuver": "turn",
                    "maneuverPoint": {
                        "type": "Point",
                        "coordinates": [28.2400, -25.7000],
                    },
                    "message": "Turn right onto the M45.",
                    "nextRoadInformation": {
                        "roadShields": [
                            {
                                "roadNumber": {"text": "M45"},
                                "countryCodeIso2": "ZA",
                            }
                        ]
                    },
                },
            ],
        }
    ]
}

INCIDENTS_PAYLOAD = {
    "incidents": [
        {
            "type": "Feature",
            "geometry": {
                "type": "LineString",
                "coordinates": [[28.05, -26.11], [28.06, -26.12]],
            },
            "properties": {
                "id": "jam-1",
                "iconCategory": 6,
                "magnitudeOfDelay": 3,
                "from": "William Nicol Drive",
            },
        },
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [28.2, -26.0]},
            "properties": {
                "id": "closed-1",
                "iconCategory": 8,
                "from": "M1 North",
            },
        },
    ]
}


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.ok = status_code < 400
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


@pytest.fixture(autouse=True)
def tomtom_env(tmp_path, monkeypatch):
    monkeypatch.setenv("TOMTOM_API_KEY", "test-key")
    monkeypatch.setenv(usage.DB_ENV, str(tmp_path / "usage.db"))
    return tmp_path / "usage.db"


def test_route_is_mapped_to_the_engine_shape(tomtom_env, monkeypatch):
    import core.providers.tomtom as tomtom

    monkeypatch.setattr(
        tomtom.http, "post", lambda *a, **k: FakeResponse(ROUTE_PAYLOAD)
    )

    route = TomTomRoutingProvider().route((-25.68, 28.22), (-25.70, 28.24))

    assert route["distance_km"] == pytest.approx(1_530.941)
    assert route["duration_h"] == pytest.approx(15.458, abs=0.01)
    assert route["traffic_delay_s"] == 202
    # Engine order is (lat, lon); Orbis sends [lon, lat].
    assert route["points"][0] == (-25.6809, 28.2205)
    assert route["steps"] == [
        {
            "name": "N1",
            "start": 0,
            "end": 2,
            "instruction": "Start driving on the N1.",
            "maneuver": "depart",
        }
    ]
    assert len(route["instructions"]) == 2


def test_steps_carry_the_verb_sentence_not_just_a_road_name(tomtom_env, monkeypatch):
    """The guidance request already pays for `message`; it must not be dropped."""
    import core.providers.tomtom as tomtom

    monkeypatch.setattr(
        tomtom.http, "post", lambda *a, **k: FakeResponse(ROUTE_PAYLOAD)
    )

    steps = TomTomRoutingProvider().route(
        (-25.68, 28.22),
        (-25.70, 28.24),
    )["steps"]

    assert steps[0]["instruction"].startswith("Start driving")
    # The road label is kept as well: corridor snapping reads it.
    assert steps[0]["name"] == "N1"


def test_route_request_follows_the_verified_contract(tomtom_env, monkeypatch):
    import core.providers.tomtom as tomtom

    captured = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        captured.update(headers=headers, body=json)
        return FakeResponse(ROUTE_PAYLOAD)

    monkeypatch.setattr(tomtom.http, "post", fake_post)

    TomTomRoutingProvider().route((-25.68, 28.22), (-25.70, 28.24))

    body = captured["body"]
    assert captured["headers"]["Attributes"] == "routes"
    assert captured["headers"]["TomTom-Api-Version"] == "3"
    assert body["travelMode"] == "car"
    assert body["guidance"] == "instructions"
    assert body["instructionPhonetics"] == "ipa"
    assert body["routePlanningLocations"]["origin"]["coordinates"] == [
        28.22,
        -25.68,
    ]


def test_avoid_polygons_fall_through_to_ors(tomtom_env, monkeypatch):
    """Orbis cannot avoid areas, so the dual-router delegates instead of failing."""
    called = {}

    def fake_ors_route(self, start, end, **kwargs):
        called.update(kwargs)
        return {"points": [(0.0, 0.0), (0.0, 1.0)], "distance_km": 1.0}

    monkeypatch.setattr(
        "core.providers.ors.ORSRoutingProvider.route", fake_ors_route
    )

    def forbidden(*args, **kwargs):
        raise AssertionError("TomTom must not be called for avoid areas")

    monkeypatch.setattr("core.providers.tomtom.http.post", forbidden)

    route = TomTomRoutingProvider().route(
        (-25.68, 28.22),
        (-25.70, 28.24),
        avoid_polygons={"type": "MultiPolygon", "coordinates": []},
    )

    assert route["distance_km"] == 1.0
    assert called["avoid_polygons"] is not None


def test_waypoints_are_sent_to_orbis_as_a_multipoint(tomtom_env, monkeypatch):
    """Verified 2026-12-02: MultiPoint is the only accepted waypoint shape."""
    import core.providers.tomtom as tomtom

    captured = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        captured["body"] = json
        return FakeResponse(ROUTE_PAYLOAD)

    monkeypatch.setattr(tomtom.http, "post", fake_post)
    monkeypatch.setattr(
        "core.providers.ors.ORSRoutingProvider.route",
        lambda *a, **k: pytest.fail("Orbis must route waypoints itself"),
    )

    TomTomRoutingProvider().route(
        (-25.68, 28.22),
        (-25.70, 28.24),
        waypoints=[(-25.69, 28.23)],
    )

    locations = captured["body"]["routePlanningLocations"]
    assert locations["waypoints"] == {
        "type": "MultiPoint",
        "coordinates": [[28.23, -25.69]],
    }
    # Guidance is still requested: the point of routing here rather than ORS.
    assert captured["body"]["guidance"] == "instructions"


def test_a_waypoint_orbis_cannot_snap_falls_back_to_ors(tomtom_env, monkeypatch):
    """One off-network stop must not fail the whole plan."""
    import core.providers.tomtom as tomtom

    def failing_post(*args, **kwargs):
        raise requests.HTTPError("TomTom routing returned HTTP 400")

    monkeypatch.setattr(tomtom.http, "post", failing_post)
    monkeypatch.setattr(
        "core.providers.ors.ORSRoutingProvider.route",
        lambda self, start, end, **kwargs: {
            "points": [(0.0, 0.0), (0.0, 1.0)],
            "distance_km": 1.0,
            "waypoints": kwargs.get("waypoints"),
        },
    )

    route = TomTomRoutingProvider().route(
        (-25.68, 28.22), (-25.70, 28.24), waypoints=[(-25.69, 28.23)]
    )

    assert route["distance_km"] == 1.0
    assert route["waypoints"] == [(-25.69, 28.23)]


def test_traffic_incidents_are_merged_and_mapped(tomtom_env, monkeypatch):
    import core.providers.tomtom as tomtom

    calls = []

    def fake_get(url, headers=None, params=None, timeout=None):
        calls.append(params["bbox"])
        return FakeResponse(INCIDENTS_PAYLOAD)

    monkeypatch.setattr(tomtom.http, "get", fake_get)

    incidents = TomTomTrafficProvider().incidents(
        route_points=[(-26.11, 28.05), (-25.0, 28.0)]
    )

    assert [item["category"] for item in incidents] == ["traffic", "closure"]
    assert incidents[1]["blocking"] is True
    assert incidents[0]["blocking"] is False
    assert incidents[0]["lat"] == pytest.approx(-26.12)  # midpoint of the line
    assert calls and all("," in bbox for bbox in calls)


def test_incident_geometry_is_kept_for_the_map_to_draw(tomtom_env, monkeypatch):
    """The LineString is what lets the client draw the road, not just a dot.

    It was being reduced to its midpoint, which threw away data the request had
    already paid for.
    """
    import core.providers.tomtom as tomtom

    monkeypatch.setattr(
        tomtom.http, "get", lambda *a, **k: FakeResponse(INCIDENTS_PAYLOAD)
    )

    incidents = TomTomTrafficProvider().incidents(
        route_points=[(-26.11, 28.05), (-25.0, 28.0)]
    )
    jam, closed = incidents

    # TomTom sends [lon, lat]; the engine stores (lat, lon) everywhere.
    assert jam["line"] == [(-26.11, 28.05), (-26.12, 28.06)]
    # A point-only incident has no stretch, and must not invent one.
    assert closed["line"] is None
    # The point still anchors the popup at the middle of the stretch.
    assert (jam["lat"], jam["lon"]) == pytest.approx((-26.12, 28.06))


def test_corridor_boxes_stay_within_the_area_cap(tomtom_env):
    import core.providers.tomtom as tomtom

    boxes = tomtom._corridor_boxes([(-26.0, 28.0)] * 20)

    assert len(boxes) <= tomtom.MAX_CORRIDOR_BOXES
    lon_min, lat_min, lon_max, lat_max = map(float, boxes[0].split(","))
    # ±0.05° is ~110 km², comfortably inside the 10,000 km² ceiling.
    assert lon_max - lon_min == pytest.approx(0.1, abs=1e-6)
    assert lat_max - lat_min == pytest.approx(0.1, abs=1e-6)


def test_place_geocode_uses_suggest_then_details(tomtom_env, monkeypatch):
    import core.providers.tomtom as tomtom

    suggest_payload = {
        "results": [
            {
                "id": "QFFaPEyFC-VqykwKh5KUGg",
                "title": "Sandton",
                "type": "area",
                "areaType": "municipality",
                "more": {
                    "operation": "details",
                    "pathParameters": [
                        {"parameter": "type", "argument": "areas"},
                        {
                            "parameter": "id",
                            "argument": "QFFaPEyFC-VqykwKh5KUGg",
                        },
                    ],
                },
            }
        ]
    }
    details_payload = {
        "position": {
            "type": "Point",
            "coordinates": [28.053437, -26.110394],
        }
    }
    seen = []

    def fake_post(url, headers=None, json=None, timeout=None):
        seen.append(("post", url, headers.get("Attributes"), json))
        return FakeResponse(suggest_payload)

    def fake_get(url, headers=None, timeout=None):
        seen.append(("get", url, headers.get("Attributes"), None))
        return FakeResponse(details_payload)

    monkeypatch.setattr(tomtom.http, "post", fake_post)
    monkeypatch.setattr(tomtom.http, "get", fake_get)

    point = TomTomPlacesProvider().geocode("Sandton")

    assert point == (-26.110394, 28.053437)
    assert seen[0][2] == "results"
    assert seen[1][1].endswith("/details/areas/QFFaPEyFC-VqykwKh5KUGg")
    assert seen[1][2] == "position"


def test_incident_categories_stay_inside_the_engine_vocabulary():
    assert set(ICON_CATEGORIES.values()) <= (
        BLOCKING_CATEGORIES | {"hazard", "roadworks", "traffic"}
    )


def test_provider_errors_carry_the_vendor_message(tomtom_env, monkeypatch):
    def fake_post(url, headers=None, json=None, timeout=None):
        return FakeResponse(
            {"detailedError": {"code": "BAD_INPUT", "message": "boom"}},
            status_code=400,
        )

    monkeypatch.setattr("core.providers.tomtom.http.post", fake_post)

    with pytest.raises(requests.HTTPError) as error:
        TomTomRoutingProvider().route((-25.68, 28.22), (-25.70, 28.24))

    assert "boom" in str(error.value)


def test_dual_router_is_selectable_by_environment():
    assert providers.get_routing_provider("tomtom").name == "tomtom"
