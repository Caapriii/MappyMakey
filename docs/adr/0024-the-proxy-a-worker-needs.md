# ADR 0024 — The proxy a service worker would need (not built yet)

**Status:** Proposed. Deliberately **not** implemented — recorded so the decision
does not have to be re-derived, and so the reason it is not done is on file.

## Context

ADR 0023 makes the app installable without a service worker. What that leaves on
the table:

- **no install prompt** — Chrome's automatic prompt still requires a worker with a
  `fetch` handler, however much the criteria have otherwise loosened;
- **no offline anything** — every launch re-downloads Streamlit's bundle (about
  2 MB) and the vendored MapLibre/pmtiles;
- **no cache strategy** — the tile pyramid and the vendored JS are re-fetched on
  every cold start.

The blocker is one missing response header. Streamlit serves `/app/static/*` without
`Service-Worker-Allowed`, so a worker hosted there can only ever control
`/app/static/`. Nothing in Streamlit's configuration adds that header.

## Decision (when it is taken)

Put **one small proxy in front of Streamlit**, and nothing else:

```
phone → cloudflared (TLS) → proxy :8080 → streamlit :8501
```

The proxy, and only the proxy:

| Path | Response |
|---|---|
| `/sw.js` | the worker, served with `Service-Worker-Allowed: /` and `Cache-Control: no-cache` |
| `/manifest.json`, `/icons/*` | static files (may then move out of `app/static`, since the proxy owns the root) |
| `/` and everything else | proxied to Streamlit, **including the websocket upgrade** (Streamlit is useless without `/_stcore/stream`) |

Caddy is the preferred vehicle: a dozen lines, automatic TLS for a real hostname,
and websocket proxying that needs no tuning. A Starlette app is the alternative if
the extra process must be Python.

The worker itself stays deliberately small: precache the icons, the manifest and
the vendored JS (immutable, hash-named by `tools/vendor_ui.py`), network-first for
navigations, and an offline fallback page that says what is true — *"No connection.
MappyMakey needs the server for routes; your last plan is not stored."* Cache-first
for Streamlit's own bundle is the tempting one and the wrong one: it is unhashed, so
a stale copy pins the app to an old version until the cache is busted.

## Why not yet

- The app is reached through a **cloudflared tunnel**, not a hostname anyone owns
  permanently; a proxy there is another hop to keep running for a prompt and a
  fallback page.
- The honest prize — "open the app offline and see your route" — is not reachable
  this way at all. The payload is built server-side and delivered over the
  websocket, so offline means a placeholder, not a working app. That is ADR 0001's
  React + API client, a different project.
- Everything gained here is a convenience on top of an app that already installs.

## What would change the answer

- A real hostname with users on it, where the install prompt measurably increases
  installs.
- A cold-start budget worth meeting: precaching the vendored bundle is worth about
  a second on a phone, which is the strongest argument for the proxy on its own.
- Any offline requirement that is more than a message, which is ADR 0001's work.

## Consequences of taking it later

- The run chain grows a hop, and `tools/nav_check.py` / `tools/pwa_check.py` must
  point at the proxy's URL rather than Streamlit's, or they will keep passing while
  the thing users reach is broken.
- `pwa_check.py` gains two checks it cannot make today: the worker registers with
  scope `/`, and `beforeinstallprompt` fires.
- The manifest and icons would move to the proxy root; ADR 0023's paths
  (`/app/static/…`) are the ones that would need changing, which is why they are
  written down there.
