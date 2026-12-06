# ADR 0018 — The island runs only code we ship

**Status:** Accepted, implemented, verified in a browser: the page now loads zero
third-party scripts. First item of `plan.md` Phase 0.

## Context

The island is not sandboxed. `st.components.v2` mounts it inside the app's own
document, which is deliberate (ADR 0006): a sandboxed frame gets its own browsing
context, and a `Map` living in one cannot survive a Streamlit rerun — which is the
whole reason the island exists.

The cost of that decision was never paid down. The island imported three packages
straight from CDNs:

| Import | From | Problem |
|---|---|---|
| `maplibre-gl@6.20.0/dist/maplibre-gl.mjs` | unpkg | no `integrity` attribute |
| `pmtiles@4.5.0` | esm.sh | the package imports `fflate` as a bare specifier; esm.sh rewrites the graph **per request**, so the bytes served are not the bytes published and SRI is impossible |
| `@protomaps/basemaps@5.7.2` | esm.sh | same |
| `maplibre-gl.css` | unpkg | same exposure as a script tag, for a stylesheet |

So a third party — or anyone who can rewrite that ESM graph in transit — could
execute arbitrary JavaScript with the privileges of the page, in an app that holds
three metered API keys server-side. `SECURITY.md` listed this as the top
technical finding; `plan.md` Phase 0 makes it a gate.

## Decision

1. **The libraries are committed to the repository, pinned by exact version, and
   served from our own origin.** `tools/vendor_ui.py` fetches each package's
   tarball from the npm registry, verifies it against the `sha512` integrity the
   registry publishes for that version, extracts only the files the island
   actually loads, and writes them to `static/vendor/` with a manifest of
   per-file `sha256`s.
2. **No bundler.** All three packages ship browser-ready ESM. `@protomaps/basemaps`
   has no imports at all, and `pmtiles` has exactly one — the bare `fflate` — which
   is rewritten to the sibling `./fflate.mjs`. That is the single rewrite esm.sh
   was performing, done once, reviewed, and committed. `vendor_ui.py` refuses to
   write a file that still contains a bare specifier, because such a file fails at
   *load* time in the browser and nothing in Python would notice.
3. **Same origin, absolute path, dynamic import.** The files are served by
   Streamlit's static serving (`enableStaticServing = true` → `static/` at
   `/app/static/`). The island imports them with `import()` on an absolute URL
   rather than a static `import`: a static specifier resolves against *this
   module's* base URL, which is Streamlit's component CDN, not the app origin.
   `tools/nav_harness.py` mirrors the same path (`app/static/vendor/` inside its
   build directory) so one path is correct in both places.
4. **`--check` is a CI gate, and it runs offline.** It verifies presence, hashes
   and the absence of bare specifiers against the manifest, so a hand-edited
   vendor file fails the build without re-downloading anything.
5. **The app does not phone home.** With the libraries vendored, the only
   remaining third-party *code* request was Streamlit's own usage telemetry
   (`webhooks.fivetran.com`), found by tracing the network rather than by reading
   the docs. `browser.gatherUsageStats = false`.

## What this does not fix

- **Basemap data is still third-party**: the PMTiles archive
  (`data.source.coop`), glyphs and sprites (`protomaps.github.io`). These are
  fetched as data, not executed, so the trust boundary is different — but they
  can be swapped, can be unavailable, and see the client's IP. Self-hosting the
  extract is already on the roadmap (`docs/tiles.md`).
- **No CSP yet.** It belongs at the reverse proxy (`plan.md` Phase 0, last item);
  a `<meta>` CSP inside an unsandboxed component would apply document-wide and
  could break Streamlit itself, which is a worse trade than waiting for the proxy.
- **Nothing forces a dependency *upgrade*** — that is `pip-audit` and Dependabot,
  which this same phase adds.

## Consequences

- Upgrading a library is: bump `PINS` in `tools/vendor_ui.py`, re-run it, commit
  the new bytes and manifest, and the diff is reviewable as data.
- The repository grows by ~1.9 MB of committed JavaScript. Accepted: it is the
  price of not handing an unsandboxed DOM to a CDN, and it is a fixed cost paid
  once per upgrade rather than per page load.
- `tests/test_vendor.py` fails if any CDN URL reappears in `ui/` or `map_view.py`,
  so re-introducing one is a test failure rather than a silent regression.

## Verification

| Claim | Result | How |
|---|---|---|
| Every file is served by the app | **PASS** | `GET /app/static/vendor/<file>` → 200 for all six, with byte counts matching the manifest |
| The island loads them from our origin | **PASS** | network trace: `maplibre-gl.mjs`, `pmtiles.mjs`, `basemaps.mjs`, `fflate.mjs`, `maplibre-gl.css` all under `127.0.0.1:8501` |
| No third-party *script* request remains | **PASS** | same trace: remaining external hosts are PMTiles/fonts/sprite (data) — and no fivetran telemetry after `gatherUsageStats = false` |
| The map still renders from vendored code | **PASS** | real window screenshot: tiles, labels, glyphs identical to the CDN build; zero console errors |
| Guidance still passes with vendored libraries | **PASS** | `tools/nav_check.py --cdp http://127.0.0.1:9222` → 30/30 |
| The rewrite actually removed the bare specifier | **PASS** | `vendor_ui.py --check`: no bare specifiers in any vendored module |
