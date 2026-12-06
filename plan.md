# MappyMakey → a Google Maps-class product (PWA-first)

> This is the forward plan. It builds on the current repo state (commit `00ec891`,
> tag `v0.2.12`; **373 passing pytest tests** at the time of writing, after Phase 0's
> first slices and the latency work in ADR 0019) and on the decisions already recorded
> in `docs/adr/`. It deliberately does **not** rewrite what exists — it turns the
> existing "Streamlit + MapLibre island" into a product client, per the exit strategy
> already written down in ADR 0001 and ADR 0013 (option C).

See `SECURITY.md` for the full security audit this plan's Phase 0 is built from.

---

## 1. What "competitor" means here — yes and no

A "full Google Maps competitor" is a multi-year program. This plan scopes it to what
MappyMakey is actually good at, on a phone, as a PWA.

**In scope (the product):**

- Installable PWA: home-screen icon, fullscreen, offline-first shell, no app store.
- Map + basemap (self-hosted PMTiles), geocoding, directions, live traffic, navigation.
- The moat: **fuel-aware long-distance planning** (derive stops from tank × consumption),
  live incidents that can reroute, off-route recalculation, safety-aware ranking.
- Search / POI browse, accounts, saved places, recent trips.
- Turn-by-turn guidance (upgrade the current guidance-lite), offline region packs.

**Out of scope for the first PWA ("for now"):**

- Native iOS/Android builds (only a PWA is required).
- Real-time *fleet/telemetry* or social feeds.
- A global marketplace — the market stays **South Africa** until the data story overseas
  is proven (basemap extract, fuel norms, incident feeds are all ZA-scoped today).

---

## 2. Current state (inventory)

### What already works (reusable as-is)

| Layer | Where | Reusable? |
|---|---|---|
| Engine | `core/` (framework-free, enforced by `test_core_import.py`) | **Yes — the whole point** |
| Provider boundary (routing/places/traffic + usage accounting) | `core/providers/`, `core/usage.py` | Yes, moves unchanged behind the API |
| Fuel planner, corridor search, alternatives, recalc | `fuel_planner.py`, `stations.py`, `alternatives.py` | Yes |
| Incidents (community + TomTom, merge, avoid polygons) | `incidents.py`, `core/providers/tomtom.py` | Yes |
| Payload contract | `map_payload.py`, `docs/payload.md`, `schema_version` | Yes — this is the port boundary |
| Client maths | `ui/map_math.js` (node-tested) | Yes — pure, DOM-free |
| Delegated decisions | 14 ADRs, incl. failed verifications | Yes — do not re-litigate |

### What is *not* there yet (the gap)

- **No PWA machinery beyond install**: the manifest, icons and head tags ship
  (ADR 0023) and Chrome will install the app, but there is **no service worker**, so
  no install prompt and no offline shell — the proxy that would allow one is
  scoped in ADR 0024 and not built.
- **No backend**: one Streamlit process. ADR 0001 says the product client is a React PWA
  served by **FastAPI**, with Streamlit retained as the internal ops console.
- **No auth / accounts / rate limits / quota enforcement** (only *accounting*).
- **No place search / POI browse** (`PlacesProvider` is submit-to-geocode only).
- **Safety data is a stub** (`core/safety_data.py` — waits on an ISS licence, ADR 0003).
- **Guidance is lite** (road names + distances; no lane guidance).

---

## 3. Target architecture

```
┌────────────────────── PWA (browser) ──────────────────────┐
│  App shell (service worker + manifest)                     │
│  React (or island v2) + MapLibre GL + PMTiles              │
│  Offline: cached shell, last plan in localStorage,         │
│           region tile packs (bounded)                       │
└───────────────────────┬────────────────────────────────────┘
                        │ HTTPS JSON API (auth, rate-limits)
┌───────────────────────▼────────────────────────────────────┐
│  FastAPI backend — a thin HTTP layer over `core/`           │
│  auth · quotas · usage enforcement · plan endpoints         │
│  serves tiles/pwa assets (same origin → no CORS)            │
└───────────────────────┬────────────────────────────────────┘
                        │ provider boundary (keys server-side)
┌───────────────────────▼────────────────────────────────────┐
│  ORS / Geoapify / TomTom · trafficlive.co.za · ISS (later) │
└─────────────────────────────────────────────────────────────┘

  Streamlit stays as an internal ops/debug console (ADR 0001),
  NOT on the product path.
```

