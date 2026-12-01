from html import escape
import math

import streamlit as st
import folium
import requests
from streamlit_folium import st_folium
from routing import (
    AVOID_MAX_ROUTE_KM,
    RoutePointUnreachable,
    geocode,
    get_route,
    redact_secrets,
)
from Garages import (
    cumulative_km,
    get_fuel_station_details,
    haversine_km,
    nearest_route_position,
    plan_fuel_stops,
    stations_along_route,
)
from alternatives import (
    ALT_MAX_DETOUR_KM,
    ALT_RADIUS_CHOICES,
    ALT_RADIUS_KM,
    max_fuel_leg_km,
    nearby_alternatives,
    reroute_with_replacement,
    route_legs,
    snap_stops_to_route,
    station_key,
)
from links import MAX_TRIP_WAYPOINTS, station_url, trip_url
from incidents import (
    INCIDENT_AVOID_EXTRA_FRACTION,
    INCIDENT_AVOID_MAX_EXTRA_KM,
    TIER_EXACT,
    avoid_blockages,
    fetch_incidents,
    place_incidents,
    recent_incidents,
)

st.set_page_config(
    page_title="MappyMakey",
    layout="wide",
    initial_sidebar_state="expanded",
)
st.session_state.setdefault("route_revision", 0)
st.session_state.setdefault("selected_route_stop_id", None)
st.session_state.setdefault("last_route_marker_click_count", None)

DAY_SECONDS = 24 * 3600

ECONOMY_UNITS = ("km/L", "L/100km")
DEFAULT_KM_PER_L = 12.0
MIN_KM_PER_L = 2.0
MAX_KM_PER_L = 40.0

# Live traffic incidents.
INCIDENT_CORRIDOR_KM = 10.0
INCIDENT_FRESH_MINUTES = 120
INCIDENT_COLORS = {
    "closure": "#b71c1c",
    "fatal_crash": "#b71c1c",
    "crash": "#e65100",
    "accident": "#e65100",
    "protest": "#6a1b9a",
    "hazard": "#f9a825",
    "roadworks": "#455a64",
    "traffic": "#1565c0",
}

# Google-branded styling for the single link button in the stop panel. Scoped
# to its widget key so no other element is affected.
GOOGLE_MAPS_BUTTON_CSS = """
<style>
div[class*="-maps-link"] a[data-testid="stLinkButton"],
div[class*="_maps_link"] a[data-testid="stLinkButton"] {
    background:
        linear-gradient(#4285F4, #4285F4) padding-box,
        linear-gradient(
            90deg,
            #4285F4 0 25%,
            #EA4335 25% 50%,
            #FBBC05 50% 75%,
            #34A853 75% 100%
        ) border-box !important;
    border: 2px solid transparent !important;
    font-weight: 600;
}
div[class*="-maps-link"] a[data-testid="stLinkButton"],
div[class*="-maps-link"] a[data-testid="stLinkButton"] *,
div[class*="_maps_link"] a[data-testid="stLinkButton"],
div[class*="_maps_link"] a[data-testid="stLinkButton"] * {
    color: #FFFFFF !important;
}
div[class*="-maps-link"] a[data-testid="stLinkButton"]:hover,
div[class*="_maps_link"] a[data-testid="stLinkButton"]:hover {
    background:
        linear-gradient(#3367D6, #3367D6) padding-box,
        linear-gradient(
            90deg,
            #4285F4 0 25%,
            #EA4335 25% 50%,
            #FBBC05 50% 75%,
            #34A853 75% 100%
        ) border-box !important;
}
</style>
"""
st.markdown(GOOGLE_MAPS_BUTTON_CSS, unsafe_allow_html=True)


@st.cache_data(ttl=7 * DAY_SECONDS, max_entries=512, show_spinner=False)
def _cached_geocode(place):
    """Place names resolve to the same point; reuse across runs and sessions."""
    return geocode(place)


@st.cache_data(ttl=DAY_SECONDS, max_entries=256, show_spinner=False)
def _cached_route(start, end, waypoints=(), avoid=None):
    """Directions are keyed by the ordered waypoint list and avoid polygons."""
    return get_route(start, end, waypoints=list(waypoints), avoid_polygons=avoid)


