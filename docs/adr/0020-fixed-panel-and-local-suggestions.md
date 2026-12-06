# ADR 0020 — A fixed panel, a start where you are, and suggestions that never leave the phone

**Status:** Accepted for the fixed panel, the start field and the muted default, and
implemented. Its fourth decision — suggestions as a list of this device's trips — read
the word wrong and is **superseded by [ADR 0021](0021-suggestions-are-feedback.md)**.

## Context

Four complaints, all about the same panel:

1. **The drawer was a promise it could not keep.** The trip panel was a bottom sheet with three
   snaps. At rest it already showed the ETA, the distance, the pills and the trip line; pulling it up
   revealed those same rows with more space between them. A drag that reveals nothing is worse than
   no drag: it costs a gesture to learn there is nothing there.
2. **The start field was empty on first open.** A driver standing next to their car was asked to
   type the place they were already in — the one field the phone can fill by itself.
3. **Guidance spoke without being asked.** Opening a route and pressing Start talked at the car.
   Most first drives happen with someone else in the vehicle, or with the phone on a desk.
4. **A planned trip was gone.** Nothing remembered where you went, so the second plan of the week was
   typed out again.

## Decision

**The panel is fixed.** It is sized to its content, docked to the bottom of the map, and capped at
62% of the map (84% while the vehicle settings are open). The drag, the snaps, and `snapHeights` /
`settleSnap` are deleted — including their node tests, because dead maths with tests is still dead.
The rail's lift and the camera padding read one measured height (`measureSheet`), so there is no
second opinion about how much of the map the panel covers.

**The start is where you are.** The island asks `getCurrentPosition` as the panel opens. The field
reads **Current location**; what it *sends* is `"lat, lon"` (`coordinateText`, five decimals), which
`geo.parse_coords` turns into a point so the route starts at the car rather than at the nearest street
a geocoder would snap to. Typing in the field clears the fix — the driver's hands outrank the browser.
A refusal is permanent for the session, so it is not retried; the placeholder says
"Location off — type a start".

**Guidance starts muted.** The mute button shows the state, not the action, with `aria-pressed` to
match. One tap turns sound on.

**Suggestions come from the device.** A small button top-left lists the trips this device has
planned, kept in `localStorage`: at most five, deduplicated, written when a plan is *sent* (a trip that
failed on a typo is still the trip you want back). One tap refills the form and opens the editor; it
never sends. The button hides while driving, because the top of the screen belongs to the next turn.

## Consequences

- **The harness had to change, and that is the important part.** `tools/nav_harness.py` mounted the
  island in the light DOM. Streamlit does not: it mounts a component in a **shadow root**, where a
  click inside arrives at `document` retargeted to the host element. A "tap outside closes the
  popover" listener therefore called every tap outside, and the suggestions panel closed on the very
  tap that opened it. The harness reported 60/60 while the app was broken. It now attaches a shadow
  root and injects the stylesheet inside it, so the harness and the app share a DOM shape as well as
  a bundle.
- Coordinates never reach a provider: a start that parses as a position skips `cached_geocode`
  entirely (`tests/test_plan_shortcuts.py` pins the call count).
- Suggestions do not sync between devices, and clearing site data forgets them. That is the trade for
  having no account, no server, and a list that works in a car park with no signal.
- The panel's height is now a measurement rather than a setting, so anything that needs to know how
  much road is visible asks `instance.sheetHeight` instead of recomputing a fraction.
