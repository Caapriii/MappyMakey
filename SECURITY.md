# Security audit — MappyMakey

**Scope:** entire repo at `00ec891` (tag `v0.2.12`), Python + Streamlit + MapLibre island
+ dev tools + CI. **Method:** full source read, then targeted scans (secrets, dangerous
APIs, HTML sinks, outbound hosts, git history). Baseline: `pytest` = 321 passed.

**One-line verdict:** internally clean and unusually disciplined for its size — secrets
never reach the browser, there is no SQL injection, no `eval`/`subprocess`/`pickle`, path
traversal is guarded, and XSS sinks are mostly escaped. The gaps are all about *becoming a
product*: there is **no authentication**, **no rate limiting/quota enforcement**, and the
client loads its JS from an integrity-unverified CDN inside an **unsandboxed** component.

---

## Findings by severity

### Critical

**C1 — No authentication or authorization.**
`app.py` (and `core/`) run as an unauthenticated single-user process. `.streamlit/config.toml`
binds to `127.0.0.1` (correct), and the README says "No auth… don't expose it publicly". But
the README also documents a `cloudflared` tunnel for real drives, and the stated goal is a
Google Maps competitor. The moment an instance is reachable, every metered provider call
(ORS/Geoapify/TomTom) is an open billing tap and an abuse surface. `core/usage.py` *records*
usage; it never *enforces* per-user limits.
**Fix:** auth + accounts + per-user quota **before** any shared/public URL (plan Phase 1).

### High

**H1 — Client JS is CDN-loaded with no Subresource Integrity, in an unsandboxed context.**
`ui/map_component.js` imports `maplibre-gl@6.20.0` (unpkg), `pmtiles@4.5.0` and
`@protomaps/basemaps@5.7.2` (esm.sh), plus the MapLibre CSS from unpkg — no `integrity`
attribute. `esm.sh` rewrites ESM graphs at request time, so SRI is impossible there anyway.
The island deliberately runs **without a sandbox** (see the comment at the top of
`ui/map_component.js`), so a tampered CDN response = arbitrary JS in the page context.
**Fix:** vendor the three deps into `ui/vendor/`, serve same-origin, add a strict CSP
(plan Phase 0).

> **Closed — ADR 0018.** The three packages and the stylesheet are now committed to
> `static/vendor/`, pinned by exact version, verified against the npm registry's
> `sha512` on the way in, and served from the app's own origin; `tests/test_vendor.py`
> fails if a CDN URL reappears. Verified by network trace: the page loads no
> third-party scripts. Streamlit's own usage telemetry (`webhooks.fivetran.com`) was
> the last third-party *code* request and is disabled. Remaining exposure is basemap
> **data** (PMTiles, glyphs, sprites) — not executed, but still third-party, and the
> CSP still belongs at the proxy.

**H2 — No rate limiting; provider quota caps are logic-only, not enforced per caller.**
Recalc is damped only by *client-side* timers (`RECALC_COOLDOWN_MS`) — bypassable by calling
the trigger directly. The budgets tested by `test_provider_budget.py` are algorithmic caps,
not abuse control. `usage.record()` is fail-open by design (correct for metrics, but there
is no fail-closed quota check anywhere upstream).
**Fix:** server-side rate limits + per-user daily budgets enforced *before* the metered call
(plan Phase 1).

### Medium

**M1 — XSS escaping is good but not uniform.**
Popup HTML is built in Python with `html.escape()` (`station_view.py`, `incident_view.py`)
and the bottom sheet uses `textContent` (safe). Two sinks interpolate *unescaped* strings:
- `incident_view.py:47` — `f"Reported by {' + '.join(sources)}"` (sources are currently
  provider-name constants, but the pattern is fragile if sources ever become input).
- `ui/map_component.js:632` — `failure.limit.label` interpolated into `<strong>…</strong>`
  (numeric-derived today, but it reaches `Popup.setHTML` unescaped).
**Fix:** a JS `escapeHtml()` applied to every `setHTML` payload, plus escape the `sources`
join (plan Phase 0).

**M2 — Wildcard CORS on the tile server.**
`tools/serve_tiles.py` sends `Access-Control-Allow-Origin: *` and `Allow-Headers: *`, and
the documented Caddy config does the same. Fine for a public tile endpoint, but it must stay
scoped to tile data only; a prod image should serve tiles same-origin (no CORS) or behind an
allowlisted CDN/null-origin, never a content-serving API.

**M3 — No CSP / security headers.**
No Content-Security-Policy, `X-Frame-Options`, or `Permissions-Policy`. Streamlit sets some
defaults, but the three CDN origins currently make a strict CSP impossible (see H1).

### Low

