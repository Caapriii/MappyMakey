# ADR 0027 — The map that was 300 pixels tall

Status: accepted, 2026-12-06. Supersedes nothing; corrects a note in ADR 0026.
Touches `ui/map_component.css`, `ui/map_component.js`, `tools/nav_check.py`.

## The symptom

ADR 0026 left an unexplained note: in the nav harness the canvas measured
**430×300 inside an 892 px map**, so nothing drawn on it could be hit — a click at
a marker's own pixel returned `.mm-map`, and `mapclicks` stayed at 0 while
`docclicks` incremented. That was recorded as a harness quirk. It is not one.

Measuring the boxes rather than the canvas made it obvious:

```
map  .mm-map          430 × 892
box  .mm-map__canvas  430 × 0     computed: position: relative, height: 0px
px   <canvas>         430 × 300
```

## What was actually wrong

MapLibre adds the class `.maplibregl-map` to **the element it is given as
`container`** — which is our `.mm-map__canvas`. The vendored stylesheet says:

```css
.maplibregl-map { font: 12px/20px Helvetica Neue,…; overflow: hidden; position: relative }
```

Our own rule was `.mm-map__canvas { position: absolute; inset: 0 }`. Both selectors
are one class, so **specificity ties and document order decides**. In the harness
the island's stylesheet is a `<style>` appended before the island markup, and
maplibre-gl.css arrives as a `<link>` *inside* that markup — so MapLibre's rule came
last and won. `inset: 0` on a `position: relative` element are offsets, not
stretches; the box is empty in flow; its height is 0. MapLibre then asked its
container for a size and got `clientHeight === 0`, and its
`_containerDimensions` fallback is `|| 300`.

## Why the app looked fine, which is the interesting part

In the app, Streamlit injects the component's CSS *after* the HTML it mounts, so our
rule came last and won the tie. The map has been working on load order, not on a
declared winner — and a change to how the island is mounted (or to Streamlit's
injection order) would have taken the map down to a 300 px strip with no other
change. A working app proved nothing here; the harness proved the fragile bit.

## Decision

1. **Out-specify, do not reorder.** `.mm-map > .mm-map__canvas` is 0,2,0 and beats
   `.maplibregl-map` wherever the stylesheets sit. The bug becomes impossible rather
   than unlikely.
2. **The font half of the same conflict is asked for explicitly.** Popups are
   appended into that container, which sets `font: 12px/20px Helvetica Neue …`, so
   every card the app showed was in Helvetica while the rest of the island was in
   the app's font. `.maplibregl-popup-content` now names the stack. (The same trick
   applied to the container would also have resized MapLibre's attribution text, so
   it is done on the popup only.)
3. **The panel's height is watched, not sampled.** Chasing the credit led to a
   second, live bug: `measureSheet` ran only during a redraw, and a panel that
   reflows afterwards — a web font landing, a row wrapping, the keyboard narrowing
   the column — left everything derived from its height stale. Measured in the
   harness: a 203 px panel with a 161 px lift, so the rail, the camera padding and
   the new credit placement were all 42 px out. A `ResizeObserver` on the sheet now
   re-measures (idempotent, so it cannot loop).

## Consequences

- `tools/nav_check.py` asserts the canvas fills the map (**81/81**), so a
  specificity regression fails as a size, not as a mysteriously untappable map.
- The tap checks no longer dispatch a synthetic click on the canvas: they click with
  the mouse, which puts the browser's hit-testing under test as well.
- The controls the app can reach are back above the fold correctly at every state
  measured (plan, vehicle settings, trip, card open, suggestions, driving).
- A judgement call worth recording: when a rule loses a tie, the fix is not "load
  the stylesheets in the right order". Order is invisible in the source, differs
  between the app and its own harness, and is exactly the kind of assumption that
  survives every test until it does not.
