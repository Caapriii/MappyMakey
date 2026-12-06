# UI review — the phone screen, measured

A full pass over every state the island can be in, on a 430×900 viewport with touch
emulation and a real geolocated plan (Johannesburg → Durban, live TomTom traffic).
Every number below was measured by `tools/ui_audit.py`, which is repeatable:

```bash
streamlit run app.py                     # with a routing provider configured
python tools/ui_audit.py                 # 72 checks; PNG + JSON per state in var/ui-audit/
```

Six states were audited: **plan**, **vehicle settings open**, **trip planned**, **a
closure's card open**, **suggestions open**, **driving**.

## What holds up

- **One island, one map, no page scroll.** `islands: 1` in all six states — the
  component's DOM survives Streamlit reruns without stacking up — and
  `pageScroll: 0`, so nothing scrolls behind the pinned map.
- **The canvas is the map.** 411×879 in every state, container and canvas alike, at
  four different panel heights (233 px, 250 px, 513 px, 131 px).
- **Text meets WCAG AA everywhere**, measured by compositing each element's text
  colour against the whole background chain (the panels are 88% opaque, so the
  naive comparison would have lied). Zero failures across six states.
- **Our own controls are 44 px or larger** — every one, including the checkboxes,
  which are 20 px boxes inside 44 px labels, and the number inputs, which now fill
  their 46 px field instead of 39 px of it.
- **Chrome gives way to the panel.** The rail, the map's credit and the camera
  padding all move with the panel's *measured* height, and the credit is clear of
  both the panel and the rail in all six states.
- **The trip's numbers are live while driving**: 21 km into a 67 km trip the panel
  reads 46 km / 37 min, not the plan's 67 km / 54 min (asserted in `nav_check.py`).

## Fixed during this review

| What | Before | After |
|---|---|---|
| The map's canvas (ADR 0027) | 430×300 inside an 892 px map in the harness; taps became 1 px drags | fills the map; out-specified, so stylesheet order cannot decide |
| Popup typography | Helvetica 12 px, inherited from MapLibre's container | the app's own stack, at the island's size |
| Map credit | under the panel: visible at 12% opacity, untappable | lifted above the panel, clear of the rail |
| Panel height → lift | measured only on redraw; a reflow left it 42 px stale | a `ResizeObserver` on the panel re-measures |
| "Fuel & options" button | white on green, **3.35:1** (needs 4.5) | dark ink on green, ~5.3:1 |
| Form fields | 46 px field with a 39 px input: 7 px of dead target | input fills the field (44 px) |
| Checkbox rows | 40 px label | 44 px |
| Suggestions **Send** | 36 px tall | 44 px |
| The sheet's `data-busy` | stuck `"true"` for the rest of the session after a plan | cleared when the trip arrives |


## Open concerns, in the order I would fix them

1. **The driver's dot and congestion incidents are the same blue.** Both are drawn
   as a filled circle with a white ring; at city zoom they overlap and read as one
   marker with a double edge (visible in `06-driving.png`). Congestion is the most
   common incident type, so this is not a rare collision. I would give the driver's
   dot a shape — a chevron or an arrow, which also answers "which way am I facing"
   once a heading is available — or move congestion to a colour nothing else uses.
2. **Stacked incident dots hide each other.** Two congestion points on the same
   junction render as overlapping circles, and the lower one cannot be tapped at
   all: the top dot's 48 px ring owns those pixels. A cluster count ("3") above a
   zoom threshold, or offsetting coincident dots, is the usual answer.
3. **Nothing announces guidance to a screen reader.** There is no `aria-live` and no
   `role="status"` anywhere in the island, so the turn banner, the next-point pill
   and the arrival card all change silently. `role="status"` on the banner (polite)
   and on the next-point pill would make the app usable with VoiceOver or TalkBack,
   which for a driving app is not a nicety.
4. **No `prefers-reduced-motion`.** The driver's dot pulses forever
   (`.mm-dot--me.is-live`) and the camera eases between positions. A
   reduced-motion block that stops the pulse and shortens the eases is three lines.
5. **Plan mode has no "you are here".** The start field reads "Current location"
   while the map opens centred on Southern Africa at zoom 5 — the driver's own
   position is not marked until navigation starts. Dropping the `--me` dot as soon
   as the fix lands, or fitting the map to it, would make the first screen answer
   the first question.
6. **Two controls do nothing in plan mode.** The rail's mute and recentre buttons
   are visible before a drive exists, and both are inert until there is a fix.
   Either hide them with the HUD, or give recentre something to centre on.
7. **The speed pill vanishes at 0 km/h**, so the layout shifts when you stop and the
   driver loses the one number that is always true. Showing `0` while navigating is
   more honest than hiding the box.
8. **Small type at arm's length.** The smallest text is the `km/h` unit at 0.65rem
   (~10 px) and the uppercase field labels at 0.7rem (~11 px). Neither is body text,
   but a car mount is further away than a desk; a 12 px floor would cost nothing.
9. **`Suggestions` is the loudest thing on the planning screen** — a 700-weight pill
   in the corner, over the map, above the route. It is a feedback channel competing
   with the product. I would demote it to an icon button or move it into the panel.
10. **Landscape is untested.** The panel is capped at 62% of a 879 px height and the
    HUD spans the full width; at 900×430 the two would cover most of the map. Not a
    phone-in-a-cradle problem, but tablets and car head units exist.

## Deliberately not changed

- **MapLibre's own controls**: its credit toggle is 24×24, which is exactly WCAG
  2.2's minimum (2.5.8), and the credit's links are inline text, which that criterion
  exempts. The audit reports them and does not fail on them — our 44 px promise is
  ours, and theirs is theirs.
- **Streamlit's page chrome** (the skip link and its own widgets): the app owns none
  of it, and the island covers it.
