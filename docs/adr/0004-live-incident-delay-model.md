# ADR 0004 — Model live-incident delay on the plan

**Status:** Proposed (not implemented; A+B shipped first)

## Context
Live incidents currently change a plan in one way only: a *blockage* on a
confident point becomes an avoid polygon, and the route is rebuilt around it
(`incidents.avoid_polygons` → `incidents.avoid_blockages`). Everything else —
hazards, roadworks, congestion, a crash that blocks no lane — is drawn on the
map and then ignored.

Two consequences:

- ORS `driving-car` is **not traffic-aware**. `duration_h` is free-flow, so a
  route through "heavy delays" shows the same ETA as an empty road.
- Roughly 85% of the live feed is informational (41 roadworks, 8 hazards, 4
  traffic of 65 events on 2026-12-01), so the majority of what we fetch never
  influences the numbers the user reads.

The feed already carries usable magnitude signals, observed in the live payload:

| Signal | Example (verbatim from the feed) |
|---|---|
| Traffic impact band | `(Traffic Impact: Lanes Blocked \| Emergency Services: On Scene)` |
| Lane split | `2 lane(s) of 4 closed`, `1 lane(s) of 2 closed`, `Shoulder Lane closed` |
| Severity wording | `causing heavy delays`, `Expect Delays`, `QUEUING TRAFFIC`, `now clear` |
| Sub-type | `Road Work`, `Crash`, `congestion`, `rain`, `Fog/Mist`, `incident`, `any` |

Fuel planning already reasons in route kilometres and legs (`route_legs`,
`max_fuel_leg_km`), so a delay can be attributed to a leg without new geometry.

## Decision (proposed)
1. **Estimate, don't simulate.** New pure function `incidents.estimate_delay(item)`
   returning minutes, from a category baseline (crash 20, fatal 30, accident 15,
   hazard 5, roadworks 5, traffic 10) scaled by the lane split
   (`closed / total`, floor 5 min), bumped ×1.5 for severity words, halved for
   unverified user posts. `closure` is **not** a delay: it stays a detour or a
   "could not be avoided" warning.
2. **Attribute per leg**, not per trip: `route["incident_delays"]` as
   `(from_km, to_km, minutes, [incident ids])`, reusing
   `nearest_route_position` so it survives the fuel-stop reroute.
3. **Show both numbers.** Keep ORS `duration_h` as free-flow and display
   "4.1 h free-flow · +25 min traffic", plus a per-leg breakdown in the sidebar
   next to `leg_warnings`.
4. **Let delays inform the detour choice.** Extend the A+B decision (see
   `avoid_blockages`) to accept a detour when
   `extra_minutes < delay_avoided - margin` even if it adds distance.
5. **Fail open.** Unparseable content → 0 min, no change to the plan.

## Consequences
- Honest, auditable "traffic-aware" ETA instead of a fabricated one.
- Needs calibration: keep the real payload shapes already captured in
  `tests/test_incidents.py` as fixtures and assert estimates stay in a band;
  revisit whenever the feed's wording changes (it already shifts between
  `Crash`/`COLLISION`, `•`/`●` separators, and `D/M/YY` timestamps).
- Delay estimates must never mask a closure, and must never make a leg look
  *faster* than free-flow.

## Open questions
- Vehicle class: should lane closures weigh more for heavy vehicles?
- Google Maps export: today it inherits blockage detours through the avoided
  route. Do delays belong in that export too, or only in our ETA?
- Trips over 150 km cannot use avoid areas on hosted ORS (ADR 0002, error
  2004), so for the long-distance case delays are the *only* live signal we
  can offer — arguably making this ADR the higher-value next step.
