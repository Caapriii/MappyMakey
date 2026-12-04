# ADR 0008 — Degrade to a second vendor when the primary is unreachable

**Status:** Accepted, implemented in V0.2.10.

## Context

On 2026-12-04 `api.heigit.org` and `api.openrouteservice.org` both resolved to
`129.206.5.53` and refused TCP 443. General egress was healthy (GitHub and
Cloudflare answered), and HeiGIT confirmed the outage. Because both hosts are the
same machine, geocoding *and* routing died together, and every plan failed at the
first geocode with a raw `HTTPSConnectionPool … MaxRetriesExceeded` shown to the
user.

The app already held a working Geoapify key for fuel stations. It could plan the
same trip; nothing was asking it to.

## Decision

1. **Geoapify joins the registry** as a first-class provider for both protocols
   (`ROUTING_PROVIDER=geoapify`, `PLACES_PROVIDER=geoapify`), alongside ORS and
   TomTom.
2. **The facades retry once on a fallback** when the configured provider raises
   `requests.ConnectionError` or `requests.Timeout`. Nothing else triggers a swap:
   a 4xx, a bad request, or a provider refusal surfaces unchanged, because a wrong
   request must not be quietly re-sent to a second vendor.
3. **The fallback is configurable and switchable off** — `ROUTING_FALLBACK` /
   `PLACES_FALLBACK`, default `geoapify`, `none` to disable.
4. **Geoapify declines polygon avoidance rather than ignoring it**, so
   avoid-area routing stays on ORS and the G2 decision in ADR 0005 is unchanged.

## Evidence (measured during the outage, live)

| Check | Result |
|---|---|
| `geocode("Sinoville")`, `geocode("Saldanha")` | `(-25.6756, 28.2197)`, `(-32.9978, 17.9456)` in 2.5 s |
| `get_route(...)` | 1558 km, 14.0 h, 12 947 points, 27 steps in 1.8 s |
| Whole app, form → plan | 1559 km, 13 009 points, 46 steps, 2 fuel stops, no exceptions |

## Implementation notes worth keeping

* **Geoapify numbers steps per leg.** A two-leg trip reported indices `0..2144`
  and then `0..10959` against 2145 + 10960 points. They are rebased onto the
  flattened geometry on parse; skipping that leaves the first leg correct and
  every later manoeuvre pointing at the wrong stretch of road. Covered by tests.
* **Step text differs between vendors.** Geoapify returns full instructions
  ("Keep left to take R101."), ORS returns road names. The banner shows whatever
  the active provider supplies, so incident-to-road matching is marginally weaker
  on the fallback path.
* **This is resilience, not a dual-router.** ORS stays the default and still owns
  polygon avoidance; the fallback only runs when the primary cannot be reached.

## Consequences

- Two outages are now survivable independently: HeiGIT down → Geoapify; Geoapify
  down → nothing (TomTom remains the traffic/guidance option, not a fallback).
- Usage rows already carry the provider name, so the dashboard distinguishes
  fallback calls without schema changes.
