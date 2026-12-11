"""Streamlit mounting for the MapLibre island.

Registers an ``st.components.v2`` component once, then mounts it with a
JSON payload built by :mod:`map_payload`. Nothing here knows about folium.
"""

from pathlib import Path

import streamlit as st

# Where the basemap comes from lives in `basemap` (no Streamlit), because the HTTP
# API needs the same answer. Re-exported here so existing callers and tests keep
# importing it from the view module they always did.
from basemap import (  # noqa: F401
    DEFAULT_TILES,
    LOCAL_TILES_DIR,
    LOCAL_TILES_NAME,
    LOCAL_TILES_URL,
    MAX_STATIC_BYTES,
    TILES_ENV,
    local_tiles_available,
    tiles_config,
)

UI_DIR = Path(__file__).resolve().parent / "ui"

# The island is composed in this order. The head tags first (the manifest link and
# the safe-area viewport must exist before anything measures the screen), then maths
# (the tested half, which depends on nothing in the DOM), then the map, the sheet,
# the suggestions, the follow loop, and the mount last so `export default` is the
# module's entry point.
ISLAND_JS = (
    "pwa.js",
    "map_math.js",
    "map_layers.js",
    "map_cars.js",
    "map_sheet.js",
    "map_feedback.js",
    "map_nav.js",
    "map_component.js",
)

# Where the basemap comes from is imported at the top of the module (see above):
# `basemap` has no Streamlit in it, and the HTTP API needs the same answer.

