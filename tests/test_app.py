from pathlib import Path
from unittest.mock import patch

import pytest
import requests
from streamlit.testing.v1 import AppTest

from alternatives import ALT_RADIUS_KM
from links import station_url, trip_url

APP_SCRIPT = Path(__file__).resolve().parent.parent / "app.py"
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


def test_economy_unit_switches_between_km_per_litre_and_litres_per_100km():
    app = AppTest.from_file(str(APP_SCRIPT), default_timeout=60)
    app.run()

    assert app.number_input(key="economy-value").value == pytest.approx(12.0)
    assert any("about 720 km" in info.value for info in app.info)

    app.radio(key="economy-unit").set_value("L/100km").run()

    # The number converts; the range it implies must not change.
    assert app.number_input(key="economy-value").value == pytest.approx(
        8.333,
        abs=0.01,
    )
    assert any("about 720 km" in info.value for info in app.info)

    app.number_input(key="economy-value").set_value(10.0).run()

    assert any("about 600 km" in info.value for info in app.info)

    app.radio(key="economy-unit").set_value("km/L").run()

    assert app.number_input(key="economy-value").value == pytest.approx(10.0)


def test_selected_stop_offers_a_google_maps_link():
    app = _app_with_selected_stop()
    stop = _route()["stops"][0]

    with patch("alternatives.fuel_stations_within_radius", return_value=[]):
        app.run()

    link = app.link_button(key="google-maps-link")
    assert [str(exception.value) for exception in app.exception] == []
    assert link.value == "Open in Google Maps"
    assert link.proto.url == station_url(stop)


def test_google_maps_link_disappears_after_back():
    app = _app_with_selected_stop()

    with patch("alternatives.fuel_stations_within_radius", return_value=[]):
        app.run()
        app.button(key="back-to-route").click().run()

    assert [str(exception.value) for exception in app.exception] == []
    keys = [link.key for link in app.link_button]
    assert "google-maps-link" not in keys
    assert "trip-maps-link" in keys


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


def test_trip_link_matches_the_planned_route():
    app = _app_with_selected_stop()
    route = _route()

    with patch("alternatives.fuel_stations_within_radius", return_value=[]):
        app.run()

    link = app.link_button(key="trip-maps-link")
    assert [str(exception.value) for exception in app.exception] == []
    assert link.value == "Import route to Google Maps"
    assert link.proto.url == trip_url(
        route["start"],
        route["stops"],
        route["end"],
    )


def test_sidebar_summary_collapses_to_two_lines():
    app = _app_with_selected_stop()

    with patch("alternatives.fuel_stations_within_radius", return_value=[]):
        app.run()

    assert [str(exception.value) for exception in app.exception] == []
    assert len(app.metric) == 0
    assert any(
        "km" in markdown.value and "fuel stop" in markdown.value
        for markdown in app.markdown
    )
    assert any(
        caption.value.startswith("stops at km")
        for caption in app.caption
    )


def test_radius_selector_refetches_with_the_chosen_radius():
    app = _app_with_selected_stop()

    with patch(
        "alternatives.fuel_stations_within_radius",
        return_value=[_candidate("Safety stop", 80.5)],
    ) as search:
        app.run()
        app.selectbox(key="alternatives-radius").set_value(10.0).run()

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
        patch("Garages.stations_along_route", return_value=stations),
        patch("Garages.get_fuel_station_details", return_value=[details]),
    ):
        app.run()
        app.text_input[0].set_value("Sinoville")
        app.text_input[1].set_value("Saldanha")
        app.sidebar.number_input[0].set_value(10)
        app.sidebar.button[0].click().run()

    assert [str(exception.value) for exception in app.exception] == []
    route = app.session_state["route"]
    assert route["fuel_corridor_incomplete"] is False
    assert [stop["name"] for stop in route["stops"]] == ["First", "Second"]
    assert not any(
        "corridor could not be searched" in caption.value
        for caption in app.caption
    )


def test_fuel_timeout_keeps_the_route_and_explains_itself():
    app = AppTest.from_file(str(APP_SCRIPT), default_timeout=60)

    with (
        patch("routing.geocode", side_effect=[(0.0, 0.0), (0.0, 2.0)]),
        patch("routing.get_route", return_value=_route()),
        patch(
            "Garages.stations_along_route",
            side_effect=requests.Timeout("read timed out"),
        ),
    ):
        app.run()
        app.text_input[0].set_value("Sinoville")
        app.text_input[1].set_value("Saldanha")
        app.sidebar.button[0].click().run()

    assert [str(exception.value) for exception in app.exception] == []
    route = app.session_state["route"]
    assert route["stops"] == []
    assert "did not respond in time" in route["fuel_plan_error"]
    assert route["points"] == _route()["points"]
    assert [
        warning.proto.title for warning in app.warning
    ] == ["Fuel planning unavailable"]

