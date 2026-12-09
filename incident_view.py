"""How an incident looks: marker colour and popup markup.

The domain half of incidents lives in :mod:`incidents`; this half only formats.
"""

from html import escape

# One colour per category, so a glance at the map separates a closure from
# roadworks without opening anything.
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

FALLBACK_COLOR = "#607d8b"

# And one glyph per category, the same way: the shape says *what* happened, the
# colour says how bad. Tokens, not SVG — the island owns every drawing it makes (the
# rail, the turn glyphs, the driver's arrow), a token is what a different client can
# honour, and it keeps markup out of the data layer (ADR 0032).
INCIDENT_ICONS = {
    "closure": "closure",
    "fatal_crash": "accident",
    "crash": "accident",
    "accident": "accident",
    "protest": "protest",
    "hazard": "hazard",
    "roadworks": "roadworks",
    "traffic": "traffic",
}

FALLBACK_ICON = "incident"


def incident_color(incident):
    return INCIDENT_COLORS.get(incident.get("category"), FALLBACK_COLOR)


def incident_icon(incident):
    return INCIDENT_ICONS.get(incident.get("category"), FALLBACK_ICON)


def incident_summary(incident):
    road = incident.get("road") or incident.get("region") or "Unknown road"
    label = str(incident.get("category") or "incident").replace("_", " ").title()
    suffix = " (approx.)" if incident.get("approx") else ""
    return f"{label} · {road}{suffix}"


def incident_popup_html(incident):
    """Title, description, delay and who reported it — nothing invented."""
    rows = [f"<strong>{escape(incident_summary(incident))}</strong>"]
    if incident.get("content"):
        rows.append(escape(incident["content"]))

    delay_s = float(incident.get("delay_s") or 0.0)
    if delay_s >= 60:
        rows.append(f"<strong>Delay:</strong> +{delay_s / 60:.0f} min")

    sources = incident.get("sources") or []
    if len(sources) > 1:
        # Escaped as one unit: these are community feed names, and the popup is
        # set as HTML in the island, so an unescaped join is an injection point.
        reported = escape(" + ".join(str(source) for source in sources))
        rows.append(f"<em>Reported by {reported}</em>")

    if incident.get("timestamp"):
        rows.append(escape(incident["timestamp"]))
    return "<br>".join(rows)