**L1 — Secrets: well handled; two nits.**
Keys are server-side only, `.env` is gitignored and `0600`, `routing.redact_secrets()` covers
all three keys (raw + `quote` + `quote_plus`) and `tests/test_secrets.py` pins it. Nits:
(a) `tools/spike_orbis.py` sends `TOMTOM_API_KEY` as a **query param** (`params={"key": …}`)
— leaks to any proxy/log; use a header. (b) No rotation/secret-manager story once a backend
exists — move to env-injection/secret-manager for prod.

**L2 — Privacy stance is good; needs a policy.**
GPS is sent to the server only on discrete `recalc` events (not per fix), and the usage DB
stores `bbox_rounded` (~1 km) plus a `route_hash` specifically to avoid locating a person.
For a navigation product, full trip paths are inherently sensitive: ship a privacy policy
and rely on the existing 30d-raw / 395d-rollup retention.

**L3 — Dependency management.**
Python deps are pinned exactly (good) but there is no hash-pinning and no automated
vuln/secret scanning in CI (CI runs pytest, node tests, and an SVG well-formedness check).
Add pip-audit/Dependabot and a gitleaks secret scan (plan Phase 0).

**L4 — Untrusted third-party text is rendered, mostly escaped.**
Incident prose (community feed + TomTom) and OSM station tags are rendered into popups; they
are escaped at the source. Feed-text regexes (`incidents.py`) are bounded (`{0,5}`, simple
alternations) — no realistic ReDoS. Keep escaping at the sink (M1) as new surface lands.

---

## What is already done well

- **Keys never reach the browser** (README invariant); every metered call is server-side.
- **Parameterized SQL** throughout `core/usage.py` — no injection.
- **Path-traversal guard** in `tools/serve_tiles.py::_target` with a test (`test_tiles.py`).
- **No `eval`/`exec`/`subprocess`/`os.system`/`pickle`/`yaml`** in app code (scan-confirmed).
- **Provider budgets** (`INCIDENT_AVOID_PASSES`, `MAX_FUEL_STOPS`, corridor chunking + a 120 s
  time budget) bound runaway work.
- **Fail-open metrics**: `usage.record()` swallows its own errors so a broken metrics store
  can never break a plan.
- **Safety data is "rank, never filter", area-level only** (`core/safety_data.py`) — an
  explicitly privacy-preserving design decision.
- Payload versioning and single-source coordinate flip reduce a whole class of bugs.

---

## Priority order (maps to plan Phase 0/1)

1. C1 auth + accounts + quotas → before any shared URL.
2. ~~H1 vendor CDN deps + CSP~~ — **vendoring done (ADR 0018); the CSP waits for the proxy.**
3. H2 server-side rate limits + quota enforcement.
4. ~~M1 uniform HTML escaping at the sink~~ — **done**: `escapeHtml` in the island,
   the `sources` join escaped, both pinned by tests.
5. M2/M3 scope CORS + add CSP/headers at the reverse proxy.
6. L1–L4 hardening (~~TomTom header~~ **done**, secret manager, ~~dep/secret
   scanning~~ **done in CI**, privacy policy).

Status as of this revision: H1, M1 (the escaping half) and L1/L3 are closed. **C1 and
H2 are open, and they are the two that matter** — nothing else on this list turns the
app into a public billing tap.

---

## Reporting a vulnerability

A personal project has no bug-bounty programme, but it holds credentials and would
spend real money if abused, so reports are welcome and taken seriously.

- **How:** open a private security advisory on the repository
  (`Security → Advisories → Report a vulnerability`) rather than a public issue.
- **Please include:** the affected commit, what an attacker gains, and the smallest
  reproduction you have.
- **Response:** acknowledgement within a few days, then an assessment with a fix or
  a reasoned "won't fix". This file is where that reasoning lands.
- **Please don't:** run automated scanners against any deployed instance, test with
  real users' data, or use the metered provider keys as a target.

## Threat model (first pass)

Assets, in the order they would actually hurt:

1. **The provider keys** (ORS/Geoapify/TomTom) — usable, billable, and the reason an
   unauthenticated public URL is the top risk.
2. **The route request stream** — an origin and destination pair says where somebody
   lives and where they go.
3. **The browser page** — the island is unsandboxed, so injected JS is total
   compromise of that session. That is what H1 was.

Trust boundaries:

| Boundary | Crossing | Trust |
|---|---|---|
| browser → app | Streamlit protocol, component payloads | untrusted input |
| app → providers | server-side HTTPS, keys in headers | trusted outbound |
| provider → app | JSON from ORS/Geoapify/TomTom/community feed | **untrusted** — escaped at the sink (M1) |
| CDN → browser | vendored, same-origin | **removed** (ADR 0018) |
| basemap → browser | PMTiles, glyphs, sprites | untrusted *data*, never executed |

Explicitly **out** of the model because the app does not do them: payments, account
recovery, file upload, multi-tenancy, and any PII beyond a route. If any of those
arrive, this section is rewritten *before* the code lands.
