# ADR 0012 — Split `Garages.py` into four modules

**Status:** Accepted, implemented after V0.2.12 (uncommitted at time of writing).

## Context

`Garages.py` was 930 lines and 33 KB holding three unrelated jobs:

* **geometry** — haversine, cumulative distance, polyline encoding, nearest-route
  projection;
* **station search** — the Geoapify client, corridor chunking with a time budget,
  retries, duplicate-station merging, proximity searches;
* **station details** — fuel grades, amenities, nearby features;
* **and a planner** — the fuel-stop algorithm, which is the app's actual
  intelligence and was buried at the bottom of a vendor client.

The cost was not line count. It was that a change to fuel-grade labelling meant
opening a file whose header talks about HTTP retries, and that the planner — the
part worth testing hardest — could only be reached past 800 lines of vendor
plumbing.

## Decision

Four modules, with dependencies pointing one way:

```
geo  ←  stations  ←  station_details
                  ←  fuel_planner
```

* `geo.py` — no HTTP, no provider, no state.
* `stations.py` — station dict shape, Geoapify search, merging, ranking.
* `station_details.py` — what a station has (grades, amenities, nearby).
* `fuel_planner.py` — `plan_fuel_stops`.

**No compatibility façade.** A `Garages.py` that re-exported these names would
have broken the tests silently: `patch("Garages.fuel_along_route")` would patch a
name nothing calls, so the mocked HTTP would become real HTTP. The ~40 mock
targets moved with the code (`patch("stations.fuel_along_route")`), which is why
the refactor was done with the suite as the oracle rather than by review alone.

**Two shadowing traps, both found by the tests:** `fuel_planner` and
`station_details` both have a parameter called `stations`, so the module is
imported as `station_search` there — otherwise `stations.stations_along_route`
resolves to the parameter. `trip_data._cached_stations` had the same collision in
its local variable.

## Evidence

| Check | Result |
|---|---|
| `Garages.py` | 930 lines → **deleted** |
| Replacement | `geo.py` 148, `stations.py` 470, `station_details.py` ~270, `fuel_planner.py` 169 |
| Largest module in the repo | was `Garages.py` (930) → now `stations.py` (470) |
| Tests | **302 passing**, unchanged in behaviour |
| Dead references | none (`grep Garages` returns nothing) |

## Consequences

- The planner is now a 169-line module you can read in one go, and the fuel
  algorithm can be reasoned about without seeing a retry policy.
- The module map is not obvious from a name alone: `stations` means "search",
  `station_details` means "amenities". Worth a line in the README layout, which
  it has.
- Anything that used to `import Garages` now imports the specific module, so an
  accidental dependency across the boundary fails at import rather than at 3 a.m.
- `stations.py` at 470 lines is the largest file again; if it grows, the split
  line is obvious — the Geoapify client (`_geoapify_post`, retries, chunking)
  from the station model (`_station_from_feature`, merging).
