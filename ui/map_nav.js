// ----------------------------------------------------------------------------
// The follow loop: the GPS watch, the guidance card and what is spoken,
// off-route detection, recalculation, and the wake lock that keeps the
// screen on.
// ----------------------------------------------------------------------------

// Turn glyphs, inline rather than from a font or a sprite: the island has no
// build step and every extra CDN request is another thing inside an unsandboxed
// frame. `turnGlyph()` (map_math) picks one from the router's own sentence.
// Stroked at 2.4 with round caps so they read at arm's length on a phone.
// Named TURN_GLYPHS because GLYPHS is already the basemap's font endpoint.
const TURN_GLYPHS = {
  straight: "M12 21V5M6 11l6-6 6 6",
  left: "M17 21v-7a4 4 0 0 0-4-4H6M9 6L5 10l4 4",
  right: "M7 21v-7a4 4 0 0 1 4-4h7M15 6l4 4-4 4",
  "slight-left": "M16 21v-7L9 7M13 7H8v5",
  "slight-right": "M8 21v-7l7-7M11 7h5v5",
  uturn: "M8 21V10a4 4 0 0 1 8 0v3M12 17l4 4 4-4",
  roundabout: "M20 12a8 8 0 1 1-2.3-5.6M18 3v4h-4",
  arrive: "M12 21s7-6.3 7-11a7 7 0 1 0-14 0c0 4.7 7 11 7 11zM12 12.5a2.2 2.2 0 1 0 0-4.4 2.2 2.2 0 0 0 0 4.4z",
};

const ICON_SOUND =
  '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" ' +
  'stroke-linecap="round" stroke-linejoin="round"><path d="M11 5 6 9H3v6h3l5 4z"/>' +
  '<path d="M16 9a4 4 0 0 1 0 6M19 6a8 8 0 0 1 0 12"/></svg>';
const ICON_MUTED =
  '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" ' +
  'stroke-linecap="round" stroke-linejoin="round"><path d="M11 5 6 9H3v6h3l5 4z"/>' +
  '<path d="M16 9l5 6M21 9l-5 6"/></svg>';
const ICON_TARGET =
  '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" ' +
  'stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="7"/>' +
  '<circle cx="12" cy="12" r="2.4"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3"/></svg>';

// The mute button is the state, never the action: guidance starts muted, and a
// driver glancing at the rail should read what the phone is *doing*, not what
// tapping it would undo.
//
// It is also the gate for WCAG 2.2 AA 4.1.3 (Status Messages) — the one criterion
// this screen used to miss (ADR 0029). The turn card and the next-point pill are
// status: they change without focus and say what to do next. The app already has
// its own voice for exactly that, so the live region is armed only while that voice
// is off. Armed together, VoiceOver and speechSynthesis would read the same turn
// over one speaker — a bug, not an accessibility feature.
function paintMute(ui, instance) {
  const muted = Boolean(instance.muted);
  const live = muted ? "polite" : "off";
  for (const element of [ui.nav, ui.nextPoint]) {
    if (element) element.setAttribute("aria-live", live);
  }
  if (!ui.mute) return;
  ui.mute.innerHTML = muted ? ICON_MUTED : ICON_SOUND;
  ui.mute.dataset.active = muted ? "true" : "false";
  ui.mute.setAttribute("aria-pressed", muted ? "false" : "true");
  ui.mute.setAttribute(
    "aria-label",
    muted ? "Turn voice guidance on" : "Mute voice guidance",
  );
}

function glyphSvg(kind) {
  const path = TURN_GLYPHS[kind] || TURN_GLYPHS.straight;
  // Static strings only: nothing here is ever built from payload text.
  return (
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
    `stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">` +
    `<path d="${path}"/></svg>`
  );
}

