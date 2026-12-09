"""Tests for the pure MapLibre payload builders.

The island itself cannot be unit tested without a browser, so every decision
that can live in Python lives here and is covered: coordinate order, the
search-radius polygon, viewport bounds, selection identity and the manoeuvre
table.
"""

import json

import pytest

from incidents import TIER_EXACT
from map_payload import (
    PAYLOAD_SCHEMA_VERSION,
    bounds_of,
    build_payload,
    circle_geojson,
    haversine_km,
    incident_features,
    line_geojson,
    lnglat,
    radius_zoom,
    station_id,
    steps_table,
    stop_features,
)

ROUTE = {
    "points": [
        (-25.6633, 28.1836),
        (-27.6697, 27.2397),
        (-33.0117, 17.9400),
    ],
    "start": (-25.6633, 28.1836),
    "end": (-33.0117, 17.9400),
    "stops": [
        {
            "name": "Kroonstad",
            "lat": -27.6697,
            "lon": 27.2397,
            "km": 240.0,
            "place_id": "place-1",
        }
    ],
    "distance_km": 1130.4,
    "duration_h": 12.5,
    "steps": [
        {"name": "N1", "start": 0, "end": 1},
        {"name": "R27", "start": 1, "end": 2},
    ],
}


def test_lnglat_flips_lat_lon_into_geojson_order():
    """folium wanted (lat, lon); MapLibre wants [lng, lat]."""
    assert lnglat((-25.6633, 28.1836)) == [28.1836, -25.6633]


def test_lnglat_accepts_a_station_dict():
    assert lnglat({"lat": -33.0117, "lon": 17.94}) == [17.94, -33.0117]


def test_lnglat_handles_negative_and_positive_longitudes():
    assert lnglat((51.5074, -0.1278)) == [-0.1278, 51.5074]


def test_line_geojson_keeps_every_point_in_order():
    feature = line_geojson(ROUTE["points"])
    coordinates = feature["geometry"]["coordinates"]
    assert len(coordinates) == 3
    assert coordinates[0] == [28.1836, -25.6633]
    assert coordinates[-1] == [17.94, -33.0117]


def test_line_geojson_refuses_a_single_point():
    assert line_geojson([(-25.0, 28.0)]) is None
    assert line_geojson([]) is None


def test_circle_polygon_is_closed_and_centred_on_the_station():
    polygon = circle_geojson(-27.6697, 27.2397, 25.0)
    ring = polygon["geometry"]["coordinates"][0]
    assert ring[0] == ring[-1]
    longitudes = [point[0] for point in ring]
    latitudes = [point[1] for point in ring]
    assert min(longitudes) < 27.2397 < max(longitudes)
    assert min(latitudes) < -27.6697 < max(latitudes)


def test_circle_polygon_grows_with_the_radius():
    small = circle_geojson(-27.0, 27.0, 10.0)["geometry"]["coordinates"][0]
    large = circle_geojson(-27.0, 27.0, 40.0)["geometry"]["coordinates"][0]
    small_span = max(point[1] for point in small) - min(point[1] for point in small)
    large_span = max(point[1] for point in large) - min(point[1] for point in large)
    assert large_span > small_span * 3.5


def test_circle_polygon_rejects_a_non_positive_radius():
    with pytest.raises(ValueError):
        circle_geojson(-27.0, 27.0, 0)


def test_bounds_of_covers_every_point():
    assert bounds_of(ROUTE["points"]) == [
        [17.94, -33.0117],
        [28.1836, -25.6633],
    ]


def test_bounds_of_an_empty_route_is_none():
    assert bounds_of([]) is None


def test_steps_table_orders_by_start_and_drops_unusable_entries():
    table = steps_table(
        [
            {"name": "second", "start": 5, "end": 9},
            {"name": "first", "start": 0, "end": 5},
            {"name": "backwards", "start": 9, "end": 9},
            {"name": "missing"},
        ]
    )
    assert table == [
        {"start": 0, "end": 5, "name": "first", "instruction": "", "maneuver": ""},
        {"start": 5, "end": 9, "name": "second", "instruction": "", "maneuver": ""},
    ]


def test_steps_table_carries_the_router_instruction():
    """A step is more useful as a sentence than as a road name alone."""
    table = steps_table(
        [
            {
                "name": "R513",
                "start": 0,
                "end": 4,
                "instruction": "Turn left onto the R513",
                "maneuver": "turn",
            }
        ]
    )

    assert table[0]["instruction"] == "Turn left onto the R513"
    assert table[0]["maneuver"] == "turn"
    assert table[0]["name"] == "R513"