@st.cache_data(ttl=DAY_SECONDS, max_entries=16, show_spinner=False)
def _cached_stations(points):
    """Corridor station list per route, so tank/economy tweaks cost nothing.

    Returns the stations plus whether the corridor search had to skip a chunk.
    """
    debug = {}
    stations = stations_along_route(points, debug=debug)
    return stations, bool(debug.get("chunk_errors"))


def _corridor_stations(points):
    """Corridor stations, retrying on the next run when the search was thin."""
    stations, incomplete = _cached_stations(points)
    if incomplete:
        # Never serve a half-searched corridor from cache for a whole day.
        _cached_stations.clear()
    return stations, incomplete


@st.cache_data(ttl=DAY_SECONDS, max_entries=1024, show_spinner=False)
def _cached_station_details(station):
    """Tags and amenities are per station, so reuse them across plans."""
    return get_fuel_station_details([station])[0]


@st.cache_data(ttl=2 * 60, max_entries=4, show_spinner=False)
def _cached_incidents():
    """Incidents change by the minute, so this cache is deliberately short."""
    return fetch_incidents()


def _known_osm_value(value):
    if value is None or value == "":
        return None
    return {"yes": "Yes", "no": "No"}.get(str(value).lower(), str(value))


def _station_popup_html(station, location_text):
    title = escape(str(station["name"]))
    aliases = [
        str(name)
        for name in (station.get("merged_names") or [])
        if str(name).casefold() != str(station["name"]).casefold()
    ]
    if aliases:
        title += f" ({escape(', '.join(aliases))})"
    rows = [
        f"<strong>{title}</strong>",
        escape(location_text),
    ]
    details = station.get("osm")
    if not details:
        return "<br>".join(rows)

    detail_rows = []
    fuel_types = [
        fuel
        for fuel in details.get("fuel_types", [])
        if fuel.get("name") and fuel.get("value") not in (None, "")
    ]
    if fuel_types:
        values = []
        for fuel in fuel_types:
            value = _known_osm_value(fuel["value"])
            values.append(
                str(fuel["name"])
                if value == "Yes"
                else f"{fuel['name']}: {value}"
            )
        detail_rows.append(
            f"<strong>Fuel:</strong> {escape(', '.join(values))}"
        )

    for label, key in (
        ("Toilets", "toilets"),
        ("Toilet fee", "toilets_fee"),
        ("Car wash", "car_wash"),
        ("Shop", "shop"),
    ):
        value = _known_osm_value(details.get(key))
        if value is not None:
            detail_rows.append(
                f"<strong>{escape(label)}:</strong> {escape(value)}"
            )

    for title, key in (
        ("Nearby food and convenience", "nearby_food"),
        ("Nearby toilets", "nearby_toilets"),
        ("Nearby car washes", "nearby_car_washes"),
    ):
        features = details.get(key, [])
        if not features:
            continue

        items = []
        for feature in features:
            category = str(feature.get("category") or "")
            name = str(feature.get("name") or "")
            if not category and not name:
                continue
            description = (
                category or name
                if not name or name.casefold() == category.casefold()
                else f"{category}: {name}" if category else name
            )
            fee = _known_osm_value(feature.get("fee"))
            if fee is not None:
                description += f" — fee: {fee}"
            items.append(f"<li>{escape(description)}</li>")
        if items:
            detail_rows.append(
                f"<strong>{escape(title)}</strong><ul>{''.join(items)}</ul>"
            )

    if detail_rows:
        rows.extend(("<hr>", *detail_rows))
    return "<br>".join(rows)


def _station_tooltip(station, location_text):
    """Hover card for a station; clicks are reserved for the alternatives."""
    return folium.Tooltip(
        _station_popup_html(station, location_text),
        sticky=False,
        style=(
            "max-width: 320px; white-space: normal; "
            "font-size: 0.85rem; line-height: 1.3;"
        ),
    )


def _endpoint_icon(color):
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="42" '
        'viewBox="0 0 32 42" aria-hidden="true">'
        f'<path d="M16 1C7.7 1 1 7.7 1 16c0 11 15 25 15 25s15-14 15-25C31 7.7 24.3 1 16 1Z" '
        f'fill="{color}" stroke="#fff" stroke-width="2"/>'
        '<circle cx="16" cy="16" r="5" fill="#fff"/>'
        '</svg>'
    )
    return folium.DivIcon(
        html=svg,
        icon_size=(32, 42),
        icon_anchor=(16, 41),
        class_name="endpoint-pin",
    )


