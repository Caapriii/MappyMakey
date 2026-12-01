# ADR 0002 — Self-host OpenRouteService for production

**Status:** Accepted (Phase 1 target)

## Context
The hosted ORS API restricts what a routing product can do:

- Avoid-polygon area: max **200 km²** per polygon.
- Distance with avoid areas: max **150 km**.
- Waypoints: max 50.

The ORS docs explicitly direct heavier use to a self-hosted backend. Live
incident avoidance can need several closure polygons on a multi-hundred-km trip.

## Decision
- Development/testing may use the hosted API.
- **Production runs a self-hosted ORS** (Docker) built from a South Africa OSM
  extract (Geofabrik `south-africa-latest.osm.pbf`).
- Hosted ORS remains a dev fallback only.

## Consequences
- One more service to operate (memory, extract refresh cadence, health checks).
- Removes the avoid-area ceiling and per-request cost of the hosted API.
- Geoapify stays for places/amenities (attribution required); its free tier is
  3,000 credits/day, 5 req/s.