// Off-route detection. 80 m clears town GPS noise but is far narrower than any
// real wrong turn, so a bad fix cannot cost a routing call on its own.
const OFF_ROUTE_KM = 0.08;
// Stay this far off the line before recalculating by itself, and never
// recalculate twice inside the cooldown however far off the line you go.
const OFF_ROUTE_GRACE_MS = 8000;
const RECALC_COOLDOWN_MS = 30000;
const RECALC_TIMEOUT_MS = 25000;
// Sentinel for "the last thing we said was the off-route warning", so returning
// to the route lets the next real instruction be spoken again.
const OFF_ROUTE_KEY = "off-route";

// Guidance has to describe now, not ten minutes ago. Past this age a fix is not
// a position, and the banner says so instead of naming a road the driver may
// already have left.
const STALE_FIX_MS = 20000;
// A cold start under trees or in a parking basement can take half a minute.
// Before giving up, say that we are still looking.
const GPS_PATIENCE_MS = 25000;
// Close enough to count as arrived. A route ends on the road outside the
// destination, not in its driveway, so a tighter number is unreachable.
const ARRIVE_KM = 0.15;
// The second, actionable prompt: same instruction, close enough to obey.
const PROMPT_NEAR_KM = 0.25;

const GEO_OPTIONS = {
  enableHighAccuracy: true,
  maximumAge: 1000,
  timeout: 20000,
};

// Chrome and Android populate getVoices() asynchronously; the first call after
// load can be empty, in which case the default voice is still better than a
// request for a language the machine does not have installed.
function preferredVoice() {
  if (!("speechSynthesis" in window)) return null;
  const voices = window.speechSynthesis.getVoices?.() || [];
  const english = voices.filter((voice) => /^en/i.test(voice.lang || ""));
  if (!english.length) return null;
  return (
    english.find((voice) => /^en[-_]ZA/i.test(voice.lang)) ||
    english.find((voice) => /^en[-_]GB/i.test(voice.lang)) ||
    english[0]
  );
}

function speak(instance, text) {
  if (instance.muted || !text) return;
  if (!("speechSynthesis" in window)) return;
  try {
    // At most one prompt is in flight at a time, and a stale one is worse than
    // none: the driver is already past it.
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(text);
    const voice = preferredVoice();
    // Only pin a language when there is a voice for it. Asking for en-ZA with
    // nothing installed is one of the ways guidance goes silently mute.
    if (voice) {
      utterance.voice = voice;
      utterance.lang = voice.lang;
    }
    window.speechSynthesis.speak(utterance);
  } catch (error) {
    /* voice guidance is best-effort */
  }
}

async function keepAwake(instance) {
  if (!("wakeLock" in navigator) || instance.wakeLock || !document) return;
  try {
    const sentinel = await navigator.wakeLock.request("screen");
    instance.wakeLock = sentinel;
    // The browser drops the lock whenever the page is hidden. Keeping the
    // release listener is what makes the next visibility change able to ask
    // again — without it the phone starts sleeping mid-drive.
    if (sentinel && typeof sentinel.addEventListener === "function") {
      sentinel.addEventListener("release", () => {
        instance.wakeLock = null;
      });
    }
  } catch (error) {
    instance.wakeLock = null;
  }
}

function releaseAwake(instance) {
  if (!instance.wakeLock) return;
  instance.wakeLock.release().catch(() => {});
  instance.wakeLock = null;
}

// The manoeuvre card. Distance and instruction are separate elements because
// the distance is the number a driver acts on and has to be the loudest thing on
// the screen; the sentence sits under it. Every state — a turn, an off-route
// countdown, "you have arrived" — goes through here, so the card can never show
// a distance next to a message that has no distance.
function setNav(ui, { distance = "", instruction = "", tone = "info" } = {}) {
  if (!ui.nav) return;
  ui.nav.hidden = !instruction && !distance;
  ui.nav.dataset.tone = tone;
  if (ui.distance) {
    ui.distance.textContent = distance;
    ui.distance.hidden = !distance;
  }
  if (ui.banner) ui.banner.textContent = instruction;
  // No glyph without a turn: an alert has no direction to point.
  if (ui.glyph) ui.glyph.hidden = !distance;
}