_STATION_OPTIONS_COMPONENT = st.components.v2.component(
    "mappymakey_station_options",
    html='<div class="station-options" aria-label="Nearby fuel stations"></div>',
    css="""
        .station-options {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
            gap: 0.5rem;
            max-height: 128px;
            overflow-y: auto;
            padding: 1px;
        }

        .station-option {
            display: flex;
            align-items: center;
            gap: 0.65rem;
            width: 100%;
            min-height: 48px;
            padding: 0.5rem 0.75rem;
            border: 1px solid var(--st-border-color, #d6d6d8);
            border-radius: 0.5rem;
            color: var(--st-text-color, #31333f);
            background: var(--st-secondary-background-color, #f0f2f6);
            text-align: left;
            cursor: pointer;
        }

        .station-option:hover,
        .station-option:focus-visible,
        .station-option[data-hovered="true"] {
            border-color: var(--st-primary-color, #ff4b4b);
            box-shadow: 0 0 0 1px var(--st-primary-color, #ff4b4b);
            outline: none;
        }

        .station-option__marker {
            width: 0.8rem;
            height: 0.8rem;
            flex: 0 0 auto;
            border-radius: 50%;
            background: #3388ff;
        }

        .station-option[data-hovered="true"] .station-option__marker {
            background: #ff7800;
        }

        .station-option__details {
            display: flex;
            flex-direction: column;
            min-width: 0;
        }

        .station-option__name {
            overflow: hidden;
            font-weight: 600;
            text-overflow: ellipsis;
            white-space: nowrap;
        }

        .station-option__distance {
            color: var(--st-secondary-text-color, #6b7280);
            font-size: 0.8rem;
        }
    """,
    js="""
        const instances = new WeakMap()

        export default function (component) {
            const { data, parentElement, setStateValue, setTriggerValue } = component
            const root = parentElement.querySelector(".station-options")
            if (!root) return

            let instance = instances.get(root)
            if (!instance) {
                instance = { buttons: new Map(), signature: null, hovered: null }
                const getButton = target => (
                    target instanceof Element
                        ? target.closest("button[data-station-id]")
                        : null
                )

                instance.onPointerOver = event => {
                    const button = getButton(event.target)
                    if (!button || !root.contains(button)) return
                    const stationId = button.dataset.stationId
                    if (instance.hovered !== stationId) {
                        instance.hovered = stationId
                        setStateValue("hovered", stationId)
                    }
                }

                instance.onPointerOut = event => {
                    const button = getButton(event.target)
                    if (!button || !root.contains(button)) return
                    const nextButton = getButton(event.relatedTarget)
                    if (!nextButton || !root.contains(nextButton)) {
                        instance.hovered = null
                        setStateValue("hovered", null)
                    }
                }

                instance.onClick = event => {
                    const button = getButton(event.target)
                    if (button && root.contains(button)) {
                        setTriggerValue("selected", button.dataset.stationId)
                    }
                }

                root.addEventListener("pointerover", instance.onPointerOver)
                root.addEventListener("pointerout", instance.onPointerOut)
                root.addEventListener("click", instance.onClick)
                instances.set(root, instance)
            }

            const stations = Array.isArray(data?.stations) ? data.stations : []
            const signature = JSON.stringify(stations)
            if (instance.signature !== signature) {
                root.replaceChildren()
                instance.buttons.clear()
                for (const station of stations) {
                    const button = document.createElement("button")
                    button.type = "button"
                    button.className = "station-option"
                    button.dataset.stationId = station.id
                    button.setAttribute(
                        "aria-label",
                        `Replace with ${station.name}, ${station.distance_km.toFixed(1)} km away`,
                    )

                    const marker = document.createElement("span")
                    marker.className = "station-option__marker"
                    marker.setAttribute("aria-hidden", "true")
                    const details = document.createElement("span")
                    details.className = "station-option__details"
                    const name = document.createElement("span")
                    name.className = "station-option__name"
                    name.textContent = station.name
                    const distance = document.createElement("span")
                    distance.className = "station-option__distance"
                    const detour = Number(station.detour_km ?? 0)
                    distance.textContent = detour >= 0.1
                        ? `${station.distance_km.toFixed(1)} km away · +${detour.toFixed(1)} km detour`
                        : `${station.distance_km.toFixed(1)} km away`
                    details.append(name, distance)
                    button.append(marker, details)
                    root.appendChild(button)
                    instance.buttons.set(station.id, button)
                }
                instance.signature = signature
            }

            const hovered = data?.hovered ?? null
            if (hovered && !instance.buttons.has(hovered)) {
                instance.hovered = null
                setStateValue("hovered", null)
            }
            for (const [stationId, button] of instance.buttons) {
                button.dataset.hovered = String(stationId === hovered)
            }

            return () => {
                root.removeEventListener("pointerover", instance.onPointerOver)
                root.removeEventListener("pointerout", instance.onPointerOut)
                root.removeEventListener("click", instance.onClick)
                instances.delete(root)
            }
        }
    """,
)