def test_steps_table_tolerates_a_step_with_no_instruction():
    """ORS-shaped and older payloads must still drive the banner."""
    table = steps_table([{"name": "N1", "start": 0, "end": 3}])

    assert table == [
        {"start": 0, "end": 3, "name": "N1", "instruction": "", "maneuver": ""}
    ]


def test_stop_features_marks_the_selected_stop_using_the_shared_key():
    stop = ROUTE["stops"][0]
    selected = stop_features([stop], lambda item: "<p>x</p>", station_id(stop))
    assert selected[0]["selected"] is True
    assert selected[0]["html"] == "<p>x</p>"

    other = stop_features([stop], None, "place:something-else")
    assert other[0]["selected"] is False
    assert other[0]["html"] == ""


def test_incident_features_marks_approximate_incidents_dashed():
    incidents = [
        {
            "category": "road_closure",
            "lat": -26.2,
            "lon": 28.0,
            "tier": TIER_EXACT,
        },
        {"category": "accident", "lat": -27.0, "lon": 27.0, "tier": "approximate"},
    ]
    features = incident_features(
        incidents,
        lambda incident: "#c62828",
        lambda incident: "<b>x</b>",
        TIER_EXACT,
    )
    assert [feature["solid"] for feature in features] == [True, False]
    assert all(feature["color"] == "#c62828" for feature in features)


def test_incident_features_carry_a_glyph_token_per_category():
    """The shape says what happened, the colour says how bad (ADR 0032)."""
    from incident_view import incident_icon

    incidents = [
        {"category": "closure", "lat": -26.2, "lon": 28.0},
        {"category": "accident", "lat": -26.3, "lon": 28.1},
        {"category": "traffic", "lat": -26.4, "lon": 28.2},
        {"category": "something_new", "lat": -26.5, "lon": 28.3},
    ]
    features = incident_features(
        incidents,
        lambda incident: "#607d8b",
        None,
        TIER_EXACT,
        incident_icon,
    )
    assert [feature["icon"] for feature in features] == [
        "closure",
        "accident",
        "traffic",
        "incident",  # a category the map has never seen still gets a marker
    ]
    # No mapping supplied: the field is present and empty, so the island falls back
    # by marker kind rather than the payload lying about a glyph.
    plain = incident_features(
        incidents[:1], lambda incident: "#607d8b", None, TIER_EXACT
    )
    assert plain[0]["icon"] == ""


def test_incident_features_skip_incidents_without_coordinates():
    features = incident_features(
        [{"category": "accident", "lat": None, "lon": None}],
        lambda incident: "#000000",
        None,
        TIER_EXACT,
    )
    assert features == []


def test_incident_features_carry_the_road_stretch_in_geojson_order():
    """The line draws the road; the point still anchors the popup."""
    incidents = [
        {
            "category": "closure",
            "lat": -26.1,
            "lon": 28.05,
            "tier": TIER_EXACT,
            "magnitude": 3,
            "line": [(-26.1, 28.05), (-26.2, 28.06)],
        },
        # One coordinate is not a stretch, so there is nothing to draw.
        {
            "category": "crash",
            "lat": -27.0,
            "lon": 27.0,
            "line": [(-27.0, 27.0)],
        },
        # The community feed has no geometry at all.
        {"category": "crash", "lat": -28.0, "lon": 26.0},
    ]
    features = incident_features(incidents, lambda incident: "#c62828", None, TIER_EXACT)

    assert features[0]["line"] == [[28.05, -26.1], [28.06, -26.2]]
    assert features[0]["magnitude"] == 3.0
    assert features[1]["line"] is None
    assert features[2]["line"] is None
    # Never None: it feeds map["line-width"] as a number.
    assert features[2]["magnitude"] == 0.0


def test_the_payload_is_versioned_in_both_shapes():
    """The island reads this contract; a silent shape change breaks it (ADR 0013)."""
    empty = build_payload(None)
    full = build_payload(ROUTE)

    assert empty["schema_version"] == PAYLOAD_SCHEMA_VERSION
    assert full["schema_version"] == PAYLOAD_SCHEMA_VERSION
    assert empty["empty"] is True
    assert "empty" not in full


def test_the_sheet_rides_in_the_payload():
    """The island renders sheet content Python wrote (ADR 0013, phase 2)."""
    sheet = {
        "title": "240 km · 3.0 h · 24 L",
        "rows": [{"text": "stops at km 96", "tone": "note", "title": None}],
    }

    payload = build_payload(ROUTE, sheet=sheet)

    assert payload["sheet"] == sheet
    # Absent rather than null when there is nothing to show, so the island's
    # `payload.sheet` check stays a single truthiness test.
    assert "sheet" not in build_payload(ROUTE)


def test_build_payload_is_json_serialisable():
    """Streamlit ships the payload over the wire as JSON."""
    payload = build_payload(ROUTE)
    assert json.loads(json.dumps(payload)) == payload