function setThen(ui, text) {
  if (!ui.then) return;
  ui.then.textContent = text || "";
  ui.then.hidden = !text;
}

// One word for a category: "closure" reads as a label, "Closure" reads as the
// start of a sentence — which is what the card is.
function startCase(text) {
  const label = String(text || "").trim();
  return label ? label.charAt(0).toUpperCase() + label.slice(1) : "";
}

// Everything marked on the road, as one list of { km, label, kind }.
//
// Stops arrive from Python already measured (`km` is where the fuel planner put
// them). Incidents arrive as positions, so they are measured against the line once
// per route here — not once per fix, which would cost a full scan sixty times a
// minute for an answer that cannot change within a route.
function collectRoutePoints(instance, payload) {
  const points = [];
  for (const stop of payload.stops || []) {
    points.push({
      km: Number(stop.km) || 0,
      label: "Fuel stop",
      kind: "stop",
    });
  }
  const coordinates = instance.coordinates || [];
  const cum = instance.cum || [];
  if (!coordinates.length) return points;
  for (const incident of payload.incidents || []) {
    if (incident.lat == null || incident.lon == null) continue;
    const index = nearestIndex(coordinates, {
      lat: incident.lat,
      lon: incident.lon,
    });
    if (!(index >= 0) || index >= cum.length) continue;
    points.push({
      km: cum[index],
      label: startCase(incident.label || "Incident"),
      kind: "incident",
    });
  }
  return points;
}

// What is *coming*, as opposed to what to do next: "Fuel stop in 45 km", "Closure
// in 3 km". The turn card answers "where do I go"; this answers "what is ahead",
// and it is the only trip detail the driver needs once the drive has started —
// which is why the sheet's own rows step out of the way (drawSheet).
function updateNextPoint(instance, ui) {
  if (!ui.nextPoint) return;

  const idle = !instance.navigating || !(instance.cum || []).length;
  const km = idle ? 0 : instance.cum[instance.index == null ? 0 : instance.index] || 0;
  const next = idle ? null : nextPointAhead(instance.routePoints, km);

  if (!next) {
    if (instance.nextPointKey !== null) {
      instance.nextPointKey = null;
      ui.nextPoint.hidden = true;
      ui.nextPoint.textContent = "";
    }
    return;
  }

  // Rounded so the card is redrawn when the number changes, not on every fix.
  const key = `${next.kind}:${next.label}:${Math.round(next.ahead)}`;
  if (key === instance.nextPointKey) return;
  instance.nextPointKey = key;
  ui.nextPoint.textContent = `${next.label} in ${formatDistance(next.ahead)}`;
  ui.nextPoint.dataset.kind = next.kind;
  ui.nextPoint.hidden = false;
}

function offRouteCountdown(instance) {
  const waited = Date.now() - (instance.offRouteSince || Date.now());
  return Math.max(0, Math.ceil((OFF_ROUTE_GRACE_MS - waited) / 1000));
}

// Where the driver is along the line, and the only place `instance.index` is
// written. Tracking from the previous fix is what keeps an ambiguous route —
// an out-and-back, a detour that doubles back, two carriageways a few metres
// apart — resolving to the pass the driver is actually on (map_math.trackIndex).
function trackPosition(instance, position) {
  instance.index = trackIndex(
    instance.coordinates,
    instance.cum,
    position,
    instance.index,
  );
  return instance.index;
}

// Two prompts per manoeuvre: the instruction as the stretch begins ("In 12
// kilometres, turn right onto the N1") and the same instruction again when it is
// close enough to act on. Speaking once at an arbitrary moment is how the old
// loop could announce a turn 40 km early and then stay silent.
function announceTurn(instance, turn, km, label) {
  const key = `${instance.routeSignature}:${turn.at}`;
  const spoken = turn.arrive ? "arrive at your destination" : turnSpeech(turn);
  const sentence = spoken || label;

  if (instance.spokenStep !== key) {
    instance.spokenStep = key;
    if (km <= PROMPT_NEAR_KM) {
      instance.promptedStep = key;
      speak(instance, sentence);
    } else {
      speak(instance, `In ${spokenDistance(km)}, ${sentence}`);
    }
    return;
  }
  if (km <= PROMPT_NEAR_KM && instance.promptedStep !== key) {
    instance.promptedStep = key;
    speak(instance, sentence);
  }
}

