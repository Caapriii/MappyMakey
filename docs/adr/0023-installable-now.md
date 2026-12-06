# ADR 0023 — Installable now, the service worker later

**Status:** Accepted, implemented, verified by Chrome's own installability check
(22/22 in `tools/pwa_check.py`).

## Context

ADR 0001 promised a React PWA served by FastAPI, with Streamlit demoted to an ops
console. That is not what this became: ADR 0013 made the Streamlit island the
*product*, so "make it a PWA" now means making **this** page installable, not
porting the client.

Three things had to be established before choosing a shape, and none could be
assumed:

1. **Chrome's current criteria.** A manifest with `name`, icons and `start_url` is
   required; a service worker with a `fetch` handler is **no longer** required for
   install *from the menu* (Chrome 108 mobile / 112 desktop), but it is still
   required for the automatic **install prompt**. Lighthouse's PWA category — the
   gate `plan.md` was written against — has been removed entirely.
2. **Whether Streamlit can carry a manifest at all.** It generates `index.html`, so
   a `<link rel="manifest">` can only be added by script. Measured on the running
   app over CDP: with no link, `Page.getAppManifest` returns nothing; after a script
   appends one, Chrome reports that manifest's URL and parses it. **Dynamic
   injection is honoured.**
3. **Whether a service worker is possible.** No. `/app/static/*` is served by
   uvicorn without `Service-Worker-Allowed`, so a worker there is scoped to
   `/app/static/` and can never control the app.

## Decision

**Ship installability, not offline.** Icons, a manifest, the head tags Streamlit
does not provide, and app-like chrome — with the service worker deliberately not
attempted (ADR 0024 records what it would take).

- `static/icons/` — artwork as SVG, rasterised by `tools/make_icons.py` to 192, 512,
  512-maskable and 180 (apple-touch). The PNGs are committed so neither the app nor
  CI needs a rasteriser.
- `static/manifest.json` — `start_url` and `scope` both `/`, because the manifest is
  served from `/app/static/` and its default scope would otherwise exclude the app.
  Chrome confirmed it accepts a widened scope: no `start-url-not-valid`, no errors.
- `ui/pwa.js` — first in `ISLAND_JS`: the manifest link, `theme-color`,
  `apple-touch-icon`, the three `apple-mobile-web-app-*` tags, and
  `viewport-fit=cover` rewritten onto Streamlit's own viewport tag (without which
  every `env(safe-area-inset-*)` in the island reads zero).
- `[client] toolbarMode = "minimal"`, `showSidebarNavigation = false` — installed,
  the browser chrome is gone but Streamlit's hamburger and deploy button would still
  float over a full-screen map.
- `st.set_page_config(page_icon=…)` — the tab icon is the same file the manifest
  declares.

## Verification

`tools/pwa_check.py` asks Chrome directly and is the gate, replacing the audit that
no longer exists:

- `Page.getAppManifest` — found, no parse errors, the URL we ship;
- **`Page.getInstallabilityErrors == []`** — the actual verdict;
- every head tag present, `viewport-fit=cover` set;
- every declared icon fetched, with the pixels matching its `sizes` string.

Two findings from writing it, both worth keeping in the tool:

- **Playwright's default context is incognito**, and Chrome refuses to install from
  one (`in-incognito`). The check launches a *persistent* profile, or the verdict
  would be a fact about the harness rather than about the app.
- Chrome's parsed manifest (`manifest.manifest`) is camelCase and **drops
  `purpose`**, so "one icon is maskable" is asserted against the raw file Chrome
  fetched, not the parsed view.

## Consequences

- Install works from the browser's menu (desktop) and *Add to Home Screen* (Android
  and iOS). There is **no install prompt** and **no offline shell**, because both
  need the worker.
- The app opens standalone and full-screen, with the map under the status bar and
  the island's controls clear of the notch and home indicator — the safe-area tokens
  were already there, and `viewport-fit=cover` is what finally makes them non-zero
  on a phone.
- `tests/test_pwa.py` pins what a browser check cannot run in CI cheaply: the icon
  files match their declared sizes, the manifest's colours still equal the map's
  tokens, and the manifest is announced at the path it is actually served from.
- Knock-on for `plan.md`: its Phase 2 gate named a Lighthouse category that no
  longer exists, so it now names `tools/pwa_check.py` — and its "usable offline"
  clause stays open, because that is ADR 0024's work, not a manifest.