The winning property to preserve: **Python decides, the client draws.** All geometry,
budgets, and stop selection stay in the tested `core/` layer; the client measures along
the line it is given (payload invariant #3).

---

## 4. Phased roadmap

Each phase is independently shippable and ends with a verification gate.

### Phase 0 — Harden before you expose it (security + CI + deps)

**Goal:** make it safe to put this in front of real users, and stop the supply-chain
risk. *Continues the audit in `SECURITY.md`.*

- [x] Vendor the three CDN JS deps (`maplibre-gl@6.20.0`, `pmtiles@4.5.0`,
      `@protomaps/basemaps@5.7.2` + the MapLibre CSS) into `static/vendor/` and
      serve them same-origin. Kills the SRI/esm.sh-rewrite exposure and enables a
      strict CSP. **Done — ADR 0018**, `tools/vendor_ui.py` (pinned + registry
      integrity + `--check` in CI). Two findings from doing it: the island must
      `import()` an *absolute* URL (a static specifier resolves against Streamlit's
      component CDN), and the only remaining third-party code request was
      Streamlit's own telemetry — now off.
- [x] Add a JS-side `escapeHtml()` and route *every* `setHTML` payload through it
      (`ui/map_component.js` Popup) as belt-and-suspenders to the Python-side
      `escape()`. **Done** — `map_math.escapeHtml`, used at the one place the
      client builds HTML itself (`failure.limit.label`), node-tested.
- [x] Fix `incident_view.incident_popup_html` to escape the `sources` join.
      **Done** — `tests/test_incident_view.py` pins it.
- [x] Move TomTom's key in `tools/spike_orbis.py` from query params to a header.
      **Done** — same `TomTom-Api-Key` header `core/providers/tomtom.py` uses.
- [x] Add dependency/secret scanning to CI (pip-audit or Dependabot; gitleaks on PRs).
      **Done** — `security` job in `.github/workflows/tests.yml`, plus a `vendor`
      job running `vendor_ui.py --check`.
- [ ] Add a `SECURITY.md` reporting policy + threat model (start with the existing file).
      **Partly** — a reporting/threat-model section is in place; STRIDE-style
      per-component analysis still to do.
- [ ] Add CSP / `Permissions-Policy` headers at the (future) reverse proxy.
      Deliberately not done in-app: a `<meta>` CSP in an unsandboxed component
      applies document-wide and would break Streamlit itself (ADR 0018).

**Gate:** CI is green (pytest + node), deps vendored, a secret scanner runs on every PR.

### Phase 1 — One backend, one contract (FastAPI over `core/`)

**Goal:** the API the PWA talks to. No Streamlit on the product path.

- [ ] FastAPI app exposing `core/` as JSON endpoints: `plan`, `geocode`, `suggest`,
      `search`, `route`, `recalc`, `incidents`, `station/details`.
- [ ] Reuse `map_payload.build_payload`'s shape as the response contract (keep payload
      versioning and `docs/payload.md`).
- [ ] **Auth + accounts** (the #1 audit finding): sign-up/sign-in, sessions (HttpOnly,
      SameSite cookie over HTTPS), per-user API keys.
- [ ] **Quota enforcement** on top of `core/usage.py`: per-user daily provider budgets —
      fail-closed *before* the metered call (today the accounting is fail-open by design).
- [ ] **Rate limiting** on the public API (the client-side recalc cooldown is bypassable).
- [ ] Secrets via environment injection / secret manager (no checked-in `.env`), rotation.

**Gate:** `test_app.py`/`test_provider_budget.py` behaviour reproduces through the API;
an unauthenticated `plan` call is rejected.

### Phase 2 — The product client becomes a real PWA

**Goal:** installable, offline-shell, phone-first. *This is "the PWA" the task asks for.*

- [x] Web app manifest + icons (install, fullscreen; safe-area tokens already exist) —
      done in ADR 0023, verified by `tools/pwa_check.py` against Chrome's own
      `Page.getInstallabilityErrors`.
- [ ] Service worker: precache the app shell + vendored JS; cache last plan payload in
      `localStorage` with an "as of HH:MM" badge (the cheap half of offline, ADR 0013).
      **Blocked on ADR 0024**: `/app/static` is served without `Service-Worker-Allowed`,
      so a worker cannot control `/` without a proxy in front of Streamlit.
- [ ] Decide client stack: **recommend** a small React (or frameworkless-vite) app — ADR
      0001 already names React; the payload contract is what ports, `map_math.js` maps over
      verbatim. Keep the island as a proven reference until the port reaches parity.
- [ ] Wire the existing `plan_requested`/`stop_click`/`recalc` trigger protocol to the API.

**Gate:** `tools/pwa_check.py` passes — Chrome's `Page.getInstallabilityErrors` is
empty, the head tags are present, and every icon is served at its declared size.
Lighthouse's PWA category was removed by Chrome, so it cannot be the gate. The
second half — *after a first visit the app opens to a usable map with no network* —
is still open and needs ADR 0024, because a Streamlit payload cannot exist offline.
The GPS→banner nav loop is already checked in `tools/nav_check.py` against the real
island in a shadow root.

### Phase 3 — Feature parity, then climb toward "competitor"

**Goal:** close the gaps a maps user expects.

- [ ] **Search & POI browse** — add `suggest`/POI endpoints (TomTom already has suggest +
      details; wire the fallbacks) and a search UI, replacing submit-to-geocode-only.
