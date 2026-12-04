"""What the page says about a planned route: headline, traffic, warnings.

Rendered top to bottom in the order a driver reads it, which is why the helpers
are called in a fixed sequence rather than branching around each other.
"""

import streamlit as st

from alternatives import max_fuel_leg_km
from links import MAX_TRIP_WAYPOINTS, trip_url
from routing import AVOID_MAX_ROUTE_KM


def render_route_summary(route):
    """Everything the route is worth saying, in reading order."""
    _render_headline(route)
    _render_incident_lines(route)
    _render_detour_lines(route)
    _render_warnings(route)
    if route.get("station_details_error"):
        st.warning(
            route["station_details_error"],
            title="Station details unavailable",
        )


def _render_headline(route):
    """The maps link, the one-line summary, and the caveats that qualify it."""
    if len(route["stops"]) <= MAX_TRIP_WAYPOINTS:
        st.link_button(
            "Import route to Google Maps",
            trip_url(route["start"], route["stops"], route["end"]),
            key="trip-maps-link",
            icon=":material/open_in_new:",
            help="Opens the whole trip, fuel stops included, in Google Maps.",
            width="stretch",
        )

    stop_count = len(route["stops"])
    summary = (
        f"**{route['distance_km']:.0f} km** · "
        f"{route['duration_h']:.1f} h · "
        f"{route['distance_km'] / route['economy']:.0f} L"
    )
    if stop_count:
        plural = "" if stop_count == 1 else "s"
        summary += f" · {stop_count} fuel stop{plural}"
    st.markdown(summary)

    if route.get("recalced_km") is not None:
        st.caption(
            "Recalculated from your position at route km "
            f"{route['recalced_km']:.0f} — the figures above are what is "
            "left of the trip."
        )
    if stop_count:
        stop_kms = ", ".join(f"{stop['km']:.0f}" for stop in route["stops"])
        st.caption(f"stops at km {stop_kms}")
    if route.get("stops_snapped_for_directions"):
        st.caption(
            "Directions follow the road nearest each stop, because a "
            "station sits away from a drivable road."
        )
    if route.get("fuel_plan_unverified"):
        st.caption(
            "No fuel stations with an OSM check date were found, so these "
            "stops are unverified — confirm before relying on them."
        )


def _render_incident_lines(route):
    """How many incidents are near the route, and how well we know them."""
    incidents = route.get("incidents") or []
    if not incidents:
        return
    approximate = sum(1 for item in incidents if item.get("approx"))
    confirmed = sum(1 for item in incidents if item.get("verified"))
    dual = sum(1 for item in incidents if len(item.get("sources") or []) > 1)
    noun = "incident" if len(incidents) == 1 else "incidents"
    line = f"{len(incidents)} live traffic {noun} on or near this route"
    if approximate:
        line += f" ({approximate} placed approximately)"
    if confirmed:
        line += f" — {confirmed} confirmed"
    if dual:
        line += f", {dual} reported by both sources"
    st.caption(line + ".")


def _render_detour_lines(route):
    """What the live reroute did: avoided, still blocked, or refused and why."""
    detour = route.get("incident_detour")
    if not detour:
        return
    avoided = detour["blockages_before"] - detour["blockages_after"]
    if avoided > 0:
        noun = "blockage" if avoided == 1 else "blockages"
        st.caption(
            f"Live detour: avoided {avoided} {noun} "
            f"(+{detour['extra_km']:.0f} km, "
            f"+{detour['extra_minutes']:.0f} min)."
        )
    if detour["blockages_after"]:
        noun = "blockage" if detour["blockages_after"] == 1 else "blockages"
        st.caption(
            f"{detour['blockages_after']} live {noun} on this route "
            "could not be avoided."
        )
    if detour["skipped_extra_km"]:
        st.caption(
            "Kept the direct route: dodging the live blockages would "
            f"add {detour['skipped_extra_km']:.0f} km "
            f"(budget {detour['budget_km']:.0f} km)."
        )
    elif detour["refused"] == "no-gain":
        st.caption(
            "Kept the direct route: the live detour would not clear "
            "any extra blockage."
        )
    elif detour["refused"] == "too-long":
        st.caption(
            "Kept the direct route: live rerouting is limited to "
            f"{AVOID_MAX_ROUTE_KM:g} km per trip, and this drive is "
            "longer."
        )


def _render_warnings(route):
    """Everything that went wrong or nearly did, in decreasing severity."""
    if route.get("incidents_error"):
        st.info(route["incidents_error"])
    if route.get("incidents_avoid_error"):
        st.warning(
            "Couldn't reroute around live incidents; showing the normal "
            "route instead.",
            title="Live avoidance unavailable",
        )
    if route.get("fuel_corridor_incomplete"):
        st.caption(
            "Part of the fuel-station corridor could not be searched, so a "
            "stop may be missing — plan the route again to retry."
        )
    if route.get("fuel_plan_error"):
        st.warning(
            "The route was found, but fuel planning failed: "
            f"{route['fuel_plan_error']}",
            title="Fuel planning unavailable",
        )
    if route.get("stop_route_error"):
        st.warning(
            "The route could not be recalculated through the planned fuel "
            "stops; the map shows the original route.",
            title="Fuel stops not included in directions",
        )
    if route.get("leg_warnings"):
        legs = "; ".join(
            f"km {start_km:.0f} to {end_km:.0f} ({leg_km:.0f} km)"
            for start_km, end_km, leg_km in route["leg_warnings"]
        )
        st.warning(
            f"These legs exceed the usable range of "
            f"{max_fuel_leg_km(route):.0f} km: {legs}.",
            title="Fuel leg exceeds usable range",
        )
    if route.get("fuel_failure"):
        _render_fuel_failure(route)


def _render_fuel_failure(route):
    """The one failure worth naming stations for: a gap beyond usable range."""
    failure = route["fuel_failure"]
    st.warning(
        f"No route-relevant fuel station was found within usable range "
        f"after route km {failure['current_km']:.0f}. The highlighted "
        f"route ends near km {failure['range_limit_km']:.0f}.",
        title="Fuel gap detected",
    )
    if failure["nearest_stations"]:
        st.write("Nearest stations to the fuel-range limit")
        for station in failure["nearest_stations"]:
            st.caption(
                f"{station['name']} — "
                f"{station['distance_km']:.1f} km away"
            )
    else:
        st.info("Geoapify returned no nearby fuel stations.")

