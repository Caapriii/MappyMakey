from html import escape

import streamlit as st
import folium
import requests
from streamlit_folium import st_folium
from routing import geocode, get_route
from Garages import (
    cumulative_km,
    get_fuel_station_details,
    nearest_route_position,
    plan_fuel_stops,
)

st.set_page_config(page_title="MappyMakey", layout="wide")
st.title("MappyMakey")


def _known_osm_value(value):
    if value is None or value == "":
        return None
    return {"yes": "Yes", "no": "No"}.get(str(value).lower(), str(value))


def _station_popup_html(station, location_text):
    rows = [
        f"<strong>{escape(str(station['name']))}</strong>",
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


with st.sidebar:
    with st.container(border=True):
        st.subheader("Plan your trip")
        start = st.text_input("Start", placeholder="e.g. Pretoria")
        destination = st.text_input("Destination", placeholder="e.g. Underberg")
        tank_size = st.number_input("Fuel tank size (L)", min_value=10, max_value=200, value=60, step=5)
        economy = st.number_input("Projected economy (km/L)", min_value=2.0, max_value=40.0, value=12.0, step=0.5)
        plan = st.button("Plan route")
    st.info(f"Range on a full tank: about {tank_size * economy:.0f} km")

# Runs only when the button is clicked
if plan:
    if not start or not destination:
        st.error("Please enter both a start and a destination.")
    else:
        try:
            a = geocode(start)
            b = geocode(destination)
            if a is None or b is None:
                st.error("Couldn't find one of those places. Try a simpler name.")
            else:
                route = get_route(a, b)
                route["start"] = a
                route["end"] = b
                try:
                    fuel_plan = plan_fuel_stops(
                        route["points"],
                        tank_size * economy,
                    )
                except (requests.RequestException, ValueError) as e:
                    route["stops"] = []
                    route["fuel_plan_error"] = str(e)
                else:
                    route["stops"] = fuel_plan["stops"]
                    route["fuel_failure"] = fuel_plan["failure"]
                if route["stops"]:
                    try:
                        routed_trip = get_route(
                            a,
                            b,
                            waypoints=[
                                (stop["lat"], stop["lon"])
                                for stop in route["stops"]
                            ],
                        )
                    except (requests.RequestException, ValueError) as e:
                        route["stop_route_error"] = str(e)
                    else:
                        route.update(routed_trip)
                        route["start"] = a
                        route["end"] = b
                        route_distances = cumulative_km(route["points"])
                        for stop in route["stops"]:
                            stop["km"], _ = nearest_route_position(
                                (stop["lat"], stop["lon"]),
                                route["points"],
                                route_distances,
                            )
                osm_stations = [
                    *route["stops"],
                    *(route.get("fuel_failure") or {}).get("nearest_stations", []),
                ]
                if osm_stations:
                    try:
                        osm_details = get_fuel_station_details(osm_stations)
                    except (requests.RequestException, ValueError) as e:
                        route["station_details_error"] = str(e)
                    else:
                        for station, details in zip(osm_stations, osm_details):
                            station["osm"] = details
                route["tank_size"] = tank_size
                route["economy"] = economy
                st.session_state["route"] = route  # remember it between re-runs
        except Exception as e:
            st.error(f"Something went wrong: {e}")

route = st.session_state.get("route")


if route:
    with st.sidebar:
        st.metric("Distance", f"{route['distance_km']:.0f} km")
        st.metric("Drive time", f"{route['duration_h']:.1f} h")
        st.metric("Fuel needed", f"{route['distance_km'] / route['economy']:.0f} L")
        if route["stops"]:
            st.metric("Fuel stops", len(route["stops"]))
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
                tooltip=escape(str(station["name"])),
                popup=folium.Popup(
                    _station_popup_html(
                        station,
                        f"{station['distance_km']:.1f} km from the fuel-range limit",
                    ),
                    max_width=350,
                ),
                icon=folium.Icon(color="orange", icon="tint", prefix="fa"),
            ).add_to(m)
    else:
        folium.PolyLine(route["points"], weight=5).add_to(m)
    for stop in route["stops"]:
        folium.Marker(
            [stop["lat"], stop["lon"]],
            tooltip=escape(str(stop["name"])),
            popup=folium.Popup(
                _station_popup_html(stop, f"Route km {stop['km']:.1f}"),
                max_width=350,
            ),
            icon=folium.Icon(color="red", icon="tint", prefix="fa"),
        ).add_to(m)
    m.fit_bounds(route["points"])  # zoom to fit the whole route

st_folium(m, width="stretch", height=800, returned_objects=[])