- [ ] **Accounts depth**: saved places, recent trips, named trips, share links.
- [ ] **Live traffic as default** (finish ADR 0005's "make a live vendor the default once
      quota cost is understood").
- [ ] **Guidance upgrade**: turn verbs + lane guidance where the provider supplies it
      (TomTom guidance is already parsed; just render it), keeping the no-map-matching
      `nearest_index` approach.
- [ ] **Safety awareness** (ADR 0003): swap in a licensed ISS-backed `SafetyProvider`;
      keep "rank, never filter" and area-level only.
- [ ] **Self-host ORS** (ADR 0002) for production scale and to drop the 150 km avoid cap.

**Gate:** a stranger can search, plan, save and re-drive a route with turn-by-turn
guidance and live traffic, end to end, on a phone home screen.

### Phase 4 — Offline + distribution

**Goal:** the "why a PWA, not an app" payoff.

- [ ] Region tile pre-download with a size budget (the ZA extract is 232 MB at
      `maxzoom=13`; offer "download this province/corridor").
- [ ] Offline routing fallback: last-mile guidance from cached line + `map_math` even
      when the router is unreachable (the snapshot already planned).
- [ ] Push-to-install prompt, update flow via service worker versioning.
- [ ] Analytics with the same "no PII" discipline as `usage.py` (rounded/aggregated).

**Gate:** airplane-mode demo — the installed app opens, shows the last plan + cached
tiles, and gives guidance on the cached line with the "offline" badge visible.

### Phase 5 — Polish & moat hardening

- Skeletons, error/empty states, reduced motion, haptics (ADR 0013 phase 5 tail).
- Battery: evaluate raster-tile fallback for long drives (known limitation).
- iOS-specific tuning (`visual-viewport`, safe areas) once real-device QA happens.

---

## 5. Security roadmap

`SECURITY.md` owns the findings; this is the order to fix them in, with what is
already closed. Nothing is repeated here — the audit is the source.

1. **Auth & quotas (Phase 1)** — the single most important thing before this is a
   *product*. Nothing is authenticated today, so a public URL is an open billing tap;
   the README's `cloudflared` tip is for one trusted user, not a competitor.
2. ~~Vendor the CDN JS~~ — **done (ADR 0018)**. The CSP still waits for the reverse proxy.
3. ~~Uniform HTML-escape at the sink~~ — **done**: `escapeHtml` in the island, the
   `sources` join escaped, both pinned by tests.
4. **TLS + reverse proxy with HSTS, CSP, secure cookies** — mandatory once internet-facing.
5. ~~Secret hygiene~~ — **mostly done**: the TomTom key is a header, not a query param;
   rotation still wants a secret store.
6. ~~Dependency & secret scanning in CI~~ — **done**: `ruff check`, gitleaks, pip-audit.

---

## 6. Data, licensing & attribution (do not skip)

- Basemap/OSM **ODbL** attribution + Protomaps (already rendered) — keep it in the PWA.
- ORS/Geoapify/TomTom terms: **server-side keys, no key in the browser** (already the case;
  preserve it) and respect per-API usage/clustering terms under the quota layer.
- Incident use is **advisory only** (community feed) — keep the disclaimer.
- Safety data: **ISS licence + granularity must be confirmed** before shipping (ADR 0003);
  keep area-level "rank, never filter".
- The ZA basemap extract's permanent home still needs hosting over TLS (roadmap item #2).

---

## 7. Risks & open questions

- **Provider cost at scale** — no per-user quota exists yet; a public plan endpoint is an
  open billing tap. Phase 1 quota enforcement is a hard prerequisite for any share/test.
- ~~**Node harness not runnable on this machine** (`node` not on PATH)~~ — **fixed**:
  `.nvmrc` pins 22.11.0, `ui/package.json` declares `engines`, and `tools/node.sh`
  downloads that exact release into `var/tooling/` (gitignored) with no sudo, so
  `tools/node.sh --test 'ui/tests/*.test.mjs'` works on a clean machine. It cost a
  real detour to discover: the JS tests were unrunnable after a reboot wiped `/tmp`.
- **Client rewrite cost** — the React port (Phase 2) is where new code lands; mitigate by
  porting the payload contract + `map_math.js` verbatim and keeping the island green until
  parity.
- **README is stale** ("228 tests", file table) — refresh it as phases land.
- ~~**A cold plan takes ~30 s.**~~ — **fixed (ADR 0019)**: pooled connections, bounded
  fan-out across the four provider fan-outs, a per-chunk corridor cache, and a
  two-stage plan that draws the road at 3.5 s. Cold pipeline 21.3 s → 11.8 s; a replan
  1.9 s. The remaining seconds are Geoapify's own server time; the next levers
  (corridor windows, self-hosted ORS) are listed in the ADR.
- **Scope creep toward "full Google Maps"** — re-anchor on the in/out list in §1.

---

## 8. Success criteria

- **PWA**: `lighthouse` PWA + best-practices pass; install flow works; offline shell works.
- **Parity**: the FastAPI+PWA stack reproduces every `pytest`/`node` behaviour the island
  has today (it is the acceptance suite).
- **Safety**: no unauthenticated metered call; secret scanner + dep scanner green in CI;
  the audit's Critical/High items are closed before the first shared/test invite.
- **Moat**: fuel-aware planning and live-incident rerouting remain the differentiator and
  stay in the tested `core/` layer, the whole way through.