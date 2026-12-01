# ADR 0006 — MapLibre island in a Streamlit v2 component (folium retired)

**Status:** Accepted. P0 spike passed on a real phone (2026-12-01). Supersedes the
folium/st_folium map described in the app shell; amends ADR 0001 (delivery is now
phone-only, desktop layout is not maintained).

## Context

The product morphed into a navigation app, so the map has to survive two things a
server-rendered map cannot:

1. **A rerun every few seconds while driving.** `st_folium` rebuilds the Leaflet
   map from Python-generated HTML on every interaction, which loses camera
   position and cannot be driven by `watchPosition`.
2. **Client state.** Off-route detection, follow-cam, voice prompts and a wake
   lock all need a live object that outlives a Streamlit script run.

Verified on this machine before any of `app.py` was rewritten:

| Fact | Evidence |
|---|---|
| `st.components.v2` components are **not sandboxed and not an iframe**; JS runs with app-page DOM privileges | `streamlit/components/v2/__init__.py` docstring, Streamlit 1.67 |
| The component's `js` is an **ES module** (`export default function(component)`), and it can import a CDN as ESM | existing `_STATION_OPTIONS_COMPONENT` in `app.py` |
| The DOM node and module scope **persist across reruns** (that component keys a `WeakMap` by root) | same |
| MapLibre GL JS v6 loads as bare ESM from unpkg, worker own-blob-laundered | `dist/maplibre-gl.mjs` + `maplibre-gl-worker.mjs` both 200, no bare specifiers |
| `pmtiles@4` imports **`fflate` as a bare specifier** → browsers cannot resolve it; `esm.sh` rewrites it | runtime error `Failed to resolve module specifier "fflate"`, then esm.sh graph clean |
| `build.protomaps.com` PMTiles sends **no CORS headers** even with `Origin`; `data.source.coop/.../v4.pmtiles` sends `access-control-allow-origin: *` **and** `accept-ranges: bytes` (206 on range GET) | curl |
| Glyphs and dark sprite on `protomaps.github.io` are CORS-open | curl |

Phone result (Chromium, over HTTPS): `secureContext: true · geolocation: yes ·
wakeLock: yes · maplibre: 6.20.0 · invocations: 2 · style: loaded` — dark Protomaps
basemap, route line, four markers, and the camera **unchanged across a rerun**.

## Decision

1. **The map is a client island.** `ui/map_component.js` owns a MapLibre instance in
   module scope, keyed by root element in a `WeakMap`; Streamlit only pushes a new
   payload into it.
2. **All geometry is computed in Python.** `map_payload.py` is framework-free and
   unit-tested (`tests/test_map_payload.py`); the island is a dumb renderer. The
   `(lat, lon)` → `[lng, lat]` flip happens in exactly one function.
3. **folium is gone.** No `folium`, no `streamlit_folium`, no click-count plumbing;
   a marker tap is a single `setTriggerValue("stop_click", id)`.
4. **Basemap is Protomaps PMTiles**, key-free, consistent with ADR 0002. Hotlinking
   Source Cooperative is a development convenience; production self-hosts a
   Southern Africa extract (`--bbox=16.3,-35.0,33.0,-22.0 --maxzoom=14`).
5. **Follow mode lives in the island, not the server.** `watchPosition` updates a
   dot and the follow camera client-side. GPS never calls `setStateValue` — that
   would rerun the script on every fix. Python is touched only on discrete user
   actions (a stop tap, a replan).
6. **No calibration, by construction.** "Which instruction am I on" is
   `nearest_index(coordinates) → step whose end > index`, using the `start`/`end`
   indices `routing.py` already returns. No hysteresis and no map-matching here;
   off-route detection and replanning are specified separately in **ADR 0007**.
7. **Voice is `speechSynthesis`, screen-stay-on is `navigator.wakeLock`.** Both are
   best-effort and both require a secure context, which is why HTTPS is now a
   prerequisite rather than a nicety.

### Frozen for this phase

Auto-reroute (now ADR 0007) · heading-up camera · lane guidance · turn-verb phrasing
was in this list until 2026-12-02: the routers were already returning a sentence per
maneuver and `_steps()` was discarding it, so the banner now reads "Turn right onto
the R513 · 2 km in" · offline PMTiles beyond browser caching · desktop layout.

## Consequences

- **Payload logic is testable, the island is not.** There is no JS test harness;
  the mitigation is that the island holds as little logic as possible.
- **Streamlit 1.67 is now load-bearing.** `st.components.v2` is new; upgrading it
  is a deliberate act, not a patch bump.
- **A phone in a car needs HTTPS.** `127.0.0.1` is a secure context, `192.168.x.x`
  is not, so GPS and wake lock need a tunnel or a local CA.
- **Battery is the real cost** of owning the screen. WebGL nav is heavier than the
  raster-Leaflet equivalent; the lever is style complexity, not code.
- The spike page (`pages/Map_spike.py`, `ui/spike_map.js`) is disposable and should
  be deleted once the real island is confirmed on a drive.
