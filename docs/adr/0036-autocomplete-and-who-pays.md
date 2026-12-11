# ADR 0036 — Autocomplete, and who pays for it

Status: accepted, 2026-12-11.

## What this is

Typing in the destination field, then pausing for three seconds, offers up to five
matching places under the field. Tapping one fills it in.

## Why the waiting is the design

Autocomplete is priced per request, and a field that asks on every keystroke turns
"Durban" into six billable searches. The island therefore asks **once, three seconds
after the driver stops typing** — and three separate things have to hold for that to stay
true:

1. **The island owns the wait** (`SUGGEST_IDLE_MS`, `installPlaceSuggest`), not the
   server: a debounce on the server is a debounce that has already been paid for.
2. **Submitting cancels a pending question.** Without this, a timer set by the last
   keystroke fires after the plan is sent and redraws the sheet with a payload from
   before it — which is what made one run of the app check look like a lost plan.
3. **Results are cached per normalised query for a day** (`place_suggest`, keyed like
   every other cache in this project, with the provider fingerprint included). The same
   town costs nothing twice, and pausing twice over "durban" is one search.

Anything under three characters, a missing key, or a provider that is down all return an
empty list. A keystroke handler has nowhere to put an exception, so it never raises.

## Where the answer comes from

**Geoapify**, regardless of `PLACES_PROVIDER`. `PlacesProvider.suggest()` exists on all
three providers, but ORS — the default places provider — returns `[]` by design, so the
list would silently never appear on this machine's configuration. Geoapify is already in
the project for fuel stations, has an autocomplete endpoint, and is a key this machine
already pays for. It is also the cheapest of the two that work.

## How it reaches the sheet

The same way everything else does: the island calls `setTriggerValue("place_query", …)`
and the answer comes back **in the payload** (`plan.suggestions`, carrying the `seq` it
answers so a slow first call cannot overwrite a fast second). Over HTTP the bridge turns
that trigger into `GET /places?q=`; in Streamlit it becomes one rerun. The island does not
know which host it is in, which is the whole point of the seam (ADR 0033).

## Proof

`tools/apk_check.py` types "durb", waits for the list, taps the first suggestion and
asserts the field is filled and the list closed — a real call against the real API. The
cost rules are unit-tested: a two-letter query never reaches the provider, the same query
is asked once, and a provider failure returns `[]` instead of raising.