def test_build_payload_carries_the_route_and_endpoints():
    payload = build_payload(ROUTE)
    assert payload["line"]["geometry"]["coordinates"][0] == [28.1836, -25.6633]
    assert payload["start"] == {"lat": -25.6633, "lon": 28.1836, "label": "Start"}
    assert payload["end"]["label"] == "Destination"
    assert payload["focus"]["bounds"] == [[17.94, -33.0117], [28.1836, -25.6633]]
    assert payload["totals"] == {"distance_km": 1130.4, "duration_h": 12.5}
    assert payload["steps"][1] == {
        "start": 1,
        "end": 2,
        "name": "R27",
        "instruction": "",
        "maneuver": "",
    }


def test_build_payload_without_a_route_is_empty():
    assert build_payload(None) == {
        "mode": "plan",
        "schema_version": PAYLOAD_SCHEMA_VERSION,
        "empty": True,
        "frame_px": 0,
    }


def test_the_payload_carries_the_height_the_page_gave_the_island():
    """The frame is what reserves room for anything rendered below the map.

    The island fills the frame or the visible screen, whichever is smaller
    (ADR 0017) — so it has to be told the frame rather than guessing a reserve.
    """
    assert build_payload(ROUTE)["frame_px"] == 0
    assert build_payload(ROUTE, frame_px=900)["frame_px"] == 900
    # The empty shape carries it too, so the island needs one check, not two.
    assert build_payload(None, frame_px=620)["frame_px"] == 620


def test_build_payload_focuses_the_search_radius_when_a_stop_is_selected():
    stop = ROUTE["stops"][0]
    payload = build_payload(
        ROUTE,
        selected_stop_id=station_id(stop),
        alternatives_radius_km=25.0,
        radius_center=stop,
    )
    assert payload["focus"]["center"] == [27.2397, -27.6697]
    assert payload["radius"]["km"] == 25.0
    assert payload["radius"]["polygon"]["geometry"]["type"] == "Polygon"


def test_build_payload_without_a_radius_centre_keeps_the_route_view():
    payload = build_payload(ROUTE, alternatives_radius_km=25.0)
    assert "radius" not in payload
    assert payload["focus"] == {"bounds": [[17.94, -33.0117], [28.1836, -25.6633]]}


def test_fuel_failure_payload_keeps_the_reachable_prefix_and_limit():
    route = dict(ROUTE)
    route["fuel_failure"] = {
        "current_km": 120.0,
        "range_limit_km": 520.0,
        "point": (-29.5, 24.0),
        "reachable_points": [(-25.6633, 28.1836), (-29.5, 24.0)],
        "nearest_stations": [{"name": "Verkeerdevlei", "lat": -28.8, "lon": 26.4}],
    }
    payload = build_payload(route)
    failure = payload["failure"]
    assert failure["limit"]["lat"] == -29.5
    assert failure["reachable"]["geometry"]["coordinates"][-1] == [24.0, -29.5]
    assert failure["full_line"] == payload["line"]
    assert failure["nearest"][0]["lat"] == -28.8


def test_radius_zoom_shrinks_as_the_radius_grows():
    assert radius_zoom(5) > radius_zoom(50)


def test_haversine_matches_a_known_distance():
    """Pretoria to Cape Town is roughly 1300 km as the crow flies."""
    distance = haversine_km((-25.7479, 28.2293), (-33.9249, 18.4241))
    assert 1250 < distance < 1360


def test_an_incident_carries_a_word_to_name_it():
    """The island announces the next thing on the road: "Closure in 3 km".

    The category is the word. Without one the driver still gets a name, because an
    unnameable marker on the card is worse than a generic one.
    """
    named = incident_features(
        [{"lat": -26.0, "lon": 28.0, "category": "closure", "tier": TIER_EXACT}],
        lambda incident: "#fff",
        None,
        TIER_EXACT,
    )
    assert named[0]["label"] == "closure"

    unnamed = incident_features(
        [{"lat": -26.0, "lon": 28.0}], lambda incident: "#fff", None, None
    )
    assert unnamed[0]["label"] == "Incident"


def test_the_suggestion_answer_rides_on_the_payload():
    """The island's reply, in both shapes: the plan-only page and the trip view.

    Without a route the payload is a different dict, and a suggestion is most
    likely on exactly that screen — a first-time user with a complaint.
    """
    assert build_payload(None).get("suggestion") is None
    assert build_payload(None, suggestion={"seq": 1, "ack": "thanks"})["suggestion"] == {
        "seq": 1,
        "ack": "thanks",
    }
    assert build_payload(ROUTE, suggestion={"seq": 2, "error": "no"})["suggestion"] == {
        "seq": 2,
        "error": "no",
    }

