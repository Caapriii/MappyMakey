# ADR 0032 — Bubbles become icons

Status: accepted, 2026-12-06. Replaces the coloured-dot markers with a glyph on a
coloured bubble, for the six things a driver looks for.

## The problem

Every marker was a circle: same silhouette, different fill. A closure and a congestion
report that happened to be near each other read as two dots, and the only way to tell
them apart was to know the colour table — which is a legend the driver does not have.
ADR 0028 already had to give the *driver's* dot an arrow for exactly this reason; the
data dots were the remaining case.

## Decision

A marker is a filled bubble carrying a glyph: **the shape says what happened, the
colour says how bad.**

| Marker | Glyph |
|---|---|
| closure | X |
| traffic / congestion | two vehicles, stacked |
| crash / accident / fatal crash | hazard triangle with an exclamation |
| fuel stop | pump |
| start of route | pin |
| finish | chequered flag |

Everything else keeps its dot — alternatives, the range limit, the nearest stations
during a failure, and the driver's own arrow. A category the feeds invent later
(`something_new`) gets the warning ring, so an unknown incident is visible rather than
invisible.

Two rules make this safe to extend:

1. **Python sends a token, the island draws.** `incident_view.incident_icon()` maps a
   category to `closure` / `traffic` / `accident` / `protest` / `hazard` /
   `roadworks` / `incident`; `map_payload` copies it into the incident entries. The
   island owns every drawing it makes (the rail, the turn glyphs, the driver's
   arrow), the payload gains no markup, and a different client can honour the same
   tokens. `docs/payload.md` records the field.
2. **The ink is derived from the fill, not assumed.** White on the amber hazard fill
   measures about 2:1. `map_math.inkOn(color)` returns black or white at the
   relative-luminance crossover where 4.5:1 against each meets (0.179), so any future
   fill is legible without a second table to maintain. The fuel green and the hazard
   amber take dark ink; the closure red, the traffic blue and the destination red take
   white.

Glyphs are inline SVG in the island, stroked at 2.2 on a 24-unit box and drawn at
15 px inside a 24 px bubble — the same reason as ADR 0018: no icon font, no second
request, and the whole marker set stays vendored with the rest.

## Consequences

- The bubble grew 22 → 24 px for incidents and 22 → 26 for the start and finish, with
  the 48 px hit ring kept (`::after` inset adjusted to match).
- `nav_check` asserts the glyphs by name: incidents carry `closure` in the harness,
  and the route's own markers carry `pin`, `fuel` and `flag`. A marker that loses its
  glyph fails as a string, not as a squint.
- `map_math.inkOn` is node-tested against the five real fills plus malformed input.
- Kept deliberately: colour. The glyph is the primary cue, but colour is still the
  redundant one for the drivers who have learned it, and it is what the incident
  *lines* on the road use.