function updateBanner(instance, ui) {
  const coordinates = instance.coordinates || [];
  const steps = instance.steps || [];
  const position = instance.position;

  // Being off the route outranks every instruction, because the instruction
  // describes a road the driver is no longer on.
  if (instance.recalcPending) {
    setNav(ui, {
      instruction: "Recalculating from your position…",
      tone: "alert",
    });
    setThen(ui, "");
    return;
  }
  if (instance.offRoute) {
    const cooling =
      Date.now() - (instance.lastRecalcAt || 0) < RECALC_COOLDOWN_MS;
    setNav(ui, {
      instruction: cooling
        ? "Off route · tap Recalculate"
        : `Off route · recalculating in ${offRouteCountdown(instance)}…`,
      tone: "alert",
    });
    setThen(ui, "");
    if (instance.spokenStep !== OFF_ROUTE_KEY) {
      instance.spokenStep = OFF_ROUTE_KEY;
      speak(instance, "Off route");
    }
    return;
  }
  if (instance.arrived) {
    setNav(ui, { instruction: "You have arrived.", tone: "done" });
    setThen(ui, "");
    return;
  }
  if (!position) {
    setNav(ui, { instruction: "Waiting for GPS…" });
    setThen(ui, "");
    return;
  }
  // A fix that stopped arriving is not a position. Saying nothing is better than
  // naming a turn on a road the driver left a minute ago.
  if (
    instance.navigating &&
    instance.lastFixAt &&
    Date.now() - instance.lastFixAt > STALE_FIX_MS
  ) {
    setNav(ui, { instruction: "Waiting for GPS…" });
    setThen(ui, "");
    return;
  }
  if (coordinates.length < 2) {
    setNav(ui, { instruction: "Following your position." });
    setThen(ui, "");
    return;
  }
  if (!steps.length) {
    setNav(ui, { instruction: "No turn-by-turn data for this route." });
    setThen(ui, "");
    return;
  }

  const index = Number.isInteger(instance.index) ? instance.index : 0;
  const turn = nextTurn(steps, index);
  if (!turn) {
    setNav(ui, { instruction: "Arriving at your destination." });
    setThen(ui, "");
    return;
  }

  const km = distanceAheadKm(
    coordinates,
    instance.cum,
    position,
    index,
    turn.at,
  );
  const label = turn.arrive ? "Arrive at your destination" : turnSentence(turn);
  setNav(ui, {
    distance: formatDistance(km),
    instruction: label,
    tone: "info",
  });

  // The glyph is redrawn only when the manoeuvre type changes: a fix arrives
  // once a second and rebuilding an SVG per fix is work for no visible gain.
  const kind = turnGlyph(turn);
  if (ui.glyph && instance.glyphKind !== kind) {
    instance.glyphKind = kind;
    ui.glyph.innerHTML = glyphSvg(kind);
  }

  // "Then ..." — the manoeuvre after this one, so a lane can be chosen now
  // rather than after the turn.
  const after = nextTurn(steps, turn.at);
  setThen(
    ui,
    after
      ? thenLine(after, distanceBetweenKm(instance.cum, turn.at, after.at))
      : "",
  );

  announceTurn(instance, turn, km, label);
}

