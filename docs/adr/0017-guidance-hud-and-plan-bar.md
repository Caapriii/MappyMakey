# ADR 0017 — A guidance HUD, and a plan bar that is not paperwork

**Status:** Accepted, implemented, verified in a browser against a real TomTom
route. Builds on ADR 0013 (the island owns the shell) and ADR 0015 (guidance).

## Context

ADR 0015 made the guidance *correct*; nothing had made it *legible at a glance*.
The HUD was one line of text — "In 300 m · Turn right onto the N1" — in a
translucent box, with Start/Recalculate/recentre/mute as small pills in the
bottom-right corner that the sheet used to paint over. A driver had to read a
sentence to find the number, and the sheet said nothing about the trip until it
was dragged open.

The planning bar had the mirror-image problem: everything the app is for was
behind a drawer. Opening it revealed eight controls of three different kinds in
one column — two text fields, three number-ish inputs, a radio, a select and two
checkboxes — with the primary action at the bottom of them and an info box under
that. You had to open a drawer, scroll, and then find the button.

The reference for the redesign was a mainstream navigation screen: a dark
instruction card with a turn arrow and the distance at hero size, the sentence
under it, a "then" line below the card, circular icon buttons on the right edge, a
speed chip, and a sheet that leads with the arrival time in green above a row of
pills.

## Decision

1. **Distance and instruction are separate elements in one card.** The number is
   the thing a driver acts on, so it is the largest type on the screen; the
   sentence is context underneath it. `setNav()` is the single entry point, so a
   state with no distance (off-route countdown, GPS error, arrival) cannot
   accidentally render a leftover number.
2. **The glyph comes from the sentence, not from `maneuver`.** That field is
   words on TomTom, numeric types on ORS and absent on Geoapify, so a shared
   client cannot switch on it; `turnGlyph()` reads the instruction text instead
   (roundabout → U-turn → keep/bear → left/right → straight). Glyphs are inline
   SVG — no icon font, no extra CDN request inside an unsandboxed frame.
3. **Two manoeuvres on screen.** A `thenLine()` under the card names the turn
   *after* the next one, so a lane can be chosen before the turn rather than
   after it. It sits in flow inside a `.mm-hud` column: a two-line instruction
   pushes it down instead of being overlapped by a fixed offset.
4. **Current speed, not a speed limit.** `fix.coords.speed` is free and true; a
   speed-limit sign would need data the payload does not have, and inventing one
   is worse than omitting it.
5. **The sheet leads with the answer.** Green ETA, then "distance · arrive HH:MM",
   then the action pills, then the trip's fuel/stops line and the status rows.
   The head does not scroll; only the rows do. Peek was raised from 22 % to 26 %
   so the whole head fits at rest.
6. **The action pills belong to the client.** Start becomes End (blue → red) and
   Recalculate appears alongside it while navigating. There is no `sheet.actions`
   field: these are in-app controls with no href, which is exactly the line
   ADR 0016 drew between "actions" and "hand-offs".
7. **Recalculate is a mode control, not an off-route alarm.** It used to appear
   only when the fix left the line; now it is available whenever a drive is
   running, because "not this way" is a legitimate want before you have left the
   road. Being off the route is communicated by the card, not by the button.
8. **The plan bar shows its two fields, always.** Labels are collapsed and the
   placeholders carry them, so each field is one line tall on a phone. One
   full-width primary button follows. Tank, economy, radius and the two toggles
   live in one "Fuel & options" disclosure, with the range estimate as a caption

## What was deliberately not adopted

- **The reference's light basemap.** The island is dark by decision (ADR 0013);
  the hierarchy was the thing worth copying, not the palette.
- **Lane guidance icons or a speed-limit sign.** No data.
- **A shrinking card on approach.** Our card already fits in one glance; extra
  motion near a turn is a distraction budget we have not tested.
