"""How a fuel station looks: popup markup, "nothing found" copy, and the
nearby-stations picker component.

The component is registered once at import, the same way :mod:`map_view` does
it, and mounted by :mod:`stop_view`.
"""

from html import escape

import streamlit as st

from alternatives import ALT_MAX_DETOUR_KM


def known_osm_value(value):
    """Normalise an OSM yes/no tag, or return the raw value unchanged."""
    if value is None or value == "":
        return None
    return {"yes": "Yes", "no": "No"}.get(str(value).lower(), str(value))


def _feature_description(feature):
    """One line for a nearby feature, without repeating its name."""
    category = str(feature.get("category") or "")
    name = str(feature.get("name") or "")
    if not category:
        description = name
    elif not name or name.casefold() == category.casefold():
        description = category
    else:
        description = f"{category}: {name}"
    fee = known_osm_value(feature.get("fee"))
    if description and fee is not None:
        description += f" — fee: {fee}"
    return description


# How a toilet's fee reads. OSM stores fee=yes/no; a driver wants an answer, and
# "Public toilets — fee: No" is a tag with a colon in it rather than one.
TOILETS_FREE = "Free to use public toilets"
TOILETS_FEE = "Fee required to make use of toilets"
TOILETS_UNKNOWN = "Public toilets"


def _toilet_description(feature):
    """A toilet, said the way a driver asks about it: is it free?"""
    fee = known_osm_value(feature.get("fee"))
    if fee is None:
        phrase = TOILETS_UNKNOWN
    elif fee == "No":
        phrase = TOILETS_FREE
    else:
        # "Yes", a price ("R2"), or anything else that is not a refusal.
        phrase = TOILETS_FEE
    name = str(feature.get("name") or "").strip()
    place = str(feature.get("category") or "").strip()
    if name and name.casefold() != place.casefold():
        return f"{phrase} — {name}"
    return phrase


def _fuel_line(fuel_types):
    values = []
    for fuel in fuel_types:
        value = known_osm_value(fuel["value"])
        values.append(
            str(fuel["name"]) if value == "Yes" else f"{fuel['name']}: {value}"
        )
    return f"<strong>Fuel:</strong> {escape(', '.join(values))}"


def _feature_list(title, features, describe=_feature_description):
    """A titled bullet list of nearby features, or ``None`` when there are none.

    Identical lines are collapsed: two unnamed toilets both reading "Public
    toilets" tell a driver nothing new — they just look like a bug.
    """
    items = []
    seen = set()
    for feature in features:
        description = describe(feature)
        if not description:
            continue
        key = description.casefold()
        if key in seen:
            continue
        seen.add(key)
        items.append(f"<li>{escape(description)}</li>")
    if not items:
        return None
    return f"<strong>{escape(title)}</strong><ul>{''.join(items)}</ul>"


# Station-level tags shown verbatim when present, in the order a driver cares
# about. Toilets are not in this list: they need a sentence, not a tag.
AMENITY_ROWS = (
    ("Car wash", "car_wash"),
    ("Shop", "shop"),
)


def _toilets_row(details):
    """The station's own toilets, with the fee said in words.

    Raw tags read "Toilets: Yes / Toilet fee: No", which never answers the
    question the driver is actually asking at the pump.
    """
    toilets = known_osm_value(details.get("toilets"))
    fee = known_osm_value(details.get("toilets_fee"))
    if toilets == "No":
        return "<strong>Toilets:</strong> none"
    if fee is None:
        if toilets is None:
            return None
        return f"<strong>Toilets:</strong> {escape(toilets)}"
    if fee == "No":
        return "<strong>Toilets:</strong> free to use"
    return "<strong>Toilets:</strong> fee required"


# Nearby features, grouped by how far from the station they were found.
NEARBY_GROUPS = (
    ("Nearby food and convenience", "nearby_food", _feature_description),
    ("Nearby toilets", "nearby_toilets", _toilet_description),
    ("Nearby car washes", "nearby_car_washes", _feature_description),
)


def station_popup_html(station, location_text):
    """Popup body for a station: name, where it is, then whatever OSM knows."""
    title = escape(str(station["name"]))
    aliases = [
        str(name)
        for name in (station.get("merged_names") or [])
        if str(name).casefold() != str(station["name"]).casefold()
    ]
    if aliases:
        title += f" ({escape(', '.join(aliases))})"
    rows = [f"<strong>{title}</strong>", escape(location_text)]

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
        detail_rows.append(_fuel_line(fuel_types))

    toilets = _toilets_row(details)
    if toilets:
        detail_rows.append(toilets)

    for label, key in AMENITY_ROWS:
        value = known_osm_value(details.get(key))
        if value is not None:
            detail_rows.append(f"<strong>{escape(label)}:</strong> {escape(value)}")

    for title, key, describe in NEARBY_GROUPS:
        entry = _feature_list(title, details.get(key) or [], describe)
        if entry is not None:
            detail_rows.append(entry)

    if detail_rows:
        rows.extend(("<hr>", *detail_rows))
    return "<br>".join(rows)


def nothing_found_message(radius_km, rejected):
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


def unreachable_point_message(error, point_names):
    """Name the place the router could not join to a drivable road."""
    index = getattr(error, "coordinate_index", None)
    if index is not None and 0 <= index < len(point_names):
        target = f"'{point_names[index]}'"
    else:
        target = "one of your places"
    return (
        f"Couldn't find a drivable road near {target}. "
        "Try a nearby town or a street address."
    )


# The picker lives in an island so hovering a station can highlight its marker
# on the map without a round trip: setStateValue("hovered", ...) travels with
# the rerun the hover itself triggers.
STATION_OPTIONS_COMPONENT = st.components.v2.component(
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