// The sheet's answer to "how long, how far, when": the ETA in green, then the
// distance and the clock time. Before navigation it is the plan's own numbers;
// while driving it is what is left, scaled by how much of the line is behind.
// One array lookup per fix instead of a fresh sum over thousands of points.
function updateStats(instance, ui) {
  if (!ui.eta) return;
  const cum = instance.cum || [];
  const totalKm = instance.totalKm || (instance.totals || {}).distance_km || 0;
  const totalH = (instance.totals || {}).duration_h || 0;

  let leftKm = totalKm;
  let leftH = totalH;
  if (
    instance.navigating &&
    Number.isInteger(instance.index) &&
    cum.length > 1
  ) {
    const doneKm = cum[instance.index] || 0;
    const fraction = totalKm > 0 ? Math.min(1, doneKm / totalKm) : 0;
    leftKm = Math.max(0, totalKm - doneKm);
    leftH = totalH * (1 - fraction);
  }

  if (instance.arrived) {
    ui.eta.textContent = "Arrived";
    if (ui.etaSub) ui.etaSub.textContent = "Trip complete";
    return;
  }

  ui.eta.textContent = formatDuration(leftH);
  if (ui.etaSub) {
    const arrive = arrivalClock(leftH);
    ui.etaSub.textContent = `${formatDistance(leftKm)} · arrive ${arrive}`;
  }
}

// Arrival is a place, not an index: the line ends on the road outside the
// destination, so "the last point is behind me" and "I am there" are the same
// claim within ARRIVE_KM. Announced once, and then the banner holds it instead
// of repeating every fix.
function updateArrival(instance, ui) {
  if (!instance.navigating || instance.arrived) return Boolean(instance.arrived);
  const cum = instance.cum || [];
  if (cum.length < 2 || !Number.isInteger(instance.index)) return false;
  const leftKm = (instance.totalKm || 0) - (cum[instance.index] || 0);
  if (leftKm > ARRIVE_KM) return false;

  instance.arrived = true;
  instance.offRoute = false;
  instance.offRouteSince = null;
  instance.recalcPending = false;
  if (ui.recalc) ui.recalc.hidden = true;
  if (instance.recalcTimer != null) {
    window.clearTimeout(instance.recalcTimer);
    instance.recalcTimer = null;
  }
  setNav(ui, { instruction: "You have arrived.", tone: "done" });
  setThen(ui, "");
  speak(instance, "You have arrived at your destination");
  return true;
}

// Off route, or not? Measured against the line rather than the nearest point,
// and only acted on once it has persisted — one bad fix in a tunnel must not
// spend a routing call.
function updateOffRoute(instance, ui, position) {
  // The Recalculate pill is shown by *mode* (navigating or not), not by this
  // state: while driving it means "re-plan from here", which is useful long
  // before a driver has actually left the line. Off-route-ness is the card's.
  if (!instance.navigating || instance.arrived) return;
  if ((instance.coordinates || []).length < 2) return;

  const km = distanceToRouteKm(instance.coordinates, position);
  instance.offRouteKm = km;
  const now = Date.now();

  if (km <= OFF_ROUTE_KM) {
    if (instance.offRoute) {
      // Back on the line: forget the alarm so the next real step announces.
      instance.offRouteSince = null;
      instance.spokenStep = null;
    }
    instance.offRoute = false;
    return;
  }

  if (instance.offRouteSince == null) instance.offRouteSince = now;
  instance.offRoute = true;

  const cooled =
    now - (instance.lastRecalcAt || 0) >= RECALC_COOLDOWN_MS;
  if (now - instance.offRouteSince >= OFF_ROUTE_GRACE_MS && cooled) {
    requestRecalc(instance, ui, "auto");
  }
}

function requestRecalc(instance, ui, reason) {
  if (!instance.position || instance.recalcPending || instance.arrived) return;
  instance.recalcPending = true;
  instance.lastRecalcAt = Date.now();
  instance.recalcSeq += 1;
  setNav(ui, {
    instruction: "Recalculating from your position…",
    tone: "alert",
  });
  setThen(ui, "");
  speak(instance, "Recalculating");

  const setter = instance.setTriggerValue;
  if (setter) {
    setter("recalc", {
      id: instance.recalcId,
      seq: instance.recalcSeq,
      reason: reason,
      lat: instance.position.lat,
      lon: instance.position.lon,
    });
  }

  // Python can legitimately decline (no route from a farm track). Nothing new
  // arrives then, so stop claiming to be recalculating and hand it to the
  // button instead.
  if (instance.recalcTimer != null) window.clearTimeout(instance.recalcTimer);
  instance.recalcTimer = window.setTimeout(() => {
    if (!instance.recalcPending) return;
    instance.recalcPending = false;
    setNav(ui, {
      instruction: "Could not recalculate · tap Recalculate",
      tone: "alert",
    });
    setThen(ui, "");
    speak(instance, "Recalculation failed");
  }, RECALC_TIMEOUT_MS);
}

