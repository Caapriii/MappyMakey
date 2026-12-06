from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pytest
import requests
from streamlit.testing.v1 import AppTest

import sheet_model
import suggestions
from alternatives import ALT_RADIUS_KM
from incidents import normalize_item

APP_SCRIPT = Path(__file__).resolve().parent.parent / "app.py"


def _sheet_text(route):
    """Everything the island's bottom sheet says about this route."""
    return " ".join(row["text"] for row in sheet_model.status_rows(route))

KM_PER_DEGREE_LON = 111.19492664455873


def _route():
    """Ten litres at 10 km/L: an 80 km leg cap plus RANGE_TOLERANCE_KM."""
    points = [(0.0, index * 0.005) for index in range(480)]
    stops = [
        {
            "name": "Chosen stop",
            "lat": 0.0,
            "lon": 80.0 / KM_PER_DEGREE_LON,
            "place_id": "chosen",
            "km": 80.0,
        },
        {
            "name": "Later stop",
            "lat": 0.0,
            "lon": 160.0 / KM_PER_DEGREE_LON,
            "place_id": "later",
            "km": 160.0,
        },
    ]
    return {
        "points": points,
        "stops": stops,
        "distance_km": 240.0,
        "duration_h": 3.0,
        "start": (0.0, 0.0),
        "end": (0.0, 2.0),
        "tank_size": 10,
        "economy": 10.0,
        "fuel_failure": None,
    }


def _candidate(name, km):
    return {
        "name": name,
        "lat": 0.0,
        "lon": km / KM_PER_DEGREE_LON,
        "place_id": name.lower().replace(" ", "-"),
        "distance_km": abs(km - 80.0),
    }


def _app_with_selected_stop():
    app = AppTest.from_file(str(APP_SCRIPT), default_timeout=60)
    app.session_state["route"] = _route()
    app.session_state["route_revision"] = 1
    app.session_state["selected_route_stop_id"] = "place:chosen"
    return app


def test_clicking_a_stop_lists_usable_alternatives():
    app = _app_with_selected_stop()

    with patch(
        "alternatives.fuel_stations_within_radius",
        return_value=[_candidate("Safety stop", 80.5)],
    ):
        app.run()

    assert [str(exception.value) for exception in app.exception] == []
    assert (
        f"Nearby fuel stations within {ALT_RADIUS_KM:g} km of Chosen stop"
        in [subheader.value for subheader in app.subheader]
    )
    assert app.session_state["station_alternative_error"] is None
    assert (1, "place:chosen", ALT_RADIUS_KM) in app.session_state[
        "alternatives_cache"
    ]
    alternatives = app.session_state["station_alternatives"]
    assert [station["name"] for station in alternatives] == ["Safety stop"]
    assert alternatives[0]["km"] == pytest.approx(80.5, abs=0.6)


def test_alternative_that_breaks_a_fuel_leg_is_not_offered():
    app = _app_with_selected_stop()

    with patch(
        "alternatives.fuel_stations_within_radius",
        return_value=[_candidate("Too early", 60.0)],
    ):
        app.run()

    assert [str(exception.value) for exception in app.exception] == []
    assert app.session_state["station_alternatives"] == []
    assert (
        f"No usable alternatives within {ALT_RADIUS_KM:g} km — "
        "1 would break a fuel leg."
        in [info.value for info in app.info]
    )


def test_alternative_search_failure_is_reported_inline():
    app = _app_with_selected_stop()

    with patch(
        "alternatives.fuel_stations_within_radius",
        side_effect=ValueError("Geoapify unavailable"),
    ):
        app.run()

    assert [str(exception.value) for exception in app.exception] == []
    assert [error.value for error in app.error] == ["Geoapify unavailable"]
    assert app.session_state["alternatives_cache"] == {}
    assert app.session_state["station_alternatives"] == []


def test_back_button_returns_to_the_full_route_when_no_alternative_fits():
    app = _app_with_selected_stop()

    with patch("alternatives.fuel_stations_within_radius", return_value=[]):
        app.run()
        app.button(key="back-to-route").click().run()

    assert [str(exception.value) for exception in app.exception] == []
    assert app.session_state["selected_route_stop_id"] is None
    assert app.session_state["station_alternatives"] == []
    assert not any(
        "Nearby fuel stations" in subheader.value
        for subheader in app.subheader
    )


