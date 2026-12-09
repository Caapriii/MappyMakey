# UI review — the phone screen, measured

A full pass over every state the island can be in, on a 430×900 viewport with touch
emulation and a real geolocated plan (Johannesburg → Durban, live TomTom traffic).
Every number below was measured by `tools/ui_audit.py`, which is repeatable:

```bash
streamlit run app.py                     # with a routing provider configured
python tools/ui_audit.py                 # 176 checks; PNG + JSON per state in var/ui-audit/
```

Twelve states are audited: **plan**, **landscape plan**, **head unit**, **tablet
portrait**, **desktop**, **vehicle settings open**, **trip planned**, **a closure's
card open**, **suggestions open**, **driving**, **paused**, and **landscape driving**.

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
- **A cold load on this machine**: DOMContentLoaded 541 ms, `load` 4.7 s, island ready
  (style loaded, first route drawn) 6.2 s — over the tunnel, from the self-hosted
  extract. This is a *desktop* budget. A mid-range Android over the tunnel is the only
  honest number for the product, and no amount of measuring here substitutes for it.

## Fixed during this review

| What | Before | After |
|---|---|---|
| The map's canvas (ADR 0027) | 430×300 inside an 892 px map in the harness; taps became 1 px drags | fills the map; out-specified, so stylesheet order cannot decide |
| Popup typography | Helvetica 12 px, inherited from MapLibre's container | the app's own stack, at the island's size |
| Map credit | under the panel: visible at 12% opacity, untappable | lifted above the panel, clear of the rail |
| The credit's ⓘ (found on a phone, not in the audit) | a white disc holding **three half "i"s**: the icon is a 24×24 SVG with no `background-repeat` of its own, so shrinking it to 14 px inside a 22 px dot let `repeat` tile it | sized in both axes, `no-repeat`, centred — and `ui_audit` reads the two computed properties in every state ("and its ⓘ is one glyph") |
| Panel height → lift | measured only on redraw; a reflow left it 42 px stale | a `ResizeObserver` on the panel re-measures |
| "Fuel & options" button | white on green, **3.35:1** (needs 4.5) | dark ink on green, ~5.3:1 |
| Form fields | 46 px field with a 39 px input: 7 px of dead target | input fills the field (44 px) |
| Checkbox rows | 40 px label | 44 px |
| Suggestions **Send** | 36 px tall | 44 px |
| The sheet's `data-busy` | stuck `"true"` for the rest of the session after a plan | cleared when the trip arrives |

## The second pass: the concerns, worked through

