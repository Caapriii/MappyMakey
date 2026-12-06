# ADR 0015 — Turn-by-turn guidance that a driver can actually follow

**Status:** Accepted, implemented, verified in a scripted browser and against a
real TomTom route; **not yet verified on a real drive** (same caveat as ADR 0007).
Supersedes the *announcement* half of ADR 0006 decision 6 and the banner wording
quoted in ADR 0007; the no-map-matching stance in ADR 0006 stands.

## Context

ADR 0006 shipped a follower and ADR 0007 taught it to recover. Reading the loop
end to end before calling it usable turned up three defects that a driver would
have hit within the first kilometre, and a set of ways it could fail silently:

1. **The banner announced the wrong turn.** Every provider attaches its sentence
   to the manoeuvre at the *start* of a step (TomTom's `message`, ORS's
   `instruction`, Geoapify's step text). The loop read `stepAhead(steps, index)`
   and printed `steps[i].instruction` next to the distance to `steps[i].end` — the
   turn the driver had *just taken*, at the distance to the *next* one. On the N1
   that is "Turn left onto the R513 · 12 km in" at a point where the road requires
   a right turn onto the N2.
2. **Progress was a global nearest-vertex scan** (`nearestIndex` over the whole
   line, once per fix). Any route that reuses its own geometry — an out-and-back,
   a fuel detour that doubles back, the return carriageway of a dual road — is
   ambiguous, and the scan resolves the tie to the *earliest* pass. A driver
   40 km into the return leg was told they were 300 km from home, with a step
   from the outbound leg on screen.
3. **Arrival did not exist.** Past the last span the banner sat on "Arriving at
   your destination" forever, the readout said "0 km to go", nothing was spoken,
   and the off-route detector could fire *at* the destination and try to replan.

And the states that make a phone navigation app fail in the field:

4. Permission denial left the Start button saying "Stop" and nothing else
   happened; a watch that never produced a fix left "Waiting for GPS…" up for
   ever; a fix that stopped arriving kept an instruction on screen indefinitely.
5. Voice guidance spoke once per manoeuvre, at an arbitrary moment — possibly
   40 km early — and never again as the turn approached.
6. `utterance.lang = "en-ZA"` on a machine with no such voice is one of the ways
   guidance goes silently mute.
7. The browser drops the screen wake lock whenever the page is hidden, and
   nothing re-requested it: switching apps once put the phone to sleep mid-drive.
8. The bottom sheet is drawn *on* the map, and at its resting height it covered
   the action buttons completely. Tapping Start did nothing: the sheet
   intercepted the pointer, so navigation could not be started at all.

## Decision

1. **A manoeuvre belongs to a boundary, not a span.** `nextTurn(steps, i)` finds
   the span the fix is inside (`currentStepIndex`) and returns the manoeuvre at
   that span's *end*, described by `steps[i + 1]`; `arrive` is true when no
   following span exists. The client derives this from the payload it already
   has — no schema change, and `stepAhead` is gone so there is no second, wrong
   way to ask.
2. **Progress is tracked, not re-scanned.** `trackIndex()` searches 40 km ahead
   and 5 km behind the previous fix (in cumulative distance, not point counts, so
   it survives providers with different vertex spacing) and keeps the answer if
   it lands within 1 km of the fix, otherwise re-anchors with a full scan. The
   forward window is what makes a looping detour followable; the 1 km re-anchor
   is what makes a jumped fix or a mid-route start survivable.
3. **Guidance distance is measured from the fix, not from the vertex behind it.**
   `distanceAheadKm()` hops to `index + 1` and then along the cumulative
   distances. Summing from the fix to the tracked index first walked *backwards*
   by up to half a vertex spacing, which is why "In 300 m" was unreachable on a
   160 m-spaced TomTom line: the figure could never fall below one spacing.
4. **Two prompts per manoeuvre.** The instruction with its distance when the span
   begins ("In 12 kilometres, turn right onto the N1"), then the bare instruction
   inside 250 m. Both are keyed on the route signature and the boundary index, so
   a replan re-announces and a stationary car does not repeat.
5. **Distances are written the way a driver reads them.** Metres under a
   kilometre, rounded to 10 m ("In 340 m"), and spelled out for speech ("in
   340 metres"), because "0.3 km" is not actionable and "300 m" read aloud is
   "three hundred em".
6. **Arrival is a place, not an index.** Within 150 m of the end of the line the
   banner says "You have arrived.", the readout says "Arrived", it is spoken
   once, and off-route detection and recalculation stop. The line ends on the road
   outside the destination, so a tighter radius is unreachable in practice.
7. **Every failure is named.** A refused permission stops navigation and says how
   to fix it (and returns the button to Start); no fix after 25 s says no fix has
   arrived; a fix older than 20 s replaces the instruction with "Waiting for GPS…"
   rather than naming a turn on a road the driver left.
8. **The wake lock is re-requested when the page becomes visible again**, and the
   voice uses the machine's own English voice when it has one, leaving `lang`
   unset when it does not.
9. **The sheet publishes its resting height** as `--mm-lift`, and the action
   buttons and progress readout sit above it. A sheet dragged open still covers
   them: an open sheet *is* the screen, and the driver collapses it to drive.
10. **The off-route grace expires on the clock**, in the one-second ticker, not
    only on the next fix — otherwise a driver stopped in a gateway watches
    "recalculating in 3…" count down and nothing happen.

## What is deliberately not here

- **No map-matching and no hysteresis** (ADR 0006 stands). Progress is an index
  into the router's own vertices; the 150 m arrival radius and the 1 km re-anchor
  absorb what hysteresis would otherwise be for.
- **No lane guidance or turn icons.** The payload carries `maneuver` but it is a
  vendor-specific token (ORS uses numeric types), so no icon is drawn from it.
- **No heading-up camera.** Bearing-follow needs a real drive to judge, and a
  rotating camera would fight the sheet's padding and the driver's own pans.
  North-up with a follow camera is honest until that is tested.
- **No offline.** ADR 0013's ladder is untouched; guidance still needs the
  tileset and the line it already has.


## Verification

| Gate | Result | Evidence |
|---|---|---|
| The turn ahead, not the one just performed | **PASS** | `nextTurn` node tests; harness banner `In 22 km · Turn right onto the N1` |
| A self-overlapping route tracks the right pass | **PASS** | `trackIndex` out-and-back test: naive scan → index 25, tracked → 65 |
| The distance is reachable below one vertex spacing | **PASS** | harness `In 170 m · Turn right onto the N1`, then the bare prompt |
| Arrival, once, spoken | **PASS** | harness `You have arrived.` + `Arrived` + one utterance |
| Off route → countdown → trigger | **PASS** | harness: banner, exactly one `recalc` trigger carrying the fix |
| Permission denied is explained and recoverable | **PASS** | real app: `Location is blocked…`, button back to `Start` |
| A real route with real TomTom steps | **PASS** | real app: `In 150 m · Turn left onto the M2 toward Hatfield`, `265 km · 2 h 48 min · arrive 19:30` |
| The controls are reachable under the sheet | **PASS** | measured: actions 642–690 px, sheet top 709 px |
| The follower survives a real drive | **NOT YET** | needs a phone, GPS and a road |

Reproduce the browser halves with `tools/nav_harness.py` (build the page) and
`tools/nav_check.py` (drive and assert); see "Verifying the follow loop" in the
README.

## Consequences

- `ui/map_math.js` gains `currentStepIndex`, `nextTurn`, `turnSentence`,
  `turnSpeech`, `trackIndex`, `distanceAheadKm`, `formatDistance`,
  `spokenDistance` and `arrivalClock`; `stepAhead` and `remainingKm` are gone
  (`remainingKm` summed backwards — decision 3). Node tests: 20 → 36.
- The payload is unchanged: all of this is derived client-side from `steps`,
  `totals` and the line. `docs/payload.md` now says what a step's `instruction`
  refers to, because that is the thing that was misread.
- ADR 0007's quoted banner ("N1 · 12 km in") is now "In 12 km · N1"; the
  off-route behaviour it specifies is untouched.
- The island's chrome now depends on a CSS custom property that its JS publishes.
  That is a small coupling, and it is the only way to keep the controls above a
  sheet whose height is only known at runtime.