def test_selected_stop_panel_offers_only_the_route_and_its_alternatives():
    """No external map hand-off: the stop panel is Back + the picker (ADR 0015)."""
    app = _app_with_selected_stop()

    with patch("alternatives.fuel_stations_within_radius", return_value=[]):
        app.run()

    assert [str(exception.value) for exception in app.exception] == []
    assert app.button(key="back-to-route").label == "← Back to full route"
    assert [link.key for link in app.link_button] == []


def test_back_returns_to_the_full_route():
    app = _app_with_selected_stop()

    with patch("alternatives.fuel_stations_within_radius", return_value=[]):
        app.run()
        app.button(key="back-to-route").click().run()

    assert [str(exception.value) for exception in app.exception] == []
    # The panel is gone, so its button is too.
    assert "back-to-route" not in [button.key for button in app.button]
    # Nothing in the page links out to a maps app, before or after.
    assert [link.key for link in app.link_button] == []


def test_returning_to_the_same_stop_reuses_the_cached_alternatives():
    app = _app_with_selected_stop()

    with patch(
        "alternatives.fuel_stations_within_radius",
        return_value=[_candidate("Safety stop", 80.5)],
    ) as search:
        app.run()
        app.button(key="back-to-route").click().run()
        app.session_state["selected_route_stop_id"] = "place:chosen"
        app.run()

    assert [str(exception.value) for exception in app.exception] == []
    assert search.call_count == 1
    assert [
        station["name"]
        for station in app.session_state["station_alternatives"]
    ] == ["Safety stop"]


def test_the_trip_is_summarised_in_the_sheet_without_a_handoff():
    app = _app_with_selected_stop()
    route = _route()

    with patch("alternatives.fuel_stations_within_radius", return_value=[]):
        app.run()

    assert [str(exception.value) for exception in app.exception] == []
    sheet = sheet_model.trip_sheet(route)
    assert sheet["title"].startswith(f"{route['distance_km']:.0f} km")
    assert "actions" not in sheet


def test_summary_is_one_line_in_the_sheet_not_a_row_of_metrics():
    """The headline moved into the island's sheet (ADR 0013, phase 2)."""
    app = _app_with_selected_stop()

    with patch("alternatives.fuel_stations_within_radius", return_value=[]):
        app.run()

    assert [str(exception.value) for exception in app.exception] == []
    assert len(app.metric) == 0
    # Nothing on the page repeats the sheet's headline.
    assert not any(
        "km" in markdown.value and "fuel stop" in markdown.value
        for markdown in app.markdown
    )
    headline = sheet_model.trip_headline(app.session_state["route"])
    assert "km" in headline and "fuel stop" in headline
    # The details live in the sheet, not on the page.
    assert "stops at km" in _sheet_text(app.session_state["route"])


def _plan(app, start="Sinoville", destination="Saldanha", tank=60):
    """Plan through the sheet's trigger, without a browser.

    The sheet's Plan button sets a component trigger; the page handler parks that
    request in session state, so seeding it here exercises the same path the
    button does (ADR 0013 phase 3).
    """
    app.session_state["plan-request"] = {
        "id": "test",
        "seq": app.session_state.get("_plan_seq", 0) + 1,
        "start": start,
        "destination": destination,
        "tank": tank,
        "economy": 12.0,
        "unit": "km/L",
        "radius": ALT_RADIUS_KM,
        "incidents": True,
        "avoid": True,
    }
    app.session_state["_plan_seq"] = app.session_state["plan-request"]["seq"]
    # The trigger is only read during a run, so seeding without running plans
    # nothing — which is exactly the mistake this comment is here to prevent.
    app.run()


def test_radius_selector_refetches_with_the_chosen_radius():
    """The radius is a plan input now, so it arrives with the inputs."""
    app = _app_with_selected_stop()
    app.session_state["plan-inputs"] = {
        "start": "",
        "destination": "",
        "tank_size": 60,
        "economy_km_per_l": 12.0,
        "alternatives_radius": 10.0,
        "show_incidents": True,
        "avoid_blocked": True,
    }

    with patch(
        "alternatives.fuel_stations_within_radius",
        return_value=[_candidate("Safety stop", 80.5)],
    ) as search:
        app.run()

    assert [str(exception.value) for exception in app.exception] == []
    assert search.call_args.kwargs["radius_km"] == 10.0
    assert (1, "place:chosen", 10.0) in app.session_state["alternatives_cache"]


