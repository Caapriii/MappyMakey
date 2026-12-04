"""The planning form: the only place trip inputs come from.

Lifted out of the page so the unit-switch state machine has one home, and so
``app.py`` receives the inputs as values rather than inheriting them as globals.
"""

from typing import NamedTuple

import streamlit as st

from alternatives import ALT_MAX_DETOUR_KM, ALT_RADIUS_CHOICES, ALT_RADIUS_KM
from incidents import INCIDENT_AVOID_EXTRA_FRACTION, INCIDENT_AVOID_MAX_EXTRA_KM

ECONOMY_UNITS = ("km/L", "L/100km")
DEFAULT_KM_PER_L = 12.0
MIN_KM_PER_L = 2.0
MAX_KM_PER_L = 40.0


class PlanInputs(NamedTuple):
    """Everything the rest of the page needs from the form, in one value.

    These used to survive from the form to the map only because a Streamlit
    script is one flat namespace. Naming them makes the dependency visible.
    """

    start: str
    destination: str
    tank_size: int
    economy_km_per_l: float
    alternatives_radius: float
    show_incidents: bool
    avoid_blocked: bool
    plan_clicked: bool


def _economy_input(economy_unit):
    """The economy number in the chosen unit, converted back to km/L.

    Switching units starts the new field from the converted value, not the
    stale number, which is why the stored km/L figure is the source of truth.
    """
    previous_unit = st.session_state.get("economy-unit-seen")
    if previous_unit is not None and previous_unit != economy_unit:
        st.session_state.pop("economy-value", None)
    st.session_state["economy-unit-seen"] = economy_unit

    stored_km_per_l = st.session_state.get("economy-km-per-l", DEFAULT_KM_PER_L)
    if economy_unit == "km/L":
        entered = st.number_input(
            "Projected economy (km/L)",
            min_value=MIN_KM_PER_L,
            max_value=MAX_KM_PER_L,
            value=float(stored_km_per_l),
            step=0.5,
            key="economy-value",
        )
        economy_km_per_l = entered
        st.caption(f"≈ {100 / economy_km_per_l:.1f} L/100km")
    else:
        entered = st.number_input(
            "Projected economy (L/100km)",
            min_value=100 / MAX_KM_PER_L,
            max_value=100 / MIN_KM_PER_L,
            value=100 / float(stored_km_per_l),
            step=0.1,
            key="economy-value",
        )
        economy_km_per_l = 100 / entered
        st.caption(f"≈ {economy_km_per_l:.1f} km/L")
    st.session_state["economy-km-per-l"] = economy_km_per_l
    return economy_km_per_l


def render_planning_form() -> PlanInputs:
    """Draw the form and return its values."""
    # The planning form lives in the page, not a sidebar: on a phone a sidebar
    # is hidden behind a control that sits in Streamlit's header, which the
    # shell CSS hides.
    with st.expander(
        "Plan your trip",
        expanded=not st.session_state.get("route"),
        icon=":material/route:",
    ):
        with st.container():
            start = st.text_input("Start", placeholder="e.g. Pretoria")
            destination = st.text_input(
                "Destination",
                placeholder="e.g. Underberg",
            )
            tank_size = st.number_input(
                "Fuel tank size (L)",
                min_value=10,
                max_value=200,
                value=60,
                step=5,
            )
            economy_unit = st.radio(
                "Fuel economy unit",
                ECONOMY_UNITS,
                index=0,
                horizontal=True,
                key="economy-unit",
            )
            economy_km_per_l = _economy_input(economy_unit)
            alternatives_radius = st.selectbox(
                "Alternative-station radius",
                options=ALT_RADIUS_CHOICES,
                index=ALT_RADIUS_CHOICES.index(ALT_RADIUS_KM),
                format_func=lambda km: f"{km:g} km",
                key="alternatives-radius",
                help=(
                    "How far around a fuel stop to look for alternatives. "
                    "A wider radius finds more stations but allows longer "
                    f"detours (capped at {ALT_MAX_DETOUR_KM:g} km)."
                ),
            )
            show_incidents = st.checkbox(
                "Show live incidents",
                value=True,
                key="show-incidents",
                help=(
                    "Live traffic incidents on or near the route, from "
                    "trafficlive.co.za."
                ),
            )
            avoid_blocked = st.checkbox(
                "Avoid blocked roads (live)",
                value=True,
                key="avoid-blocked",
                help=(
                    "Route around live closures and crashes that have a known "
                    "or approximate location, and re-check the detour for new "
                    "blockages. A detour is only taken while it costs "
                    f"{INCIDENT_AVOID_EXTRA_FRACTION:.0%} of the trip or less "
                    f"(capped at {INCIDENT_AVOID_MAX_EXTRA_KM:g} km), so it "
                    "may still lengthen the drive."
                ),
            )
            plan = st.button("Plan route", key="plan-route")
        st.info(
            f"Range on a full tank: about {tank_size * economy_km_per_l:.0f} km"
        )

    return PlanInputs(
        start=start,
        destination=destination,
        tank_size=tank_size,
        economy_km_per_l=economy_km_per_l,
        alternatives_radius=alternatives_radius,
        show_incidents=show_incidents,
        avoid_blocked=avoid_blocked,
        plan_clicked=plan,
    )
