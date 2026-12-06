# ADR 0022 — What a driver needs on screen, and what was clutter

**Status:** Accepted, implemented, verified in the follow-loop harness (70 checks).

## Context

Three things were wrong once the panel stopped moving (ADR 0020) and the first real
drives went past it:

1. **The plan button sat above the settings.** Pressing *Plan route* meant reaching
   past *Fuel & options*, and opening the settings pushed the action further from
   the thumb rather than under it.
2. **The panel kept its planning paperwork while driving.** A route in progress still
   showed "stops at km 357", "13 live traffic incidents on or near this route",
   "4 live blockages could not be avoided", "Kept the direct route: live rerouting
   is limited to 150 km per trip". Every one of those is a *decision already taken*
   at planning time. At 100 km/h it is four lines of paragraph in the place the eye
   goes for the ETA.
3. **The card said how to drive, but not what was coming.** The turn card announces
   the next manoeuvre and the "then" pill the one after it. Nothing on the map said
   "your fuel stop is in 45 km" or "there is a closure in 3 km" — the two things the
   trip was planned around, and the only things that matter once the road is
   underway.

## Decision

**The settings come first and the action last.** `<details>` above the primary
button, so opening it pushes the button down towards the thumb, and the last thing
under the finger is the one thing to press.

**The paperwork leaves the panel while driving.** `drawSheet` hides the trip's title
and rows when `instance.navigating`, keeping the ETA and the pills. Start and Stop
both redraw the panel, so the change happens on the press rather than on the next
server rerun.

**The next thing on the road gets a pill under the turn card.** "Fuel stop in 45 km",
"Closure in 3 km", "Crash in 12 km".

- It is the **nearest** marked point **strictly ahead** — a point the car has passed
  is behind it, and naming it would be a wrong instruction rather than a stale one.
  The rule is `nextPointAhead` in `map_math.js`, a pure function with node tests,
  because "which one is next" is exactly the kind of thing that goes wrong quietly.
- Fuel stops arrive from Python already measured (`km` is where the fuel planner put
  them). Incidents arrive as positions, so they are measured against the line **once
  per route**, not once per fix: the answer cannot change within a route, and a full
  scan sixty times a minute would be paid for nothing.
- The kind is carried by colour as well as words: fuel green for a stop, the alert
  tint for anything that could slow the drive.
- `incident_features` now carries a `label` — the category, because the card has no
  room for a sentence. Adding a payload field needs no schema bump; the client
  tolerates what it does not know.

## Consequences

- The harness route now carries one incident (km 33) and one fuel stop (km 56), so
  the checks assert the ordering for real: the closure is named first, the stop once
  the car is past it, and nothing at all after arrival.
- The panel is shorter while driving, which is also less map covered — `measureSheet`
  re-measures on the redraw, so the rail's lift and the camera padding follow without
  a second source of truth.
- The trip's rows are still one press away: they come back the moment navigation
  stops, because planning again is what the panel is for.