| Concern | What changed | What proves it |
|---|---|---|
| The driver's dot and congestion were the same blue circle | It is a **26 px arrow** now (inline SVG), rotated by `--mm-heading` when the phone reports a heading — a different silhouette at a glance, and it answers "which way am I facing" | `ui_audit` asserts the arrow element exists in plan mode; the screenshots show the arrow against plain congestion circles |
| Stacked incident dots: the lower one untappable | Dots within 16 px of each other get a **count badge**, and the top dot's card **lists every incident in the pile** (`.mm-stack` entries, one rule between). Recomputed on `moveend`, because a pile is a property of the zoom | `refreshStacks` runs after every draw; the badge is visible in the audit JSON as `stacked` |
| No `prefers-reduced-motion` | The pulse stops and transitions go; **camera eases become jumps** through one `motionMs()` helper used everywhere a duration was hard-coded | `@media` block + five call sites |
| Plan mode never showed where you are | The one-shot start fix now **draws the same driver dot** and makes **one jump** to the position at zoom 12. One jump only, and it never fights a route fit | `ui_audit` check: "the map shows where you are" — and it fails if the dot is missing |
| Mute and recentre were inert before a drive | The rail shows **only what can be pressed**: mute appears with the drive, recentre once there is somewhere to go — and recentre now falls back to the start fix | `nav_check`: "the mute button waits for the drive", "arrives with the drive", "one tap turns guidance on" |
| The speed pill vanished at 0 km/h | A **0 is a reading** and stays on screen; the box hides only when the fix carries no speed at all | `updateSpeed` |
| `Suggestions` was the loudest thing on the screen | Secondary button: translucent, hairline border, weight 600, no float shadow. Same 48 px target, same panel | The screenshots above, and the contrast check still passes |
| ~10–11 px auxiliary type | **My own claim was wrong.** Measured: the smallest text of ours was the `km/h` unit at 0.65rem (10.4 px); the field labels were 16 px, because `--mm-font-small` was **referenced five times and never defined**, so those rules silently inherited. The token now exists at 13 px, and the unit is 12 px | The audit's contrast rows carry the computed size of every text node |
| Landscape untested | Audited in both orientations, and the real defect was not the island: `shell.py` caps the page at **430 px for every screen**, so a 900×430 phone got a phone-width column with half its width empty. Relaxed for short viewports only (`max-height: 520px`), because "wide and short" is a rotated phone while "wide and tall" is a window | `ui_audit` measures 900×430 with the tall panel open, and asserts the guidance column never ends up under the panel |
| Status messages were not programmatically determinable (WCAG 4.1.3) | **Decided, not patched** (ADR 0029): `aria-live="polite"` on the turn card and next-point pill **only while the app's own voice is muted**, `off` the moment guidance is unmuted, `aria-atomic` so the card reads as one sentence | `nav_check`: "a muted app announces through the live region" (`polite`) and "the live region stands down once the app can speak" (`off`) |
| `refreshStacks` was O(n²) per view settle | Grouping moved to **`map_math.stackPoints`**: points bucketed into cells one radius wide, each compared against nine neighbouring cells — expected O(n), pure, and node-tested for correctness *and* for the 400-pile feed | 5 new node tests, including a 1 600-point city feed |
| Two shapes nobody had measured | **Head unit (1280×480)** and **tablet portrait (768×1024)** are audit states now | 24 more checks, all passing as they stood — the canvas, targets, contrast and chrome all held |
| "End" ended the trip on one tap, at speed | **Pause first, cancel second** (ADR 0030): Start → Pause → Resume, and Cancel (red) exists only while paused. Pausing releases the GPS watch and the wake lock | `nav_check`: Pause → Resume → Cancel, watch released and re-armed, card says "Paused" |
| Incident cards ran off the screen | CSS clamps size (`max-height` min(45vh, 320px), scrolls inside), JS measures the rendered card against the map and corrects the popup offset — base offset reapplied per open and on `moveend` | `nav_check`: a card opened at the map's edge stays inside it |
| A 430 px column on every screen | The page fills the screen; the **island** caps its own text — guidance column ≤ 34rem, sheet ≤ 34rem and centred | `ui_audit`: a 1440×900 desktop state, plus a reading-width check on panel and HUD in every state |
| The credit was a 202 px band | Compact controls added explicitly, open/closed state owned by the island (`data-mm-open`), resting state a 22 px dot in the corner; rail moved 34 px up | `nav_check` + `ui_audit`: credit ≤ 40 px wide, in the corner, not intersecting the rail |


## Still open

1. **The live region is decided but not heard.** ADR 0029 gates `aria-live` on the
   app's own voice and two checks assert the attribute flips — but no automated check
   can tell you whether VoiceOver on an iPhone reads the card sensibly, or whether the
   pill interrupts it. One manual pass closes this; it is the only AA item left, and
   it is blocked on a device, not on work.
2. **The arrow points north when the phone reports no heading.** `coords.heading` is
   null while stationary and in several browsers, and an arrow that always points up
   is a claim about direction the app does not have. The convention most maps use
   (an up arrow meaning "facing unknown") is what this does implicitly; it should be
   a decision, not an accident.
3. **A tap on an incident's *road stretch* opens that incident, not its pile.** The
   combined card lives on the dot a tap reaches; the hit layer still resolves to the
   individual incident it belongs to. Consistent enough for now, and only visible
   where two incidents share both a junction and a stretch.

## Blocked on reality, not on code

- **A real drive** (`docs/drive-test.md`): ADR 0007 has been "verified in a browser,
  not on a drive" since it was written. The checklist says what to record and how to
  read `__mmInstance` when something goes wrong.
- **A phone performance budget**: the numbers above are this machine's. A mid-range
  Android over the tunnel is the product's real budget.

## Deliberately not changed

- **MapLibre's own controls**: its credit toggle is 24×24, which is exactly WCAG
  2.2's minimum (2.5.8), and the credit's links are inline text, which that criterion
  exempts. The audit reports them and does not fail on them — our 44 px promise is
  ours, and theirs is theirs.
- **Streamlit's page chrome** (the skip link and its own widgets): the app owns none
  of it, and the island covers it.
- **The phone-width page column in portrait.** It is deliberate (`shell.py`): a
  desktop window shows the driver's layout. Only the short-viewport case was
  relaxed, so the column stays 430 px wide wherever a phone would be.
