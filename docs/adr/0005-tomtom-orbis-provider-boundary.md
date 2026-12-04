# ADR 0005 — TomTom Orbis behind a provider boundary (with usage accounting)

**Status:** Accepted. Spike gates G1–G4 must pass before the TomTom adapter lands.

## Context
The product target is a fullscreen mobile web app: search (town/street/address),
traffic-aware routing, live incidents, the existing fuel-stop planner, simple
navigation. Today the engine uses hosted ORS (no live traffic, and avoid-area
requests are capped at 150 km — verified live: HTTP 400, error 2004) plus a
scraped local incident feed.

Verified provider facts (checked 2026-12-01):

| Fact | Source |
|---|---|
| TomTom Traffic covers **South Africa ZA/ZAF for flow *and* incidents** ("detailed data") | Traffic API market coverage, last edit 2026.09.15 |
| HERE Traffic v7 also covers ZA (market `D0A17`, flow ✅ + incidents ✅) | HERE traffic coverage |
| TomTom free tiers per API, no credit card: Routing **20K**, Traffic Incidents Details **2.5K**, Traffic flow segment **20K**, Map Display vector tiles **200K**, Traffic tiles **200K**, Places Suggest **10K**, Discover **5K**, Details **5K**, Geocoding **20K**, Matrix **2.5K**, Reachable Range **2.5K** per month | TomTom pricing |
| TomTom **Fuel Prices API is automotive-only / contact sales** — cannot serve "price per litre" | TomTom pricing |
| TomTom **Maps SDK for JS 1.0 is built on MapLibre GL JS**, map stays exposed | SDK overview |
| Orbis routing: `POST /maps/orbis/routing/routes/calculate?apiVersion=3`, `routePlanningLocations`, `legs`, `routeType`, `avoid{tollRoads,motorways,ferries}`, `Attributes` header, traffic sections with `delayMagnitude` | Orbis v3 Calculate Route |
| Mapbox traffic data is enterprise-licensed per region; `driving-traffic` only for listed geographies (ZA unconfirmed) | Mapbox Traffic Data |

## Decision

1. **Orbis-only targets.** New work uses the Orbis generation (Maps/Routing v3/
   Places Search/Traffic-Orbis). Legacy TomTom endpoints are not adopted, as
   they are being deprecated.
2. **Provider boundary in `core/providers/`.** The engine talks to
   `RoutingProvider`, `PlacesProvider`, `TrafficProvider` protocols; ORS,
   TomTom and the local feed are implementations. Swapping vendors is a config
   change (`ROUTING_PROVIDER`, `PLACES_PROVIDER`, `TRAFFIC_PROVIDER`), never a
   rewrite.
3. **Key split.** Browser gets a **domain-restricted** key for tiles only.
   Routing/traffic/places go through our API layer, which holds the real key,
   enforces a per-key request cap and records usage.
4. **Local incidents stay.** The trafficlive/i-traffic feed is kept as a
   supplementary, community-flagged layer merged with TomTom incidents
   (dedupe on road + time + proximity). It covers protests/blockades that
   commercial feeds lag on.
5. **Admin dashboard (Streamlit, `admin/app.py`).** Reads the same SQLite usage
   store; no second product, no billing logic. Money shows only once prices are
   entered; units are always accurate.
6. **Efficiency is normative.** The budget table below is enforced by tests, not
   by good intentions.

### Frozen for this phase
Offline maps · POI browsing (town/street/address only) · fuel prices ·
ISS/safety data (awaiting institutional permission) · iOS Safari tuning
(smoke test only, not a release gate) · monetisation logic.

### Snapshot cache (greenlit)
Latest plan (polyline6 via `Garages.encode_polyline6`, stops, distance,
ETA-as-of, labels) persisted in `localStorage`, keyed by plan version + route
hash. On network failure: render the snapshot with an "as of HH:MM" badge, keep
the GPS dot live, disable search/re-plan. Optional follow-up (F6b): a
*schematic mode* drawing the route line, km markers and stops on a plain SVG
background when tiles fail.

## Efficiency budget (normative)

| Layer | Budget |
|---|---|
| Provider calls per plan | ≤2 routing, 1 incidents fetch, 1 corridor request per 250 km, 2 geocodes |
| Caching | geocode 7 days, routing 60–120 s, station corridor 24 h, feed 2 min |
| Payload | polyline6 geometry, Orbis `Attributes` field selection, gzip/br |
| Incidents fetch | bbox-scoped, `timeValidityFilter=present`, never global |
| Client bundle | ≤250 KB gzip initial JS |
| Position updates | `watchPosition` only while navigating |
| Tests | suite <15 s, zero network |

## Usage accounting (schema)

`usage_events(ts_utc, key_id, plan_id, provider, endpoint, units, unit_kind,
cached, status, latency_ms, bytes_in, bytes_out, cost_micros, route_hash,
bbox_rounded)` · `usage_daily(day, provider, endpoint, units, calls,
cache_hits, errors, cost_micros)` · `price_list(provider, endpoint, unit_kind,
price_micros, free_units_month, updated_at)`.

