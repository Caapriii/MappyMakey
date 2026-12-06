# ADR 0011 — Draw an incident on the road it occupies

**Status:** Accepted, implemented after V0.2.12 (uncommitted at time of writing).

## Context

Incidents were dots. TomTom's `incidentDetails` answer was already being asked for
`geometry{type,coordinates}` — a `LineString` of the affected stretch of road —
and then collapsed to its midpoint in one line:

```python
if geometry.get("type") == "LineString":
    lon, lat = coordinates[len(coordinates) // 2]   # the stretch, discarded
```

So the data was paid for and thrown away, and a 40 km closure looked identical to
a single jammed junction. Meanwhile the corridor filter accepted anything within
**10 km** of the route, which meant incidents on parallel roads and other routes
appeared as if they were on this drive.

## Decision

1. **Keep the geometry.** The adapter stores `line` as a list of `(lat, lon)`
   pairs (TomTom sends `[lon, lat]`) and keeps `lat`/`lon` as the midpoint, which
   is what anchors the popup and what the corridor filter measures.
2. **Draw it as a line, keep the dot.** The client gets an `mm-incidents` GeoJSON
   source and two line layers — solid, and dashed for approximate placements —
   because `line-dasharray` is not reliably expression-driven across MapLibre
   builds, while a filter is exact. Colour comes from the category, width from
   `magnitudeOfDelay` (0 unknown … 4 long queues). The dot stays: it is the tap
   target, the popup anchor, and the only thing the community feed can produce.
3. **Off-route incidents do not appear.** The corridor drops from 10 km to
   **1 km**: the road plus its shoulders, which also absorbs a point reported at
   the middle of a junction rather than on the carriageway. An incident off this
   road is not on this drive, and drawing it as a line would paint a closure onto
   a road the driver is not using.
4. **A merge keeps one stretch, from the more precise tier.** Geometry follows
   exactly the rule `lat`/`lon` already followed; a tie keeps the base's, and if
   only one side surveyed the road, that one wins. Two stretches never stack.
5. **No new API cost.** The field was already in `fields`; nothing was added to
   the request.

## Evidence

A live 1,539 km Sinoville → Saldanha plan with `ROUTING_PROVIDER=tomtom
TRAFFIC_PROVIDER=tomtom`:

| Measure | Result |
|---|---|
| Incidents shown, 10 km corridor (before) | 28 |
| Incidents shown, 1 km corridor (after) | **8** |
| Furthest incident from the route | **0.98 km** (was up to 10) |
| Incidents carrying geometry | 4 of 8 (the other 4 are community points) |
| Stretch length | 0.05–1.6 km, up to 29 points |
| Tests | **289** passing (4 added: adapter geometry, payload line order, 2 merge cases) |

The 71 % drop is the intent, not a regression: those 20 incidents were on other
roads. If it ever feels too strict, `INCIDENT_CORRIDOR_KM` in `trip_planning.py`
is the single number to move.

## Consequences

- A closure is now the size of the road it closes, which is what the map should
  have said all along.
- **Asymmetry, accepted deliberately:** vendor incidents have extent, community
  incidents are dots. Giving the community items a matching-coloured dot keeps
  both reading as "incident", differing only in what is known.
- Long roadworks are drawn whole — a 40 km stretch will look like 40 km of
  roadworks, because it is. No trimming.
- The geometry lives only in memory and in the payload; it is not persisted, so
  it re-arrives with each plan (the vendor call is cached for 2 minutes).
