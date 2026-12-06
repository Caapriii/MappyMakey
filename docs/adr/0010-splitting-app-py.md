# ADR 0010 — Split `app.py` into a page and eight modules

**Status:** Accepted, implemented in V0.2.12.

## Context

`app.py` reached 1,288 lines holding 17 functions. The line count was not the
problem; the shape was. Roughly 300 of those lines were markup strings (a 170-line
inline component, two CSS blocks, 80 lines of popup HTML) and about 250 were pure
functions with no Streamlit calls at all, living in a file whose real job is to
draw one screen in order.

It also forced invisible coupling. The form's six locals (`show_incidents`,
`avoid_blocked`, `alternatives_radius`, …) reached the map block 500 lines later
only because a Streamlit script is one flat namespace. Nothing named that
dependency, so nothing stopped a later edit from reading one of them before the
form had run.

## Decision

1. **`app.py` is the running order of one screen.** Page config, shell, form,
   plan, summary, map, stop panel — about 150 lines that can be read in one go.
   If you need to know *what* the app does, read `app.py`; if you need to know
   *how*, open the module it names.
2. **Each block moved verbatim into a function called at the same source
   position.** Streamlit renders in call order, so a split is only safe as pure
   relocation. No block was reordered, "tidied" or merged while moving.
3. **Widget keys are the contract.** `economy-unit`, `economy-value`,
   `alternatives-radius`, `show-incidents`, `avoid-blocked`, `plan-route`,
   `back-to-route`, `google-maps-link`, `trip-maps-link`, `trip-map` moved
   unchanged; renaming one would silently reset a driver's form mid-trip.
   `tests/test_app_contract.py` now pins them.
4. **Domain calls stay late-bound.** New modules call `routing.geocode(...)`,
   `Garages.stations_along_route(...)`, `incidents.fetch_incidents(...)`, never
   `from routing import geocode`. The existing tests patch the origin modules,
   and an early-bound import would have defeated every mock without failing a
   test that names the behaviour.
5. **Inputs became values.** `PlanInputs` (a `NamedTuple`) replaces six implicit
   globals, so an accidental dependency has to be written down to exist.

Modules, in dependency order: `shell.py` (CSS + session helpers), `incident_view.py`
and `station_view.py` (markup, plus the picker component registered like
`map_view.py` already did), `trip_data.py` (the seven `st.cache_data` wrappers),
`trip_planning.py` (placement, merge, detour, recalculation, the plan pipeline),
`form_view.py`, `route_view.py`, `stop_view.py`.

> Amended later: `route_view.py` has since been deleted — the trip's headline,
> actions and rows are the island's sheet now, built by `sheet_model.py`
> (ADR 0013).

## Evidence

| Check | Before | After |
|---|---|---|
| `app.py` | 1,288 lines | **150 lines** |
| Largest module | 1,288 (`app.py`) | 391 (`trip_planning.py`) |
| Tests | 282 | **285** (3 contract tests added) |
| `build_payload`, 13k points / 120 steps / 30 incidents | — | **8.0 ms** |

The 8 ms measurement is the reason there is no payload cache keyed on
`route_revision`: it would add a megabyte of session state to save less time than
a breath. Reruns are rare by design (GPS ticks never rerun), so the rerun cost was
never the problem — the reading cost was.

## Consequences

- `plan_trip` went from 125 lines nested six deep to four functions with early
  returns: `plan_trip`, `_planned_route`, `_plan_fuel`, `_route_through_stops`,
  `_attach_station_details`. Behaviour is identical except that **one station's
  detail lookup failing no longer blanks the others** — which follows the same
  rule the incident merge already applies.
- The repeated "clear the selection" three-liner is now `shell.clear_stop_selection()`,
  and "the route changed" is `shell.bump_route_revision()`, both previously inline
  in five places.
- One new import edge: `trip_planning` imports `unreachable_point_message` from
  `station_view`, because the orchestrator renders that error. It is a UI string
  in an orchestration module; if that grates later, the copy belongs in its own
  module rather than back in `app.py`.
- `Garages.py` is now the largest and most mixed module (search + planner +
  details in 33 KB). It is the obvious next target, not this change.
