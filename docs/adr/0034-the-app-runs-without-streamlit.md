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

- **No stop-selection round trip** *(since done — see the amendment below)*.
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
  restart, so the app shows one field on launch. `?api=` still pins one for the checks,
  and `?setup=1` forces the box.

  *Revised on the second day of use, from the driver's side:* the first version stored
  the address in `localStorage` and skipped the question next time, which is wrong for a
  link that changes every restart — the stored one is usually yesterday's. It now asks
  **every launch**, keeps the old value only as a pre-fill, checks `/healthz` before it
  trusts a paste, and offers a one-tap clipboard paste, because doing this in a car
  should cost a tap rather than sixty characters.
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

`tools/apk_check.py` is 16 checks now: the seven above plus the launch box (it asks
when nothing is configured, boots against what was typed, does not ask again, and the
plan inputs are reachable), the fuel half of the plan, and a stop tap.

### The stop tap found the bug the whole APK was living with

Wiring `stop_click` needed a stop to tap, and the check had no stop because the
default trip (60 L × 12 km/L = 720 km, Johannesburg to Durban = 570 km) needs none.
Asking for a 30 L tank asked the planner for one — and `GET /plan/<token>` answered
**200 with zero stops**, because `finish_plan` still wrote `st.session_state["route"]`
and bumped `route_revision`. In the API that raised `KeyError`, the handler died
mid-request, and the socket closed with no body at all: the client reported
`Failed to fetch`, the map kept the first half, and the driver got a route with no
fuel stops. Every APK plan had been like that since the API existed. Nothing caught it
because no check asserted the second phase had arrived.

Three fixes, all the same shape as the ones above:

- **`finish_plan` returns the finished route** instead of storing it — and the caller
  must *take* it, because a live detour comes back as a different dict.
- **The handler answers even when the work raises**: a JSON 500 with the exception,
  never a dropped connection. "Something broke" and silence are not the same message.
- **The check waits for the second phase** before asserting, because it is a second
  request that lands seconds later; sampling early is how zero looked like success.

Stop selection itself is `POST /stop`: the open stop is stored per token (so a second
tap closes it), `stop_view.selection_for_stop` is the pure half of `resolve_selection`
(`alternatives_for_stop` is its fetch), and the answer is a whole payload with the
alternatives in it — one request, because the alternatives are what the tap costs.


### An empty payload is not a screen

Reopening the app showed a map with no UI. The cause was `boot()`'s fallback: when
`/bootstrap` failed it drew an *empty* payload, and the island hides the sheet when there
is nothing to put in it — so the only chrome left was the Suggestions button and the
credit dot. Measured in the DOM: `sheetHidden: true`, `display: none`, rect `[0, 0]`. A
map with nothing on it and no way back.

An unreachable API is now a question, not a state: the launch box returns with the reason
and nothing is mounted behind it. `apk_check` asserts the whole shape of it — a dead
address puts the box back, says why, and mounts no map behind it — and the same for a
call that fails mid-session because the tunnel restarted.

## Consequence

The estimate in ADR 0033 was "~2.5 weeks for a foreground-only Capacitor app". All three
chunks are done and checked: API, client, shell. What remains is a device, a tunnel
address that outlives a coffee break, and the background-navigation spike.
