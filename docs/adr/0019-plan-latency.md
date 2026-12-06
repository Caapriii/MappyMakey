# ADR 0019 — A plan in three seconds

**Status:** Accepted, implemented, measured against the live providers.

## Context

A cold plan took roughly thirty seconds from the Plan button to a finished route.
Nothing about that was a surprise in the code — it was a straight line of `for`
loops — but nobody had measured *which* loop, because the slowest phase recorded
no usage at all.

The first job was therefore an instrument, not an optimisation. `tools/plan_timing.py`
runs the real pipeline cold and prints each phase; `stations._geoapify_post` now
records itself in `usage_events` like every other provider call, so the corridor
search stopped being invisible.

Baseline, Pretoria → Cape Town, 1 447 km, on a cold cache:

| Phase | What it is | Time | Share |
|---|---|---|---|
| geocode | ORS, From then To | 1 400 ms | 7% |
| route | TomTom Orbis | 1 452 ms | 7% |
| incidents | community feed + 8 TomTom corridor boxes + landmark geocodes | 3 426 ms | 16% |
| **fuel** | **Geoapify corridor: 6 chunks, 250 km each, one after another** | **12 730 ms** | **60%** |
| route_through_stops | the same router, asked to pass through the stops | 1 296 ms | 6% |
| station_details | Geoapify, per stop, paginated | 997 ms | 5% |
| | | **21 301 ms** | |

Three facts did the rest of the work:

1. **Nothing ran concurrently.** No `ThreadPoolExecutor`, no `asyncio` anywhere in
   the app; every fan-out — eight traffic boxes, six corridor chunks, up to twelve
   landmark geocodes — was a serial loop.
2. **No connection pooling.** Every call was a bare `requests.get`/`post`, so each
   one paid a fresh TCP + TLS handshake to Europe. At ~20 calls a plan that is
   seconds of pure handshake: pooling alone cut routing from 1 452 ms to 910 ms.
3. **The slowest phase was unmeasured.** `geoapify places_search` was absent from
   `usage_events`, so the number that mattered most could not be attributed.

## Decision

Six changes, in the order they were made and measured:

1. **Instrument before optimising.** `tools/plan_timing.py` reports per-phase wall
   clock; the Geoapify corridor and details calls now record usage. Anything
   optimised without this would have been a guess.
2. **One connection pool per thread** (`core/http.py`). A thread-local
   `requests.Session`; `requests.get`/`post` at the call sites became `http.get`/
   `post`. Per thread, not shared: `Session` is not thread-safe, and the pipeline
   now fans out. Tests patch `core.http.*` — our seam, not the library's.
3. **Bounded fan-out** (`core/parallel.py`, `pmap`). Order preserved, failures
   returned as values so a dead chunk still degrades exactly as it did, and a
   deadline that stops work from starting. Six workers: enough to collapse a wave,
   few enough to look like a browser to a provider.
4. **A per-chunk corridor cache** (`trip_data._cached_chunk`, injected into
   `stations_along_route` as its `search`). The old cache was per route, so a
   shifted line re-fetched the whole corridor; chunks are 250 km and mostly
   survive that.
5. **No second route when the stops are already on it.** If every fuel stop is
   within 150 m of the line, routing through them returns the same road for 1.3 s.
6. **Two-stage planning.** The page stores the route with `plan_pending`, draws it,
   and completes traffic + fuel on the next rerun.

## Results

| Measurement | Before | After |
|---|---|---|
| Cold plan, whole pipeline | 21 301 ms | **11 772 ms** |
| Cold plan, first repaint (road on screen) | ~21 s | **3.5 s** |
| Replan (route shifted, chunks kept) | 21 s | **1.9 s** |
| Second plan of the same trip (all cached) | ~1 s | **0.9 s** |
| fuel phase | 12 730 ms | 5 158 ms |
| incidents phase | 3 426 ms | 2 889 ms |

The remaining 5 s in `fuel` is Geoapify's own server time: the six chunks now go
out together and the wave costs as long as its slowest answer (measured 653 ms to
4 400 ms across chunks, all HTTP 200, no retries).

## What this costs

- **The calls are still the same calls.** No extra provider spend — the usage table
  shows identical counts, which is the invariant to check when touching this code.
- **Concurrency is a new way to be rate-limited.** Bursts are how a fast plan
  becomes a 429, hence `MAX_WORKERS = 6` and the existing backoff. The recorded
  runs so far show `units = 1` throughout, i.e. no retries.
- **Tests that keyed on call order had to change.** Three did (below). They now
  key on the request's own identity, which is the property that was always meant.
- **Two extra Streamlit reruns** per plan (~0.7 s total) buy the 3.5 s first paint.
- **A stale chunk can outlive a changed road.** TTL is a day, as it was for the
  whole corridor; the cache granularity changed, not the freshness.

## The tests that had to change, and why

- `test_station_search_reports_per_chunk_counts_when_asked` and
  `test_station_search_keeps_the_chunks_that_answered` used `side_effect` lists —
  "the second call fails". With the chunks in flight together there is no call
  order to key that off, so they identify the chunk by its own geometry.
- `test_station_search_stops_once_the_time_budget_is_spent` asserted that a spent
  budget stopped a loop after two chunks. What a budget can still do under
  concurrency is refuse to *start* work; the test now pins that, deterministically.

## What is left on the table

- **Overlap the two incident sources.** The community feed (~1.4 s) and the vendor
  boxes run one after the other inside `with_live_incidents`. Both are cached, and
  calling `st.cache_data` from worker threads is the thing this ADR deliberately
  avoids, so the overlap needs the cache seam moved down a layer.
- **Corridor windows.** A 720 km range needs about two search windows, not six
  chunks; that would take `fuel` from 5 s to ~2 s but changes what the fuel planner
  can see, so it needs care.
- **Self-hosted ORS** (ADR 0002) would take the two routing calls from ~1.5 s to
  ~0.2 s each.
- **Geoapify's payload.** Corridor pages run to ~900 KB because every place carries
  its full OSM tag bag; trimming the fields we ask for would cut transfer and parse
  time for all six chunks.
