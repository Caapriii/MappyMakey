# ADR 0026 — A closure you could not tap

**Status:** Accepted, implemented, verified (76 browser checks, including five new ones).

## Context

Report from a phone: **road-closure bubbles are not tappable**, so the card behind them
cannot be read.

The desk answer was "the tap handler is broken on touch". It was not. The dot's tap
path was already careful — `click`, `dblclick`, and a `pointerdown`/`pointerup` pair
for browsers that do not synthesise a click inside a map container. The bug was what
the driver was tapping.

A vendor closure arrives with a surveyed stretch of road and is drawn as a **line
layer** (`mm-incident-line`, `mm-incident-line-approx`). Line layers live on the
canvas, and canvas layers only respond to events if something registers a listener on
them. The island's entire set of map listeners was:

```
map.on("load", …) · map.on("dragstart", …) · map.on("error", …)
```

**Nothing listened to a line.** So the coloured bubble — the object that looks like the
thing to press, and the only part of the incident with any size — was inert. The one
interactive element was the incident's 18 px dot at its reported point, often at the
end of a stretch hundreds of pixels long. That is a target a mouse cursor finds and a
thumb does not, and on touch `HOVER_CAPABLE` is false, so the hover path that opens
the card on a desktop never arms either. A miss by 18 px produced no feedback at all,
which reads as "broken" rather than "missed".

Two supporting defects made it survive:

- `incidentLineCollection` (map_math) emitted only `color`, `solid` and `magnitude`
  per feature — **no popup HTML and no anchor** — so even a listener would have had
  nothing to show or nowhere to point.
- The nav harness's synthetic incident had **no stretch and no popup content**, so 71
  browser checks could not have noticed. A test that cannot see the object cannot miss
  it.

## Decision

**Make the bubble the tap target, and keep the card anchored on the dot.**

- A transparent **hit layer** (`mm-incident-hit`, 30 px wide, `line-opacity: 0.01`)
  over the same source as the painted stretches. Opacity is not 0 because a layer that
  paints nothing is not reliably hit-tested, and "usually tappable" is the bug.
- Each line feature now carries `index` (into `payload.incidents`), the incident's
  `lat`/`lon`, and its `html` — a canvas tap has no marker to ask, so the feature has
  to answer both "which incident" and "where does its card go".
- The handler opens **the dot's own popup object**, so a tap on the stretch and a tap
  on the dot cannot disagree, and the card appears where the dot is rather than under
  the thumb that just covered it.
- `closeOnClick` is off, because a tap on a stretch *is* a map click: MapLibre's own
  dismissal would close the card on the click that opened it. Dismissal is the
  island's: a map click that does not land on the hit layer closes the active card.
- On a pointer device the hit layer sets `cursor: pointer`, giving the stretch the
  same affordance a dot has.
- The incident dot grew to **22 px with a 48 px hit ring** (from 18/34). This is the
  only fix that helps **point-only incidents** — the dashed `is-approx` ones and feed
  items with no geometry, for which a dot is the whole object.

## Consequences

- The five new checks in `tools/nav_check.py` aim by **projecting real coordinates**
  through the island's own map (`window.__project`), not at guessed pixels, and assert
  the whole chain: the stretch has a tap target, tapping it opens the card, the card is
  anchored on the dot, the dot still opens the same card, and a tap elsewhere closes it.
- **Verified on a real plan**, not only the harness: Johannesburg → Durban drew 9–11
  live TomTom incidents, and a **genuine mouse click** on a closure's stretch opened its
  card ("Traffic · Rosettenville Road (M11) … Delay: +6 min"). Each incident marker
  carried all eight properties (`index`, `lat`, `lon`, `html`, `label`, `color`,
  `solid`, `magnitude`) and `queryRenderedFeatures` found the hit layer at its point.
- **The harness cannot hit-test its own canvas, and that is now written down.** Measured
  while building these checks: the harness's canvas is **430×300 inside an 892 px map**
  — MapLibre sized it before the harness gave the element height — so nothing inside it
  is hit-testable, `elementFromPoint` at the dot's own centre returns `.mm-map`, and a
  coordinate click there becomes a 1 px map drag (`mapclicks` stays 0 while
  `docclicks` increments). The checks therefore dispatch the click **on the canvas
  element** and assert the geometry separately with `queryRenderedFeatures`. That
  dispatch reaches MapLibre's layer delegate in the harness, but **not** through
  Streamlit's shadow tree in the app — which is why the app check above used a real
  mouse. The underlying harness sizing bug is real and unfixed; it does not affect the
  app, where the canvas fills the map and marker taps have always worked.
- The regression is now testable in one direction only: if the hit layer were removed,
  "has a tap target" fails immediately.

## A second bug found on the way

Printing the instance state during the real-plan check showed `routePoints: 0` while 11
incidents were drawn. A plan arrives in **two phases** (ADR 0019): the road first, fuel
stops and incidents on the next rerun. `collectRoutePoints` only ran inside the
`signature !== routeSignature` branch — the geometry had not changed, so it never ran
again, and the "next point" card (ADR 0022) could never name an incident on a real plan.
It is now keyed on the line **and** the markers (`pointsKey`), so the card fills in when
they land. Verified on the same real plan: `points: 0` before, `points: 11` after.

## What this cost to find

The lesson worth keeping: **the interactive surface is not the visible surface.** The
dot had a paragraph of careful touch handling and a 34 px hit ring; the line had 95% of
the pixels and no listener. Reading the dot's code would never have found it — counting
`map.on` calls did.
