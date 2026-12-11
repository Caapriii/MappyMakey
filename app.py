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
import place_suggest
import suggestions
from map_view import render_map
from page_model import build_map_payload
from shell import bump_route_revision, inject_shell_css, install_session_defaults
from stop_view import render_stop_panel, resolve_selection
from trip_planning import finish_plan, handle_recalc, plan_trip

# The map is the screen: these are the *most* it may use, and the island clamps
# them to the visible viewport (ui/map_component.js). The stop panel gets its
# room by shrinking the frame here, not by a separate reserve: the frame *is*
# the space the island may have.
MAP_HEIGHT = 900
MAP_HEIGHT_WITH_STOP = 620


# The payload assembly lives in `page_model` now, free of Streamlit, so the same
# bytes can be served over HTTP by tools/api_spike.py (ADR 0033). This page passes
# the two values it used to read from session state inside that function.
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
        waypoints=inputs.waypoints,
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


def _handle_place_query(map_result):
    """Autocomplete on the page: one question, one rerun.

    The island has already waited for the driver to stop typing, so a rerun here
    costs one debounce, not one keystroke. Deduplicated on ``id:seq`` like every
    other trigger, so a value left over from the previous rerun cannot ask twice.

    Returns True when a question was answered (the caller reruns, and the answer
    goes out in the payload).
    """
    request = getattr(map_result, "place_query", None)
    if not isinstance(request, dict):
        return False
    request_key = f"{request.get('id')}:{request.get('seq')}"
    if request_key == st.session_state.get(plan_inputs.LAST_SUGGEST_KEY):
        return False
    st.session_state[plan_inputs.LAST_SUGGEST_KEY] = request_key
    st.session_state[plan_inputs.SUGGEST_KEY] = {
        "seq": request.get("seq"),
        # Which field asked: the answer is drawn under it.
        "field": request.get("field") or "to",
        "items": place_suggest.suggest(request.get("text")),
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
        # The two things the assembly used to read from session state itself.
        selected_stop_id=selected_stop_id,
        suggestion=st.session_state.get(suggestions.RESULT_KEY),
        # The answer to the last autocomplete question, if there is one. It carries
        # the `seq` it answers so a slow call cannot overwrite a newer one.
        suggestions=st.session_state.get(plan_inputs.SUGGEST_KEY),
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

# Autocomplete: one question per pause in typing, answered by the next render.
if _handle_place_query(map_result):
    st.rerun()

# The route is on screen before its fuel plan is: the second half runs here,
# after the map has drawn, so the driver waits looking at the road (ADR 0019).
# `finish_plan` returns the finished route rather than storing it, so the API can
# call the same function (ADR 0034).
if route and route.get("plan_pending"):
    finished_route = finish_plan(route)
    if finished_route:
        st.session_state["route"] = finished_route
        bump_route_revision()
        st.rerun()

if route:
    _handle_stop_click(map_result, selected_stop_id)
    _handle_recalc_request(map_result, route, inputs)

render_stop_panel(route, selection, inputs.alternatives_radius)
