# ADR 0033 — The APK path, and the stub that had to come first

Status: accepted, 2026-12-06. Spike built (`tools/api_spike.py`); nothing shipped.
Supersedes the estimate I gave verbally, corrected by review.

## The seam is proven, not assumed

`tools/api_spike.py` serves the island's payload over HTTP from the *real* assembly
(`page_model.build_map_payload`, the same call the page makes). The harness renders
it with `?api=http://…` — no fallback payload, no island change:

```
rendered from http: {ready: True, coordinates: 301, incidents: 2, stops: 1,
                     schema: 3, title: "67 km · 0.9 h · 6 L · 1 fuel stop"}
```

Three tests pin the contract (`tests/test_api_spike.py`): the payload's shape, that
it serialises without help, and that a bad request is refused before any provider is
touched.

## What the stub found in the first hour

It was worth writing before the estimate, because it found two couplings that a line
count would not:

1. **`plan_trip` wrote `st.session_state["route"]`** (and bumped a revision, cleared
   the open stop). It could not be called outside Streamlit at all. Split into
   `trip_planning.plan_route` (pure: returns `(route, error)`) and `plan_trip` (that
   plus the page's bookkeeping). This is the shape an endpoint needs, and it is now
   the shape the code has.
2. **`build_map_payload` read session state twice** — which stop is open, the last
   suggestion's answer. Those are arguments now, and the assembly moved to
   `page_model.py`, free of Streamlit.

Both are the same lesson: the coupling was never in the map or the maths, it was in
*values smuggled through session state*. The island needed nothing.

## Corrections accepted (they change the estimate, not the plan)

- **Screen-off navigation is not a wrapper job.** A foreground service keeps the
  process; it does not stop Android throttling or suspending JS in a WebView, and
  `speechSynthesis` is unreliable in Android WebViews. Background geolocation needs a
  native plugin, speech needs native TTS, and the follow loop has to be re-fed its
  ticks from that plugin. Revised: **a time-boxed spike of 3–5 days** to answer one
  question — does the follow loop survive with the screen off — before any commitment.
  If it does, 2–4 weeks to productionise.
- **Android Auto is a second project, not a line item.** It is the Car App Library's
  template UI: the JS island cannot be drawn there, and the navigation category needs
  Google's approval. Re-estimated at **4–8 weeks, separately**, and only if drivers
  ask for it.
- **A public API changes the risk profile.** Today the provider keys sit behind
  Streamlit. An API spends TomTom/Geoapify/ORS quota on every request, so key
  protection, per-device rate limiting and abuse control are prerequisites, not
  polish. Provider terms for mobile distribution, caching and traffic display need
  reading before the first public build. **1–3 days of known work, open-ended on the
  terms review.**
- **Line counts measure code, not unknowns.** The 758-line figure says how much is
  touched; the stub is what says whether "pure functions" survive a multi-user
  server. Trust the stub.
- **Play Store is heavier here than usual**: background location triggers extra
  data-safety scrutiny and a written justification. A week, and it is a form, not a
  test.

## Decision: refresh traffic by polling, SSE deferred

While navigating, the client polls `POST /plan`/a cheaper traffic endpoint **no more
often than every 5 minutes** (the incident TTL is 2 minutes, so faster buys nothing),
and only while a drive is live. SSE is deferred: it adds a second transport and
reconnect logic for a single driver on a phone, and the poll reuses the one contract
already proven above. Revisit if the backend grows to serve many drivers.

## Sequencing (agreed)

1. Stub + the traffic decision — **done here**.
2. **Capacitor, foreground-only**, with API, cache (`st.cache_data` → real TTL cache)
   and key hardening. That is a Play Store presence and real-world use, without the
   part nobody has costed: background.
3. **Background-navigation spike, time-boxed**, on a real phone with the screen off.
   Decide then.
4. **Android Auto last**, and only on demand.

### Step 2, first commit: the cache (done)

`trip_data.py` no longer touches Streamlit. Its eight caches are `core.cache.ttl_cache`
— same semantics (process-wide, argument-keyed, per-entry TTL, bounded, LRU, and a
`.clear()` for the thin-corridor retry), sixty lines instead of a framework, and
now testable with a hand-moved clock. `clear_all()` exists so the test suite and a
provider switch can forget everything at once; the suite needed it immediately,
because a route planned by one test was otherwise served to the next.

That leaves **three** Streamlit-shaped things in the backend: `app.py`'s trigger
loop, `map_view.py`'s component mounting, and `sheet_model`/`plan_inputs` reading
`st.session_state` for the two values the payload already takes as arguments (done
here). None of them is in the planning path.


The estimate that stands: **~2.5 weeks** for step 2, **+2–4 weeks** if step 3 goes
well, **AA separately**. What does not change: no Kotlin rewrite — the 3,476-line
framework-free island is the asset, and it has now rendered from HTTP with zero
changes.
