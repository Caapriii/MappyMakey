# ADR 0037 — Cars live on the device

Status: accepted, 2026-12-11.

## What this is

First launch asks for a car: a name, a tank size, an economy figure. From then on the
plan pane offers a picker instead of retyping numbers every trip, and switching cars
swaps the numbers behind the plan.

## The constraint that decided the design

The request was explicit: *this information should not leave the device.* So a car is
stored in `localStorage` — `mappyMakey.cars` — and nowhere else:

- **no server route**, no `var/cars.json`, nothing in `data/`;
- **nothing about a car in any payload** — the plan payload still carries only the tank
  and economy a plan always needed;
- **the name is never sent.** `tools/apk_check.py` captures every `POST /plan` body and
  fails if the selected car's name appears in one.

The price is stated plainly: cars are per browser/WebView. Two phones have two sets, the
Streamlit page and the phone do not share theirs, and reinstalling forgets them. That is
acceptable for a name and a tank size, and it is the only way to promise "it does not
leave the device" without an account.

## How it behaves

- **First launch**, an overlay asks: name, tank, economy (with the same unit toggle the
  sheet used to have). "Not now" leaves no car and the sheet behaves exactly as before
  cars existed — tank and economy, typed per trip.
- **The picker** sits inside "Fuel & options", above the numbers it fills in, with one
  *Add* button. Changing the selection writes it back and repaints the plan pane.
- **Editing** the tank or economy in the disclosure edits the selected car, saved on
  change: there is no second copy of those numbers to drift.
- **Bounds** match the server's (tank 10–200 L, economy 2–40 km/L) and are enforced in
  the island, because this store has no server to re-validate it. A corrupt or hostile
  blob degrades to "no cars" rather than a NaN tank — `parseCars` is pure and
  node-tested for exactly that.

## Known limits

- No sync, no export: that follows from the guarantee above.
- Deleting a car is not offered yet; *Add* and switch is the whole repertoire.
- The per-car unit is stored, but the sheet's own unit toggle now edits the car — a
  deliberate simplification, not an oversight.

## Proof

`tools/apk_check.py` (45 checks) covers the first-launch question, persistence in
`localStorage`, a second car, switching between them, and the privacy claim above.
`ui/tests/map_cars.test.mjs` covers the parser: round trips, rubbish input, unnamed cars,
clamped numbers, a stale selection, and the six-car bound.
