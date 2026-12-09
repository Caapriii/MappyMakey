"""Pure builders for the MapLibre island payload.

Everything here is framework-free so it can be unit tested: the coordinate
flip from the app's internal ``(lat, lon)`` convention to GeoJSON
``[lng, lat]``, the search-radius polygon, viewport bounds and the
manoeuvre table the client walks while driving.

The human-facing HTML (popups, tooltips) stays in ``app.py`` and is injected
through callables, so this module never imports Streamlit or folium.
"""

import math

from alternatives import station_key

EARTH_RADIUS_KM = 6371.0088
KM_PER_DEGREE_LAT = 111.32
CIRCLE_STEPS = 72

# The island reads this payload and nothing else, so the shape is a contract
# between Python and JavaScript (ADR 0013). Bump this whenever a field is
# removed or its meaning changes; adding a field does not need a bump, because
# the client is written to tolerate what it does not know.
# v3: `plan` (the sheet's own trip form, ADR 0013 phase 3) — the island edits
# the trip now, so the payload carries the inputs as well as the result.
PAYLOAD_SCHEMA_VERSION = 3


def lnglat(point):
    """GeoJSON ``[lng, lat]`` from a ``(lat, lon)`` tuple or a station dict.

    The app stores every coordinate as ``(lat, lon)`` because that is what
    folium wanted; MapLibre and GeoJSON want longitude first. Getting this
    backwards silently drops the route into the Gulf of Guinea, so it happens
    in exactly one place and is covered by tests.
    """
    if isinstance(point, dict):
        lat, lon = point["lat"], point["lon"]
    else:
        lat, lon = point
    return [float(lon), float(lat)]


def line_geojson(points):
    """A ``LineString`` feature for a list of ``(lat, lon)`` points."""
    coordinates = [lnglat(point) for point in points or ()]
    if len(coordinates) < 2:
        return None
    return {
        "type": "Feature",
        "properties": {},
        "geometry": {"type": "LineString", "coordinates": coordinates},
    }


def circle_geojson(lat, lon, radius_km, steps=CIRCLE_STEPS):
    """A closed polygon approximating a circle of ``radius_km``.

    Replaces folium's ``Circle(radius=...)``, which MapLibre has no equivalent
    for. A 72-gon is indistinguishable from a circle at street zoom.
    """
    if radius_km <= 0:
        raise ValueError("radius_km must be positive")

    latitude = float(lat)
    longitude = float(lon)
    latitude_delta = radius_km / KM_PER_DEGREE_LAT
    # Clamp the cosine so a circle near a pole cannot explode numerically.
    longitude_scale = max(abs(math.cos(math.radians(latitude))), 0.01)
    longitude_delta = radius_km / (KM_PER_DEGREE_LAT * longitude_scale)

    ring = []
    for step in range(steps):
        angle = 2 * math.pi * step / steps
        ring.append(
            [
                longitude + longitude_delta * math.cos(angle),
                latitude + latitude_delta * math.sin(angle),
            ]
        )
    ring.append(list(ring[0]))

    return {
        "type": "Feature",
        "properties": {"radius_km": float(radius_km)},
        "geometry": {"type": "Polygon", "coordinates": [ring]},
    }


def bounds_of(points):
    """``[[west, south], [east, north]]`` for a list of ``(lat, lon)`` points."""
    coordinates = [lnglat(point) for point in points or ()]
    if not coordinates:
        return None
    longitudes = [coordinate[0] for coordinate in coordinates]
    latitudes = [coordinate[1] for coordinate in coordinates]
    return [
        [min(longitudes), min(latitudes)],
        [max(longitudes), max(latitudes)],
    ]


