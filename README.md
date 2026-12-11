# MappyMakey

[![tests](https://github.com/Caapriii/MappyMakey/actions/workflows/tests.yml/badge.svg)](https://github.com/Caapriii/MappyMakey/actions/workflows/tests.yml)

**Fuel-aware long-distance trip planning for South Africa — plan, fuel, live incidents and
turn-by-turn guidance in one installable app, with no hand-off to another maps app.**

Most planners let you *add* fuel stops. MappyMakey **derives** them: give it your tank size and
consumption, and it works out where you have to stop for fuel, then plans the route through those
stops. On top of that it layers the live incidents South African drivers actually care about —
closures, protests, jams — and can reroute around them inside a detour budget you set.

**Scope, as it stands.** One Streamlit process *is* the product: the page, the planning engine, and
the MapLibre island that draws the map and drives the guidance. It installs to a phone's home
screen and opens full-screen (**ADR 0023**), serves its own basemap instead of borrowing one
(**ADR 0025**), and the only things it sends anywhere are the metered provider calls a plan needs.

It is **not** a multi-user service, and it is not a prototype waiting for a rewrite. ADR 0001
sketched a React client behind a FastAPI backend; ADR 0013 replaced that by making the island the
client, and the single-user constraint is deliberate — no accounts, no quotas, no billing. What is
left on the platform list — auth, rate limits, offline — is written down in
[`plan.md`](plan.md) rather than assumed.

![Runtime architecture](docs/architecture.svg)

---

## What it does — and what it deliberately doesn't

| Working today | Not built (on purpose) |
|---|---|
| Geocode start/destination (street-level, ZA-scoped) | Lane guidance icons |
| Turn-by-turn: an arrow, the distance at hero size, the instruction, and the turn after it (ADR 0017) | Offline maps, and the automatic install prompt (ADR 0024 has the proxy that would give both) |
| Two spoken prompts per manoeuvre, arrival announced, muted until asked (ADR 0020) | Accounts, multi-user, billing |
| The next fuel stop or incident named under the turn card — "Fuel stop in 45 km" (ADR 0022) | iOS-specific tuning |
| Derive fuel stops from tank size × consumption | Desktop layout (this is a phone app) |
| Alternative stations within a radius, with detour cost | |
| Live incidents placed on the route and drawn along the road where the vendor surveys it, dashed when approximate | |
| Detour around blockages inside a km budget | |
| Off-route detection + recalculation from your position | |
| Follow view: GPS dot, follow camera, wake lock, speed, ETA-led panel | |
| Installs to the home screen; opens standalone with no browser chrome; start defaults to the phone's position (ADR 0023) | |
| A feedback channel that reaches the developer: type it, press Send, it lands as a file (ADR 0021) | |
| Its own basemap, served same-origin — 5 s cold instead of 12 s (ADR 0025) | |

The honest one-liner: **the whole trip in one app — plan, fuel, incidents, turn-by-turn — with no
hand-off to another maps app**, plus planning intelligence the commercial apps don't do.

---

## Quickstart

```bash
git clone https://github.com/Caapriii/MappyMakey.git
cd MappyMakey

python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env               # then add your keys
streamlit run app.py               # http://127.0.0.1:8501
```

**Requires Python 3.14 and Streamlit 1.67+** (the map uses `st.components.v2`, which is new).
That is exactly what CI runs and what the pinned `requirements.txt` was verified against.

**Basemap:** if `static/tiles/za.pmtiles` exists, the app serves it itself — same origin,
Range answered from disk in ~2 ms, and a phone needs no extra route (**ADR 0025**). Without
it you get the public Protomaps mirror, whose CDN takes ~1.2 s per range request: a cold
map load measured **12 s** against the mirror and **5 s** from disk. One `pmtiles extract`
is all it takes (`docs/tiles.md`, and mind the 200 MiB size Streamlit will serve).

### Install it on a phone

The app is installable (**ADR 0023**), and `http://127.0.0.1:8501` counts as a secure
context, so it installs on the machine that runs it. A phone needs HTTPS — any tunnel
or proxy with a certificate will do, because the manifest is served same-origin from
`/app/static/`.

- **Android / desktop Chrome:** menu → *Install MappyMakey* (or the install icon in
  the address bar). Opens standalone, no browser chrome.
- **iOS Safari:** Share → *Add to Home Screen*.

There is no automatic install prompt: that needs a service worker, and Streamlit's
static files cannot host one for the app's scope (**ADR 0024** has the proxy that
would change it). The same reason means there is no offline mode — the app is
server-driven by design.

### The APK

For a drive there is an actual Android app: `android/` is a Capacitor shell around the
same island, talking to `api/` instead of Streamlit (**ADR 0034**).

```bash
. tools/android_env.sh                    # JDK 17 + SDK, at ~/mm-toolchain
python -m api --host 0.0.0.0 --port 8912
cloudflared tunnel --url http://localhost:8912

python tools/build_web.py && npx cap sync android
cd android && ./gradlew assembleDebug     # → app/build/outputs/apk/debug/app-debug.apk
```

On launch it asks for the tunnel address — every launch, because a `trycloudflare` host
changes whenever the tunnel restarts — with a one-tap paste of the link you copied, and
the basemap comes down that same tunnel: the API serves the extract with Range. A
straight answer. Full runbook, including why the toolchain lives outside this repo:
`docs/apk.md`.

### Keys you need

| Variable | Used for | Where |
|---|---|---|
| `ORS_API_KEY` | geocoding + directions (including polygon avoidance) | [openrouteservice.org](https://openrouteservice.org/dev/#/signup) — free tier |
| `GEOAPI_API_KEY` | fuel stations along the corridor + OSM amenity details | [geoapify.com](https://www.geoapify.com/) — free tier |
| `TOMTOM_API_KEY` | optional; only `tools/spike_orbis.py` uses it | developer.tomtom.com |

Keys stay server-side. The browser gets no key at all: the basemap is key-free PMTiles, and every
metered call is made from Python.

### Testing it on a phone (important)

`navigator.geolocation` and `navigator.wakeLock` only work in a **secure context**. `http://127.0.0.1`
counts as secure; `http://192.168.x.x` does **not**. So for a real drive you need HTTPS — a tunnel
(`cloudflared tunnel --url http://localhost:8501`) or a local CA with Caddy. Without it the follow
view silently has no GPS.

---

## Architecture

One Python process does all the thinking; one browser island does all the drawing. The interesting
part is what *doesn't* cross the boundary.

```
┌───────────────────────── phone browser ─────────────────────────┐
│  Streamlit page shell              MapLibre island (app shell)  │
│  (app.py: shell → plan → map → stop)  (ui/*.js, composed)        │
└────────────┬─────────────────────────────────▲──────────────────┘
             │ rerun on interaction            │ data = JSON payload
             │                                 │ triggers: stop_click, recalc,
             │                                 │           plan, suggest
┌────────────▼─────────────────────────────────┴──────────────────┐
│  Python app layer (one Streamlit process)                       │
│  routing · stations · alternatives · incidents · trip_planning  │
│  plan_inputs · sheet_model · map_payload · trip_data            │
│  suggestions.py → var/suggestions/*.json                 (0021) │
│  serves static/tiles/za.pmtiles with Range, same origin  (0025) │
└────────────┬────────────────────────────────────────────────────┘
             │ HTTPS (keys server-side)
┌────────────▼────────────────────────────────────────────────────┐
│  ORS · Geoapify · live incident feed                            │
└─────────────────────────────────────────────────────────────────┘
```

Three invariants worth knowing:

1. **GPS ticks never touch the server.** `watchPosition` updates a marker and the camera inside the
   island. Calling `setStateValue` there would rerun the whole script on every fix; the island
   deliberately doesn't. Python hears from the client only on discrete events (a stop tap, a
   recalculate).
2. **Geometry is Python.** Fuel legs, detour budget, stop selection, coordinate flipping and the
   manoeuvre table all live in `map_payload.py` — pure, framework-free, unit-tested. JavaScript
   renders; it does not decide.
3. **The basemap is read straight from a tileset** by the browser (PMTiles over HTTP range
   requests): no tile proxy, no tile key, no server hop per pan. Since ADR 0025 that archive is
   served from this app's own origin (`static/tiles/za.pmtiles`), so a pan is a disk read rather
   than a round trip to somebody else's CDN.

### The follow loop

```mermaid
sequenceDiagram
    participant D as Driver
    participant I as MapLibre island
    participant P as Python app layer
    D->>I: taps Start
    I->>I: watchPosition + wake lock
    loop every GPS fix
        I->>I: move dot, follow camera, pick next manoeuvre
        I-->>D: instruction card + "then" line + spoken prompt
    end
    Note over I,P: no server round-trip while driving
    D->>I: taps Recalculate
    I->>P: setTriggerValue(recalc, position)
    P->>P: reroute from here to the next stop
    P->>I: new payload
```

"Which instruction am I on" is `trackIndex(geometry, previous fix) → the span the fix is inside →
the manoeuvre at that span's *end*`, using the `start`/`end` way-point indices the router already
returns. The index is tracked forward from the last fix (40 km ahead, 5 km back, re-anchored by a
full scan when the window lands more than a kilometre from the driver). No map-matching, no
hysteresis, no tuning sessions on real roads — the calibration problem is deleted rather than solved,
and the window is what stops a route that reuses its own geometry (an out-and-back, a detour that
doubles back) resolving to the wrong pass.

Two details that are easy to get backwards, and were:

- A step's sentence belongs to the manoeuvre at its **start**. While inside span `i` the turn ahead
  is `steps[i + 1]`, measured to `steps[i].end`. Reading `steps[i]` announced the turn the driver had
  just taken, at the distance to the next one.
- The distance is measured from the fix to the *next vertex* and then along cumulative distance. Summing
  from the fix to the tracked vertex first walks backwards by up to half a vertex spacing, which is why
  a figure below one vertex spacing used to be unreachable on 160 m-spaced TomTom geometry.

### What the driver actually sees

One dark card at the top of the map (**ADR 0017**): the turn arrow, the distance at hero size
(`800 m`), and the instruction under it (`Go straight onto Troye Street`). Below the card, a pill for
the manoeuvre *after* that one, so a lane can be picked before the turn rather than after it, and
under that the next thing on the road — `Fuel stop in 45 km`, `Closure in 3 km` — named and measured
(**ADR 0022**). The right edge carries circular mute and recentre buttons; the bottom-left carries
current speed when the fix reports one. Examples come from a real Pretoria→Cape Town plan, not a mock.

Below the map, the panel leads with the answer — the ETA in green (`14 h 22 min`), then
`1464 km · arrive 08:11`, then the pills: `Start navigation` in the accent colour before a drive,
`Pause` and `Recalculate` during one, and — once paused — `Resume` beside a red `Cancel`, so ending a
trip is never one stray thumb away (**ADR 0030**). It is fixed rather than draggable (**ADR 0020**): sized to
what it is showing, docked to the bottom, and it does not move, so the ETA and the buttons are always
in the same place. The trip's totals and the incident rows scroll inside it while planning, and step
out of the way once the drive starts (**ADR 0022**) — the next thing on the road is on the map, not
in a list of counts.

The start field fills itself from the phone (`Current location`) and asks for location permission as
the panel opens; tapping it lets you type a place instead. Voice guidance starts muted. A
`Suggestions` button, top left while you are planning, is how a user tells me what to fix: type it,
press Send, and it lands as a file in `var/suggestions/` on this machine — no account, no third
party, nothing about the trip attached (**ADR 0021**). `python tools/suggestions.py` reads it.

### Verifying the follow loop without a car

`tools/nav_harness.py` mounts the real island against a synthetic route with `navigator.geolocation`
and `speechSynthesis` replaced by stubs (`window.__fix(lat, lon)`, `window.__spoken`), and
`tools/nav_check.py` drives it and asserts what a driver would see — the banner, both spoken
prompts, arrival, the off-route countdown and the recalculate trigger:

```bash
python tools/nav_harness.py --serve          # then poke window.__fix() by hand
python tools/nav_check.py                    # 105 checks, no GPS needed
python tools/nav_check.py --cdp http://127.0.0.1:9222   # drive the visible window instead
python tools/pwa_check.py                    # 22 checks: Chrome's own installability verdict
python tools/ui_audit.py                     # the running app: tap sizes, contrast, geometry
```

`--cdp` attaches to the window started by `tools/dev_browser.sh` rather than launching
its own headless copy: a failure is then on screen as it happens, and MapLibre is
composited by real hardware. That matters — headless Chromium paints the map badly
enough that a rendering bug and a capture artefact look identical, which is how the
blank strip under the sheet survived a passing test suite.

```bash
tools/dev_browser.sh                         # visible Helium + CDP on 9222
```

Neither needs OS location access. A real drive still does (see "Testing it on a phone"): what a
browser cannot be asked about is how the camera and the screen behave at 120 km/h.

---

## Design decisions

Decisions are recorded as ADRs, including the ones that *failed* verification.

| ADR | Decision |
|---|---|
| [0001](docs/adr/0001-delivery-pwa.md) | Ship a PWA; keep Streamlit as the ops console *(its React client was replaced by 0013 — the island is the product — and delivery arrived as 0023)* |
| [0002](docs/adr/0002-self-host-ors.md) | Self-host OpenRouteService for production |
| [0003](docs/adr/0003-area-safety-h3.md) | Safety data is area-level: it ranks, never filters |
| [0004](docs/adr/0004-live-incident-delay-model.md) | Model live-incident delay on the plan *(proposed)* |
| [0005](docs/adr/0005-tomtom-orbis-provider-boundary.md) | TomTom Orbis behind a provider boundary + usage accounting. Gates G1/G3/G4 passed; **G2 (polygon avoidance) failed**, so avoid-polygons stay on ORS |
| [0006](docs/adr/0006-maplibre-client-island.md) | MapLibre island in an `st.components.v2` component; folium retired |
| [0007](docs/adr/0007-off-route-recalculation.md) | Off-route detection + recalculation *(implemented, not yet verified on a drive)* |
| [0008](docs/adr/0008-provider-outage-fallback.md) | Degrade to a second vendor when the primary is unreachable — written during the 2026-12-04 HeiGIT outage |
| [0009](docs/adr/0009-incident-source-merge.md) | Merge vendor and community incidents; location decides, nothing is discarded |
| [0010](docs/adr/0010-splitting-app-py.md) | Split `app.py` into a 150-line page and eight modules, by relocation only |
| [0011](docs/adr/0011-incident-geometry-as-lines.md) | Keep the vendor's road geometry and draw incidents as lines; drop anything off the route |
| [0012](docs/adr/0012-splitting-garages-py.md) | Split `Garages.py` into geometry, search, details and planner — no compatibility façade |
| [0013](docs/adr/0013-island-owns-the-shell.md) | The island owns the shell: full-bleed map, bottom sheet, planning in the sheet *(phases 0–4 done)* |
| [0014](docs/adr/0014-island-js-test-harness.md) | Extract the island's maths to `ui/map_math.js` and test it with `node --test` |
| [0015](docs/adr/0015-turn-by-turn-guidance.md) | The manoeuvre *ahead* (a step's sentence belongs to its start), tracked progress, two spoken prompts, arrival, and named GPS failure states *(verified in a browser; not yet on a drive)* |
| [0016](docs/adr/0016-no-external-directions-handoff.md) | Delete the Google Maps hand-offs: the island is the navigation, and nothing hands the drive to another app |
| [0017](docs/adr/0017-guidance-hud-and-plan-bar.md) | The guidance HUD (hero distance, glyph, "then" line, ETA-led sheet) and a plan bar whose fields are one tap away |
| [0018](docs/adr/0018-vendored-browser-dependencies.md) | The island runs only code we ship: MapLibre/pmtiles/basemaps vendored into `static/vendor/`, pinned and checksummed, no CDN |
| [0019](docs/adr/0019-plan-latency.md) | A plan in three seconds: pooled connections, bounded fan-out, per-chunk corridor cache, and the route drawn before its fuel plan |
| [0020](docs/adr/0020-fixed-panel-and-local-suggestions.md) | The trip panel is fixed, the start defaults to the phone's position, and guidance starts muted *(its suggestions decision is superseded by 0021)* |
| [0021](docs/adr/0021-suggestions-are-feedback.md) | Suggestions are the user's feedback: one JSON file per idea in `var/suggestions/`, read with `tools/suggestions.py` — no account, no token in the browser |
| [0022](docs/adr/0022-what-the-driver-needs.md) | The settings sit above the plan button, the panel's planning paperwork leaves while driving, and the next stop or incident is named under the turn card |
| [0023](docs/adr/0023-installable-now.md) | Installable without a service worker: manifest, icons and head tags injected by the island, gated on Chrome's own `Page.getInstallabilityErrors` |
| [0024](docs/adr/0024-the-proxy-a-worker-needs.md) | *(proposed, not built)* The proxy that would let a service worker own `/` — the install prompt and an offline fallback page, and why that is not worth a hop yet |
| [0025](docs/adr/0025-the-basemap-is-ours.md) | The basemap comes from our own origin: Streamlit serves PMTiles with Range, so a local extract cut a 12 s cold load to 5 s — and the CDN's 1.2 s per-range floor is why |
| [0026](docs/adr/0026-a-closure-you-could-not-tap.md) | A closure's road stretch is tappable: a transparent hit layer over the line opens the dot's own card (the dot was the only listener, and on touch it is a 22 px target) |
| [0027](docs/adr/0027-the-map-that-was-300-pixels-tall.md) | The map was 300 px tall in the harness because `.maplibregl-map` tied on specificity with `.mm-map__canvas` and won on document order: out-specify it, and watch the panel's height instead of sampling it |
| [0028](docs/adr/0028-six-things-the-screen-was-getting-wrong.md) | The driver's dot is an arrow (it was the same blue circle as congestion), a pile of incidents is one card with a count, motion respects `prefers-reduced-motion`, the first screen shows where you are, the rail offers only what it can do, and landscape gets the whole width |
| [0029](docs/adr/0029-which-channel-announces-the-turn.md) | Which channel announces the turn: `aria-live` on the card and pill only while the app's own voice is muted, so the two never speak at once (closes WCAG 4.1.3) |
| [0030](docs/adr/0030-pause-cards-screen-and-corner.md) | A drive pauses before it can be cancelled (Cancel only exists while paused, and pause releases the GPS watch); cards clamp to the map instead of running off it; the page is as wide as the screen; the map credit is a corner dot that expands |
| [0031](docs/adr/0031-the-camera-had-no-test.md) | The camera had no test, and the panel's padding easement could cancel the follow glide |
| [0032](docs/adr/0032-bubbles-become-icons.md) | Markers are glyphs on coloured bubbles — X for a closure, stacked vehicles for traffic, hazard triangle for a crash, pump, pin, chequered flag — with the ink derived from the fill |
| [0033](docs/adr/0033-the-apk-path-and-the-stub.md) | The APK path: the HTTP stub proves the seam (`coords 301, incidents 2` rendered from a socket), `plan_route`/`page_model` split the session state out, traffic refreshes by 5-minute poll, and background nav gets its own time-boxed spike before any commitment |
| [0034](docs/adr/0034-the-app-runs-without-streamlit.md) | The app runs without Streamlit: `api/server.py` (token-scoped, keyed, rate-limited, and serves the tileset with Range), `web/bridge.js` turning the island's triggers into HTTP with a launch field for the cloudflared tunnel, and a real APK — `tools/apk_check.py` proves plan, fuel stops, a stop tap, drive and fix over the wire (34/34). Wiring the tap found that the plan's second half had been failing silently in the API all along |
| [0035](docs/adr/0035-stops-between-start-and-destination.md) | Stops between start and destination: "+" on the destination adds a row, holding one wiggles the list and drags it into order, and the route follows that order — including through a recalculation, which merges the driver's stops with the fuel stops by distance along the road |
| [0036](docs/adr/0036-autocomplete-and-who-pays.md) | Autocomplete priced like a commodity: the island waits three seconds of quiet before asking, never asks under three characters, caches per query for a day, and cancels a pending question on submit. Geoapify answers, because ORS's `suggest()` is a deliberate no-op. Both place fields ask; the From field still defaults to Current location until it is touched |
| [0037](docs/adr/0037-cars-live-on-the-device.md) | Cars on the device: first launch asks once for name/tank/economy, the plan pane becomes a picker, editing a number edits that car — and the name never leaves `localStorage`, which the app check verifies by capturing every plan request |

Decision records also have a [thematic index](docs/adr/README.md).

---

## Testing

**419 Python tests + 58 JavaScript tests, no network access, ~8 seconds.** On top of those, two
browser suites that need a real Chromium: 105 follow-loop checks (`tools/nav_check.py`) and 22
installability checks (`tools/pwa_check.py`). `tools/ui_audit.py` is the third: it drives the
*running* app and measures what the screen is made of — hit sizes, WCAG contrast, clipped text,
and whether the floating chrome has given way to the panel (see `docs/ui-review.md`).

```bash
pytest -q                                    # 419 passed
tools/node.sh --test 'ui/tests/*.test.mjs'   # 52 passed (fetches node once into var/)
```

`tools/node.sh` exists because `node` is not guaranteed to be on `PATH`: it downloads the
version in `.nvmrc` into `var/tooling/` (gitignored, no sudo) and runs it. Any `node`
invocation below works through it.

### How long a plan takes

```bash
tools/plan_timing.py                     # cold plan, per phase, then a replan
tools/plan_timing.py --repeat 3          # median of three cold runs
```

A cold 1 450 km plan is ~12 s of pipeline (it was 21), and the road is on screen after
~3.5 s because the route is drawn before its fuel plan ([ADR 0019](docs/adr/0019-plan-latency.md)).
A replan that keeps the corridor cache is ~2 s, and planning the same trip again is under
a second. The tool reports each phase so the next optimisation has a number to beat.

| Suite | What it pins down |
|---|---|
| `test_garages.py` | corridor station search, fuel-leg maths, stop placement |
| `test_station_view.py` | the popup wording a driver reads: fuel, toilet fees, nearby features |
| `test_provider_switching.py` | a named provider beats config; a timeout must not replan elsewhere |
| `test_incidents.py` | feed parsing, exact-vs-approximate tiering, corridor placement, detour budget |
| `test_alternatives.py` | radius search, detour cost, station replacement, recalculation |
| `test_geo.py` | a "lat, lon" string is a position and everything else is a place name |
| `test_suggestions.py` | the suggestion inbox: what is stored, what is refused, and the filename never comes from the text |
| `test_tiles.py` | whose basemap wins — env, a local archive under Streamlit's cap, or the public mirror — plus range arithmetic |
| `test_pwa.py` | the manifest says what Chrome needs, icons are the size they claim, colours match the map's tokens |
| `test_app.py` | the Streamlit flow end to end via `AppTest`, including component triggers |
| `test_app_contract.py` | the page's contract: widget keys, session defaults, replan isolation |
| `test_map_payload.py` | coordinate order, radius polygon, bounds, manoeuvre table |
| `test_routing.py`, `test_providers.py`, `test_tomtom_provider.py` | provider response shapes and error paths |
| `test_recalc.py` | off-route detection and replanning from a position |
| `test_secrets.py` | API keys never reach an error message or log line |
| `test_usage.py`, `test_provider_budget.py` | usage accounting and per-plan call budgets |
| `test_map_component_js.py` | the island is seven JS files composed into one module; nothing defined twice |
| `ui/tests/map_math.test.mjs` | `node --test`: the turn ahead, tracked progress, off-route distance, guidance distances, arrival clock, incident lines |

Everything that talks to a provider is faked at the module boundary. The suite also asserts
**budgets** — a plan may not exceed *N* routing calls — rather than only checking outputs.

The client island's maths lives in `ui/map_math.js` and is tested separately, with node's built-in
runner and no dependencies: `node --test 'ui/tests/*.test.mjs'`. That is where the manoeuvre lookup,
progress tracking, off-route detection and the guidance distances are pinned — they have no Python
equivalent to fall back on, and the two bugs that mattered (the turn announced one manoeuvre late, and
a fix snapping to an earlier pass of a route that doubles back) were both in there.

---

## Known limitations

- **No auth.** It is a single-user app you run yourself. Don't expose it publicly as-is.
- **No install prompt, no offline.** Both need a service worker, and Streamlit's static route cannot
  host one for the app's scope, so installing goes through the browser menu or *Add to Home Screen*
  ([ADR 0023](docs/adr/0023-installable-now.md)) and offline waits on the proxy in
  [ADR 0024](docs/adr/0024-the-proxy-a-worker-needs.md).
- **The plan depends on providers.** Geocoding and routing come from HeiGIT's
  OpenRouteService; on 2026-12-04 both its hosts refused connections and took every
  plan with them, so a refusal retries once on Geoapify (whose key is already here
  for fuel stations) before failing. A timed-out *route* is reported instead of
  retried elsewhere: the provider may have served and charged for it, and a second
  one would plan without the same traffic data. A 4xx is never retried
  — see [ADR 0008](docs/adr/0008-provider-outage-fallback.md).
- **The basemap is ours, and that is a 105 MB file you make once.** With `static/tiles/za.pmtiles`
  present the app serves it same-origin — Streamlit answers Range, and the measured cold load went
  **12 s → 5 s** ([ADR 0025](docs/adr/0025-the-basemap-is-ours.md)). Without it, tiles come from
  Protomaps' Source Cooperative mirror at ~1.2 s per range request. Streamlit refuses to serve a
  static file over 200 MiB, which is why the served extract is `--maxzoom=12`; `docs/tiles.md` has
  both extracts, and `tools/serve_tiles.py` for the bigger one on its own port.
- **`core/` is wired for routing, places and traffic.** `routing.geocode()` / `routing.get_route()`
  resolve `core.providers`, so `ROUTING_PROVIDER` / `PLACES_PROVIDER` switch the vendor by config with
  usage accounting on every paid call. Vendor traffic (`TRAFFIC_PROVIDER=tomtom`) is merged with the
  community feed and duplicate markers are collapsed by location
  ([ADR 0009](docs/adr/0009-incident-source-merge.md)) — a live plan went from 49 dots to 26 markers
  with none stacked.
- **Only the vendor surveys road geometry.** A TomTom incident arrives with the `LineString` of the
  road it affects, so it is drawn as a line along that stretch; the community feed publishes a point,
  so its incidents stay dots. The line costs nothing extra — the field was already in the request.
  Only incidents within 1 km of the route appear at all
  ([ADR 0011](docs/adr/0011-incident-geometry-as-lines.md)).
- **Guidance is lite**: road names and distances, no turn verbs or lane guidance.
- **Phone use requires HTTPS**; without a secure context there is no GPS and no wake lock.
- **Battery**: WebGL vector rendering costs more than raster tiles on a long drive.

---

## Roadmap

[`plan.md`](plan.md) is the single roadmap — phased, gated, and updated as phases land.
Only two things are worth duplicating here:

- **Done since v0.3:** installable as a PWA — manifest, icons and the head tags Streamlit
  will not give us (ADR 0023); user suggestions delivered as files, read with
  `tools/suggestions.py` (ADR 0021); the fixed trip panel with the next-point card — "Fuel
  stop in 45 km" (ADRs 0020, 0022); a start that defaults to the phone's position; and the
  basemap served from our own origin, **12 s → 5 s cold** (ADR 0025). Before that: the
  provider boundary, the `app.py`/`Garages.py`/island splits, turn-by-turn guidance,
  vendored libraries and a three-second plan (ADRs 0013, 0015–0019).
- **Not yet verified on a road:** off-route recalculation (ADR 0007) and the camera at
  speed. One test drive has been completed; its write-up is still pending.

---

## Repo layout

```
app.py             the running order of one screen: shell → form → plan → map → stop
shell.py           page CSS, session defaults, and "the route changed" bookkeeping
plan_inputs.py     the trip's inputs as a validated value: ranges, unit conversion,
                   session keys (no widgets — the sheet owns them now)
sheet_model.py     what the trip says, as data: title, actions and rows for the island sheet
suggestions.py     the user's Suggestions box: what is accepted, and the inbox it lands in
stop_view.py       the selected stop: alternatives fetch, picker, reroute
station_view.py    station popup markup + the nearby-stations component
incident_view.py   incident marker colour and popup markup
trip_planning.py   plan pipeline, source merge, live detour, off-route recalculation
trip_data.py       the st.cache_data wrappers — one place where every TTL lives
map_payload.py     pure payload builders — geometry, bounds, manoeuvre table (unit-tested)
map_view.py        mounts the island and decides which basemap it reads
ui/                the island, composed in this order by map_view.ISLAND_JS:
                   pwa.js (head tags: manifest, theme colour, safe-area viewport),
                   map_math.js (pure, node-tested), map_layers.js (style, sources,
                   layers, markers), map_sheet.js (the fixed panel, the plan form,
                   the start field), map_feedback.js (the Suggestions box),
                   map_nav.js (the follow loop), map_component.js (the mount)
static/manifest.json  installability: name, scope, icons, splash colours (ADR 0023)
static/icons/      the mark as SVG + the PNGs the manifest declares; regenerate with
                   tools/make_icons.py (the PNGs are committed, so CI needs no rasteriser)
static/tiles/      the basemap extract (gitignored): served by Streamlit itself, with Range,
                   from this origin — docs/tiles.md, ADR 0025
static/vendor/     the island's libraries, committed and pinned (ADR 0018); regenerate with
                   tools/vendor_ui.py, verified by `--check` in CI
routing.py         geocoding and directions (OpenRouteService)
geo.py             haversine, cumulative distance, polyline, route projection (no HTTP)
stations.py        station model + Geoapify search along a corridor / near a point
station_details.py what a station has: fuel grades, toilets, nearby amenities
fuel_planner.py    the fuel-stop algorithm and its failure budget
alternatives.py    nearby-station search, stop replacement, recalculation
incidents.py       live incident feed, placement on the route, avoidance
incident_text.py   what the feed says: tiers, categories, and the prose parsing
incident_merge.py  two feeds describing one closure: the merge rules
core/              provider boundary + usage accounting + the pooled transport
                   (http.py) and the bounded fan-out (parallel.py)
tools/             live-API spikes, the dev PMTiles server (serve_tiles.py) and the
                   follow-loop harness (nav_harness.py) + its browser assertions
                   (nav_check.py), the visible dev browser (dev_browser.sh), vendoring
                   (vendor_ui.py), node (node.sh), the suggestion inbox reader
                   (suggestions.py), icon rendering (make_icons.py), the installability
                   check (pwa_check.py), the UI audit (ui_audit.py), and the plan's
                   phase timer (plan_timing.py)
tests/             419 tests + 58 JS (node)
docs/adr/          decision records, including failed verifications
docs/payload.md    the Python↔island contract: fields, triggers, invariants
docs/tiles.md      how to extract and serve your own basemap
```

---

## Data and attribution

Map data © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors (ODbL).
Basemap by [Protomaps](https://protomaps.com). Geocoding and routing by
[OpenRouteService](https://openrouteservice.org) (HeiGIT). Fuel station data by
[Geoapify](https://www.geoapify.com). Incident reports come from a community traffic source and are
advisory only — always verify before relying on them.

## Licence

MIT — see [LICENSE](LICENSE).