def _clicked_route_stop(route, clicked):
    if not clicked or not route["stops"]:
        return None

    clicked_point = (float(clicked["lat"]), float(clicked["lng"]))
    closest = min(
        route["stops"],
        key=lambda stop: haversine_km(
            clicked_point,
            (stop["lat"], stop["lon"]),
        ),
    )
    if haversine_km(
        clicked_point,
        (closest["lat"], closest["lon"]),
    ) > 0.05:
        return None
    return closest


def _nothing_found_message(radius_km, rejected):
    """Explain why no alternative survived instead of a blanket message."""
    rejected = rejected or {}
    reasons = []
    if rejected.get("leg"):
        reasons.append(f"{rejected['leg']} would break a fuel leg")
    if rejected.get("detour"):
        reasons.append(
            f"{rejected['detour']} add a detour over {ALT_MAX_DETOUR_KM:g} km"
        )
    if rejected.get("duplicate"):
        reasons.append(f"{rejected['duplicate']} duplicate the selected station")
    if not reasons:
        return f"No other fuel stations within {radius_km:g} km were found."
    return (
        f"No usable alternatives within {radius_km:g} km — "
        f"{'; '.join(reasons)}."
    )


def _unreachable_point_message(error, point_names):
    """Name the place ORS could not join to a drivable road."""
    index = getattr(error, "coordinate_index", None)
    if index is not None and 0 <= index < len(point_names):
        target = f"'{point_names[index]}'"
    else:
        target = "one of your places"
    return (
        f"Couldn't find a drivable road near {target}. "
        "Try a nearby town or a street address."
    )


def _alternative_label(station):
    """Tooltip text: name, distance from the stop, and extra detour."""
    label = f"{station['name']} · {station['distance_km']:.1f} km away"
    detour_km = station.get("detour_km") or 0.0
    if detour_km >= 0.1:
        label += f" · +{detour_km:.1f} km detour"
    return label


def _clear_stop_selection():
    """Drop the selected stop so the map returns to the full route view."""
    st.session_state["selected_route_stop_id"] = None
    st.session_state["station_alternatives"] = []
    st.session_state["station_alternative_error"] = None


def _incident_color(incident):
    return INCIDENT_COLORS.get(incident.get("category"), "#607d8b")


def _incident_summary(incident):
    road = incident.get("road") or incident.get("region") or "Unknown road"
    label = str(incident.get("category") or "incident").replace("_", " ").title()
    suffix = " (approx.)" if incident.get("approx") else ""
    return f"{label} · {road}{suffix}"


def _incident_popup_html(incident):
    rows = [f"<strong>{escape(_incident_summary(incident))}</strong>"]
    if incident.get("content"):
        rows.append(escape(incident["content"]))
    if incident.get("timestamp"):
        rows.append(escape(incident["timestamp"]))
    return "<br>".join(rows)


