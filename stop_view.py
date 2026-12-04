"""Selecting a fuel stop and offering nearby alternatives.

Two phases, in the order the page needs them: :func:`resolve_selection` (before
the map, because the payload needs the alternatives and the hovered id) and
:func:`render_stop_panel` (after it, under the map).
"""

from typing import NamedTuple

import requests
import streamlit as st

from alternatives import nearby_alternatives, reroute_with_replacement, station_key
from links import station_url
from routing import redact_secrets
from shell import bump_route_revision, clear_stop_selection
from station_view import STATION_OPTIONS_COMPONENT, nothing_found_message

# Alternatives are cheap to keep and expensive to fetch, so a driver paying for
# one detour twice should not pay twice.
ALTERNATIVES_CACHE_LIMIT = 20


class Selection(NamedTuple):
    """Which stop is open, what was found near it, and what is hovered."""

    index: int | None
    stop: dict | None
    alternatives: list
    component_key: str | None
    hovered_id: str | None


def resolve_selection(route, selected_id, alternatives_radius):
    """Locate the selected stop and make sure its alternatives are loaded.

    Returns an empty selection when nothing is open or the stored id no longer
    matches a stop (a replan can remove the one that was selected).
    """
    if not (route and selected_id):
        return Selection(None, None, [], None, None)

    index = next(
        (
            position
            for position, stop in enumerate(route["stops"])
            if station_key(stop) == selected_id
        ),
        None,
    )
    if index is None:
        return Selection(None, None, [], None, None)

    stop = route["stops"][index]
    alternatives = _alternatives_for(route, index, stop, alternatives_radius)
    component_key = (
        f"station-options-{st.session_state['route_revision']}-{index}"
    )
    component_state = st.session_state.get(component_key, {})
    return Selection(
        index,
        stop,
        alternatives,
        component_key,
        component_state.get("hovered"),
    )


def _alternatives_for(route, index, stop, alternatives_radius):
    """Alternatives for one stop, from the per-revision cache when possible."""
    cache = st.session_state.setdefault("alternatives_cache", {})
    cache_key = (
        st.session_state["route_revision"],
        station_key(stop),
        alternatives_radius,
    )
    alternatives, rejected = cache.get(cache_key, (None, None))
    if alternatives is not None:
        st.session_state["station_alternative_error"] = None
    else:
        try:
            with st.spinner(
                f"Finding fuel stations within {alternatives_radius:g} km..."
            ):
                rejected = {}
                alternatives = nearby_alternatives(
                    route,
                    index,
                    stop,
                    radius_km=alternatives_radius,
                    rejected=rejected,
                )
        except (
            requests.RequestException,
            ValueError,
            TypeError,
            KeyError,
        ) as error:
            alternatives = []
            st.session_state["station_alternative_error"] = redact_secrets(
                str(error)
            )
        else:
            st.session_state["station_alternative_error"] = None
            cache[cache_key] = (alternatives, rejected)
            while len(cache) > ALTERNATIVES_CACHE_LIMIT:
                cache.pop(next(iter(cache)))

    st.session_state["station_alternatives"] = alternatives
    st.session_state["station_alternative_rejections"] = rejected or {}
    return st.session_state.get("station_alternatives", [])


def render_stop_panel(route, selection, alternatives_radius):
    """The panel under the map for the open stop: back, maps link, alternatives."""
    stop = selection.stop
    if stop is None:
        return

    st.subheader(
        f"Nearby fuel stations within {alternatives_radius:g} km of "
        f"{stop['name']}"
    )
    st.caption("Hover over a station to highlight its location on the map.")
    back_column, maps_column, _ = st.columns([1, 1, 3], gap="small")
    with back_column:
        st.button(
            "← Back to full route",
            key="back-to-route",
            on_click=clear_stop_selection,
            help="Return to the whole route without changing this fuel stop.",
            width="stretch",
        )
    with maps_column:
        st.link_button(
            "Open in Google Maps",
            station_url(stop),
            key="google-maps-link",
            icon=":material/open_in_new:",
            help="Opens this station in Google Maps in a new tab.",
            width="stretch",
        )

    if st.session_state.get("station_alternative_error"):
        st.error(st.session_state["station_alternative_error"])
    elif not selection.alternatives:
        st.info(
            nothing_found_message(
                alternatives_radius,
                st.session_state.get("station_alternative_rejections"),
            )
        )
    else:
        _render_picker(route, selection)


def _options(stations):
    """The picker's view of a station: only what it draws."""
    return [
        {
            "id": station_key(station),
            "name": str(station["name"]),
            "distance_km": float(station["distance_km"]),
            "detour_km": float(station.get("detour_km") or 0.0),
        }
        for station in stations
    ]


def _render_picker(route, selection):
    """Mount the picker and reroute when a station is chosen."""
    result = STATION_OPTIONS_COMPONENT(
        key=selection.component_key,
        data={
            "stations": _options(selection.alternatives),
            "hovered": selection.hovered_id,
        },
        default={"hovered": None},
        on_hovered_change=lambda: None,
        on_selected_change=lambda: None,
    )
    if not result.selected:
        return

    alternative = next(
        (
            station
            for station in selection.alternatives
            if station_key(station) == result.selected
        ),
        None,
    )
    if alternative is None:
        return

    try:
        with st.spinner("Updating route through the selected station..."):
            updated_route = reroute_with_replacement(
                route,
                selection.index,
                alternative,
            )
    except (requests.RequestException, ValueError) as error:
        st.error(
            f"Could not replace this fuel stop: {redact_secrets(str(error))}"
        )
        return

    st.session_state["route"] = updated_route
    bump_route_revision()
    clear_stop_selection()