// Where the driver is, as a marker. Two callers: the follow loop, with a heading
// when the phone reports one, and the one-shot start fix that fills the form before
// a route exists — a first visit should show where "Current location" is instead of
// opening on the whole country with no trace of the phone.
function placeMe(instance, position, heading) {
  const map = instance.map;
  if (!map) return null;
  if (!instance.me) {
    instance.me = new maplibregl.Marker({
      element: meElement(),
      anchor: "center",
    })
      .setLngLat([position.lon, position.lat])
      .addTo(map);
  } else {
    instance.me.setLngLat([position.lon, position.lat]);
  }
  if (Number.isFinite(heading)) {
    const element = instance.me.getElement();
    if (element) element.style.setProperty("--mm-heading", `${heading}deg`);
  }
  return instance.me;
}

// The start fix, shown before there is a route. A jump rather than a glide: the
// camera has nothing to move *from* (the map opens at the country), and an eased
// fly-to is exactly the motion a reduced-motion driver asked not to see. It is also
// one jump only — a driver who pans away is not dragged back, and once a route
// exists applyFocus owns the camera, so this can never fight a fit of the trip.
function showStart(instance, point) {
  placeMe(instance, point);
  const planned = (instance.coordinates || []).length > 1;
  if (instance.startCentred || planned || instance.navigating) return;
  instance.startCentred = true;
  instance.map.jumpTo({ center: [point.lon, point.lat], zoom: 12 });
}

// The rail is driving chrome, so it says what it can do right now. Mute has nothing
// to mute before guidance runs, and recentre needs somewhere to go: a button that
// looks live and does nothing is worse than a button that is not there.
function paintRail(instance, ui) {
  if (!ui.rail) return;
  const hasWhere = Boolean(instance.position || instance.startFix);
  if (ui.mute) ui.mute.hidden = !instance.navigating;
  if (ui.recenter) ui.recenter.hidden = !hasWhere;
  ui.rail.hidden = !(instance.navigating || hasWhere);
}

function onFix(instance, ui, fix) {
  const position = { lat: fix.coords.latitude, lon: fix.coords.longitude };
  instance.position = position;

  placeMe(instance, position, fix.coords.heading);

  if (instance.followCamera) {
    instance.map.easeTo({
      center: [position.lon, position.lat],
      zoom: Math.max(instance.map.getZoom(), 13),
      duration: motionMs(500),
    });
  }
  if (ui.recenter && ui.recenter.hidden) paintRail(instance, ui);

  // Progress first: arrival, the card and the sheet's stats all read it.
  trackPosition(instance, position);
  updateSpeed(instance, ui, fix);
  if (updateArrival(instance, ui)) {
    updateStats(instance, ui);
    updateNextPoint(instance, ui);
    return;
  }
  updateOffRoute(instance, ui, position);
  updateBanner(instance, ui);
  updateStats(instance, ui);
  updateNextPoint(instance, ui);
}

// Current speed, straight off the fix. Nothing else in the app knows it, and a
// driver glancing down should not have to leave the map for it.
function updateSpeed(instance, ui, fix) {
  if (!ui.speed || !ui.speedValue) return;
  const metresPerSecond = fix && fix.coords ? fix.coords.speed : null;
  // 0 km/h is a reading — the driver is stopped at a light — and hiding the box
  // made the layout jump every time traffic stopped. A fix with *no* speed is not a
  // reading at all, and that is the case worth hiding.
  const known = Number.isFinite(metresPerSecond);
  const kmh = known ? Math.round(metresPerSecond * 3.6) : 0;
  const show = instance.navigating && !instance.paused && known;
  ui.speed.hidden = !show;
  if (show) ui.speedValue.textContent = String(kmh);
}

