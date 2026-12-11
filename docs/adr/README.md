# Decision records, by theme

Twenty-nine records, in the order they were written. The table in `README.md` is the
chronological list; this is the same set grouped so a question ("how does the map
work?") lands on the relevant two or three instead of all of them.

Statuses mean what they say: **(proposed)** is unbuilt, *(not verified)* is built and
unchecked against reality.

## Getting the app to a driver

| ADR | Record |
|---|---|
| [0001](0001-delivery-pwa.md) | Ship a PWA; Streamlit as ops console — its React client was later replaced by 0013 |
| [0023](0023-installable-now.md) | Installable without a service worker: manifest, icons, head tags, gated on Chrome's own verdict |
| [0024](0024-the-proxy-a-worker-needs.md) | *(proposed)* The proxy a service worker would need — and why it is not worth a hop yet |

## Data and providers

| ADR | Record |
|---|---|
| [0002](0002-self-host-ors.md) | Self-host OpenRouteService for production |
| [0003](0003-area-safety-h3.md) | Safety data is area-level: it ranks, never filters |
| [0004](0004-live-incident-delay-model.md) | *(proposed)* Model live-incident delay on the plan |
| [0005](0005-tomtom-orbis-provider-boundary.md) | TomTom Orbis behind a provider boundary + usage accounting; G2 (polygon avoidance) failed |
| [0008](0008-provider-outage-fallback.md) | Degrade to a second vendor when the primary is unreachable |
| [0009](0009-incident-source-merge.md) | Merge vendor and community incidents; location decides |
| [0011](0011-incident-geometry-as-lines.md) | Draw an incident on the road it occupies |

## The island (map, guidance, screen)

| ADR | Record |
|---|---|
| [0006](0006-maplibre-client-island.md) | MapLibre island in a Streamlit v2 component; folium retired |
| [0013](0013-island-owns-the-shell.md) | The island owns the shell: full-bleed map, bottom sheet, planning in the sheet |
| [0017](0017-guidance-hud-and-plan-bar.md) | The guidance HUD and an ETA-led sheet |
| [0020](0020-fixed-panel-and-local-suggestions.md) | Fixed panel, start where you are, guidance starts muted |
| [0022](0022-what-the-driver-needs.md) | Settings above the plan button, paperwork leaves while driving |
| [0026](0026-a-closure-you-could-not-tap.md) | A closure's road stretch is tappable — the dot was the only listener |
| [0027](0027-the-map-that-was-300-pixels-tall.md) | A CSS specificity tie made the map 300 px tall in the harness |
| [0028](0028-six-things-the-screen-was-getting-wrong.md) | Arrow for the driver, piles with counts, reduced motion, where-you-are, an honest rail, landscape |
| [0029](0029-which-channel-announces-the-turn.md) | Which channel announces the turn: the live region is gated on the app's own voice |
| [0030](0030-pause-cards-screen-and-corner.md) | Pause before cancel, cards that clamp to the map, the whole screen for the map, a credit dot in the corner |
| [0031](0031-the-camera-had-no-test.md) | The camera had no test: the padding ease could cancel a follow glide |
| [0032](0032-bubbles-become-icons.md) | Markers are glyphs on coloured bubbles; ink derived from the fill |
| [0033](0033-the-apk-path-and-the-stub.md) | The APK path: the HTTP stub proves the seam; session state split out of planning |
| [0034](0034-the-app-runs-without-streamlit.md) | The app runs without Streamlit: API + bridge + a real plan/drive check |
| [0035](0035-stops-between-start-and-destination.md) | Stops between start and destination: a list the route follows in order, dragged into place, and kept through a detour |
| [0036](0036-autocomplete-and-who-pays.md) | Autocomplete that asks once, three seconds after the driver stops typing — Geoapify, because ORS's suggest is a deliberate no-op |
| [0037](0037-cars-live-on-the-device.md) | Cars live on the device: first launch asks once, the picker replaces retyping a tank, and the name never leaves `localStorage` |

## Navigation correctness

| ADR | Record |
|---|---|
| [0007](0007-off-route-recalculation.md) | Off-route detection and recalculation *(built, not verified on a drive — `docs/drive-test.md`)* |
| [0015](0015-turn-by-turn-guidance.md) | The manoeuvre ahead, tracked progress, two spoken prompts, arrival, named GPS failures |
| [0016](0016-no-external-directions-handoff.md) | No external directions hand-off: the island is the navigation |

## Performance

| ADR | Record |
|---|---|
| [0019](0019-plan-latency.md) | A plan in three seconds: pooling, bounded fan-out, corridor cache, route before fuel plan |
| [0025](0025-the-basemap-is-ours.md) | The basemap comes from our own origin; 12.2 s cold load cut to 5.2 s |

## How the code is shaped

| ADR | Record |
|---|---|
| [0010](0010-splitting-app-py.md) | Split `app.py` into a page and eight modules |
| [0012](0012-splitting-garages-py.md) | Split `Garages.py` into four modules |
| [0014](0014-island-js-test-harness.md) | Extract the island's maths to `map_math.js` and test it with `node --test` |
| [0018](0018-vendored-browser-dependencies.md) | The island runs only code we ship: vendored, pinned, checksummed |

## Feedback from the driver

| ADR | Record |
|---|---|
| [0021](0021-suggestions-are-feedback.md) | Suggestions are the user's feedback: one JSON file per idea, no account |
