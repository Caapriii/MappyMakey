# ADR 0016 — No external directions hand-off

**Status:** Accepted, implemented, removed in one slice. Follows ADR 0015, which
made the island's own guidance good enough to be the only guidance.

## Context

MappyMakey began as a planner that handed the drive to Google Maps: a
`trip_url()` directions link in the sheet with the fuel stops as waypoints (capped
at nine), and a `station_url()` pin for a single forecourt. Both were honest at
the time — the app could plan but not guide — and both were also the reason the
product was never self-contained: the last step of every trip left the app.

ADR 0015 changed that. The island now announces the manoeuvre ahead at the right
distance, speaks twice per turn, tracks progress along the line, and says when
you have arrived. The hand-off was no longer the only way to finish a drive; it
was a second way, and the worse one: it dropped the fuel plan, the live incidents
and the off-route recovery, and it made a privacy promise ("GPS never leaves the
device") only as true as the next tap.

Three things had to be weighed:

1. **Redundancy.** On a 1400 km night drive, a second opinion is worth something.
2. **Capability.** Google has offline maps and lane guidance; this does not.
3. **Answers in the app.** Without the link there is no escape hatch if guidance
   misbehaves — the driver has Stop, Recalculate, and a plan they can see.

## Decision

1. **Delete the hand-offs, do not hide them.** `links.py`, its eight tests, the
   sheet's `actions` contract, the `--maps-link` button in the stop panel and its
   Google-branded CSS all go. `sheet_model.trip_sheet()` now returns
   `{title, rows}` and the payload documents why there are no `actions`. A
   commented-out or flag-gated link would just be the same dependency with a
   longer path back.
2. **The island is the navigation.** Start/Stop, the next-manoeuvre banner, the
   two spoken prompts, progress with an arrival clock, off-route recalculation
   and arrival (ADR 0015). This is what replaces the button, and it is why the
   button could go.
3. **`MAX_FUEL_STOPS` stays at nine, for a product reason.** It used to be pinned
   to Google's waypoint ceiling; it is now justified on its own terms (more than
   nine stops is a spreadsheet, not a route).
4. **Accept the loss of redundancy.** What remains is the trip summary in the
   sheet and the fact that the plan is data: a driver who wants a second device
   can re-plan from the same two place names. A share/export of *our own* (a
   copied summary, not a vendor URL) is the right way to restore that, and is
   not built yet.

## What this does not change

- **No provider keys move.** Every metered call was already server-side, and the
  basemap was already key-free.
- **Nothing about the fuel plan, incidents or safety ranking.** They were never
  in the link.
- **The `stop_click` / `recalc` triggers.** Unaffected.

## Verification

| Gate | Result | Evidence |
|---|---|---|
| No link button anywhere in the page | **PASS** | real app: 0 `.stLinkButton`, 0 `a[href*="google.com/maps"]` |
| The sheet still carries its trip content | **PASS** | real app: `1451 km · 14.4 h · 121 L · 2 fuel stops`, stops, incidents, blockage note |
| No `actions` key left in the sheet contract | **PASS** | `test_the_sheet_carries_no_external_directions_link`, `test_the_trip_is_summarised_in_the_sheet_without_a_handoff` |
| The stop panel is Back plus the picker | **PASS** | `test_selected_stop_panel_offers_only_the_route_and_its_alternatives`; real app with a stop open |
| Guidance still works with no hand-off to fall back on | **PASS** | `tools/nav_check.py` 16/16 (ADR 0015's harness) |

## Consequences

- 314 Python tests (nine fewer, all of them URL-building) and 36 JS tests.
- `core/__init__.py` no longer re-exports `MAX_TRIP_WAYPOINTS`, `station_url` or
  `trip_url`.
- A trip larger than nine stops no longer loses a hand-off it could not have had;
  that edge case disappears with the link.
- If an exported trip is wanted later, it is a new decision with a new ADR — and
  it should be *our* format, not a competitor's URL.
