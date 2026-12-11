"""The trip inputs are the page's new trust boundary.

They arrive from the browser over a component trigger, so this module is where
"number the sheet sent" becomes "number the app will act on". The sheet's
``<input min/max>`` is a hint to a well-behaved browser; these are the rules.
"""

import pytest

import plan_inputs
from alternatives import ALT_RADIUS_CHOICES, ALT_RADIUS_KM


def _request(**overrides):
    base = {
        "id": "abc",
        "seq": 1,
        "start": "Pretoria",
        "destination": "Cape Town",
        "tank": 60,
        "economy": 12.0,
        "unit": "km/L",
        "radius": ALT_RADIUS_KM,
        "incidents": True,
        "avoid": True,
    }
    base.update(overrides)
    return base


def test_a_well_formed_request_is_taken_as_is():
    inputs = plan_inputs.normalise(_request())
    assert inputs.start == "Pretoria"
    assert inputs.destination == "Cape Town"
    assert inputs.tank_size == 60
    assert inputs.economy_km_per_l == pytest.approx(12.0)
    assert inputs.alternatives_radius == ALT_RADIUS_KM
    assert inputs.show_incidents is True
    assert inputs.avoid_blocked is True


def test_without_any_state_the_defaults_are_what_the_app_was_built_with():
    inputs = plan_inputs.stored_inputs({})
    assert inputs.start == ""
    assert inputs.waypoints == ()
    assert inputs.tank_size == plan_inputs.DEFAULT_TANK_L
    assert inputs.economy_km_per_l == pytest.approx(plan_inputs.DEFAULT_KM_PER_L)
    assert inputs.alternatives_radius == ALT_RADIUS_KM


def test_stops_keep_the_order_they_were_entered_in():
    """Order *is* the meaning: the same three towns reordered are a different trip.

    Nothing here sorts or de-duplicates, and duplicates are allowed because two
    stops in one town at different places is a real thing to plan.
    """
    inputs = plan_inputs.normalise(
        _request(waypoints=["Bloemfontein", "Colesberg", "Bloemfontein"])
    )
    assert inputs.waypoints == ("Bloemfontein", "Colesberg", "Bloemfontein")


def test_an_empty_stop_field_is_dropped_rather_than_refused():
    """A driver who tapped "+" and changed their mind should not have to delete it."""
    inputs = plan_inputs.normalise(
        _request(waypoints=["  Bloemfontein  ", "", "   ", None, "Colesberg"])
    )
    assert inputs.waypoints == ("Bloemfontein", "Colesberg")


def test_stops_are_capped_at_what_the_sheet_offers():
    inputs = plan_inputs.normalise(
        _request(waypoints=[f"Stop {index}" for index in range(9)])
    )
    assert len(inputs.waypoints) == plan_inputs.MAX_WAYPOINTS


def test_a_stop_that_is_not_a_list_falls_back_to_what_was_stored():
    previous = plan_inputs.normalise(_request(waypoints=["Colesberg"]))
    inputs = plan_inputs.normalise(_request(waypoints=42), previous)
    assert inputs.waypoints == ("Colesberg",)


def test_a_single_stop_sent_as_a_string_still_works():
    inputs = plan_inputs.normalise(_request(waypoints="Colesberg"))
    assert inputs.waypoints == ("Colesberg",)


def test_the_sheet_gets_its_stops_back_to_edit():
    """The echo is what keeps the rows through a rerun after a stop tap."""
    inputs = plan_inputs.normalise(_request(waypoints=["Bloemfontein", "Colesberg"]))
    payload = plan_inputs.plan_payload(inputs)
    assert payload["waypoints"] == ["Bloemfontein", "Colesberg"]
    assert payload["max_waypoints"] == plan_inputs.MAX_WAYPOINTS


def test_a_stored_list_is_coerced_back_into_a_tuple():
    """Session state hands back what it was given, which is not always a tuple."""
    stored = plan_inputs.stored_inputs(
        {plan_inputs.INPUTS_KEY: {"waypoints": ["Colesberg", " "]}}
    )
    assert stored.waypoints == ("Colesberg",)


@pytest.mark.parametrize(
    "sent, expected",
    [
        (0, plan_inputs.MIN_TANK_L),
        (-50, plan_inputs.MIN_TANK_L),
        (10_000, plan_inputs.MAX_TANK_L),
        ("75", 75),
        (75.4, 75),
    ],
)
def test_a_tank_outside_the_range_is_clamped_rather_than_trusted(sent, expected):
    assert plan_inputs.normalise(_request(tank=sent)).tank_size == expected


@pytest.mark.parametrize("sent", [None, "", "lots", float("nan"), float("inf"), {}])
def test_a_tank_that_is_not_a_number_falls_back(sent):
    """A malformed trigger must not be able to take the page down mid-drive."""
    inputs = plan_inputs.normalise(_request(tank=sent))
    assert inputs.tank_size == plan_inputs.DEFAULT_TANK_L


