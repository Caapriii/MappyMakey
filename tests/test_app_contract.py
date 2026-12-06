"""The page's contract: widget keys, session defaults, and replanning.

Splitting ``app.py`` is only safe while these hold. A renamed widget key
silently resets a driver's form mid-trip; a stale session default moves the map
on first load; a cache that hands back the same object lets the second plan
inherit the first one's stops.
"""

from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

APP_SCRIPT = Path(__file__).resolve().parent.parent / "app.py"
KM_PER_DEGREE_LON = 111.19492664455873


def _app():
    return AppTest.from_file(str(APP_SCRIPT), default_timeout=60)


def _routed():
    """Geometry worth ~266 km, reported as 240 km of driving."""
    return {
        "points": [(0.0, index * 0.005) for index in range(480)],
        "distance_km": 240.0,
        "duration_h": 3.0,
        "steps": [],
    }


def _stations():
    return [
        {
            "name": name,
            "lat": 0.0,
            "lon": km / KM_PER_DEGREE_LON,
            "place_id": name.lower(),
            "check_date": "2026-01-01",
        }
        for name, km in (("First", 96.0), ("Second", 192.0))
    ]


def test_the_page_has_nothing_above_the_map():
    """The whole point of ADR 0013 phase 3.

    The form, the vehicle settings and the plan button all moved into the island's
    sheet, so the page is the map and nothing else. If a widget comes back here it
    has also come back as a reason to scroll before reaching the map.
    """
    app = _app()
    app.run()

    assert [str(exception.value) for exception in app.exception] == []
    for widgets in (
        app.text_input,
        app.number_input,
        app.radio,
        app.selectbox,
        app.checkbox,
        app.button,
        app.expander,
        app.error,
    ):
        assert len(widgets) == 0, f"the page still renders {widgets}"


def test_first_load_installs_the_session_defaults():
    app = _app()
    app.run()

    assert [str(exception.value) for exception in app.exception] == []
    assert app.session_state["route_revision"] == 0
    assert app.session_state["selected_route_stop_id"] is None
    # Nothing has been planned, so there is nothing to echo back yet.
    assert "route" not in app.session_state


def _plan_request(app, **overrides):
    """What the sheet's Plan button sends, without needing a browser.

    The handler parks the request in session state, so seeding it is exactly what
    a trigger does — no test-only hook in the app.
    """
    request = {
        "id": "contract",
        "seq": app.session_state.get("_seq", 0) + 1,
        "start": "Sinoville",
        "destination": "Saldanha",
        "tank": 10,
        "economy": 12.0,
        "unit": "km/L",
        "radius": 5.0,
        "incidents": True,
        "avoid": True,
    }
    request.update(overrides)
    app.session_state["_seq"] = request["seq"]
    app.session_state["plan-request"] = request


def test_a_second_plan_starts_from_the_new_tank_not_the_cached_route():
    """Guards against a cache that returns the object the first plan mutated."""
    app = _app()

    with (
        patch("routing.geocode", side_effect=[(0.0, 0.0), (0.0, 2.0)]),
        patch("routing.get_route", return_value=_routed()),
        patch("stations.stations_along_route", return_value=_stations()),
        patch(
            "station_details.get_fuel_station_details",
            return_value=[
                {
                    "station_found": True,
                    "fuel_types": [],
                    "toilets": None,
                }
            ],
        ),
        patch("incidents.fetch_incidents", return_value=[]),
    ):
        _plan_request(app)
        app.run()

        assert [str(exception.value) for exception in app.exception] == []
        assert [stop["name"] for stop in app.session_state["route"]["stops"]] == [
            "First",
            "Second",
        ]

        # A 30 L tank at the default 12 km/L covers the whole 240 km trip.
        _plan_request(app, tank=30)
        app.run()

    assert [str(exception.value) for exception in app.exception] == []
    assert app.session_state["route"]["stops"] == []
    assert app.session_state["route"]["tank_size"] == 30
