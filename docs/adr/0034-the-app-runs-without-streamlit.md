# ADR 0034 — The app runs without Streamlit

Status: accepted, 2026-12-06. The client and the API exist and are checked; the
Android shell needs a JDK and SDK licences (see `docs/apk.md`).

## What this is

The island, unchanged, mounted by a page that talks to an HTTP API instead of a
Streamlit rerun. Proven by `tools/apk_check.py`, which starts the real API, serves the
real bundle and drives a real trip:

```
PASS the island mounts with no Streamlit
PASS a real plan arrives over HTTP
PASS and it carries a token for the next call
PASS the sheet is the trip's now
PASS start drives without a rerun
PASS and the guidance card is up
PASS and a device fix reaches the map
```

Seven checks. The navigation loop, the speech, the GPS watch and the map are the same
code that ships in the PWA, because they always were client-side (ADR 0006).

## The three pieces

- **`api/server.py`** — stdlib, no framework: `POST /plan` (token + first phase),
  `GET /plan/<token>` (second phase), `POST /recalc`, `GET /traffic?token=`,
  `POST /suggest`, `GET /bootstrap`, `GET /healthz`. A token maps to one stored route
  for twelve hours, bounded at sixteen; that store is the API's only state.
  `X-Api-Key` when `MAPPYMAKEY_API_KEY` is set, and a fixed-window rate limit per
  caller because every request spends provider quota.
- **`web/bridge.js`** — the whole port: `setTriggerValue` → HTTP → mount the answer.
  Plus the five-minute traffic poll, which reads `instance.navigating` from the island
  rather than inventing a second notion of "driving".
- **`tools/build_web.py`** — generates the bundle from the *same* Python the page
  uses (`_MAP_HTML`, `component_css()`, `component_js()`), so the APK cannot drift
  from the PWA. One path is rewritten (the vendored stylesheet) and one is declared
  (`meta[name=mm-vendor]`), which is now how the island finds its libraries.

## What the work found

- **`plan_trip` and `handle_recalc` both wrote session state.** Split into
  `plan_route`/`recalc_route` (pure, `(route, error)`) plus page wrappers, the same
  shape the API needs. Both were the only reason the planner could not be called
  outside Streamlit.
- **`tiles_config` lived in `map_view`**, i.e. behind an `import streamlit`. Moved to
  `basemap.py`; the view module re-exports it so nothing else changed.
- **A payload without `tiles` builds a style with no source.** The map mounted, loaded
  and drew nothing — which looked exactly like a broken bridge. Every API answer now
  carries the tileset, in one place (`_send`).
- **The island hardcoded Streamlit's vendor path.** It reads a meta tag now, so one
  bundle serves both hosts.

## Deliberately not done

- **No `android/` directory.** Scaffolding an Android project that cannot be built on
  the machine that made it would be generated code nobody verified. The config, the
  web bundle and the runbook are ready; `npx cap add android` is one command on a
  machine with the SDK.
- **No stop-selection round trip.** `stop_click` is a no-op in the bridge today; a
  selected stop's alternatives are a server call that has not been wired.
- **No background work.** Screen-off navigation is its own spike (ADR 0033), and a
  foreground service does not solve it.

## Consequence

The estimate in ADR 0033 was "~2.5 weeks for a foreground-only Capacitor app". Two of
the three chunks are now done and checked — the API and the client — which leaves the
Android shell (hours, once the SDK is there) and key/deploy hardening. The licence
acceptance and the tileset/API addresses are decisions for the owner, not the code.
