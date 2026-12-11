# ADR 0035 — Stops between start and destination

Status: accepted, 2026-12-11.

## What this is

The plan form used to take one destination. It now takes a list of stops between the
start and the destination, in the order they are visited, and the route goes through
them in that order.

```
From [ Current location ]
     [ Stop 1  ⠿ Bloemfontein        × ]
     [ Stop 2  ⠿ Colesburg          × ]
To   [ Durban                    + ]
```

- **"+"** on the destination field adds a stop row, up to five.
- **Holding a row** makes the list wiggle (the old-iOS affordance) and then drags: the
  row under the finger decides where it goes, and the DOM is reordered as it moves, so
  what is on screen during the drag is what gets read at the end.
- **"×"** removes a row; the next stop takes its number.
- **The list is the meaning.** Nothing is sorted or de-duplicated, because
  Johannesburg → Bloemfontein → Durban is a different trip from Johannesburg →
  Durban → Bloemfontein. Two stops in one town is a real thing to plan.

## What it cost

**The routing layer already took waypoints.** `routing.get_route(start, end, waypoints)`
and `trip_data.cached_route(start, end, waypoints)` were both there, keyed by the
ordered waypoint tuple, because the *fuel* planner has been routing through its own
stops since ADR 0007. This feature is the first thing to pass a driver's stops down the
same pipe, and it needed no new provider work at all.

The work was at the edges:

- `plan_inputs` validates the list (order kept, blanks dropped, capped at five) and
  echoes it back, so a Streamlit rerun after a fuel-stop tap cannot empty a list the
  driver is halfway through typing.
- `trip_planning._planned_route` geocodes each stop and **names the one that failed** —
  "Couldn't find stop 2 (Nowhere)" — because with five fields "couldn't find one of
  those places" is not an answer.
- Each stop is stored with its distance along the route, which is what lets a
  recalculation keep the ones still ahead. A detour merges the driver's stops and the
  fuel stops **by distance**, so they come out in the order they are actually reached
  rather than all the fuel stops first.
- The row markup is a `<template>` in `map_view._MAP_HTML`, cloned by the island. That
  keeps the labels with the rest of the form and means the nav harness check ("every
  `data-role` the island queries is mounted") still holds for controls that only exist
  once the driver asks for them.

## What it deliberately does not do

- **No autocomplete yet.** `PlacesProvider.suggest()` exists and is real on TomTom and
  Geoapify, but it is a no-op on ORS — the default places provider — so a dropdown
  today would silently never appear. Wiring it means choosing which provider pays per
  keystroke, which is the owner's call, and it needs a debounce, a minimum length and a
  cache before it goes anywhere near a metered API.
- **No reorder by keyboard.** The handle is a button with an accessible name, but the
  move itself is pointer-only for now.
- **No per-stop dwell time or "arrive by".** A stop is a point to pass through.

## Proof

`tools/apk_check.py` (34 checks) adds a stop through the UI, plans, and asserts the
route's closest approach to the named town is under 20 km — measured at 0.2 km — that
the row survives the round trip, that "×" removes it, that dragging two stops swaps
their order, and that the request carries that order. `moveItem` (the reorder maths) is
node-tested for both directions and for indices off either end; the recalc merge is
tested in `tests/test_recalc.py`.
