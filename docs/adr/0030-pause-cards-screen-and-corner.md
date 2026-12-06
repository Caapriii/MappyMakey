# ADR 0030 — Pause, readable cards, the whole screen, and a quiet corner

Status: accepted, 2026-12-06. Four UI decisions from one review pass; each is small,
each has a check, and none changes the payload contract.

## 1. A drive pauses before it can be cancelled

The action row had one pill that said "End" while driving and ended it on a single
tap. At 120 km/h a thumb that lands on the wrong pill ends the trip, and the driver
then has to re-plan while moving.

**Decision:** the top pill is the reversible one — `Start navigation` → `Pause` →
`Resume` — and **Cancel only appears while paused**, as the loud red one. Pausing
also releases the GPS watch and the wake lock: a paused drive that keeps reading
position is a paused drive that still pays the battery bill. The card says "Paused",
the route and the last position stay, and one place (`paintControls`) paints all
three buttons so planning, driving and paused cannot disagree.

Rejected: a long-press to end (undiscoverable); a confirm dialog (two taps either way,
and a dialog in a moving car is worse than two labelled pills).

## 2. A card cannot leave the map

Incident cards carry a road list and sometimes several reports, and MapLibre places
them at the marker with a fixed offset. Near an edge that puts them off the map —
unreadable and unreachable, which is the complaint that opened this.

**Decision:** two halves. CSS clamps the card's size (`max-width` from the viewport,
`max-height` min(45vh, 320px), scrolls inside itself); JS measures the rendered card
against the map and corrects the popup's own offset to pull it back inside, with the
base offset reapplied on every open and on `moveend` so a correction never follows
the card to the next dot.

Rejected: panning the map under the card (the driver loses their place); banning long
popup content (the information is the point).

## 3. The app is as wide as the screen

`shell.py` pinned the page to 430 px "so a desktop browser shows the layout the
driver gets". On a desktop that was true; on a landscape phone it produced a 410 px
column with half the screen given to page background — the opposite of the intent.

**Decision:** the page fills the screen, and the *island* caps its own text: the
guidance column and the sheet keep a reading width and the sheet centres itself. The
map is the product, so the map gets the pixels; the type gets a measure.

## 4. The credit is a corner dot

The map's attribution measured 202×24 px, a band across the bottom edge, and the
"compact" constructor option did not produce the compact form: MapLibre adds
`compact-show` as soon as the first credit arrives, so it renders expanded.

**Decision:** the control is added explicitly with `compact: true`, the island owns
the open/closed state (`data-mm-open`) and CSS honours it rather than MapLibre's
class, so the resting state is a 22 px dot in the bottom-right corner that expands on
tap. The rail moves 34 px up, because two things cannot both own that corner.

Rejected: hiding the credit (it is a licence term); our own attribution element (it
would stop tracking what the tileset says).

## Consequences

- `nav_check` grows to 97: Pause → Resume → Cancel with the watch released and
  re-armed; a card opened at the map's edge stays inside; the credit is ≤ 40 px wide
  and in the corner and does not intersect the rail.
- `ui_audit` grows to 176 over twelve states, including a 1440×900 desktop and a
  paused drive, and asserts the panel and guidance column keep a reading width.
- The cancelled drive and the ended drive are now the same event (`stopNavigation`),
  reached deliberately; the "End" label no longer exists anywhere.
