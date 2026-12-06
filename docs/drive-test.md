# The first real drive

Everything checked so far pushes synthetic GPS at a browser. This is the list for
the drive that ADR 0007 (off-route recalculation) has been waiting on since it was
written: *"implemented, not yet verified on a drive"*. Nothing in the harness
substitutes for it — the harness has no real fix timing, no tunnels, no OS battery
policy, and no reality in its route.

## Before you leave

- [ ] `ROUTING_PROVIDER` and `TRAFFIC_PROVIDER` set; app reachable from the phone
      over the tunnel (not just `127.0.0.1`).
- [ ] Phone in a cradle, screen on, app installed to the home screen (ADR 0023), not
      a browser tab — a tab gets discarded under memory pressure and this is exactly
      the difference the drive is meant to expose.
- [ ] `tools/ui_audit.py` run once against the same build, so a visual regression on
      the drive is known to be new.
- [ ] Note the phone, the OS version, and whether battery optimisation is on for the
      app — on Android that setting decides whether the GPS watch survives.

## What to watch, in order of what would hurt most

1. **A turn the app gets wrong.** The whole follow loop rests on `trackIndex`
   (`ui/map_math.js`): a fix near two passes of the same road (an out-and-back, two
   carriageways) must resolve to the pass you are on. If a prompt arrives for a turn
   you have already taken, that is the bug.
2. **Off-route.** Deliberately take a wrong turn. Expected: the banner counts down
   from the grace period, then either recalculates or says it could not — and the
   new line replaces the old one without the map jumping. **This is the ADR 0007
   verification.** Note: how long until it noticed, and whether the new route kept
   the same fuel plan.
3. **Screen off / backgrounded.** Lock the phone for two minutes, then unlock.
   Expected: guidance continues (wake lock, ADR 0020-era behaviour), the dot is on
   the route, and no card is stale. A PWA that loses the watch here is the trigger
   for the APK conversation, not a bug to fix.
4. **Speech.** Start muted, unmute with the rail button: the turn is spoken once, not
   twice, and the live region stands down (ADR 0029). If VoiceOver is on, this is the
   manual pass that closes 0029 — note whether the card reads sensibly, and whether
   the pill interrupts it.
5. **Incidents mid-drive.** Tap a closure's stretch (ADR 0026): the card opens on the
   dot, not under your thumb. Two incidents on one junction should show a count
   badge and one card listing both (ADR 0028).
6. **Battery and heat after 30 minutes.** A dark map at 120 km/h with a wake lock is
   a real load. Note battery percent, whether the phone throttled, and whether the
   dot got jerky.

## How to record it

The island exposes itself for exactly this: in the phone's USB debugger or a desktop
remote inspector, `document.querySelector('.mm-map').__mmInstance` gives the map, the
markers, `position`, `index`, `offRoute`, `routePoints` and the last payload. Reading
`__mmInstance.index` at the moment a prompt goes wrong turns "the app was confused"
into a number.

Record: what happened, where (drop a pin), `index` and `offRoute` at the time, and
whether a rerun happened. One line per event is enough — the value is in the
sequence, not in prose.

## After

- If (2) behaved: update ADR 0007 from "implemented, not yet verified" to verified,
  with the grace period and the observed behaviour, and tag `v0.4`.
- If (3) failed: that is the APK trigger. The port is Capacitor over the existing
  island, not a rewrite (see the plan in `docs/ui-review.md`'s conversation record).
- If anything looked wrong on screen: `python tools/ui_audit.py` first, so the fix
  lands against a measured baseline rather than a memory.