def test_fuel_plan_flows_through_the_corridor_search():
    app = AppTest.from_file(str(APP_SCRIPT), default_timeout=60)
    # 10 L at 12 km/L: a 96 km usable leg, so this 266 km route needs two stops.
    stations = [
        {
            "name": name,
            "lat": 0.0,
            "lon": km / KM_PER_DEGREE_LON,
            "place_id": name.lower(),
            "check_date": "2026-01-01",
        }
        for name, km in (("First", 96.0), ("Second", 192.0))
    ]
    details = {"station_found": True, "fuel_types": [], "toilets": None}
    # get_route() only reports geometry and totals: no stops of its own.
    routed = {
        key: value
        for key, value in _route().items()
        if key not in {"stops", "fuel_failure"}
    }

    with (
        patch("routing.geocode", side_effect=[(0.0, 0.0), (0.0, 2.0)]),
        patch("routing.get_route", return_value=routed),
        patch("stations.stations_along_route", return_value=stations),
        patch("station_details.get_fuel_station_details", return_value=[details]),
        patch("incidents.fetch_incidents", return_value=[]),
    ):
        app.run()
        _plan(app, tank=10)

    assert [str(exception.value) for exception in app.exception] == []
    route = app.session_state["route"]
    assert route["fuel_corridor_incomplete"] is False
    assert [stop["name"] for stop in route["stops"]] == ["First", "Second"]
    assert "corridor could not be searched" not in _sheet_text(route)


def test_fuel_timeout_keeps_the_route_and_explains_itself():
    app = AppTest.from_file(str(APP_SCRIPT), default_timeout=60)

    with (
        patch("routing.geocode", side_effect=[(0.0, 0.0), (0.0, 2.0)]),
        patch("routing.get_route", return_value=_route()),
        patch(
            "stations.stations_along_route",
            side_effect=requests.Timeout("read timed out"),
        ),
        patch("incidents.fetch_incidents", return_value=[]),
    ):
        app.run()
        _plan(app)

    assert [str(exception.value) for exception in app.exception] == []
    route = app.session_state["route"]
    assert route["stops"] == []
    assert "did not respond in time" in route["fuel_plan_error"]
    assert route["points"] == _route()["points"]
    warnings = [
        row["title"]
        for row in sheet_model.status_rows(app.session_state["route"])
        if row["tone"] == "warn"
    ]
    assert warnings == ["Fuel planning unavailable"]


def test_live_incidents_are_attached_to_the_planned_route():
    app = AppTest.from_file(str(APP_SCRIPT), default_timeout=60)
    incident = normalize_item(
        {
            "id": "evt-1",
            "category": "closure",
            "roadwayName": "N1",
            "location": "N1",
            "region": "Gauteng",
            "content": "Road closed for protest action.",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "verified": True,
            "latitude": -26.0,
            "longitude": 28.5,
        }
    )

    routed = dict(_route())
    routed["points"] = [
        (-26.0, 28.0 + index * 0.005) for index in range(480)
    ]

    with (
        patch("routing.geocode", side_effect=[(0.0, 0.0), (0.0, 2.0)]),
        patch("routing.get_route", return_value=routed),
        patch("stations.stations_along_route", return_value=[]),
        patch("incidents.fetch_incidents", return_value=[incident]),
    ):
        app.run()
        _plan(app, tank=10)

    assert [str(exception.value) for exception in app.exception] == []
    incidents_on_route = app.session_state["route"]["incidents"]
    assert [item["id"] for item in incidents_on_route] == ["evt-1"]
    assert "1 live traffic incident" in _sheet_text(app.session_state["route"])


def _live_closure(lat=-26.0, lon=28.05):
    return normalize_item(
        {
            "id": "evt-closure",
            "category": "closure",
            "roadwayName": "N1",
            "location": "N1",
            "region": "Gauteng",
            "content": "Road closed for protest action.",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "verified": True,
            "latitude": lat,
            "longitude": lon,
        }
    )


def _route_along(lat, distance_km, duration_h):
    """A fake ORS route hugging one parallel, so incidents sit on it."""
    return {
        "points": [(lat, 28.0 + index * 0.005) for index in range(480)],
        "distance_km": distance_km,
        "duration_h": duration_h,
        "steps": [],
    }


def test_a_short_live_detour_is_taken_and_explained():
    app = AppTest.from_file(str(APP_SCRIPT), default_timeout=60)
    plain = _route_along(-26.0, 100.0, 1.3)
    detour = _route_along(-26.2, 112.0, 1.5)  # 12 km extra, inside the budget

    with (
        patch("routing.geocode", side_effect=[(0.0, 0.0), (0.0, 2.0)]),
        patch("routing.get_route", side_effect=[plain, detour]),
        patch("stations.stations_along_route", return_value=[]),
        patch("incidents.fetch_incidents", return_value=[_live_closure()]),
    ):
        app.run()
        _plan(app)

    assert [str(exception.value) for exception in app.exception] == []
    route = app.session_state["route"]
    assert route["distance_km"] == 112.0
    assert route["avoid_polygons"]["type"] == "MultiPolygon"
    assert route["incident_detour"]["blockages_before"] == 1
    assert route["incident_detour"]["blockages_after"] == 0
    # The list describes the road actually driven, not the one we left.
    assert route["incidents"] == []
    assert "Live detour: avoided 1 blockage" in _sheet_text(route)


