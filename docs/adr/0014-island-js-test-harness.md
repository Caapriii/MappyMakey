# ADR 0014 — A test harness for the island's maths

**Status:** Accepted, implemented after V0.2.12 (uncommitted at time of writing).

## Context

ADR 0006 accepted "the island holds as little logic as possible" precisely
because there was no way to test it. Two client bugs then shipped in one session
without a failing test anywhere:

* `Marker.setPopup()` never sets a popup's position, so hover had never worked;
* `position: relative` on `.mm-dot` overrode MapLibre's `position: absolute` and
  scattered every marker into columns.

Both were found by reading the vendor's source, which is not a repeatable
technique. The island still contains real decisions: off-route detection
(ADR 0007), remaining-distance arithmetic, and the incident line builder.

## Decision

1. **Pure functions live in `ui/map_math.js`** — no DOM, no MapLibre, no
   Streamlit. Twelve of them: `toRadians`, `haversineKm`, `nearestIndex`,
   `stepAhead`, `segmentDistanceKm`, `distanceToRouteKm`, `routeSignature`,
   `remainingKm`, `formatKm`, `formatDuration`, `cumulativeKm`,
   `incidentLineCollection`.
2. **Tested with node's built-in runner**, `node --test 'ui/tests/*.test.mjs'`:
   zero dependencies, no install step, works in CI via `actions/setup-node`.
3. **Composed, not imported.** `map_view.component_js()` concatenates
   `map_math.js` + `map_component.js` into one module, because a relative
   `import "./map_math.js"` cannot resolve inside a Streamlit component — the only
   base URL available is the CDN. The `export` keywords are therefore inert at
   runtime and load-bearing for the tests.
4. **`ui/package.json` says `"type": "module"`.** Without it node reads `ui/*.js`
   as CommonJS and rejects `export`.
5. **Python pins the plumbing** (`tests/test_map_component_js.py`): both halves
   present and in order, no function defined twice, every function exported.

## Evidence

| Check | Result |
|---|---|
| JS tests | **16**, no dependencies |
| Python plumbing tests | 4 |
| First run | found a real bug (below) |

The bug: `haversineKm` read coordinate index 0 as latitude while every caller
passes GeoJSON `[lon, lat]`. Every client-computed distance therefore had its axes
swapped — about 12 % short north–south and 11 % long east–west at South African
latitudes, partially cancelling on diagonal legs, which is why it survived manual
testing. It fed the remaining-km readout and the banner's arithmetic.

That bug is the argument for the harness: `segmentDistanceKm` was right,
`haversineKm` was wrong, they disagreed, and nothing but a test could tell which.

## Consequences

- Anything DOM-shaped stays in `map_component.js` and remains untested; the split
  is "pure maths out, everything else in", and it has to be respected.
- Composition order matters: maths first, because function declarations hoist
  within a module and the component calls them.
- A future bundler (phase 2+, or the C exit path in ADR 0013) can drop the
  concatenation entirely and import the module normally — the tests would not
  change.
