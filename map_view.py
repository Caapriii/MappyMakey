"""Streamlit mounting for the MapLibre island.

Registers an ``st.components.v2`` component once, then mounts it with a
JSON payload built by :mod:`map_payload`. Nothing here knows about folium.
"""

import os
from pathlib import Path

import streamlit as st

UI_DIR = Path(__file__).resolve().parent / "ui"

# Where the basemap comes from. The default is the public Protomaps mirror we
# develop against; point MAPPYMAKEY_TILES_URL at a self-hosted extract (see
# docs/tiles.md) to stop depending on someone else's bucket.
TILES_ENV = "MAPPYMAKEY_TILES_URL"
DEFAULT_TILES = (
    "https://data.source.coop/protomaps/openstreetmap/v4.pmtiles"
)


def tiles_config():
    """The tileset the island should read, normalised to a pmtiles:// URL."""
    configured = (os.getenv(TILES_ENV) or "").strip()
    url = configured or DEFAULT_TILES
    if not url.startswith("pmtiles://"):
        url = f"pmtiles://{url}"
    return {"url": url, "self_hosted": bool(configured)}

_MAP_HTML = """
    <link rel="stylesheet"
          href="https://unpkg.com/maplibre-gl@6.20.0/dist/maplibre-gl.css">
    <div class="mm-map">
        <div class="mm-map__canvas"></div>
        <div class="mm-banner" data-role="banner" hidden></div>
        <div class="mm-remaining" data-role="remaining" hidden></div>
        <div class="mm-actions">
            <button type="button" data-role="recalc" hidden>Recalculate</button>
            <button type="button" data-role="start" hidden>Start</button>
            <button type="button" data-role="recenter"
                    aria-label="Recentre on me">&#9678;</button>
            <button type="button" data-role="mute"
                    aria-label="Mute voice guidance">&#128266;</button>
        </div>
    </div>
"""

MAP_COMPONENT = st.components.v2.component(
    "mappymakey_map",
    html=_MAP_HTML,
    css=(UI_DIR / "map_component.css").read_text(encoding="utf-8"),
    js=(UI_DIR / "map_component.js").read_text(encoding="utf-8"),
)


def render_map(payload, key="trip-map", height=460, on_stop_click=None):
    """Mount the island and return its component state.

    ``on_stop_click`` receives no arguments: it exists to force a rerun when a
    fuel-stop marker is tapped, and the tapped id is read from the returned
    trigger value.
    """
    callbacks = {}
    if on_stop_click is not None:
        callbacks["on_stop_click_change"] = on_stop_click
    data = dict(payload)
    data.setdefault("tiles", tiles_config())
    return MAP_COMPONENT(
        key=key,
        data=data,
        height=height,
        **callbacks,
    )