- **Planning inside the sheet** (ADR 0013 phase 3). This redesign makes the page
  bar usable; moving the fields into the island is still the next structural step
  and still needs the `plan_requested` trigger.

## Verification

| Gate | Result | Evidence |
|---|---|---|
| The distance is its own element, the instruction under it | **PASS** | `tools/nav_check.py`: `800 m` / `Go straight onto Troye Street` |
| The glyph follows the manoeuvre | **PASS** | harness: right-turn path, then left-turn path; `turnGlyph` node tests |
| The "then" line names the following manoeuvre | **PASS** | real app: `Then 580 m · Turn right onto Justice Mahomed Street toward O R Tambo Int` |
| The ETA leads the sheet | **PASS** | real app: `14 h 22 min`, `1464 km · arrive 08:11` |
| Start/End and Recalculate are reachable while driving | **PASS** | real app: blue `Start navigation` → `Recalculate` + red `End` |
| A state with no distance shows none | **PASS** | harness: off-route countdown and arrival both have an empty distance and no glyph |
| The plan bar needs one tap to reach its fields | **PASS** | real app: From / To / Plan route / Fuel & options in one card |
| Guidance chrome only exists while driving | **PASS** | real app: no stray card in the planned state |
| The sheet sits on the screen's bottom edge, not the page's | **PASS** | measured at 900/780/700 px tall: island ends 8 px above the visible bottom, sheet bottom the same |
| The open stop's panel still gets its room | **PASS** | island fills the 620 px frame; panel starts at 696 px (Streamlit's block gap), as before |

## Consequences

- `map_math.js` gains `turnGlyph`, `thenLine`, `distanceBetweenKm`; `SHEET_SNAPS.peek`
  is 0.26. Node tests: 36 → 41.
- The payload gains `frame_px` and loses `reserve_below_px`, so
  `schema_version` is 2. Anything that builds a payload by hand must pass the
  frame height it is about to give the component.
- A stale payload used to be kept in `instance.pending` and re-used by every
  re-measure, so a rerun that opened the stop panel could resize the island from
  the *previous* payload and cover that panel. The current payload is now kept on
  every render.
- The island's markup gains `.mm-hud`, `.mm-rail`, `.mm-speed` and
  `.mm-sheet__head`; `.mm-banner`, `.mm-actions` and `.mm-remaining` are gone.
- A duplicate top-level `const` in the concatenated bundle is a SyntaxError that
  kills the whole island, so `test_map_component_js.py` now fails on one — and on
  any `data-role` the component queries but the markup does not mount. Both were
  found by this slice.
- The plan bar still has one disclosure, with one nested inside it. If that ever
  feels like a drawer again, the fix is phase 3, not a third style.

   beside the numbers it comes from rather than an info box below the form.
9. **The bar names the trip once there is one.** "Pretoria → Cape Town" instead
   of a generic "Plan your trip", so a collapsed bar answers the question it was
   opened for.
10. **One accent across the page and the map.** `primaryColor` in
    `.streamlit/config.toml` is now the island's accent; Streamlit's default red
    read as destructive on the button that plans a trip.
11. **The island fills its frame and pins only when it reaches the screen's
    bottom.** Laid out in the page, its bottom edge is wherever the *layout*
    viewport ends, which on a phone differs from what the driver can see by a
    browser bar's height: the sheet then floats above a strip of page
    background. So the island is `position: fixed` to the visible viewport —
    top, left, width and height measured from `visualViewport` — whenever it can
    fill the screen from its own top to the bottom. When the page has given it
    less room than that (the open stop's panel needs the rest), it stays in flow
    and fills the frame instead.
12. **`frame_px` replaces `reserve_below_px`.** The page's component height is
    what reserves room below the map; the island subtracting a *second* reserve
    counted that room twice and left a band. The island is told the frame and
    takes `min(frame, screen)`, which is one owner for one number. The payload's
    `schema_version` is now 2.