// A refused permission is a decision only the driver can change, so stop
// pretending to watch rather than leaving a Start button that says "End".
function onGeoError(instance, ui, error) {
  const code = error && error.code;
  const message = (error && error.message) || "position unavailable";
  instance.geoError = code == null ? null : code;
  if (code === 1) {
    stopNavigation(instance, ui);
    setNav(ui, {
      instruction: "Location is blocked. Allow it for this site, then tap Start.",
      tone: "alert",
    });
    speak(instance, "Location access is blocked");
    return;
  }
  setNav(ui, { instruction: `GPS unavailable: ${message}`, tone: "alert" });
}

function startNavigation(instance, ui) {
  if (instance.navigating) return;
  if (!navigator.geolocation) {
    setNav(ui, {
      instruction: "This browser has no GPS access.",
      tone: "alert",
    });
    return;
  }

  instance.navigating = true;
  instance.paused = false;
  instance.followCamera = true;
  instance.spokenStep = null;
  instance.promptedStep = null;
  instance.offRoute = false;
  instance.offRouteSince = null;
  instance.offRouteKm = 0;
  instance.recalcPending = false;
  instance.lastRecalcAt = 0;
  // A new start re-anchors on the line: the previous index belonged to the
  // previous run, and may have been on a route that has since been replanned.
  instance.index = null;
  instance.arrived = false;
  instance.lastFixAt = 0;
  instance.geoError = null;
  instance.startedAt = Date.now();
  // Re-planning mid-drive is a real want ("not this way"), so the pill is
  // available while navigating, not only when the car has already left the line.
  paintControls(instance, ui);
  paintRail(instance, ui);
  setNav(ui, { instruction: "Waiting for GPS…" });
  setThen(ui, "");
  // The top of the screen is the next turn's now, not the suggestion box's.
  drawFeedback(instance, ui);
  // And the next thing on the road, before the first fix arrives.
  updateNextPoint(instance, ui);
  // The sheet keeps the ETA and the pills while driving; its detail rows are
  // planning paperwork and step out of the way (drawSheet owns that rule).
  drawSheet(instance, ui, instance.payload || {});

  armWatch(instance, ui);

  speak(instance, "Navigation started");
}

function stopNavigation(instance, ui) {
  disarmWatch(instance);
  if (instance.recalcTimer != null) {
    window.clearTimeout(instance.recalcTimer);
    instance.recalcTimer = null;
  }
  instance.navigating = false;
  instance.paused = false;
  instance.offRoute = false;
  instance.offRouteSince = null;
  instance.recalcPending = false;
  // Everything the next Start re-establishes: arrival, prompts and the anchor
  // on the line all belong to one run of navigation.
  instance.arrived = false;
  instance.promptedStep = null;
  instance.index = null;
  instance.lastFixAt = 0;
  instance.startedAt = 0;
  instance.geoError = null;
  if (ui.recalc) ui.recalc.hidden = true;
  if (ui.speed) ui.speed.hidden = true;
  releaseAwake(instance);
  // Start, Pause/Resume and Cancel are one decision, painted in one place.
  paintControls(instance, ui);
  // Guidance is over: clear the card rather than leaving the last turn on
  // screen, and put the plan's own numbers back in the sheet.
  setNav(ui, {});
  setThen(ui, "");
  updateStats(instance, ui);
  // Planning again, so the suggestion box gets its corner back.
  drawFeedback(instance, ui);
  // Nothing is coming any more: the next-point pill goes with the card.
  updateNextPoint(instance, ui);
  // The trip's own rows come back, because the driver is planning again rather
  // than driving (drawSheet owns that rule).
  drawSheet(instance, ui, instance.payload || {});
  // Guidance is over, so the mute button goes with it; recentre stays if there is
  // still a position to go back to.
  paintRail(instance, ui);
  if ("speechSynthesis" in window) window.speechSynthesis.cancel();
}