def _with_live_incidents(route, start, end, show, avoid):
    """Attach live incidents to the route and, if asked, route around them.

    With ``avoid`` the route is rebuilt around the blockages on the road it
    actually takes, keeping the detour only when it stays inside the detour
    budget, so traffic can improve the plan but never blow it up.
    """
    route["incidents"] = []
    if not (show or avoid):
        return route
    try:
        recent = recent_incidents(_cached_incidents(), minutes=INCIDENT_FRESH_MINUTES)
    except (requests.RequestException, ValueError):
        route["incidents_error"] = "Live traffic feed is unavailable right now."
        return route
    if not recent:
        return route

    if not avoid:
        try:
            route["incidents"] = place_incidents(
                recent,
                route["points"],
                route.get("steps") or [],
                corridor_km=INCIDENT_CORRIDOR_KM,
                geocoder=_cached_geocode,
            )
        except Exception:
            route["incidents_error"] = "Live incidents could not be placed."
        return route

    try:
        planned, incidents, result = avoid_blockages(
            route,
            recent,
            lambda polygons: _cached_route(start, end, avoid=polygons),
            corridor_km=INCIDENT_CORRIDOR_KM,
            geocoder=_cached_geocode,
            max_route_km=AVOID_MAX_ROUTE_KM,
        )
    except Exception:
        route["incidents_error"] = "Live incidents could not be placed."
        return route

    planned["incidents"] = incidents
    if result is None:
        return planned
    planned["incident_detour"] = result
    if result["polygons"]:
        planned["avoid_polygons"] = result["polygons"]
    if result["error"]:
        planned["incidents_avoid_error"] = redact_secrets(str(result["error"]))
    if planned is not route:
        planned["start"] = start
        planned["end"] = end
    return planned


with st.sidebar:
    with st.container(border=True):
        st.subheader("Plan your trip")
        start = st.text_input("Start", placeholder="e.g. Pretoria")
        destination = st.text_input("Destination", placeholder="e.g. Underberg")
        tank_size = st.number_input("Fuel tank size (L)", min_value=10, max_value=200, value=60, step=5)
        economy_unit = st.radio(
            "Fuel economy unit",
            ECONOMY_UNITS,
            index=0,
            horizontal=True,
            key="economy-unit",
        )
        previous_unit = st.session_state.get("economy-unit-seen")
        if previous_unit is not None and previous_unit != economy_unit:
            # Start the new unit from the converted value, not the stale number.
            st.session_state.pop("economy-value", None)
        st.session_state["economy-unit-seen"] = economy_unit

        stored_km_per_l = st.session_state.get(
            "economy-km-per-l",
            DEFAULT_KM_PER_L,
        )
        if economy_unit == "km/L":
            entered_economy = st.number_input(
                "Projected economy (km/L)",
                min_value=MIN_KM_PER_L,
                max_value=MAX_KM_PER_L,
                value=float(stored_km_per_l),
                step=0.5,
                key="economy-value",
            )
            economy_km_per_l = entered_economy
            st.caption(f"≈ {100 / economy_km_per_l:.1f} L/100km")
        else:
            entered_economy = st.number_input(
                "Projected economy (L/100km)",
                min_value=100 / MAX_KM_PER_L,
                max_value=100 / MIN_KM_PER_L,
                value=100 / float(stored_km_per_l),
                step=0.1,
                key="economy-value",
            )
            economy_km_per_l = 100 / entered_economy
            st.caption(f"≈ {economy_km_per_l:.1f} km/L")
        st.session_state["economy-km-per-l"] = economy_km_per_l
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
                "Route around live closures and crashes that have a known or "
                "approximate location, and re-check the detour for new "
                "blockages. A detour is only taken while it costs "
                f"{INCIDENT_AVOID_EXTRA_FRACTION:.0%} of the trip or less "
                f"(capped at {INCIDENT_AVOID_MAX_EXTRA_KM:g} km), so it may "
                "still lengthen the drive."
            ),
        )
        plan = st.button("Plan route")
    st.info(
        f"Range on a full tank: about {tank_size * economy_km_per_l:.0f} km"
    )

