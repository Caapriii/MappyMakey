# ADR 0034 — The app runs without Streamlit

Status: accepted, 2026-12-06. Client, API and Android shell all exist and are checked;
the APK builds (`docs/apk.md`). Amended 2026-12-09 with the shell. 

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

- **No stop-selection round trip.** `stop_click` is a no-op in the bridge today; a
  selected stop's alternatives are a server call that has not been wired.
- **No background work.** Screen-off navigation is its own spike (ADR 0033), and a
  foreground service does not solve it.

## Amendment, 2026-12-09 — the shell exists

The owner said "download the needed sdk" and "hosting will be solved later, use temp
cloudflared tunnels". Both decisions collapsed the three open questions:

- **The toolchain is installed** — Temurin JDK 17 and `cmdline-tools` at
  `~/mm-toolchain` (not in the repo: Gradle and `sdkmanager` die on the spaces in
  `/media/Bluey/Git Related Nonsense/MappyMakey`, with `Could not find or load main
  class Related`). Licences accepted by `yes | sdkmanager --licenses` on the owner's
  instruction. `android/` is now scaffolded, committed, and builds:
  `app-debug.apk`, 4.3 MB, `za.mappymakey.app`, targetSdk 34, minSdk 22.
- **The API address is asked for, not baked.** A `trycloudflare.com` URL changes every
  restart, so the app shows one field on launch when nothing is saved, stores it in
  `localStorage` and reloads. `?setup=1` reopens it. Precedence is
  `?api=` → saved → `meta[name=mm-api]`, so a build *can* pin one, and the check proves
  the box works with nothing pinned.
- **Tiles ride the same tunnel.** `api/server.py` serves `static/tiles/za.pmtiles`
  itself with Range (`206` + `Content-Range`) and answers every payload with a
  root-relative `pmtiles:///tiles/za.pmtiles`; `bridge.js` resolves that against the
  address the driver typed. One tunnel, plans and basemap, no CDN to configure, and
  no 232 MB download. The route is unauthenticated on purpose — a PMTiles client cannot
  carry `X-Api-Key`, and the archive is public map data.

Two things the WebView needed that the PWA did not: manifest entries for
`ACCESS_FINE_LOCATION` / `ACCESS_COARSE_LOCATION` (Capacitor's `BridgeWebChromeClient`
does the runtime prompt, but only for permissions the manifest declares — without them
the map plans and guidance never starts), and `allowMixedContent` +
`usesCleartextTraffic` so a typed LAN `http://` address works as well as a tunnel.

`tools/apk_check.py` is 11 checks now: the seven above plus the launch box (it asks when
nothing is configured, boots against what was typed, does not ask again, and the plan
inputs are reachable). What is still untested is the only thing that matters next —
installing it on a phone and driving.

## Consequence

The estimate in ADR 0033 was "~2.5 weeks for a foreground-only Capacitor app". All three
chunks are done and checked: API, client, shell. What remains is a device, a tunnel
address that outlives a coffee break, and the background-navigation spike.
