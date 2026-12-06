# ADR 0013 — The island owns the shell

**Status:** Accepted. Phases 0–3 implemented; phase 4 partly pulled forward (the page's
duplicate "Trip details" drawer and its Google Maps link are gone — the sheet is the only
copy of both). Phase 5 pending.

Phase 3 removed the last of the page: the trip inputs live in the sheet and arrive as a
`plan_requested` trigger, so `app.py` renders nothing above the map — asserted by
`tests/test_app_contract.py`, which fails if a widget comes back.

Stop *details* are still a page panel under the map, which is why the payload carries
`frame_px`: the island is told the height the page gave it and fills the smaller of that and
the visible screen (ADR 0017). That reserve disappears when the panel becomes sheet content
(phase 4).

## Context

The app is a phone-first map, but the page is a Streamlit form with a map widget
underneath it. Everything a user calls "alpha" follows from that one fact:

| Symptom | Cause |
|---|---|
| The map is a block on a page, not the app | fixed 560 px height, *below* the form and summary |
| You scroll to reach the map | form → summary → up to eight captions → map |
| Not viewport-aware | `applyHeight()` guesses `0.6 × innerHeight`; no `dvh`, no safe areas |
| Not a real phone app | a 430 px column plus `[data-testid]` CSS to hide Streamlit chrome |
| Details pull you off the map | tapping a stop renders a panel *under* the map |
| Default-looking controls | Streamlit widgets; the one branded button needed a CSS hack |

A proper mobile maps UI is a full-bleed canvas with a bottom sheet over it. A
sheet needs drag gestures, snap states and map padding that follows it. Streamlit
cannot host that; it can only frame it.

## Decision

**The client island owns the shell.** It already holds the map, the GPS watch, the
wake lock, the banner and the buttons; it becomes the thing that fills the screen
and draws its own chrome. Python stays the brain: it plans, and it answers
discrete triggers.

Three alternatives were considered:

| | Ceiling | Cost |
|---|---|---|
| **A. Polish Streamlit** | a tidy form with a map; no sheet, no gestures | days, but the ceiling is the problem |
| **B. Island owns the shell** ✅ | a real mobile maps app, no framework, no build step | weeks; more JS (now mitigated by the harness) |
| **C. Standalone frontend** | runtime control, distribution, offline | a new server layer, and `AppTest` is lost |

B now, with C as a documented exit: the payload contract is what would port, and
the view layer is the only thing that would be rewritten.

### Phases

0. **Contract and guardrails** — this ADR, `schema_version` in the payload, the
   trigger protocol written down, and a JS test harness (done: ADR 0014).
1. **Full-bleed and tokens** — one stylesheet of design tokens, safe-area insets,
   viewport-aware height. No behaviour change.
2. **Bottom sheet** — three snaps (peek / half / full), content states for plan,
   summary, stop and warnings; `fitBounds` padding tracks the sheet.
3. **Planning inside the sheet** — start/destination rows and a pinned *Plan*
   button; tank and economy behind a settings disclosure; a `plan_requested`
   trigger replaces the Streamlit form.
4. **Details and status** — stop and incident details as sheet content on touch;
   the caption stack collapses into one status strip; "as of HH:MM" on stale data.
5. **Polish** — skeletons, empty/error states, reduced motion, haptics, PWA.

## Invariants that must survive

1. **GPS ticks never rerun the script.** No `setStateValue` on a fix. This is why
   folium was retired (ADR 0006); a sheet that rerenders per fix would undo it.
2. **One stable component key** (`trip-map`) and discrete triggers (`id:seq`), so
   a recalculation cannot fire twice.
3. **Python decides, the island draws.** Geometry, budget and stop selection stay
   in the tested Python layer; the island does not compute plans.
4. **The payload stays JSON and versioned**, so phases can land independently.

## On the installable web app

A PWA is enough for B: home-screen icon, fullscreen, no browser chrome, safe
areas. It does **not** solve offline, and neither does C — a standalone frontend
still has to fetch tiles. PMTiles is read with HTTP Range requests, so caching it
in a service worker is fragile and large (the ZA extract is 232 MB). The offline
ladder is therefore separate: (1) app shell + last plan in `localStorage` with an
"as of" badge, (2) region pre-download with a size budget, (3) packaged extracts.

