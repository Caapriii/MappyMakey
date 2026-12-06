"""What the sheet says about a route, as data rather than Streamlit calls.

The island's bottom sheet (ADR 0013, phase 2) and the Streamlit page have to say
the same thing, so the wording lives here once. Rows are plain dicts:

    {"text": str, "tone": "heading" | "note" | "info" | "warn", "title": str | None}

``tone`` maps to a Streamlit widget and to a sheet style; ``title`` is the bold
heading a warning carries. Order is reading order, top to bottom — the same order
a driver reads, which is why nothing here sorts.
"""

from alternatives import max_fuel_leg_km
from routing import AVOID_MAX_ROUTE_KM


def _row(text, tone="note", title=None):
    return {"text": text, "tone": tone, "title": title}


def _route_position_rows(route):
    rows = []
    if route.get("recalced_km") is not None:
        rows.append(
            _row(
                "Recalculated from your position at route km "
                f"{route['recalced_km']:.0f} — the figures above are what is "
                "left of the trip."
            )
        )
    if route["stops"]:
        stop_kms = ", ".join(f"{stop['km']:.0f}" for stop in route["stops"])
        rows.append(_row(f"stops at km {stop_kms}"))
    if route.get("stops_snapped_for_directions"):
        rows.append(
            _row(
                "Directions follow the road nearest each stop, because a "
                "station sits away from a drivable road."
            )
        )
    if route.get("fuel_plan_unverified"):
        rows.append(
            _row(
                "No fuel stations with an OSM check date were found, so these "
                "stops are unverified — confirm before relying on them."
            )
        )
    return rows


def _incident_rows(route):
    incidents = route.get("incidents") or []
    if not incidents:
        return []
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
    return [_row(line + ".")]


def _detour_rows(route):
    detour = route.get("incident_detour")
    if not detour:
        return []
    rows = []
    avoided = detour["blockages_before"] - detour["blockages_after"]
    if avoided > 0:
        noun = "blockage" if avoided == 1 else "blockages"
        rows.append(
            _row(
                f"Live detour: avoided {avoided} {noun} "
                f"(+{detour['extra_km']:.0f} km, "
                f"+{detour['extra_minutes']:.0f} min)."
            )
        )
    if detour["blockages_after"]:
        noun = "blockage" if detour["blockages_after"] == 1 else "blockages"
        rows.append(
            _row(
                f"{detour['blockages_after']} live {noun} on this route "
                "could not be avoided."
            )
        )
    if detour["skipped_extra_km"]:
        rows.append(
            _row(
                "Kept the direct route: dodging the live blockages would "
                f"add {detour['skipped_extra_km']:.0f} km "
                f"(budget {detour['budget_km']:.0f} km)."
            )
        )
    elif detour["refused"] == "no-gain":
        rows.append(
            _row(
                "Kept the direct route: the live detour would not clear "
                "any extra blockage."
            )
        )
    elif detour["refused"] == "too-long":
        rows.append(
            _row(
                "Kept the direct route: live rerouting is limited to "
                f"{AVOID_MAX_ROUTE_KM:g} km per trip, and this drive is "
                "longer."
            )
        )
    return rows


def _fuel_failure_rows(route):
    failure = route.get("fuel_failure")
    if not failure:
        return []
    rows = [
        _row(
            "No route-relevant fuel station was found within usable range "
            f"after route km {failure['current_km']:.0f}. The highlighted "
            f"route ends near km {failure['range_limit_km']:.0f}.",
            tone="warn",
            title="Fuel gap detected",
        )
    ]
    if failure["nearest_stations"]:
        rows.append(_row("Nearest stations to the fuel-range limit", "heading"))
        rows.extend(
            _row(f"{station['name']} — {station['distance_km']:.1f} km away")
            for station in failure["nearest_stations"]
        )
    else:
        rows.append(_row("Geoapify returned no nearby fuel stations.", "info"))
    return rows


def status_rows(route):
    """Every line the page and the sheet show under the headline, in order."""
    rows = []
    if route.get("plan_pending"):
        # The road is already on the map; say what is still coming.
        rows.append(_row("Checking live traffic and fuel stops…", "info"))
    rows.extend(_route_position_rows(route))
    rows.extend(_incident_rows(route))
    rows.extend(_detour_rows(route))

    if route.get("incidents_error"):
        rows.append(_row(route["incidents_error"], "info"))
    if route.get("incidents_avoid_error"):
        rows.append(
            _row(
                "Couldn't reroute around live incidents; showing the normal "
                "route instead.",
                "warn",
                "Live avoidance unavailable",
            )
        )
    if route.get("fuel_corridor_incomplete"):
        rows.append(
            _row(
                "Part of the fuel-station corridor could not be searched, so a "
                "stop may be missing — plan the route again to retry."
            )
        )
    if route.get("fuel_plan_error"):
        rows.append(
            _row(
                "The route was found, but fuel planning failed: "
                f"{route['fuel_plan_error']}",
                "warn",
                "Fuel planning unavailable",
            )
        )
    if route.get("stop_route_error"):
        rows.append(
            _row(
                "The route could not be recalculated through the planned fuel "
                "stops; the map shows the original route.",
                "warn",
                "Fuel stops not included in directions",
            )
        )
    if route.get("leg_warnings"):
        legs = "; ".join(
            f"km {start_km:.0f} to {end_km:.0f} ({leg_km:.0f} km)"
            for start_km, end_km, leg_km in route["leg_warnings"]
        )
        rows.append(
            _row(
                "These legs exceed the usable range of "
                f"{max_fuel_leg_km(route):.0f} km: {legs}.",
                "warn",
                "Fuel leg exceeds usable range",
            )
        )

    rows.extend(_fuel_failure_rows(route))

    if route.get("station_details_error"):
        rows.append(
            _row(
                route["station_details_error"],
                "warn",
                "Station details unavailable",
            )
        )
    return rows


def trip_headline(route):
    """Distance, time and fuel, as plain text: the sheet's title line."""
    stop_count = len(route["stops"])
    plural = "" if stop_count == 1 else "s"
    stops = f" · {stop_count} fuel stop{plural}" if stop_count else ""
    return (
        f"{route['distance_km']:.0f} km · {route['duration_h']:.1f} h · "
        f"{route['distance_km'] / route['economy']:.0f} L{stops}"
    )


def trip_sheet(route):
    """The sheet's content: headline and rows, all plain data.

    Nothing here needs Streamlit, so it is unit-tested and shipped straight to
    the island in the payload (docs/payload.md).

    There is no hand-off out of the sheet: the app navigates the trip itself
    (ADR 0015), so there is no external directions link to offer.
    """
    if not route:
        return None
    return {
        "title": trip_headline(route),
        "rows": status_rows(route),
    }

