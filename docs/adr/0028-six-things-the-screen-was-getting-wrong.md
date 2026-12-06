# ADR 0028 — Six things the screen was getting wrong

Status: accepted, 2026-12-06. Follows the UI review (`docs/ui-review.md`) and the
scan that produced it (`tools/ui_audit.py`, 88 checks over eight states).

Each of these was a *seen* problem with a cheap fix and a check behind it. They are
one ADR because each is a small decision about the same screen, not a strategy.

## 1. The driver's dot is an arrow, not a circle

A white-ringed blue circle is exactly what a congestion incident looks like, and
congestion is the most common incident on a busy route — at city zoom the two
overlapped and read as one marker with a double edge. **Decision:** the driver is a
26 px arrow (inline SVG), rotated by `coords.heading` when the phone reports one.
Rejected: recolouring congestion (blue *is* the convention for congestion, and the
collision would return with the next blue thing); a ring or a halo (more of the same
silhouette). Cost: while a heading is unknown the arrow points north, which is the
usual "facing unknown" convention but is, strictly, a claim we do not have.

## 2. A pile of incidents is one card, and says how many

Two incidents on one junction draw as two dots on the same pixel, and markers paint
in insertion order — so the top dot's 48 px ring owned every tap and the lower one
was unreachable, not merely hard to hit. **Decision:** dots within 16 px of each
other get a count badge, and the top dot's card lists every incident in the pile.
Grouping is computed from the *projected* positions on `moveend`, because "the same
pixel" is a property of the zoom, not of the data. Rejected: clustering with a
synthetic cluster marker (more machinery than this needs, and the individual
incidents are what the driver wants to read); offsetting coincident dots (moves them
off the road they describe).

## 3. Motion is an affordance

The driver's dot pulsed forever and every camera move eased, with no regard for
`prefers-reduced-motion`. **Decision:** a `@media` block stops the pulse and the
transitions, and one `motionMs()` helper turns camera eases into jumps. Behaviour
that is *information* (the dot appearing, the card opening) is untouched.

## 4. The first screen says where you are

The start field read "Current location" over a map of Southern Africa at zoom 5, with
no marker anywhere: the one fact the app had just fetched was invisible. **Decision:**
the one-shot start fix draws the same driver dot and makes **one** jump to it at zoom
12; the jump is once per island, and it never competes with a route fit. Rejected:
following the fix before a drive (it is a one-shot reading, not a stream); fitting
bounds to a single point (MapLibre answers that by zooming to the maximum).

## 5. The rail offers only what it can do

Mute and recentre sat in the corner before a drive existed and both did nothing.
**Decision:** mute appears with the drive, recentre appears once there is somewhere
to go, and recentre falls back to the start fix. Nothing is hidden that works, and
nothing is shown that does not. Rejected: disabling them (a disabled button still
asks "what is this?", and the corner is worth more as map).

## 6. Landscape is a phone on its side, not a desktop window

`shell.py` caps the page at 430 px for every screen — deliberately, so a desktop
window shows the driver's layout. But a 900×430 phone got a 430 px column with half
its width empty, which is the opposite of that intent. **Decision:** relax the cap
only for short viewports (`max-height: 520px`), because wide-and-short is a rotated
phone or a head unit while wide-and-tall is a window. The audit now measures both
orientations, including the tall-panel case where the guidance column and the panel
have the least room to share.

## Also fixed here, without a decision to record

The speed pill hid at 0 km/h (a 0 is a reading; only an absent speed hides it), the
`Suggestions` pill was the loudest object on the screen (secondary button now), and
`--mm-font-small` was referenced five times and defined nowhere — so five rules
silently inherited 16 px. It exists now, at 13 px, and the smallest text on the
screen is 12 px.
