# ADR 0007 — Off-route detection and recalculation

**Status:** Accepted, implemented; not yet verified on a drive. Amends ADR 0006
decision 6, which deliberately left "off-route tuning" out of the first phase.

Closing condition: `docs/drive-test.md` — the grace period, the recalculation and the
story the banner tells while it happens are assertions a browser cannot make.

## Context

ADR 0006 shipped a **follower**: it tracked a GPS dot against a route and read out
the next manoeuvre. It could not recover, because nothing compared the driver's
position to the route. Drive five kilometres off and the banner still announced
"N1 · 12 km in", measured against a road the car was no longer on. A navigation
app is defined by what it does when you leave the route, so this is the gap
between the two.

Three constraints came from the existing design:

1. GPS must still never touch Python (ADR 0006 §5) — a fix cannot cause a rerun.
2. Routing costs money per call (`core/usage.py`), so detection has to be local
   and recalculation has to be rare.
3. The map must not be recreated while someone is driving with it.

## Decision

1. **Distance is measured to the line, not to the nearest point.**
   `segmentDistanceKm()` projects the fix onto each segment in a local
   equirectangular frame and takes the perpendicular distance. TomTom geometry
   lands a vertex roughly every 160 m over a long trip, so a vertex-only measure
   reports up to 80 m of error on a dead-straight road — exactly the threshold
   below, which would produce phantom "off route" alarms on the N1.
2. **Threshold 80 m, grace 8 s, cooldown 30 s.** 80 m clears town GPS noise but
   is far narrower than a real wrong turn. Crossing it is announced immediately
   (banner turns red, **Recalculate** appears) but acted on only after the
   condition has persisted 8 s, so one bad fix under a bridge cannot spend a
   routing call. Automatic attempts are rate-limited to one per 30 s; the manual
   button bypasses the cooldown.
3. **The request is a discrete trigger**, `setTriggerValue("recalc", {id, seq,
   lat, lon, reason})` — the same shape as the existing `stop_click`. This keeps
   ADR 0006 §5 intact: Python is touched on an event, never on a fix.
4. **`id:seq` makes each request fire exactly once.** A v2 trigger value can
   still be present on the next rerun, so Python compares `f"{id}:{seq}"` with
   the last one it handled. `id` is random per page load, so a reload cannot
   collide with a stale value.
5. **Recalculation is position → original destination, through the stops still
   ahead.** A stop more than `RECALC_STOP_MARGIN_KM` (1 km) behind the driver is
   dropped rather than revisited: driving back down the road just covered is
   worse than skipping a stop, and the next planned stop is reachable on the
   same tank by construction. With no stop ahead the route goes straight to the
   destination.
6. **What carries over and what does not.** `tank_size`, `economy`, the
   corridor-incomplete and unverified flags, and any `avoid_polygons` survive.
   `fuel_failure` does **not**: its reachable prefix and range-limit marker
   describe the old geometry, and redrawing them over a new line would put the
   fuel limit on a road the driver is not on.
7. **A live detour may not drop the plan.** `_with_live_incidents()` gained a
   `waypoints` argument and the recalculation passes the remaining stops through
   it, so `avoid_blockages()` detours still visit them. Any geometry the router
   returns has the stops re-measured against it afterwards.
8. **The component key is stable (`trip-map`).** Keying it by
   `route_revision` — as the first phase did — meant every recalculation
   destroyed the Map, the `watchPosition` id and the driver's dot. `focusKey`
   already refits the camera when the line changes, so nothing needed the
   remount.
9. **A probe that never answers must not lie.** The island starts a 25 s timer
   when it asks; if no new route arrives (Python can legitimately refuse — no
   road within snap radius of a farm track), it stops claiming to recalculate,
   says so, and hands control back to the button.

## Consequences

- **One deviation costs one routing call** (plus corridor work if live avoidance
  is on and a blockage was found). The count is bounded by the 30 s cooldown, so
  a genuinely lost driver cannot burn the free tier.
- **The island now holds real logic** (two thresholds, a state machine, a
  timer) — a change from ADR 0006's "dumb renderer" stance. The mitigation is
  that everything that decides *what* the new route is stayed in Python:
  `alternatives.recalc_from_position()` is pure and covered by
  `tests/test_recalc.py` (11 tests), and takes the router as an argument.
- **Still missing, in priority order:** distance-remaining and ETA for the whole
  trip (the banner shows distance to the *next* step), stop-reached tick-off,
  heading-up camera, and an offline PMTiles extract. Background GPS is a
  platform limit on iOS — locking the phone suspends the watch.
- **Unverified in a browser.** The off-route geometry, the trigger round trip
  and the recovery path are reasoned and unit-tested, not yet driven.
