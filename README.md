# MappyMakey

[![tests](https://github.com/Caapriii/MappyMakey/actions/workflows/tests.yml/badge.svg)](https://github.com/Caapriii/MappyMakey/actions/workflows/tests.yml)

**Fuel-aware long-distance trip planning for South Africa, with live incidents and a phone-first follow view.**

Most planners let you *add* fuel stops. MappyMakey **derives** them: give it your tank size and
consumption, and it works out where you have to stop for fuel, then plans the route through those
stops. On top of that it layers the live incidents South African drivers actually care about —
closures, protests, jams — and can reroute around them inside a detour budget you set.

It runs as a Streamlit app with a hand-written MapLibre client island, so the map keeps its state
while the GPS moves.

![Runtime architecture](docs/architecture.svg)

---

## What it does — and what it deliberately doesn't

| Working today | Not built (on purpose) |
|---|---|
| Geocode start/destination (street-level, ZA-scoped) | Turn verbs — the router returns road names, so the banner reads `N1 · 12 km in` |
| Derive fuel stops from tank size × consumption | Lane guidance |
| Alternative stations within a radius, with detour cost | Automatic reroute at full nav quality |
| Live incidents placed on the route, dashed when approximate | Offline maps |
| Detour around blockages inside a km budget | Accounts, multi-user, billing |
| Off-route detection + recalculation from your position | iOS-specific tuning |
| Follow view: GPS dot, follow camera, next-manoeuvre banner, speech, wake lock | Desktop layout (this is a phone app) |
| Deep-link handoff to Google Maps / Waze with stops preserved | |

The honest one-liner: **navigation-grade tracking with guidance-lite**, plus planning intelligence
the commercial apps don't do.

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
│  Streamlit page shell                MapLibre island            │
│  (app.py → form/route/stop views)    (ui/map_component.js)      │
└────────────┬─────────────────────────────────▲──────────────────┘
             │ rerun on interaction            │ data = JSON payload
             │                                 │ triggers: stop_click, recalc
┌────────────▼─────────────────────────────────┴──────────────────┐
│  Python app layer (one Streamlit process)                       │
│  routing · Garages · alternatives · incidents · trip_planning   │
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
3. **The basemap is read straight from the tileset** by the browser (PMTiles over HTTP range
   requests). No tile proxy, no tile key, no server hop per pan.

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
        I-->>D: banner + spoken prompt
    end
    Note over I,P: no server round-trip while driving
    D->>I: taps Recalculate
    I->>P: setTriggerValue(recalc, position)
    P->>P: reroute from here to the next stop
    P->>I: new payload
```

"Which instruction am I on" is `nearest_index(geometry) → first step whose end > index`, using the
`start`/`end` way-point indices the router already returns. No map-matching, no hysteresis, no
tuning sessions on real roads — the calibration problem is deleted rather than solved.

---

## Design decisions

Decisions are recorded as ADRs, including the ones that *failed* verification.

| ADR | Decision |
|---|---|
| [0001](docs/adr/0001-delivery-pwa.md) | Ship a PWA; keep Streamlit as the ops console |
| [0002](docs/adr/0002-self-host-ors.md) | Self-host OpenRouteService for production |
| [0003](docs/adr/0003-area-safety-h3.md) | Safety data is area-level: it ranks, never filters |
| [0004](docs/adr/0004-live-incident-delay-model.md) | Model live-incident delay on the plan *(proposed)* |
| [0005](docs/adr/0005-tomtom-orbis-provider-boundary.md) | TomTom Orbis behind a provider boundary + usage accounting. Gates G1/G3/G4 passed; **G2 (polygon avoidance) failed**, so avoid-polygons stay on ORS |
| [0006](docs/adr/0006-maplibre-client-island.md) | MapLibre island in an `st.components.v2` component; folium retired |
| [0007](docs/adr/0007-off-route-recalculation.md) | Off-route detection + recalculation *(implemented, not yet verified on a drive)* |
| [0008](docs/adr/0008-provider-outage-fallback.md) | Degrade to a second vendor when the primary is unreachable — written during the 2026-12-04 HeiGIT outage |
| [0009](docs/adr/0009-incident-source-merge.md) | Merge vendor and community incidents; location decides, nothing is discarded |
| [0010](docs/adr/0010-splitting-app-py.md) | Split `app.py` into a 150-line page and eight modules, by relocation only |

---

## Testing

**228 tests, no network access, ~12 seconds.**

```bash
pytest -q      # 228 passed
```

| Suite | What it pins down |
|---|---|
| `test_garages.py` | corridor station search, fuel-leg maths, stop placement |
| `test_incidents.py` | feed parsing, exact-vs-approximate tiering, corridor placement, detour budget |
| `test_alternatives.py` | radius search, detour cost, station replacement, recalculation |
| `test_app.py` | the Streamlit flow end to end via `AppTest`, including component triggers |
| `test_app_contract.py` | the page's contract: widget keys, session defaults, replan isolation |
| `test_map_payload.py` | coordinate order, radius polygon, bounds, manoeuvre table |
| `test_routing.py`, `test_providers.py`, `test_tomtom_provider.py` | provider response shapes and error paths |
| `test_recalc.py` | off-route detection and replanning from a position |
| `test_secrets.py` | API keys never reach an error message or log line |
| `test_usage.py`, `test_provider_budget.py` | usage accounting and per-plan call budgets |

Everything that talks to a provider is faked at the module boundary. The suite also asserts
**budgets** — a plan may not exceed *N* routing calls — rather than only checking outputs.

---

## Known limitations

- **No auth.** It is a single-user app you run yourself. Don't expose it publicly as-is.
- **The plan depends on providers.** Geocoding and routing come from HeiGIT's
  OpenRouteService; on 2026-12-04 both its hosts refused connections and took every
  plan with them, so unreachability now retries once on Geoapify (whose key is
  already here for fuel stations) before failing. A 4xx is never retried elsewhere
  — see [ADR 0008](docs/adr/0008-provider-outage-fallback.md).
- **Basemap defaults to a public mirror.** Tiles come from Protomaps' Source Cooperative mirror unless
  `MAPPYMAKEY_TILES_URL` points somewhere better. [docs/tiles.md](docs/tiles.md) has the extract and
  serving recipe — measured 232 MB for South Africa at `--maxzoom=13`, and `tools/serve_tiles.py`
  covers the fact that PMTiles needs HTTP Range.
- **`Garages.py` is the last oversized module** — corridor search, fuel-stop planning and station
  details in one 33 KB file. The page split ([ADR 0010](docs/adr/0010-splitting-app-py.md)) is the
  shape to copy when it gets broken up.
- **`core/` is wired for routing, places and traffic.** `routing.geocode()` / `routing.get_route()`
  resolve `core.providers`, so `ROUTING_PROVIDER` / `PLACES_PROVIDER` switch the vendor by config with
  usage accounting on every paid call. Vendor traffic (`TRAFFIC_PROVIDER=tomtom`) is merged with the
  community feed and duplicate markers are collapsed by location
  ([ADR 0009](docs/adr/0009-incident-source-merge.md)) — a live plan went from 49 dots to 26 markers
  with none stacked.
- **Guidance is lite**: road names and distances, no turn verbs or lane guidance.
- **Phone use requires HTTPS**; without a secure context there is no GPS and no wake lock.
- **Battery**: WebGL vector rendering costs more than raster tiles on a long drive.

---

## Roadmap

1. ✅ **Provider boundary wired** for routing, places and traffic (V0.2.8–V0.2.11). Remainder: make a
   live vendor the default rather than an opt-in switch, once its quota cost is understood.
2. ✅ **Self-hosted basemap** supported (V0.2.9): `MAPPYMAKEY_TILES_URL` plus [docs/tiles.md](docs/tiles.md).
   Remainder: pick a permanent home for the 232 MB ZA extract and serve it over TLS.
3. ✅ **`app.py` split** into a 150-line page plus planning and view modules (V0.2.12,
   [ADR 0010](docs/adr/0010-splitting-app-py.md)). Next in line: `Garages.py`.
4. Verify off-route recalculation on a real drive (ADR 0007 is implemented but untested on road).
5. Snapshot cache: last plan in `localStorage`, rendered with an "as of" badge when the network drops.

---

## Repo layout

```
app.py             the running order of one screen: shell → form → plan → summary → map → stop
shell.py           page CSS, session defaults, and "the route changed" bookkeeping
form_view.py       the planning form; returns PlanInputs instead of leaking globals
route_view.py      route summary, incident counts, detour outcome, every warning
stop_view.py       the selected stop: alternatives fetch, picker, reroute
station_view.py    station popup markup + the nearby-stations component
incident_view.py   incident marker colour and popup markup
trip_planning.py   plan pipeline, source merge, live detour, off-route recalculation
trip_data.py       the st.cache_data wrappers — one place where every TTL lives
map_payload.py     pure payload builders — geometry, bounds, manoeuvre table (unit-tested)
map_view.py        mounts the MapLibre island
ui/                map_component.js + map_component.css (the client island)
routing.py         geocoding and directions (OpenRouteService)
Garages.py         fuel-station corridor search and fuel-stop planning
alternatives.py    nearby-station search, stop replacement, recalculation
incidents.py       live incident feed, placement on the route, avoidance, merge
links.py           Google Maps / Waze deep links (no keys, no tiles)
core/              provider boundary + usage accounting
tools/             live-API spike scripts + the dev PMTiles server (serve_tiles.py)
tests/             285 tests
docs/adr/          decision records, including failed verifications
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