## Consequences

- Streamlit keeps the planning logic and the page's *existence*; it loses the
  claim to the layout. The `[data-testid]` hacks go away as phases land.
- Every phase is independently shippable: the payload contract is frozen first,
  so the island can gain a sheet while the form is still Streamlit.
- The risk surface moves into JavaScript, which is why the harness (ADR 0014)
  exists and why no phase ships without its tests.

## Phase 3, as built

1. **Inputs are a validated value, not widgets.** `plan_inputs.py` owns the
   ranges, the unit conversion and the session keys. The sheet's `<input min/max>`
   is advice to a well-behaved browser; `normalise()` is the enforcement, because
   the numbers now arrive over a component trigger. A malformed request cannot
   raise: it falls back.
2. **One trigger, one plan.** `plan` carries `id:seq` like `recalc`, so a value
   left over from a previous rerun cannot plan twice. The page handler parks the
   request in session state between trigger and plan — which is also how the page
   tests exercise the path without a browser.
3. **Errors come back in the sheet.** `plan_trip` returns a sentence instead of
   calling `st.error`; the page has nowhere to paint one now. A refused plan
   leaves the previous route alone, so a driver mid-trip keeps what they were
   following.
4. **Typing never reruns the script.** Fields are local until Plan is pressed
   (invariant #1 applies to the keyboard as much as to GPS), and `planDirty` stops
   a rerun — a stop tap, a promoted recalculation — from overwriting a half-typed
   destination.
5. **The sheet is an editor, not a form you refill.** Whatever Python last sent is
   echoed back, so "Edit trip" reopens on the trip you are driving.
6. **The plan pane sizes itself to its content** (`data-snap="auto"`, capped at
   58%, or 84% once the settings are opened). A fraction of the screen with a
   short form in it is a panel with a hole in it — which is the complaint this
   whole ADR exists to answer.
7. **The vehicle settings are a button, not a link.** Under a full-width blue
   Plan pill, a bare grey "Fuel & options" text read as an afterthought, so it is
   now the same pill in fuel green with an inline pump glyph and a chevron for
   state. Still a `<details>`/`<summary>`: one tap, no JavaScript.
8. **The economy unit converts what is on screen.** km/L and L/100km are the same
   car, and the sheet offers both (the Streamlit form had a radio for it, which
   phase 3 deleted by accident and this restores). Tapping the unit button
   rewrites the number — 15 becomes 6.7 — rather than relabelling it, because
   doing that arithmetic at a filling station is exactly what the app is for.

   Two bugs worth recording, both caught by tests written for this and not by
   reading the code:
   - The canonical figure must be **km/L, unrounded**, and the display is a
     projection of it. Converting the *display* back (6.7 → 14.9) drifts, so the
     field is only re-read when the driver changed it since the last toggle.
   - When a request omits `economy`, the fallback has to be re-expressed in the
     unit being kept, or it is converted twice and the car halves its thirst.

### A bug this phase exposed

The first trip planned in a session came up at **zoom −0.25 with the centre on the
equator**: the whole world, route invisible.

`applySheetPadding` sets the map's bottom padding to the sheet's resting height,
and `fitBounds` then passed the sheet height *again* as fit padding. MapLibre
measures a fit against the viewport **after** the map's own padding, so the sheet
was subtracted twice: 807 − 48 − 375 − 379 ≈ 5 px of usable map. Asked to fit a
1 000 km route into five pixels, it gave up and showed the planet.

It only became reachable once the sheet existed *before* a route did — with no
route the sheet used to be hidden, so no padding was set and the fit was fine.
The fix is to set the padding first and fit with margins only.

Recorded because it was invisible to 41 passing browser checks: the harness drives
a route that is already fitted, so nothing there ever re-fits a camera. Reading
the numbers (`zoom`, `center`, `padding`, `canvas`) from the island's debug handle
is what found it — `root.__mmInstance` exists for exactly this.