# Runs only when the button is clicked
if plan:
    if not start or not destination:
        st.error("Please enter both a start and a destination.")
    else:
        try:
            a = _cached_geocode(start)
            b = _cached_geocode(destination)
            if a is None or b is None:
                st.error("Couldn't find one of those places. Try a simpler name.")
            else:
                route = _cached_route(a, b)
                route["start"] = a
                route["end"] = b
                route = _with_live_incidents(
                    route,
                    a,
                    b,
                    show_incidents,
                    avoid_blocked,
                )
                route["tank_size"] = tank_size
                route["economy"] = economy_km_per_l
                route["fuel_corridor_incomplete"] = False
                try:
                    stations, corridor_incomplete = _corridor_stations(
                        route["points"]
                    )
                    fuel_plan = plan_fuel_stops(
                        route["points"],
                        tank_size * economy_km_per_l,
                        stations=stations,
                    )
                except requests.Timeout:
                    # Retries and partial corridors live in Garages, so this
                    # only fires when Geoapify never answered at all.
                    route["stops"] = []
                    route["fuel_plan_error"] = (
                        "Geoapify did not respond in time while searching for "
                        "fuel stations along this route. The route itself is "
                        "fine — plan again to retry."
                    )
                except (requests.RequestException, ValueError) as e:
                    route["stops"] = []
                    route["fuel_plan_error"] = redact_secrets(str(e))
                else:
                    route["stops"] = fuel_plan["stops"]
                    route["fuel_failure"] = fuel_plan["failure"]
                    route["fuel_plan_unverified"] = fuel_plan.get(
                        "unverified_stations",
                        False,
                    )
                    route["fuel_corridor_incomplete"] = corridor_incomplete
                if route["stops"]:
                    waypoints = tuple(
                        (stop["lat"], stop["lon"]) for stop in route["stops"]
                    )
                    routed_trip = None
                    snapped_stops = False
                    try:
                        routed_trip = _cached_route(
                            a,
                            b,
                            waypoints,
                            avoid=route.get("avoid_polygons"),
                        )
                    except RoutePointUnreachable:
                        try:
                            routed_trip = _cached_route(
                                a,
                                b,
                                tuple(
                                    snap_stops_to_route(
                                        route["points"],
                                        route["stops"],
                                    )
                                ),
                                avoid=route.get("avoid_polygons"),
                            )
                        except (requests.RequestException, ValueError) as e:
                            route["stop_route_error"] = redact_secrets(str(e))
                        else:
                            snapped_stops = True
                    except (requests.RequestException, ValueError) as e:
                        route["stop_route_error"] = redact_secrets(str(e))
                    if routed_trip is not None:
                        route.update(routed_trip)
                        route["start"] = a
                        route["end"] = b
                        if snapped_stops:
                            route["stops_snapped_for_directions"] = True
                        route_distances = cumulative_km(route["points"])
                        for stop in route["stops"]:
                            stop["km"], _ = nearest_route_position(
                                (stop["lat"], stop["lon"]),
                                route["points"],
                                route_distances,
                            )
                        max_leg_km = max_fuel_leg_km(route)
                        route["leg_warnings"] = [
                            leg
                            for leg in route_legs(
                                route["stops"],
                                route["distance_km"],
                            )
                            if leg[2] > max_leg_km
                        ]
                osm_stations = [
                    *route["stops"],
                    *(route.get("fuel_failure") or {}).get("nearest_stations", []),
                ]
                if osm_stations:
                    try:
                        for station in osm_stations:
                            station["osm"] = _cached_station_details(station)
                    except (requests.RequestException, ValueError) as e:
                        route["station_details_error"] = redact_secrets(str(e))
                st.session_state["route"] = route  # remember it between re-runs
                st.session_state["route_revision"] += 1
                st.session_state["selected_route_stop_id"] = None
                st.session_state["last_route_marker_click_count"] = None
                st.session_state["station_alternatives"] = []
                st.session_state["station_alternative_error"] = None
        except RoutePointUnreachable as error:
            st.error(_unreachable_point_message(error, [start, destination]))
        except Exception as e:
            st.error(f"Something went wrong: {redact_secrets(str(e))}")

route = st.session_state.get("route")


if route:
    with st.sidebar:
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
        incidents = route.get("incidents") or []
        if incidents:
            approximate = sum(1 for item in incidents if item.get("approx"))
            noun = "incident" if len(incidents) == 1 else "incidents"
            line = f"{len(incidents)} live traffic {noun} on or near this route"
            if approximate:
                line += f" ({approximate} placed approximately)"
            st.caption(line + ".")
        detour = route.get("incident_detour")
        if detour:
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
                f"The route was found, but fuel planning failed: "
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
if route and route.get("station_details_error"):
    st.warning(
        route["station_details_error"],
        title="Station details unavailable",
    )