// GPS and a wake lock are a battery bill, and they start and stop together —
// whether the driver ended the trip or merely paused it (ADR 0030).
function armWatch(instance, ui) {
  if (instance.watchId != null) return;
  if (!navigator.geolocation) return;
  instance.watchId = navigator.geolocation.watchPosition(
    (fix) => onFix(instance, ui, fix),
    (error) => onGeoError(instance, ui, error),
    GEO_OPTIONS,
  );
  keepAwake(instance);

  // The countdown has to tick while the car is stopped, when no fixes arrive,
  // and a fix that stops arriving has to be noticed without one.
  if (instance.ticker != null) window.clearInterval(instance.ticker);
  instance.ticker = window.setInterval(() => {
    if (!instance.navigating || instance.paused) return;
    if (!instance.position) {
      // A cold start under trees can take half a minute. Saying nothing for
      // that long reads as a frozen app.
      if (
        instance.startedAt &&
        Date.now() - instance.startedAt > GPS_PATIENCE_MS
      ) {
        setNav(ui, {
          instruction: "No GPS fix yet — move into the open or check location.",
          tone: "alert",
        });
      }
      return;
    }
    const stale =
      instance.lastFixAt && Date.now() - instance.lastFixAt > STALE_FIX_MS;
    // The off-route grace has to end on the clock, not on the next fix: a driver
    // stopped in a farm gateway sees "recalculating in 3…" and would otherwise
    // wait for a GPS update that never comes.
    if (instance.offRoute && !instance.recalcPending && !instance.arrived) {
      updateOffRoute(instance, ui, instance.position);
    }
    if (instance.offRoute || instance.recalcPending || instance.arrived || stale) {
      updateBanner(instance, ui);
    }
  }, 1000);
}

function disarmWatch(instance) {
  if (instance.watchId != null) {
    navigator.geolocation.clearWatch(instance.watchId);
    instance.watchId = null;
  }
  if (instance.ticker != null) {
    window.clearInterval(instance.ticker);
    instance.ticker = null;
  }
  releaseAwake(instance);
}

// What the action row offers, in one place: a drive is a small state machine —
// planning, driving, paused — and every transition paints this rather than editing
// three buttons from three functions (ADR 0030).
function paintControls(instance, ui) {
  const driving = Boolean(instance.navigating);
  const paused = driving && Boolean(instance.paused);
  if (ui.start) {
    ui.start.textContent = !driving
      ? "Start navigation"
      : paused
        ? "Resume"
        : "Pause";
    if (driving && !paused) ui.start.dataset.active = "true";
    else delete ui.start.dataset.active;
  }
  // Cancel only exists while paused: ending a trip is deliberate, never a wobble
  // at a hundred kilometres an hour.
  if (ui.cancel) ui.cancel.hidden = !paused;
  // Recalculate is a driving action, and a paused drive has nothing to recalculate.
  if (ui.recalc) ui.recalc.hidden = !(driving && !paused);
}

// Pause is the reversible stop: the route stays, the last position stays, the dot
// stays where the car was last seen — and the GPS watch goes with it.
function pauseNavigation(instance, ui) {
  if (!instance.navigating || instance.paused) return;
  instance.paused = true;
  disarmWatch(instance);
  setNav(ui, { instruction: "Paused", tone: "info" });
  setThen(ui, "");
  // A speed from a minute ago is not the driver's speed.
  updateSpeed(instance, ui, null);
  paintControls(instance, ui);
  paintRail(instance, ui);
  speak(instance, "Navigation paused");
}

function resumeNavigation(instance, ui) {
  if (!instance.navigating || !instance.paused) return;
  instance.paused = false;
  instance.lastFixAt = 0;
  setNav(ui, { instruction: "Waiting for GPS…" });
  paintControls(instance, ui);
  paintRail(instance, ui);
  armWatch(instance, ui);
  speak(instance, "Navigation resumed");
}