_MAP_HTML = """
    <link rel="stylesheet" href="/app/static/vendor/maplibre-gl.css">
    <div class="mm-map">
        <div class="mm-map__canvas"></div>

        <!-- Guidance chrome is one column: the card, then the manoeuvre after
             it. A wrapper rather than two absolute boxes, so a two-line
             instruction pushes the "then" pill down instead of under the card. -->
        <div class="mm-hud">
            <section class="mm-nav" data-role="nav" data-tone="info" hidden
                     aria-live="polite" aria-atomic="true">
                <div class="mm-nav__glyph" data-role="glyph" hidden></div>
                <div class="mm-nav__text">
                    <div class="mm-nav__distance" data-role="distance" hidden></div>
                    <div class="mm-nav__instruction" data-role="banner"></div>
                </div>
            </section>
            <!-- What is coming, next to where to go: a fuel stop or an incident
                 ahead on this road. The trip's own totals stay in the panel and
                 step out of the way while driving (ADR 0022). -->
            <div class="mm-next" data-role="next-point" data-kind="stop" hidden></div>
            <div class="mm-then" data-role="then" hidden></div>
        </div>

        <div class="mm-rail" data-role="rail">
            <button type="button" data-role="mute" aria-label="Mute voice guidance"
                    aria-pressed="false" hidden></button>
            <button type="button" data-role="recenter" aria-label="Recentre on me"
                    hidden></button>
        </div>

        <!-- Suggestions: the way out of the app. Top left, and hidden while
             driving — the guidance column owns the top of the screen then, and
             nobody should be invited to type at a hundred. Where it goes is a
             delivery decision (ADR 0021): one file per idea, in an inbox on the
             machine serving the app. -->
        <div class="mm-suggest">
            <button type="button" class="mm-suggest__button" data-role="suggest"
                    aria-expanded="false" aria-controls="mm-suggestions">Suggestions</button>
            <form class="mm-suggest__panel" id="mm-suggestions"
                  data-role="suggestions" hidden>
                <p class="mm-suggest__title">Suggest an improvement</p>
                <textarea class="mm-suggest__text" data-role="suggestion-text"
                          rows="3" maxlength="2000" enterkeyhint="done"
                          aria-label="Your suggestion"
                          placeholder="What would make this better?"></textarea>
                <div class="mm-suggest__row">
                    <button type="button" class="mm-suggest__send"
                            data-role="suggestion-send">Send</button>
                </div>
                <p class="mm-suggest__note" data-role="suggestion-note"
                   data-tone="info" hidden></p>
            </form>
        </div>

        <div class="mm-speed" data-role="speed" hidden>
            <strong data-role="speed-value">0</strong><span>km/h</span>
        </div>

        <!-- The trip panel. Fixed, not a drawer: sized to its content and docked
             to the bottom of the map. Pulling the old sheet up revealed the rows
             that were already on screen, and nothing else. -->
        <section class="mm-sheet" data-role="sheet" hidden>
            <!-- The trip's inputs, in the panel rather than on the page: there is
                 nothing above the map any more (ADR 0013 phase 3). A real form
                 element, so Enter submits and phones offer their keyboards. -->
            <form class="mm-plan" data-role="plan-pane" hidden>
                <div class="mm-plan__fields">
                    <label class="mm-plan__field">
                        <span>From</span>
                        <input data-role="plan-start" type="text" autocomplete="off"
                               enterkeyhint="next" maxlength="120"
                               placeholder="A town or an address">
                    </label>
                    <!-- Stops go between From and To, in the order they are visited.
                         Rendered by the island, because how many there are is the
                         driver's business. -->
                    <div class="mm-plan__vias" data-role="plan-vias"></div>
                    <!-- One stop row, cloned when "+" is tapped. A template keeps the
                         markup with the rest of the form instead of building eight
                         elements in JS, and keeps the labels where they are edited. -->
                    <template data-role="via-template">
                        <div class="mm-plan__via" data-role="via">
                            <button type="button" class="mm-plan__via-handle"
                                    data-role="via-handle"
                                    aria-label="Reorder stop">≡</button>
                            <label class="mm-plan__field">
                                <span>Stop</span>
                                <input data-role="via-input" type="text"
                                       autocomplete="off" enterkeyhint="next"
                                       maxlength="120"
                                       placeholder="A town or an address">
                            </label>
                            <button type="button" class="mm-plan__via-remove"
                                    data-role="via-remove"
                                    aria-label="Remove stop">×</button>
                        </div>
                    </template>
                    <div class="mm-plan__field mm-plan__field--to">
                        <span>To</span>
                        <div class="mm-plan__to">
                            <input data-role="plan-to" type="text" autocomplete="off"
                                   enterkeyhint="go" maxlength="120"
                                   aria-label="Destination"
                                   placeholder="A town or an address">
                            <button type="button" class="mm-plan__add"
                                    data-role="plan-add-via" aria-label="Add a stop"
                                    title="Add a stop">+</button>
                        </div>
                    </div>
                    <!-- Candidates for a half-typed destination. Filled by the island
                         from the payload, only after the driver stops typing. -->
                    <ul class="mm-plan__suggestions" data-role="plan-suggestions"
                        role="listbox" aria-label="Place suggestions" hidden></ul>
                </div>
                <p class="mm-plan__error" data-role="plan-error" hidden></p>
                <details class="mm-plan__more" data-role="plan-more">
                    <summary>
                        <!-- Fuel pump, inline like the turn glyphs: an icon font or
                             a CDN request would be another thing to trust. -->
                        <svg class="mm-plan__icon" viewBox="0 0 24 24" fill="none"
                             stroke="currentColor" stroke-width="2"
                             stroke-linecap="round" stroke-linejoin="round"
                             aria-hidden="true">
                            <path d="M6 21V6a3 3 0 0 1 3-3h2a3 3 0 0 1 3 3v15"/>
                            <path d="M4 21h12"/>
                            <path d="M8 8h4"/>
                            <path d="M14 11h2a2 2 0 0 1 2 2v3.5a1.9 1.9 0 0 0 3.8 0V8.5L19 5"/>
                        </svg>
                        <span>Fuel &amp; options</span>
                    </summary>
                    <!-- The car, not the numbers: a driver switches cars far more often
                         than they change a tank size. The tank and economy below are the
                         selected car's, and editing them edits that car. -->
                    <div class="mm-plan__car">
                        <select class="mm-plan__car-pick" data-role="car-select"
                                aria-label="Car"></select>
                        <button type="button" class="mm-plan__car-add"
                                data-role="car-add" aria-label="Add a car">Add</button>
                    </div>
                    <div class="mm-plan__grid">
                        <label class="mm-plan__field">
                            <span>Tank (L)</span>
                            <input data-role="plan-tank" type="number"
                                   inputmode="numeric" step="5">
                        </label>
                        <div class="mm-plan__row">
                            <label class="mm-plan__field">
                                <span data-role="plan-economy-label">Economy (km/L)</span>
                                <input data-role="plan-economy" type="number"
                                       inputmode="decimal" step="0.5">
                            </label>
                            <!-- Converts what is already in the field, rather than
                                 just relabelling it: type 15, tap, read 6.7. -->
                            <button class="mm-plan__unit" data-role="plan-unit"
                                    type="button" aria-label="Switch fuel-economy units">km/L</button>
                        </div>
                        <label class="mm-plan__field">
                            <span>Alternatives</span>
                            <select data-role="plan-radius"></select>
                        </label>
                    </div>
                    <p class="mm-plan__range" data-role="plan-range"></p>
                    <label class="mm-plan__toggle">
                        <input data-role="plan-incidents" type="checkbox">
                        <span>Show live incidents</span>
                    </label>
                    <label class="mm-plan__toggle">
                        <input data-role="plan-avoid" type="checkbox">
                        <span>Avoid blocked roads (live)</span>
                    </label>
                </details>
                <!-- The one thing to press, last: the settings open above it, so
                     the thumb ends where the action is (ADR 0022). -->
                <button class="mm-plan__go" data-role="plan-go" type="submit">
                    Plan route
                </button>
            </form>
            <div class="mm-sheet__head" data-role="trip-head">
                <div class="mm-sheet__stats">
                    <strong class="mm-sheet__eta" data-role="eta"></strong>
                    <span class="mm-sheet__sub" data-role="eta-sub"></span>
                </div>
                <div class="mm-sheet__actions" data-role="sheet-actions">
                    <button type="button" data-role="edit" hidden>Edit trip</button>
                    <button type="button" data-role="recalc" hidden>Recalculate</button>
                    <button type="button" data-role="cancel" hidden>Cancel</button>
                    <button type="button" data-role="start" hidden>Start navigation</button>
                </div>
                <!-- The trip's own totals (fuel, stops) sit below the actions:
                     the sheet leads with the answer, not with the paperwork. -->
                <p class="mm-sheet__title" data-role="sheet-title"></p>
            </div>
            <div class="mm-sheet__rows" data-role="sheet-rows"></div>
        </section>

        <!-- First launch: which car is this? Everything here is stored on this
             device and never sent anywhere (map_cars.js, ADR 0037). -->
        <form class="mm-car" data-role="car-form" hidden>
            <h2 class="mm-car__title">Which car is this?</h2>
            <p class="mm-car__note">
                The name, tank and economy stay on this device. Nothing about your
                car is sent to the server.
            </p>
            <label class="mm-plan__field">
                <span>Name</span>
                <input data-role="car-name" type="text" maxlength="40"
                       autocomplete="off" placeholder="My car">
            </label>
            <label class="mm-plan__field">
                <span>Tank (L)</span>
                <input data-role="car-tank" type="number" inputmode="numeric"
                       step="5">
            </label>
            <div class="mm-plan__row">
                <label class="mm-plan__field">
                    <span data-role="car-economy-label">Economy (km/L)</span>
                    <input data-role="car-economy" type="number"
                           inputmode="decimal" step="0.5">
                </label>
                <button class="mm-plan__unit" data-role="car-unit" type="button"
                        aria-label="Switch fuel-economy units">km/L</button>
            </div>
            <p class="mm-plan__error" data-role="car-error" hidden></p>
            <button class="mm-plan__go" data-role="car-save" type="submit">Save car</button>
            <button class="mm-car__later" data-role="car-cancel" type="button">
                Not now
            </button>
        </form>
    </div>
"""