selected_route_stop_id = st.session_state.get("selected_route_stop_id")
selected_stop_index = None
selected_stop = None
alternatives = []
if route and selected_route_stop_id:
    selected_stop_index = next(
        (
            index
            for index, stop in enumerate(route["stops"])
            if station_key(stop) == selected_route_stop_id
        ),
        None,
    )
    if selected_stop_index is not None:
        selected_stop = route["stops"][selected_stop_index]
        alternatives_cache = st.session_state.setdefault(
            "alternatives_cache",
            {},
        )
        cache_key = (
            st.session_state["route_revision"],
            selected_route_stop_id,
            alternatives_radius,
        )
        alternatives, rejected = alternatives_cache.get(cache_key, (None, None))
        if alternatives is None:
            try:
                with st.spinner(
                    f"Finding fuel stations within "
                    f"{alternatives_radius:g} km..."
                ):
                    rejected = {}
                    alternatives = nearby_alternatives(
                        route,
                        selected_stop_index,
                        selected_stop,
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
                alternatives_cache[cache_key] = (alternatives, rejected)
                while len(alternatives_cache) > 20:
                    alternatives_cache.pop(next(iter(alternatives_cache)))
        else:
            st.session_state["station_alternative_error"] = None
        st.session_state["station_alternatives"] = alternatives
        st.session_state["station_alternative_rejections"] = rejected or {}
        alternatives = st.session_state.get("station_alternatives", [])

alternative_component_key = None
hovered_alternative_id = None
if selected_stop_index is not None:
    alternative_component_key = (
        f"station-options-{st.session_state['route_revision']}-"
        f"{selected_stop_index}"
    )
    component_state = st.session_state.get(alternative_component_key, {})
    hovered_alternative_id = component_state.get("hovered")

m = folium.Map(location=[-29.0, 25.0], zoom_start=6)
if route:
    folium.Marker(
        route["start"],
        tooltip="Start",
        icon=_endpoint_icon("#22863a"),
    ).add_to(m)
    folium.Marker(
        route["end"],
        tooltip="Destination",
        icon=_endpoint_icon("#c62828"),
    ).add_to(m)
    if route.get("fuel_failure"):
        failure = route["fuel_failure"]
        folium.PolyLine(
            route["points"],
            color="gray",
            dash_array="8, 8",
            opacity=0.6,
            weight=3,
            tooltip="Route beyond the available fuel range",
        ).add_to(m)
        folium.PolyLine(
            failure["reachable_points"],
            color="blue",
            weight=5,
            tooltip="Route within the available fuel range",
        ).add_to(m)
        folium.Marker(
            failure["point"],
            tooltip=f"Usable fuel range ends near km {failure['range_limit_km']:.0f}",
            icon=folium.Icon(color="orange", icon="info-sign", prefix="glyphicon"),
        ).add_to(m)
        for station in failure["nearest_stations"]:
            folium.Marker(
                [station["lat"], station["lon"]],
                tooltip=_station_tooltip(
                    station,
                    f"{station['distance_km']:.1f} km from the fuel-range limit",
                ),
                icon=folium.Icon(color="orange", icon="tint", prefix="fa"),
            ).add_to(m)
    else:
        folium.PolyLine(route["points"], weight=5).add_to(m)
    for stop in route["stops"]:
        folium.Marker(
            [stop["lat"], stop["lon"]],
            tooltip=_station_tooltip(stop, f"Route km {stop['km']:.1f}"),
            icon=folium.Icon(color="red", icon="tint", prefix="fa"),
        ).add_to(m)
    if show_incidents:
        for incident in route.get("incidents") or []:
            if incident.get("lat") is None or incident.get("lon") is None:
                continue
            color = _incident_color(incident)
            folium.CircleMarker(
                [incident["lat"], incident["lon"]],
                radius=8,
                color=color,
                weight=2,
                dash_array=None
                if incident.get("tier") == TIER_EXACT
                else "4, 3",
                fill=True,
                fill_color=color,
                fill_opacity=0.75,
                tooltip=escape(_incident_summary(incident)),
                popup=folium.Popup(
                    _incident_popup_html(incident),
                    max_width=320,
                ),
            ).add_to(m)

if selected_stop is not None:
    station_lat = float(selected_stop["lat"])
    station_lon = float(selected_stop["lon"])
    folium.Circle(
        [station_lat, station_lon],
        radius=alternatives_radius * 1000,
        color="#596579",
        dash_array="5, 6",
        fill=False,
        tooltip=f"{alternatives_radius:g} km search radius",
    ).add_to(m)

    for alternative in alternatives:
        is_hovered = station_key(alternative) == hovered_alternative_id
        marker_color = "#ff7800" if is_hovered else "#3388ff"
        folium.CircleMarker(
            [alternative["lat"], alternative["lon"]],
            radius=9 if is_hovered else 7,
            color=marker_color,
            fill=True,
            fill_color=marker_color,
            fill_opacity=0.9,
            weight=3 if is_hovered else 2,
            tooltip=escape(_alternative_label(alternative)),
            popup=folium.Popup(
                _station_popup_html(
                    alternative,
                    f"{alternative['distance_km']:.1f} km from "
                    f"{selected_stop['name']}",
                ),
                max_width=350,
            ),
        ).add_to(m)

    view_km = alternatives_radius * 1.15
    latitude_delta = view_km / 111.32
    longitude_delta = view_km / (
        111.32 * max(abs(math.cos(math.radians(station_lat))), 0.01)
    )
    m.fit_bounds(
        [
            [station_lat - latitude_delta, station_lon - longitude_delta],
            [station_lat + latitude_delta, station_lon + longitude_delta],
        ]
    )
elif route:
    m.fit_bounds(route["points"])

map_height = 450 if selected_stop is not None else 650
map_state = st_folium(
    m,
    key=f"route-map-{st.session_state['route_revision']}",
    width=None,
    height=map_height,
    returned_objects=["last_object_clicked", "last_object_clicked_count"],
    use_container_width=True,
)

if route:
    click_count = map_state.get("last_object_clicked_count")
    if (
        click_count is not None
        and click_count != st.session_state["last_route_marker_click_count"]
    ):
        st.session_state["last_route_marker_click_count"] = click_count
        clicked_stop = _clicked_route_stop(
            route,
            map_state.get("last_object_clicked"),
        )
        if clicked_stop is not None:
            clicked_stop_id = station_key(clicked_stop)
            if clicked_stop_id == selected_route_stop_id:
                clicked_stop_id = None
            st.session_state["selected_route_stop_id"] = clicked_stop_id
            st.session_state["station_alternatives"] = []
            st.session_state["station_alternative_error"] = None
            st.rerun()

if selected_stop is not None:
    st.subheader(
        f"Nearby fuel stations within {alternatives_radius:g} km of "
        f"{selected_stop['name']}"
    )
    st.caption("Hover over a station to highlight its location on the map.")
    back_column, maps_column, _ = st.columns([1, 1, 3], gap="small")
    with back_column:
        st.button(
            "← Back to full route",
            key="back-to-route",
            on_click=_clear_stop_selection,
            help="Return to the whole route without changing this fuel stop.",
            width="stretch",
        )
    with maps_column:
        st.link_button(
            "Open in Google Maps",
            station_url(selected_stop),
            key="google-maps-link",
            icon=":material/open_in_new:",
            help="Opens this station in Google Maps in a new tab.",
            width="stretch",
        )
    if st.session_state.get("station_alternative_error"):
        st.error(st.session_state["station_alternative_error"])
    elif not alternatives:
        st.info(
            _nothing_found_message(
                alternatives_radius,
                st.session_state.get("station_alternative_rejections"),
            )
        )
    else:
        options = [
            {
                "id": station_key(station),
                "name": str(station["name"]),
                "distance_km": float(station["distance_km"]),
                "detour_km": float(station.get("detour_km") or 0.0),
            }
            for station in alternatives
        ]
        option_result = _STATION_OPTIONS_COMPONENT(
            key=alternative_component_key,
            data={
                "stations": options,
                "hovered": hovered_alternative_id,
            },
            default={"hovered": None},
            on_hovered_change=lambda: None,
            on_selected_change=lambda: None,
        )
        if option_result.selected:
            alternative = next(
                (
                    station
                    for station in alternatives
                    if station_key(station) == option_result.selected
                ),
                None,
            )
            if alternative is not None:
                try:
                    with st.spinner(
                        "Updating route through the selected station..."
                    ):
                        updated_route = reroute_with_replacement(
                            route,
                            selected_stop_index,
                            alternative,
                        )
                except (requests.RequestException, ValueError) as error:
                    st.error(f"Could not replace this fuel stop: {redact_secrets(str(error))}")
                else:
                    st.session_state["route"] = updated_route
                    st.session_state["route_revision"] += 1
                    st.session_state["selected_route_stop_id"] = None
                    st.session_state["last_route_marker_click_count"] = None
                    st.session_state["station_alternatives"] = []
                    st.session_state["station_alternative_error"] = None
                    st.rerun()