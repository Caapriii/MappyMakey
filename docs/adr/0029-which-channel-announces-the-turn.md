# ADR 0029 — Which channel announces the turn

Status: accepted, 2026-12-06. Closes the last WCAG 2.2 AA gap found by the UI
review (`docs/ui-review.md`), which is 4.1.3 Status Messages.

## The problem

The turn card and the next-point pill change without focus and say what to do next.
That is a status message, and 4.1.3 (AA) requires it be programmatically
determinable. The island had no `aria-live` and no `role="status"` anywhere.

It also has **its own voice**: `speak()` in `ui/map_nav.js`, `speechSynthesis`,
announcing turns and arrival, on by default? No — muted by default, with a rail
button whose label describes the state ("Turn voice guidance on" while muted).

So the screen was not silent. It was silent *to assistive technology*.

## The two candidate channels

1. `aria-live="polite"` on the card and pill, always on.
2. Extend `speak()` to the next-point pill and rely on native speech.

Channel 1 alone is a bug: with guidance unmuted, VoiceOver and `speechSynthesis`
would both read the same turn, interrupting each other over one speaker. Channel 2
alone fails the reader who has their own screen reader and keeps the app's voice off
— a real, if narrow, group — and it also loses the *visual* driver nothing.

## Decision

**Gate one region on the other channel.** `paintMute` sets
`aria-live="polite"` on the turn card and the next-point pill **while the app is
muted**, and `aria-live="off"` the moment the driver turns guidance on. `aria-atomic`
is set on the card so the distance and the instruction are read as one sentence, not
two fragments.

The mute state already existed, already drives the button's label and `aria-pressed`,
and is the user's own statement about which channel they want. It is the natural
gate, and it means the two never talk at once.

## Consequences

- 4.1.3 is met for the driver who has chosen silence: status is announced by the
  platform screen reader, because nothing else is speaking.
- With guidance on, the app's voice is the channel. That is defensible under 4.1.3
  — the status is conveyed — and it is verified by `nav_check`: "a muted app announces
  through the live region" (`polite`) and "the live region stands down once the app
  can speak" (`off`).
- **Not verified by any automated check:** whether VoiceOver on a real iPhone reads
  the card sensibly (punctuation, double reads, the pill interrupting the card). The
  audits measure pixels and attributes, not assistive behaviour. One manual pass on a
  device is the closure condition for this ADR, and it is listed as blocked in
  `docs/ui-review.md` until someone does it.
- The ETA in the sheet stays `aria-live` free on purpose: it changes on every fix,
  and an announcement per fix is noise that would swamp the turn.
