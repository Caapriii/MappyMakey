# ADR 0031 — The camera had no test, and the panel could cancel it

Status: accepted, 2026-12-06. Fixes a follow regression reported after ADR 0030.

## What was reported

"The viewport of the map doesn't follow the car once a trip is started."

## What was actually true

The follow code was intact — `onFix` still eases to the car whenever
`instance.followCamera` is set, and that flag is cleared in exactly one place
(`dragstart`) and set in three (`startNavigation`, `recentre`, the instance default).
Reading the diff back to the last release found no change to that path at all.

Two things were wrong around it.

**1. The panel could cancel the glide.** ADR 0027 added a `ResizeObserver` on the
sheet, and `measureSheet` → `applySheetPadding` runs `map.easeTo({padding})` whenever
the panel's height changes. Starting a drive shrinks the panel (250 → 131 px), so
that easement fires at the same moment as the first fix's glide onto the car — and
MapLibre replaces any animation already in flight. Whichever landed second won: the
padding ease left the map on the route's old centre and dropped the follow glide. On
a phone whose watch hands over a cached fix immediately, that is the *first* thing
the driver sees, and with a slow next fix it reads as a map that has stopped
following.

**2. Nothing tested the camera.** `tools/nav_check.py` asserted the banner, the
distance, the spoken prompt, the ETA and the pills — 97 checks, none of which looked
at `map.getCenter()`. A follow regression could not fail the suite. `ui_audit` is a
geometry audit of the DOM and does not touch the viewport either. That is the real
defect: a feature with no assertion behind it.

## Decision

- `applySheetPadding` never animates over a follow. When the driver is navigating, is
  being followed and has a position, the padding and the anchor change together in
  one `duration: 0` call, so the two can no longer race.
- `nav_check` gains four checks that read the viewport itself: the centre tracks the
  fix, `followCamera` is true, the zoom is a driving zoom, a deliberate drag stops
  the chase, and recentre starts it again with the car back at the centre.

## Consequence worth stating plainly

The fix is a documented race removal, not a reproduction of the driver's report: the
harness pushes fixes synchronously and never reproduced the failure, and the new
checks pass both before and after the change. If the report survives this, the next
step is on the device, not in the source — read
`document.querySelector('.mm-map').__mmInstance` for `followCamera`, `position` and
`map.getCenter()` while the map is refusing to move, and the answer will be one of
three numbers. `docs/drive-test.md` now asks for exactly that.
