"""The sheet's content, which the page and the island both show.

One wording, two surfaces: if these strings drift, the page and the sheet tell a
driver different things about the same trip.
"""

import json

from sheet_model import status_rows, trip_headline, trip_sheet


def route(**overrides):
    base = {
        "points": [(0.0, 0.0), (0.0, 1.0)],
        "stops": [],
        "distance_km": 240.0,
        "duration_h": 3.0,
        "economy": 10.0,
        "incidents": [],
        # A start and end, because a route always has them.
        "start": (0.0, 0.0),
        "end": (0.0, 2.0),
    }
    base.update(overrides)
    return base


def test_the_headline_reads_like_the_page():
    assert trip_headline(route()) == "240 km · 3.0 h · 24 L"


def test_stops_are_counted_and_placed():
    stop = {"km": 96.0}

    assert status_rows(route(stops=[stop])) == [
        {"text": "stops at km 96", "tone": "note", "title": None}
    ]
    assert "1 fuel stop" in trip_headline(route(stops=[stop]))


def test_warnings_keep_their_title_and_tone():
    rows = status_rows(route(fuel_plan_error="boom"))

    assert rows == [
        {
            "text": "The route was found, but fuel planning failed: boom",
            "tone": "warn",
            "title": "Fuel planning unavailable",
        }
    ]


def test_a_fuel_gap_names_the_nearest_stations():
    failure = {
        "current_km": 100.0,
        "range_limit_km": 120.0,
        "nearest_stations": [{"name": "Engen", "distance_km": 2.5}],
    }
    rows = status_rows(route(fuel_failure=failure))

    assert [row["tone"] for row in rows] == ["warn", "heading", "note"]
    assert rows[1]["text"] == "Nearest stations to the fuel-range limit"
    assert rows[2]["text"] == "Engen — 2.5 km away"


def test_incidents_are_described_once_with_their_detail():
    incident = {
        "approx": True,
        "verified": True,
        "sources": ["tomtom", "trafficlive"],
    }
    rows = status_rows(route(incidents=[incident]))

    assert rows[0]["text"] == (
        "1 live traffic incident on or near this route (1 placed "
        "approximately) — 1 confirmed, 1 reported by both sources."
    )


def test_a_detour_explains_what_it_costs():
    detour = {
        "blockages_before": 2,
        "blockages_after": 0,
        "extra_km": 12.0,
        "extra_minutes": 9.0,
        "skipped_extra_km": 0.0,
        "refused": None,
    }
    rows = status_rows(route(incident_detour=detour))

    assert rows[0]["text"] == (
        "Live detour: avoided 2 blockages (+12 km, +9 min)."
    )


def test_no_route_means_no_sheet():
    assert trip_sheet(None) is None


def test_the_sheet_carries_no_external_directions_link():
    """The trip is navigated in the island, so there is nothing to hand off."""
    sheet = trip_sheet(route(stops=[{"km": 96.0, "lat": -1.0, "lon": 1.0}]))

    assert "actions" not in sheet
    assert sheet["title"] and sheet["rows"] is not None


def test_the_sheet_is_plain_json_data():
    sheet = trip_sheet(route(stops=[{"km": 96.0, "lat": -1.0, "lon": 1.0}], fuel_plan_error="boom"))

    assert json.loads(json.dumps(sheet)) == sheet
    assert sheet["title"].startswith("240 km")
    assert [row["tone"] for row in sheet["rows"]] == ["note", "warn"]
