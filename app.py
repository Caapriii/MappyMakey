"""MappyMakey — phone-first, fuel-aware trip planning for long South African drives.

This file is the running order of one screen and nothing else. Every block lives
in a module beside it; the order of the calls below is the order the page
renders, because a Streamlit script runs top to bottom. If you need to know what
the app does, read this file. If you need to know how, open the module it names.
"""

import streamlit as st

from form_view import render_planning_form
from incident_view import incident_color, incident_popup_html
from incidents import TIER_EXACT
from map_payload import build_payload
from map_view import render_map
from route_view import render_route_summary
from shell import inject_shell_css, install_session_defaults
from station_view import station_popup_html
from stop_view import render_stop_panel, resolve_selection
from trip_planning import handle_recalc, plan_trip

# The map is the app. It gets shorter when a stop panel sits underneath it.
MAP_HEIGHT = 560
MAP_HEIGHT_WITH_STOP = 420


def build_map_payload(route, selection, show_incidents, alternatives_radius):
    """Assemble the island's payload from the route and the open stop.

    Turning incidents off hides them from the payload rather than dropping them
    from the route, so the toggle needs no replan to come back.
    """
    if not show_incidents and route:
        # folium only drew incidents when the toggle was on; keep that contract.
        route = {**route, "incidents": []}
    stop = selection.stop
    centre = stop["name"] if stop else "the planned stop"
    return build_payload(
        route,
        stop_html=lambda station: station_popup_html(
            station,
            f"Route km {station['km']:.1f}",
        ),
        alternative_html=lambda station: station_popup_html(
            station,
            f"{station['distance_km']:.1f} km from {centre}",
        ),
        incident_html=incident_popup_html,
        color_of=incident_color,
        exact_tier=TIER_EXACT,
        failure_html=lambda station: station_popup_html(
            station,
            f"{station['distance_km']:.1f} km from the fuel-range limit",
        ),
        failure_label=lambda failure: (
            f"Usable fuel range ends near km {failure['range_limit_km']:.0f}"
        ),
        alternatives=selection.alternatives if stop is not None else (),
        selected_stop_id=st.session_state.get("selected_route_stop_id"),
        hovered_alternative_id=selection.hovered_id,
        alternatives_radius_km=(
            alternatives_radius if stop is not None else None
        ),
        radius_center=stop,
    )


def _handle_stop_click(map_result, selected_stop_id):
    """A tapped marker toggles that stop; the map reruns onto the new view."""
    clicked_stop_id = getattr(map_result, "stop_click", None)
    if not clicked_stop_id:
        return
    st.session_state["selected_route_stop_id"] = (
        None if clicked_stop_id == selected_stop_id else clicked_stop_id
    )
    st.session_state["station_alternatives"] = []
    st.session_state["station_alternative_error"] = None
    st.rerun()


def _handle_recalc_request(map_result, route, inputs):
    """Re-plan after an off-route event the driver asked for.

    The trigger is a discrete event: ``id:seq`` is unique per request, so a
    value still sitting there from the previous rerun cannot fire it twice.
    """
    request = getattr(map_result, "recalc", None)
    if not isinstance(request, dict):
        return
    request_key = f"{request.get('id')}:{request.get('seq')}"
    if request_key == st.session_state.get("last_recalc_request"):
        return
    st.session_state["last_recalc_request"] = request_key
    if handle_recalc(
        request,
        route,
        inputs.show_incidents,
        inputs.avoid_blocked,
    ):
        st.rerun()


st.set_page_config(
    page_title="MappyMakey",
    layout="centered",
)
install_session_defaults()
inject_shell_css()

inputs = render_planning_form()
if inputs.plan_clicked:
    plan_trip(
        start=inputs.start,
        destination=inputs.destination,
        tank_size=inputs.tank_size,
        economy_km_per_l=inputs.economy_km_per_l,
        show_incidents=inputs.show_incidents,
        avoid_blocked=inputs.avoid_blocked,
    )

route = st.session_state.get("route")
selected_stop_id = st.session_state.get("selected_route_stop_id")
selection = resolve_selection(
    route,
    selected_stop_id,
    inputs.alternatives_radius,
)

if route:
    render_route_summary(route)

# One stable key, deliberately: the island keeps its Map, its GPS watch and the
# driver's dot across reruns, so selecting a stop or recalculating mid-drive
# never restarts navigation. New data redraws in place.
map_result = render_map(
    build_map_payload(
        route,
        selection,
        inputs.show_incidents,
        inputs.alternatives_radius,
    ),
    key="trip-map",
    height=MAP_HEIGHT_WITH_STOP if selection.stop is not None else MAP_HEIGHT,
)

if route:
    _handle_stop_click(map_result, selected_stop_id)
    _handle_recalc_request(map_result, route, inputs)

render_stop_panel(route, selection, inputs.alternatives_radius)
