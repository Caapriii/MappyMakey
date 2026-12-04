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


def test_the_form_still_answers_to_every_key_it_shipped_with():
    app = _app()
    app.run()

    assert [str(exception.value) for exception in app.exception] == []
    assert app.radio(key="economy-unit").value == "km/L"
    assert app.number_input(key="economy-value").value > 0
    assert app.selectbox(key="alternatives-radius").value == 5.0
    assert app.checkbox(key="show-incidents").value is True
    assert app.checkbox(key="avoid-blocked").value is True
    assert app.button(key="plan-route") is not None


def test_first_load_installs_the_session_defaults():
    app = _app()
    app.run()

    assert [str(exception.value) for exception in app.exception] == []
    assert app.session_state["route_revision"] == 0
    assert app.session_state["selected_route_stop_id"] is None


def test_a_second_plan_starts_from_the_new_tank_not_the_cached_route():
    """Guards against a cache that returns the object the first plan mutated."""
    app = _app()

    with (
        patch("routing.geocode", side_effect=[(0.0, 0.0), (0.0, 2.0)]),
        patch("routing.get_route", return_value=_routed()),
        patch("Garages.stations_along_route", return_value=_stations()),
        patch(
            "Garages.get_fuel_station_details",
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
        app.run()
        app.text_input[0].set_value("Sinoville")
        app.text_input[1].set_value("Saldanha")
        app.number_input[0].set_value(10)
        app.button(key="plan-route").click().run()

        assert [str(exception.value) for exception in app.exception] == []
        assert [stop["name"] for stop in app.session_state["route"]["stops"]] == [
            "First",
            "Second",
        ]

        # A 30 L tank at the default 12 km/L covers the whole 240 km trip.
        app.number_input[0].set_value(30)
        app.button(key="plan-route").click().run()

    assert [str(exception.value) for exception in app.exception] == []
    assert app.session_state["route"]["stops"] == []
    assert app.session_state["route"]["tank_size"] == 30