def test_economy_is_clamped_to_what_the_planner_can_use():
    assert plan_inputs.normalise(_request(economy=0)).economy_km_per_l == pytest.approx(
        plan_inputs.MIN_KM_PER_L
    )
    assert plan_inputs.normalise(
        _request(economy=999)
    ).economy_km_per_l == pytest.approx(plan_inputs.MAX_KM_PER_L)


def test_litres_per_100km_arrives_in_the_same_unit_everywhere_else():
    """The sheet may show L/100km; the fuel planner only ever speaks km/L."""
    # 8.33 L/100km and 12 km/L are the same car.
    inputs = plan_inputs.normalise(_request(economy=8.333, unit="L/100km"))
    assert inputs.economy_km_per_l == pytest.approx(12.0, abs=0.01)
    # 10 L/100km is a thirstier car than 8.33.
    thirstier = plan_inputs.normalise(_request(economy=10.0, unit="L/100km"))
    assert thirstier.economy_km_per_l == pytest.approx(10.0)


def test_a_radius_the_picker_does_not_offer_snaps_to_one_that_it_does():
    """The payload's circle and the fetch must agree, so invent nothing."""
    for sent in (0, 3.7, 999, "8"):
        assert (
            plan_inputs.normalise(_request(radius=sent)).alternatives_radius
            in ALT_RADIUS_CHOICES
        )


def test_place_names_are_trimmed_and_bounded():
    inputs = plan_inputs.normalise(_request(start="  Pretoria  ", destination="x" * 500))
    assert inputs.start == "Pretoria"
    assert len(inputs.destination) == 120


def test_missing_places_stay_missing_rather_than_becoming_the_word_none():
    inputs = plan_inputs.normalise(_request(start=None, destination=None))
    assert inputs.start == ""
    assert inputs.destination == ""


@pytest.mark.parametrize(
    "sent, expected",
    [(False, False), ("false", False), ("0", False), (True, True), ("true", True)],
)
def test_the_toggles_survive_the_trip_through_json(sent, expected):
    """A browser can send the string "false", which is truthy in Python."""
    inputs = plan_inputs.normalise(_request(incidents=sent))
    assert inputs.show_incidents is expected


def test_a_partial_request_keeps_the_previous_answers():
    """Editing one field must not silently reset the others."""
    previous = plan_inputs.normalise(_request(tank=45, incidents=False))
    inputs = plan_inputs.normalise({"start": "Durban"}, previous)
    assert inputs.start == "Durban"
    assert inputs.destination == previous.destination
    assert inputs.tank_size == 45
    assert inputs.show_incidents is False


def test_the_payload_echoes_the_inputs_back_for_editing():
    inputs = plan_inputs.normalise(_request(tank=60, economy=10.0))
    payload = plan_inputs.plan_payload(inputs)
    assert payload["start"] == "Pretoria"
    assert payload["destination"] == "Cape Town"
    assert payload["tank"] == 60
    assert payload["economy"] == pytest.approx(10.0)
    assert payload["unit"] == "km/L"
    assert payload["radius"] == ALT_RADIUS_KM
    assert payload["radii"] == list(ALT_RADIUS_CHOICES)
    # The consequence, where the two numbers are set.
    assert payload["range_km"] == 600
    assert payload["error"] is None


def test_the_chosen_unit_round_trips_through_the_payload():
    """Replanning must not switch the driver back to km/L behind their back."""
    inputs = plan_inputs.normalise(_request(economy=6.7, unit="L/100km"))
    payload = plan_inputs.plan_payload(inputs)
    assert payload["unit"] == "L/100km"
    # Shown in the unit that was chosen, and the canonical figure is unchanged.
    assert payload["economy"] == pytest.approx(6.7)
    assert inputs.economy_km_per_l == pytest.approx(14.925, abs=0.01)


def test_a_unit_the_sheet_did_not_offer_is_ignored():
    inputs = plan_inputs.normalise(_request(unit="mpg"))
    assert inputs.economy_unit == "km/L"
    assert inputs.economy_km_per_l == pytest.approx(12.0)


def test_the_unit_survives_a_partial_request():
    """Editing the destination must not reset the unit to the default."""
    previous = plan_inputs.normalise(_request(economy=7.0, unit="L/100km"))
    inputs = plan_inputs.normalise({"destination": "Durban"}, previous)
    assert inputs.economy_unit == "L/100km"
    assert inputs.economy_km_per_l == pytest.approx(previous.economy_km_per_l)


def test_a_refused_plan_carries_its_sentence_back_to_the_sheet():
    payload = plan_inputs.plan_payload(
        plan_inputs.stored_inputs({}), error="Couldn't find one of those places."
    )
    assert payload["error"] == "Couldn't find one of those places."
