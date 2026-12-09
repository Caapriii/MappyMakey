"""MappyMakey — phone-first, fuel-aware trip planning for long South African drives.

This file is the running order of one screen and nothing else. Every block lives
in a module beside it; the order of the calls below is the order the page
renders, because a Streamlit script runs top to bottom. If you need to know what
the app does, read this file. If you need to know how, open the module it names.

There is no form on the page any more: the map fills the screen and the sheet
owns the trip, including the inputs (ADR 0013 phase 3). Planning therefore
arrives as a *trigger* — the sheet's Plan button — and everything here is built
out of the trigger protocol.
"""

from pathlib import Path

import streamlit as st

import plan_inputs
import sheet_model
import suggestions
from incident_view import incident_color, incident_icon, incident_popup_html
from incident_text import TIER_EXACT
from map_payload import build_payload
from map_view import render_map
from shell import inject_shell_css, install_session_defaults
from station_view import station_popup_html
from stop_view import render_stop_panel, resolve_selection
from trip_planning import finish_plan, handle_recalc, plan_trip

# The map is the screen: these are the *most* it may use, and the island clamps
# them to the visible viewport (ui/map_component.js). The stop panel gets its
# room by shrinking the frame here, not by a separate reserve: the frame *is*
# the space the island may have.
MAP_HEIGHT = 900
MAP_HEIGHT_WITH_STOP = 620


def build_map_payload(
    route,
    selection,
    inputs,
    frame_px,
    plan_error=None,
):
    """Assemble the island's payload from the route, the open stop and the inputs.

    Turning incidents off hides them from the payload rather than dropping them
    from the route, so the toggle needs no replan to come back.
    """
    if not inputs.show_incidents and route:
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
        icon_of=incident_icon,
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
            inputs.alternatives_radius if stop is not None else None
        ),
        radius_center=stop,
        sheet=sheet_model.trip_sheet(route),
        plan=plan_inputs.plan_payload(inputs, error=plan_error),
        # The answer to the last suggestion, if there is one: the island shows it
        # and then forgets it, because `seq` is what it matches on.
        suggestion=st.session_state.get(suggestions.RESULT_KEY),
        frame_px=frame_px,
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


def _handle_plan_request(map_result):
    """The sheet's Plan button: one plan, then a repaint.

    Discrete in the same way as recalculation — ``id:seq`` is unique per press, so
    a value left over from the previous rerun cannot plan twice. The request is
    parked in session state between the trigger and the plan so that the whole
    flow is one function with one early return, which is also the seam the page
    tests use instead of driving a browser.

    Returns True when a request was consumed (the caller reruns).
    """
    request = getattr(map_result, "plan", None)
    if isinstance(request, dict):
        request_key = f"{request.get('id')}:{request.get('seq')}"
        if request_key != st.session_state.get(plan_inputs.LAST_REQUEST_KEY):
            st.session_state[plan_inputs.LAST_REQUEST_KEY] = request_key
            st.session_state[plan_inputs.REQUEST_KEY] = request

    pending = st.session_state.pop(plan_inputs.REQUEST_KEY, None)
    if not pending:
        return False

    # Everything the browser sent is validated and clamped here: the sheet's
    # input limits are advice, and this is the only place that is enforced.
    inputs = plan_inputs.normalise(
        pending, plan_inputs.stored_inputs(st.session_state)
    )
    st.session_state[plan_inputs.INPUTS_KEY] = inputs._asdict()
    st.session_state[plan_inputs.ERROR_KEY] = None
    error = plan_trip(
        start=inputs.start,
        destination=inputs.destination,
        tank_size=inputs.tank_size,
        economy_km_per_l=inputs.economy_km_per_l,
        show_incidents=inputs.show_incidents,
        avoid_blocked=inputs.avoid_blocked,
    )
    if error:
        st.session_state[plan_inputs.ERROR_KEY] = error
    return True


def _handle_suggestion_request(map_result, has_route):
    """The Suggestions button: one idea from the driver, into the inbox.

    Discrete in the same way as the other triggers — ``id:seq`` is unique per
    press, so a value left over from the previous rerun cannot file the same idea
    twice. The reply (or the reason it was refused) is parked for the payload,
    which is how the island gets to say "thank you" without a second round trip.

    Returns True when a request was consumed (the caller reruns).
    """
    request = getattr(map_result, "suggest", None)
    if isinstance(request, dict):
        request_key = f"{request.get('id')}:{request.get('seq')}"
        if request_key != st.session_state.get(suggestions.LAST_REQUEST_KEY):
            st.session_state[suggestions.LAST_REQUEST_KEY] = request_key
            st.session_state[suggestions.REQUEST_KEY] = request

    pending = st.session_state.pop(suggestions.REQUEST_KEY, None)
    if not pending:
        return False

    seq = pending.get("seq")
    try:
        record = suggestions.record(
            pending.get("text"),
            seq=seq,
            # The one fact that helps triage, and nothing about the trip.
            context={"has_route": bool(has_route)},
        )
    except suggestions.SuggestionRejected as error:
        st.session_state[suggestions.RESULT_KEY] = {"seq": seq, "error": str(error)}
        return True
    except OSError:
        # A read-only deployment or a full disk: the driver's words are not lost
        # in silence, and the island keeps the text in the box to try again.
        st.session_state[suggestions.RESULT_KEY] = {
            "seq": seq,
            "error": "Could not save that just now. Try again in a moment.",
        }
        return True

    st.session_state[suggestions.RESULT_KEY] = {
        "seq": seq,
        "id": record["id"],
        "ack": "Thank you — the developer reads every one of these.",
    }
    return True


# The installed app's icon is the same file the manifest declares, so the browser
# tab and the home screen cannot disagree about what this app looks like (ADR 0023).
ICON_PATH = Path(__file__).resolve().parent / "static" / "icons" / "icon-192.png"

st.set_page_config(
    page_title="MappyMakey",
    page_icon=str(ICON_PATH),
    layout="centered",
)
install_session_defaults()
inject_shell_css()

route = st.session_state.get("route")
inputs = plan_inputs.stored_inputs(st.session_state)
selected_stop_id = st.session_state.get("selected_route_stop_id")
selection = resolve_selection(
    route,
    selected_stop_id,
    inputs.alternatives_radius,
)

# One stable key, deliberately: the island keeps its Map, its GPS watch and the
# driver's dot across reruns, so selecting a stop or recalculating mid-drive
# never restarts navigation. New data redraws in place.
map_height = MAP_HEIGHT_WITH_STOP if selection.stop is not None else MAP_HEIGHT
map_result = render_map(
    build_map_payload(
        route,
        selection,
        inputs,
        map_height,
        plan_error=st.session_state.get(plan_inputs.ERROR_KEY),
    ),
    key="trip-map",
    height=map_height,
)

# Triggers are read *after* the render, because that is when the browser hands
# them over. A plan request changes the route, so it reruns into a laid-out page.
if _handle_plan_request(map_result):
    st.rerun()

# A suggestion is not about the route at all: it is a note to the developer, and
# it is answered by the next render (ADR 0021).
if _handle_suggestion_request(map_result, bool(route)):
    st.rerun()

# The route is on screen before its fuel plan is: the second half runs here,
# after the map has drawn, so the driver waits looking at the road (ADR 0019).
if route and route.get("plan_pending") and finish_plan(route):
    st.rerun()

if route:
    _handle_stop_click(map_result, selected_stop_id)
    _handle_recalc_request(map_result, route, inputs)

render_stop_panel(route, selection, inputs.alternatives_radius)
