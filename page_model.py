"""The page's payload assembly: route + selection + inputs → the island's JSON.

This is the one place that knows which *view* callables a payload is built with
(the stop card, the incident card, the incident colour and glyph), which is why it
does not belong in :mod:`map_payload` — that module takes callables precisely so it
stays free of the view layer.

It is deliberately free of Streamlit. The two values it used to read from session
state — which stop is open, and the answer to the last suggestion — are arguments.
That is what lets a stub serve the identical bytes over HTTP (ADR 0033), and it is
the seam an APK would call.
"""

import plan_inputs
import sheet_model
from incident_text import TIER_EXACT
from incident_view import incident_color, incident_icon, incident_popup_html
from map_payload import build_payload
from station_view import station_popup_html


def build_map_payload(
    route,
    selection,
    inputs,
    frame_px,
    plan_error=None,
    selected_stop_id=None,
    suggestion=None,
    suggestions=None,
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
        selected_stop_id=selected_stop_id,
        hovered_alternative_id=selection.hovered_id,
        alternatives_radius_km=(
            inputs.alternatives_radius if stop is not None else None
        ),
        radius_center=stop,
        sheet=sheet_model.trip_sheet(route),
        plan=plan_inputs.plan_payload(
            inputs, error=plan_error, suggestions=suggestions
        ),
        # The answer to the last suggestion, if there is one: the island shows it
        # and then forgets it, because `seq` is what it matches on.
        suggestion=suggestion,
        frame_px=frame_px,
    )
