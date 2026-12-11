"""What the driver asked to plan, as data.

Trip inputs used to be Streamlit widgets in the page above the map. They now come
from the island's sheet (ADR 0013 phase 3), which means they arrive over the
component trigger — so this module is the *validation boundary*: the browser sends
numbers, and the `<input min/max>` on its side is advice, not enforcement.

Three responsibilities, no widgets:

* ``DEFAULTS``/``LIMITS`` — one place for the ranges the app will accept.
* ``apply_plan_request`` — turn a trigger payload into sane inputs.
* ``plan_payload`` — hand the current inputs back to the sheet to be edited.
"""

from typing import NamedTuple

from alternatives import ALT_RADIUS_CHOICES, ALT_RADIUS_KM
from incidents import INCIDENT_AVOID_EXTRA_FRACTION, INCIDENT_AVOID_MAX_EXTRA_KM

ECONOMY_UNITS = ("km/L", "L/100km")
DEFAULT_KM_PER_L = 12.0
MIN_KM_PER_L = 2.0
MAX_KM_PER_L = 40.0

DEFAULT_TANK_L = 60
MIN_TANK_L = 10
MAX_TANK_L = 200

# Stops between the start and the destination. Five is where the sheet stops being a
# list and starts being a spreadsheet, and every one of them is a geocode.
MAX_WAYPOINTS = 5
WAYPOINT_CHARS = 120

# Session keys. Named so the payload and the trigger cannot drift apart.
INPUTS_KEY = "plan-inputs"
REQUEST_KEY = "plan-request"
LAST_REQUEST_KEY = "last_plan_request"
ERROR_KEY = "plan-error"
# The answer to the last autocomplete question, waiting to be put in the payload.
SUGGEST_KEY = "place-suggestions"
LAST_SUGGEST_KEY = "last_place_query"

DEFAULTS = {
    "start": "",
    "destination": "",
    "waypoints": (),
    "tank_size": DEFAULT_TANK_L,
    "economy_km_per_l": DEFAULT_KM_PER_L,
    "alternatives_radius": ALT_RADIUS_KM,
    "show_incidents": True,
    "avoid_blocked": True,
    "economy_unit": "km/L",
}


class PlanInputs(NamedTuple):
    """Everything the rest of the app needs from the sheet, in one value."""

    start: str
    destination: str
    # Between the start and the destination, in the order they are visited: the same
    # three towns in a different order are a different trip, so this is never sorted
    # or de-duplicated.
    waypoints: tuple = ()
    tank_size: int = DEFAULT_TANK_L
    # Canonical, km/L, unrounded: the fuel planner and the payload's litres maths
    # only ever want this. `economy_unit` is how the sheet displays it.
    economy_km_per_l: float = DEFAULT_KM_PER_L
    alternatives_radius: float = ALT_RADIUS_KM
    show_incidents: bool = True
    avoid_blocked: bool = True
    economy_unit: str = "km/L"


def _clamp(value, low, high, fallback):
    """A number from the browser, forced into range.

    Anything unparseable falls back rather than raising: a malformed trigger must
    not be able to take the page down mid-drive.
    """
    try:
        number = float(value)
    except (TypeError, ValueError):
        return fallback
    if number != number or number in (float("inf"), float("-inf")):
        return fallback
    return max(low, min(high, number))


def _as_bool(value, fallback):
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() not in ("", "0", "false", "no", "off")
    if value is None:
        return fallback
    return bool(value)


def economy_to_km_per_l(value, unit):
    """The economy figure in km/L, whichever unit the sheet was showing.

    km/L is the source of truth everywhere else (the fuel planner, the payload),
    so the conversion happens once, here, at the edge.
    """
    if unit == "L/100km":
        litres = _clamp(value, 100 / MAX_KM_PER_L, 100 / MIN_KM_PER_L, 100 / DEFAULT_KM_PER_L)
        return 100 / litres
    return _clamp(value, MIN_KM_PER_L, MAX_KM_PER_L, DEFAULT_KM_PER_L)


def radius_choice(value):
    """Snap to a radius the picker offers, so the sheet cannot invent one."""
    number = _clamp(value, min(ALT_RADIUS_CHOICES), max(ALT_RADIUS_CHOICES), ALT_RADIUS_KM)
    return min(ALT_RADIUS_CHOICES, key=lambda choice: abs(choice - number))


def _as_mapping(value):
    """Stored inputs may arrive as the namedtuple or as a plain dict."""
    if isinstance(value, PlanInputs):
        return value._asdict()
    return dict(value or DEFAULTS)


def waypoint_list(value, fallback=()):
    """The stops between start and destination, as the sheet sent them.

    Order *is* the meaning: Johannesburg → Bloemfontein → Durban is not the same trip
    as Johannesburg → Durban → Bloemfontein, so nothing here sorts or de-duplicates.
    Empty fields are dropped rather than rejected — a driver who tapped "+" and then
    changed their mind should not have to delete the row to plan.
    """
    if value is None:
        return tuple(fallback or ())
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return tuple(fallback or ())
    cleaned = []
    for item in value:
        text = str(item if item is not None else "")[:WAYPOINT_CHARS].strip()
        if not text:
            continue
        cleaned.append(text)
        if len(cleaned) >= MAX_WAYPOINTS:
            break
    return tuple(cleaned)