def test_a_expensive_live_detour_is_refused_and_explained():
    app = AppTest.from_file(str(APP_SCRIPT), default_timeout=60)
    plain = _route_along(-26.0, 100.0, 1.3)
    far = _route_along(-27.5, 300.0, 4.5)  # 200 km extra, far past the budget

    with (
        patch("routing.geocode", side_effect=[(0.0, 0.0), (0.0, 2.0)]),
        patch("routing.get_route", side_effect=[plain, far]),
        patch("stations.stations_along_route", return_value=[]),
        patch("incidents.fetch_incidents", return_value=[_live_closure()]),
    ):
        app.run()
        _plan(app)

    assert [str(exception.value) for exception in app.exception] == []
    route = app.session_state["route"]
    assert route["distance_km"] == 100.0
    assert "avoid_polygons" not in route
    assert route["incident_detour"]["refused"] == "budget"
    assert route["incident_detour"]["skipped_extra_km"] == 200.0
    assert [item["id"] for item in route["incidents"]] == ["evt-closure"]
    assert "Kept the direct route" in _sheet_text(route)


def test_a_trip_longer_than_the_router_allows_says_so():
    """Hosted ORS cannot avoid areas beyond 150 km: never call, just explain."""
    app = AppTest.from_file(str(APP_SCRIPT), default_timeout=60)
    plain = _route_along(-26.0, 240.0, 3.0)

    with (
        patch("routing.geocode", side_effect=[(0.0, 0.0), (0.0, 2.0)]),
        patch("routing.get_route", return_value=plain),
        patch("stations.stations_along_route", return_value=[]),
        patch("incidents.fetch_incidents", return_value=[_live_closure()]),
    ):
        app.run()
        _plan(app)

    assert [str(exception.value) for exception in app.exception] == []
    route = app.session_state["route"]
    assert route["distance_km"] == 240.0
    assert route["incident_detour"]["refused"] == "too-long"
    assert "live rerouting is limited to" in _sheet_text(route)


def _suggest(app, text, seq=1):
    """Submit a suggestion the way the island's Send button does (ADR 0021)."""
    app.session_state["suggestion-request"] = {"id": "test", "seq": seq, "text": text}
    app.run()
    return [str(exception.value) for exception in app.exception]


def test_a_suggestion_reaches_the_inbox(tmp_path, monkeypatch):
    """The whole point of the button: what the user typed ends up somewhere I read."""
    monkeypatch.setenv(suggestions.ENV_DIR, str(tmp_path))
    app = AppTest.from_file(str(APP_SCRIPT), default_timeout=60)

    assert _suggest(app, "Let me pin a stop I always use.") == []

    stored = suggestions.entries(tmp_path)
    assert [entry["text"] for entry in stored] == ["Let me pin a stop I always use."]
    # And the island is told, under the seq it asked with, so it can say thank you.
    result = app.session_state[suggestions.RESULT_KEY]
    assert result["seq"] == 1
    assert "Thank you" in result["ack"]
    # No route was planned in this run: the context says so, and nothing else.
    assert stored[0]["context"] == {"has_route": False}


def test_an_empty_suggestion_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv(suggestions.ENV_DIR, str(tmp_path))
    app = AppTest.from_file(str(APP_SCRIPT), default_timeout=60)

    assert _suggest(app, "   ") == []

    assert suggestions.entries(tmp_path) == []
    assert "Write a suggestion" in app.session_state[suggestions.RESULT_KEY]["error"]


def test_a_suggestion_is_filed_once_not_once_per_rerun(tmp_path, monkeypatch):
    """id:seq is the protocol's guard: a value still sitting there must not refile."""
    monkeypatch.setenv(suggestions.ENV_DIR, str(tmp_path))
    app = AppTest.from_file(str(APP_SCRIPT), default_timeout=60)

    assert _suggest(app, "the speed card is hard to read") == []
    app.run()  # a rerun with the same trigger value still in place
    app.run()

    assert len(suggestions.entries(tmp_path)) == 1



