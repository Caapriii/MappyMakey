# ADR 0003 — Safety data is area-level, ranks, never filters

**Status:** Accepted (Phase 0 interface)

## Context
ISS crime/police data (pending licence) is aggregated at an area/precinct level,
not incident points. Treating it as precise would be false precision and risks
stigmatising whole communities ("redlining").

## Decision
- Safety is modelled as **cells** (`core.safety_data.SafetyCell`): a place is
  scored by the area it falls in, keyed by H3/geohash/precinct id.
- Safety **re-orders** options (`rank_stops_by_safety`); it never hides a place.
- Copy is neutral: "lower/higher reported-incident density", never "dangerous".
- The default provider is a **stub that reports no data**, so the system is
  honest until a licensed provider is wired in.

## Consequences
- `safety_data.py` defines a provider interface; ISS slots in at Phase 3.
- Methodology, source and period must be surfaced to users.
- No point-level crime markers, ever — this is a hard product rule.