def steps_table(steps):
    """Manoeuvre index ranges, ordered, with unusable entries dropped.

    ``routing.py`` already returns ``start``/``end`` way-point indices per
    named step, so "which instruction am I on" is an index lookup rather than
    anything that needs calibrating on a real road.

    ``instruction`` is the router's own sentence ("Turn left onto the R513") and
    is optional: a route planned before this existed, or one whose provider
    omits it, must still render with the road name alone.
    """
    table = []
    for step in steps or ():
        try:
            start = int(step["start"])
            end = int(step["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if end <= start:
            continue
        table.append(
            {
                "start": start,
                "end": end,
                "name": str(step.get("name") or ""),
                "instruction": str(step.get("instruction") or ""),
                "maneuver": str(step.get("maneuver") or ""),
            }
        )
    return sorted(table, key=lambda item: (item["start"], item["end"]))


def stop_features(stops, html_of, selected_id=None):
    """Marker payloads for the planned fuel stops."""
    features = []
    for stop in stops or ():
        identifier = str(stop.get("id") or station_id(stop))
        features.append(
            {
                "id": identifier,
                "name": str(stop.get("name") or "Fuel stop"),
                "lat": float(stop["lat"]),
                "lon": float(stop["lon"]),
                "km": float(stop.get("km") or 0.0),
                "selected": identifier == selected_id,
                "html": html_of(stop) if html_of else "",
            }
        )
    return features


def alternative_features(alternatives, html_of, hovered_id=None):
    """Marker payloads for the nearby fuel-station search."""
    features = []
    for alternative in alternatives or ():
        identifier = str(alternative.get("id") or station_id(alternative))
        features.append(
            {
                "id": identifier,
                "name": str(alternative.get("name") or "Fuel station"),
                "lat": float(alternative["lat"]),
                "lon": float(alternative["lon"]),
                "hovered": identifier == hovered_id,
                "html": html_of(alternative) if html_of else "",
            }
        )
    return features


def incident_features(incidents, color_of, html_of, exact_tier, icon_of=None):
    """Marker payloads for live incidents, plus the road stretch when known.

    A vendor incident carries the surveyed ``LineString`` of the road it affects,
    so it is drawn as a line; an incident that only has a point keeps just its
    dot. ``lat``/``lon`` are always present because they anchor the popup.
    """
    features = []
    for incident in incidents or ():
        if incident.get("lat") is None or incident.get("lon") is None:
            continue
        line = incident.get("line") or []
        features.append(
            {
                "lat": float(incident["lat"]),
                "lon": float(incident["lon"]),
                "color": color_of(incident),
                # The glyph, as a token: the island draws it (ADR 0032). Empty when
                # no mapping was supplied, and the island falls back by kind.
                "icon": icon_of(incident) if icon_of else "",
                "solid": incident.get("tier") == exact_tier,
                # 0 (unknown) to 4 (long queues): the client widens the line.
                "magnitude": float(incident.get("magnitude") or 0.0),
                # What to call it in one word when the island announces it as the
                # next thing on the road ("Closure in 3 km"). The category, not the
                # sentence: the card has no room for a sentence.
                "label": str(incident.get("category") or "Incident"),
                # GeoJSON order, and only when there is a stretch to draw.
                "line": (
                    [lnglat(point) for point in line] if len(line) >= 2 else None
                ),
                "html": html_of(incident) if html_of else "",
            }
        )
    return features


def fuel_failure_payload(failure, html_of, label_of):
    """The "you cannot reach the next station" overlay.

    Carries the blue reachable prefix, the range-limit marker and the stations
    nearest to that limit. The grey full-route line is added by
    ``build_payload`` because only it has the geometry.
    """
    if not failure:
        return None

    nearest = [
        {
            "lat": float(station["lat"]),
            "lon": float(station["lon"]),
            "html": html_of(station) if html_of else "",
        }
        for station in failure.get("nearest_stations") or ()
    ]
    point = failure["point"]
    return {
        "reachable": line_geojson(failure.get("reachable_points") or ()),
        "limit": {
            "lat": float(point[0]),
            "lon": float(point[1]),
            "label": label_of(failure) if label_of else "",
        },
        "nearest": nearest,
    }


def station_id(station):
    """Stable identity for a station, borrowed from ``alternatives``.

    Duplicating this would be a bug farm: the island must agree with the
    station-picker list about which station is selected.
    """
    return station_key(station)


def radius_zoom(radius_km):
    """Roughly frame a search radius of ``radius_km`` on a phone screen."""
    if radius_km <= 0:
        return 10
    zoom = 11.5 - math.log2(max(radius_km, 0.5))
    return round(min(max(zoom, 8), 14), 2)


def haversine_km(a, b):
    """Great-circle distance between two ``(lat, lon)`` points, in km."""
    lat1, lon1 = math.radians(a[0]), math.radians(a[1])
    lat2, lon2 = math.radians(b[0]), math.radians(b[1])
    delta_lat = lat2 - lat1
    delta_lon = lon2 - lon1
    h = (
        math.sin(delta_lat / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(delta_lon / 2) ** 2
    )
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(h)))


def build_payload(
    route,
    *,
    stop_html=None,
    alternative_html=None,
    incident_html=None,
    color_of=None,
    icon_of=None,
    exact_tier=None,
    failure_html=None,
    failure_label=None,
    alternatives=(),
    selected_stop_id=None,
    hovered_alternative_id=None,
    alternatives_radius_km=None,
    radius_center=None,
    sheet=None,
    plan=None,
    suggestion=None,
    frame_px=0,
    mode="plan",
):
    """Assemble the JSON-serialisable payload the island renders.

    ``frame_px`` is the height the page has given the island (Streamlit's
    component height). The island fills that frame or the visible screen,
    whichever is smaller, so a page that reserves room below the map for
    something else (the open stop's panel) does not have to be guessed at from
    the inside — see ADR 0017.

    ``plan`` is the sheet's plan pane: the current inputs plus anything the last
    attempt refused (ADR 0013 phase 3). It is sent even when a route exists, so
    the sheet can always be flipped back to editing without a round trip.

    ``suggestion`` is the answer to the Suggestions button — the acknowledgement,
    or the reason a submission was refused (ADR 0021). The island echoes the
    request's ``seq`` so it can tell its own answer from one it has already shown.

    ``mode`` is ``"plan"`` for the trip view; the follow view reuses the same
    payload because the client already holds the route geometry and the
    manoeuvre table it needs to walk.
    """
    frame_px = int(frame_px or 0)
    if not route:
        payload = {
            "mode": mode,
            "schema_version": PAYLOAD_SCHEMA_VERSION,
            "empty": True,
            "frame_px": frame_px,
            # Without a route the plan pane is the whole sheet, and it is the
            # only thing on the screen: the shell is the map plus this form.
            **({"plan": plan} if plan else {}),
        }
        if suggestion:
            payload["suggestion"] = suggestion
        return payload

    points = route.get("points") or []
    payload = {
        "mode": mode,
        "schema_version": PAYLOAD_SCHEMA_VERSION,
        "line": line_geojson(points),
        "start": _endpoint(route.get("start"), "Start"),
        "end": _endpoint(route.get("end"), "Destination"),
        "stops": stop_features(route.get("stops"), stop_html, selected_stop_id),
        "incidents": incident_features(
            route.get("incidents"),
            color_of or (lambda incident: "#607d8b"),
            incident_html,
            exact_tier,
            icon_of,
        ),
        "alternatives": alternative_features(
            alternatives, alternative_html, hovered_alternative_id
        ),
        "steps": steps_table(route.get("steps")),
        "totals": {
            "distance_km": float(route.get("distance_km") or 0.0),
            "duration_h": float(route.get("duration_h") or 0.0),
        },
        "focus": {"bounds": bounds_of(points)},
        "frame_px": frame_px,
    }

    failure = fuel_failure_payload(
        route.get("fuel_failure"), failure_html, failure_label
    )
    if failure:
        failure["full_line"] = payload["line"]
        payload["failure"] = failure

    if alternatives_radius_km and radius_center:
        payload["radius"] = {
            "polygon": circle_geojson(
                radius_center["lat"],
                radius_center["lon"],
                alternatives_radius_km,
            ),
            "km": float(alternatives_radius_km),
            "center": lnglat(radius_center),
        }
        payload["focus"] = {
            "center": lnglat(radius_center),
            "zoom": radius_zoom(alternatives_radius_km),
        }

    if sheet:
        # The bottom sheet's content, built in Python so the sheet and the page
        # cannot say different things (ADR 0013, phase 2).
        payload["sheet"] = sheet

    if plan:
        payload["plan"] = plan

    if suggestion:
        payload["suggestion"] = suggestion

    return payload


def _endpoint(point, label):
    if point is None:
        return None
    coordinates = lnglat(point)
    return {"lat": coordinates[1], "lon": coordinates[0], "label": label}