def component_js():
    """The island's module: pure maths first, then map, sheet, nav, and the mount.

    Concatenated rather than imported. Streamlit loads this as its own module,
    where a relative ``import "./map_math.js"`` cannot resolve — the only base
    URL available is the CDN. One module scope also means the ``export`` keywords
    in map_math.js are simply inert at runtime, while still making the file
    importable by ``node --test``.

    One scope is why the order matters and why the split is by *declaration*:
    functions hoist, so they can be called from any file, but a top-level ``const``
    is evaluated where it stands. `tests/test_map_component_js.py` fails on a
    duplicate top-level name, because that is a silent shadow rather than an error.
    """
    return "\n".join(
        (UI_DIR / name).read_text(encoding="utf-8")
        for name in ISLAND_JS
    )


def component_css():
    """Tokens first, then the island's rules. One stylesheet, no ``@import``.

    The component's CSS is mounted in a shadow root, so an ``@import`` of a
    sibling file would have no URL to resolve against — same constraint as the JS.
    """
    return "\n".join(
        (UI_DIR / name).read_text(encoding="utf-8")
        for name in ("tokens.css", "map_component.css")
    )


MAP_COMPONENT = st.components.v2.component(
    "mappymakey_map",
    html=_MAP_HTML,
    css=component_css(),
    js=component_js(),
)


def render_map(
    payload,
    key="trip-map",
    height=460,
    on_stop_click=None,
    on_place_query=None,
):
    """Mount the island and return its component state.

    ``on_stop_click`` receives no arguments: it exists to force a rerun when a
    fuel-stop marker is tapped, and the tapped id is read from the returned
    trigger value. ``on_place_query`` is the same shape for the autocomplete field:
    the island asks after the driver has stopped typing, and the answer comes back
    in the payload.
    """
    callbacks = {}
    if on_stop_click is not None:
        callbacks["on_stop_click_change"] = on_stop_click
    if on_place_query is not None:
        callbacks["on_place_query_change"] = on_place_query
    data = dict(payload)
    data.setdefault("tiles", tiles_config())
    return MAP_COMPONENT(
        key=key,
        data=data,
        height=height,
        **callbacks,
    )
