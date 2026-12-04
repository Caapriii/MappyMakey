# ADR 0009 — Merge vendor and community incidents; location decides

**Status:** Accepted, implemented in V0.2.11.

## Context

The app has two incident sources: the community feed (trafficlive, publishes
everything, no corridor needed) and a commercial provider (TomTom, corridor-scoped
and polled per route). Enabling the second without a merge puts two markers on the
same closure — which reads as a bug — while merging carelessly hides a genuine
second event.

Measured on a live 1,539 km Sinoville → Saldanha plan: 33 vendor incidents and 16
community incidents placed on the route. Left alone that is **49 dots**, of which
several sat on identical coordinates.

## Decision

1. **Both sources are fetched independently** and neither can take the other down.
   `extra_traffic_incidents()` returns nothing when `TRAFFIC_PROVIDER=local`, so
   the feed is never fetched twice.
2. **Location decides first.** Two items within `SAME_PLACE_KM` (150 m) merge
   regardless of category or road name — at that distance they are one dot on
   screen. This is not theoretical: TomTom reports a junction roadworks once per
   road, giving two "different" incidents at **0 m** apart (N3/M1, N1/N4).
3. **Beyond that, stricter rules.** Items merge only when their categories are
   compatible (equal, or one of them vague such as `traffic`/`hazard`) *and* their
   named road codes do not conflict, within `MERGE_RADIUS_KM` (1 km).
4. **Nothing is discarded.** The merge takes the most precise tier's coordinates,
   the more severe category, the longest delay, the union of descriptions, and the
   second road name when they differ. Every contributing source is listed, and the
   popup shows "Reported by …" when there is more than one.
5. **Clearing needs agreement.** `cleared` is true only when both sources say so — a
   stale feed lagging a reopening must not un-block a live closure.
6. **A provider refusal is a request error.** `ProviderUnavailable` now subclasses
   `requests.RequestException`, so `avoid_blockages` keeps the plain route (and the
   incidents) when the active provider cannot avoid polygons instead of losing the
   whole layer.

## Evidence

| Check | Result |
|---|---|
| Live plan, both sources | 49 placed → **26 markers**, **0 stacked coordinates** |
| Whole app, form → plan (ORS down, TomTom active) | 1,539 km, 26 incidents, `exceptions: []` |
| Caption | "26 live traffic incidents on or near this route (1 placed approximately) — 26 confirmed." |
| Tests | 282 passing, incl. 20 merge/fallback cases |

Cross-source overlap was **zero** in that sample: the two feeds are watching
different things right now, so the merge's value here was collapsing TomTom's own
per-road duplicates. The rule is there for when they do overlap.

## Consequences

- Marker counts drop sharply (49 → 26 on that route), which is the intent: one
  marker per event, not one per report.
- The merged item is a composite, so "which source said this" is only available as
  the `sources` list rather than one origin field.
- Detour logic is unaffected: `blocking` is recomputed from the merged category,
  trust and cleared flags.