Writes are fire-and-forget and batched; a failed metrics insert must never fail
a plan. Raw events are kept 30 days, rollups 13 months. Coordinates are stored
rounded to 2 dp — enough to attribute cost, not enough to track a user.

## Spike gates (answered 2026-12-01, live against the real API)

| Gate | Result | Evidence |
|---|---|---|
| **G1** guidance + traffic | **PASS** | 3 SA routes: 28 / 15 / 16 instructions per route; `summary.trafficDelayDurationInSeconds` 0 / 0 / 90–177 s. Requirements: `Attributes: routes` (mandatory), `travelMode: "car"`, `guidance: "instructions"` + `instructionPhonetics` (mandatory together). Instructions arrive **route-level**, and geometry at `legs[].path` as GeoJSON `[lon, lat]`. |
| **G2** polygon avoidance | **FAIL → contingency** | `avoidAreas` rejected for five encodings (GeoJSON ring, keyed map, two-point bbox, NE/SW object, NE/SW array); `avoid.areas` also rejected. Orbis v3 documents only `avoid{tollRoads,motorways,ferries}`. **Arbitrary polygon avoidance stays on ORS** (self-hosted, per ADR 0002); TomTom is used for traffic and guidance. |
| **G3** SA incidents | **PASS** | 6–7 incidents across 6 route samples, `iconCategory` 6 (jam) and 9 (roadworks). Caveat: **bbox ≤ 10,000 km²**, so a long trip is sampled as a corridor of small boxes, never one big rectangle. |
| **G4** places | **PASS** | `POST /maps/orbis/places/suggest` with `TomTom-Api-Version: 3` + `Attributes: results` headers and a JSON body accepting only `query`/`origin`; town, street and address each returned 5 results. |

Cross-cutting findings worth keeping: `Attributes` is a *mandatory* header whose nested
syntax is dot/parenthesis notation (`results(address,distanceInMeters)`), not braces;
and the live adapter run (1,531 km Sinoville→Saldanha) returned **9,389 geometry
points against ORS's 6,497**, so Orbis is *not* the lighter payload — the route
response is ~308 KB. Payload discipline therefore has to come from field selection
and from not re-requesting geometry we already hold, not from assuming a leaner vendor.

## Consequences

- ~8 weeks (2 devs) to the mobile web MVP described above, including the
  dashboard and budget enforcement.
- Two providers coexist by design: **TomTom for traffic + guidance, ORS for
  polygon avoidance** (and for self-hosted cost control). The boundary is what
  keeps that from becoming tangled.

  *Amendment, 2026-12-02.* The original wording here read "ORS for polygon
  avoidance **and waypoints**", because Orbis v3 waypoint support was unverified.
  It is now verified, and the delegation was actively harmful: **every trip with
  fuel stops has waypoints**, so the traffic-aware route was computed and then
  thrown away in favour of a plain ORS one — the driven route had no live traffic
  and no turn instructions. Orbis accepts waypoints as a GeoJSON **`MultiPoint`**
  under `routePlanningLocations.waypoints`:

  | Shape sent | Result |
  |---|---|
  | `[{"type": "Point", ...}]` | 400, `Invalid value at or within ...waypoints` |
  | `{"type": "LineString", ...}` | 400, `GeoJSON type must be MultiPoint` |
  | `{"type": "MultiPoint", "coordinates": [[lon, lat], ...]}` | **accepted, honoured** |

  Live check: Pretoria → Kroonstad direct is 255.3 km / 2.65 h / 18 steps;
  with an N1 fuel stop as a waypoint it is 276.4 km / 3.20 h / **33 steps, all 33
  carrying a verb sentence** ("Turn right onto the R513."). ORS is now used for
  avoid-polygons only, plus a fallback when a waypoint sits off the drivable
  network — Orbis will not snap one the way ORS does within 2 km, and losing the
  whole route to one bad station is worse than losing the traffic layer.
- Vendor pricing remains external; the dashboard is unit-accurate until a
  quote populates `price_list`.

## Implementation status (V0.2.8)

Decision 2 is now true in code, for two of the three protocols:

| Protocol | Wired | How |
|---|---|---|
| `RoutingProvider` | yes | `routing.get_route()` → `get_routing_provider()`; raw ORS kept as `routing._ors_route()` |
| `PlacesProvider` | yes | `routing.geocode()` → `get_places_provider()`; raw ORS kept as `routing._ors_geocode()` |
| `TrafficProvider` | partial | `incidents.traffic_incidents(route_points)` exists and is tested, but the app still reads the community feed; merging the two is decision 4 |

Two implementation notes worth keeping:

* The provider import inside each facade is **local**. `core.providers.ors` imports
  the raw ORS functions back out of `routing`, so a module-level import would be a
  cycle; the local import also keeps `core` importable in either order.
* `fetch_incidents()` was deliberately **not** turned into a provider call. It is
  the community feed: it publishes everything and needs no corridor, whereas a
  commercial traffic provider is corridor-scoped. Collapsing them into one source
  would silently empty the feed whenever `TRAFFIC_PROVIDER` was set.