def normalise(request, previous=None):
    """A trigger payload (or stored inputs) as validated PlanInputs."""
    base = _as_mapping(previous)
    if not isinstance(request, dict):
        return PlanInputs(**{key: base[key] for key in DEFAULTS})

    start = request.get("start", base["start"])
    destination = request.get("destination", base["destination"])
    unit = request.get("unit") or base.get("economy_unit") or "km/L"
    if unit not in ECONOMY_UNITS:
        # Anything the sheet did not offer is the unit we already had.
        unit = base.get("economy_unit") or "km/L"
    economy = request.get("economy")
    if economy is None:
        # The stored figure is canonical km/L, so it has to be re-expressed in
        # whatever unit the sheet is keeping — otherwise it gets converted a
        # second time and the car halves its thirst.
        stored = base["economy_km_per_l"]
        economy = stored if unit == "km/L" else 100 / stored
    return PlanInputs(
        # Long place names are accepted; unbounded strings are not.
        start=str(start if start is not None else "")[:120].strip(),
        destination=str(destination if destination is not None else "")[:120].strip(),
        waypoints=waypoint_list(
            request.get("waypoints", base.get("waypoints")),
            fallback=base.get("waypoints") or (),
        ),
        tank_size=int(round(_clamp(request.get("tank", base["tank_size"]), MIN_TANK_L, MAX_TANK_L, DEFAULT_TANK_L))),
        economy_km_per_l=economy_to_km_per_l(economy, unit),
        alternatives_radius=radius_choice(request.get("radius", base["alternatives_radius"])),
        show_incidents=_as_bool(request.get("incidents"), base["show_incidents"]),
        avoid_blocked=_as_bool(request.get("avoid"), base["avoid_blocked"]),
        economy_unit=unit,
    )


def stored_inputs(state):
    """The inputs the page is currently planning with.

    Already validated — it came out of :func:`normalise` — so this reads the
    field names directly instead of re-parsing them as a trigger payload. Those
    two shapes differ on purpose: the browser sends short keys, the app stores
    the namedtuple's fields.
    """
    stored = state.get(INPUTS_KEY)
    if isinstance(stored, PlanInputs):
        return stored
    if isinstance(stored, dict) and stored:
        values = {key: stored.get(key, DEFAULTS[key]) for key in DEFAULTS}
        # A dict that came back out of session state has been through JSON-shaped
        # territory once, so the list is re-coerced rather than trusted.
        values["waypoints"] = waypoint_list(values["waypoints"])
        return PlanInputs(**values)
    return PlanInputs(**DEFAULTS)


def plan_payload(inputs, error=None, suggestions=None):
    """The sheet's plan pane: what it should show, and any failure to report.

    Echoing the current inputs back is what makes the sheet an editor rather than
    a form you refill from scratch; ``error`` is how a rejected plan comes back
    (a geocode that found nothing, a provider that was down).

    ``suggestions`` is the answer to the last autocomplete question, carrying the
    ``seq`` it answers — the island matches on that rather than trusting arrival
    order.

    ``economy`` is in ``unit`` — the sheet shows whichever unit was last chosen,
    so the number it gets back must be in that unit, not in km/L.
    """
    km_per_l = inputs.economy_km_per_l
    unit = inputs.economy_unit if inputs.economy_unit in ECONOMY_UNITS else "km/L"
    shown = 100 / km_per_l if unit == "L/100km" else km_per_l
    return {
        "start": inputs.start,
        "destination": inputs.destination,
        # Echoed so the sheet's rows survive a rerun: a rerun after a stop tap must
        # not empty the driver's list of stops mid-edit.
        "waypoints": list(inputs.waypoints),
        "max_waypoints": MAX_WAYPOINTS,
        "tank": inputs.tank_size,
        "economy": round(shown, 1),
        "unit": unit,
        "units": list(ECONOMY_UNITS),
        "radius": inputs.alternatives_radius,
        "radii": list(ALT_RADIUS_CHOICES),
        "incidents": inputs.show_incidents,
        "avoid": inputs.avoid_blocked,
        "error": error,
        **( {"suggestions": suggestions} if suggestions else {} ),
        # Shown where the setting is, not in a box elsewhere on the page.
        "range_km": round(inputs.tank_size * inputs.economy_km_per_l),
        "limits": {
            "tank": [MIN_TANK_L, MAX_TANK_L],
            "economy": [MIN_KM_PER_L, MAX_KM_PER_L],
            "avoid_note": (
                f"{INCIDENT_AVOID_EXTRA_FRACTION:.0%} of the trip, up to "
                f"{INCIDENT_AVOID_MAX_EXTRA_KM:g} km"
            ),
        },
    }
