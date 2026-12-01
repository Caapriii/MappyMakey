import streamlit as st
import folium
import requests
from streamlit_folium import st_folium
from routing import geocode, get_route
from Garages import plan_fuel_stops

st.set_page_config(page_title="MappyMakey", layout="wide")
st.title("MappyMakey")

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
        elif route.get("fuel_failure"):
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

m = folium.Map(location=[-29.0, 25.0], zoom_start=6)
if route:
    folium.Marker(route["start"], tooltip="Start").add_to(m)
    folium.Marker(route["end"], tooltip="Destination").add_to(m)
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
                tooltip=station["name"],
                popup=(
                    f"{station['name']} - "
                    f"{station['distance_km']:.1f} km from the fuel-range limit"
                ),
                icon=folium.Icon(color="orange", icon="tint", prefix="fa"),
            ).add_to(m)
    else:
        folium.PolyLine(route["points"], weight=5).add_to(m)
    for stop in route["stops"]:
        folium.Marker(
            [stop["lat"], stop["lon"]],
            tooltip=stop["name"],
            popup=f"{stop['name']} - {stop['km']:.1f} km along route",
            icon=folium.Icon(color="red", icon="tint", prefix="fa"),
        ).add_to(m)
    m.fit_bounds(route["points"])  # zoom to fit the whole route

st_folium(m, width="stretch", height=800, returned_objects=[])