// ----------------------------------------------------------------------------
// The bottom panel: the trip's pane, the trip's *editor* (the plan pane), how
// tall it is, and the camera fit above it.
//
// It is fixed, not a drawer. It used to be draggable between snaps, and a driver
// who pulled it up found the rows that were already on screen — motion that
// promised more than it delivered. Room is asked for where it is needed instead:
// the vehicle settings are a disclosure inside the pane, and the panel grows to
// show them.
// ----------------------------------------------------------------------------

// A plan that has not come back in this long is not coming: the panel says so
// and takes input again, rather than spinning through a drive.
const PLAN_TIMEOUT_MS = 45000;

// What the start field says while it carries the driver's own position. What it
// *sends* is "lat, lon" (map_math.coordinateText); these are only the words.
const LOCATION_LABEL = "Current location";

// The camera keeps the route above the panel: padding is how MapLibre lets you
// say "this much of the screen is covered".
//
// This must never animate over a follow glide. MapLibre's easeTo replaces any
// animation in flight, and starting a drive shrinks the panel (250 -> 131 px), so
// the padding change used to fire exactly when the first fix was easing the camera
// onto the car — cancelling it, and leaving the map stuck on the old route centre
// until the next fix. With a slow first lock that reads as "the map stopped
// following". Now the padding jumps, and when the driver is being followed the
// camera is re-anchored to the car in the same call.
function applySheetPadding(instance) {
  const map = instance.map;
  if (!map || !instance.sheetHeight) return;
  const padding = {
    top: 0,
    bottom: instance.sheetHeight + 12,
    left: 0,
    right: 0,
  };
  if (instance.navigating && instance.followCamera && instance.position) {
    map.easeTo({
      padding,
      center: [instance.position.lon, instance.position.lat],
      duration: 0,
    });
    return;
  }
  map.easeTo({ padding, duration: motionMs(200) });
}

// The pill buttons and the progress readout are map chrome, but the panel is on
// the map too, and it painted over Start, Stop and Recalculate and swallowed
// every tap. The rail is lifted by the panel's *measured* height, so the control
// moves out of the way of whatever the panel turns out to need.
function setActionLift(instance, height) {
  const root = instance.root;
  if (!root) return;
  const lift = Math.max(0, Math.round((Number(height) || 0) + 12));
  root.style.setProperty("--mm-lift", `${lift}px`);
}

// The one place the panel's height is read. The rail's lift, the camera padding
// and the route fit all come from here, so there is no second opinion to drift.
//
// Height follows content, so this runs after the DOM has painted rather than
// being told a number by a drag.
function measureSheet(instance, ui) {
  if (!ui.sheet || ui.sheet.hidden) {
    if (instance.sheetHeight === 0) return;
    instance.sheetHeight = 0;
    setActionLift(instance, 0);
    return;
  }
  const height = Math.round(ui.sheet.getBoundingClientRect().height);
  if (height === instance.sheetHeight) return;
  instance.sheetHeight = height;
  setActionLift(instance, height);
  applySheetPadding(instance);
}

function drawSheet(instance, ui, payload) {
  if (!ui.sheet) return;
  const sheet = payload.sheet;
  // The sheet is also the trip's editor now, so "no route" no longer means "no
  // sheet": the plan pane is what a first-time visitor sees.
  if (!sheet && !payload.plan) {
    ui.sheet.hidden = true;
    instance.sheetHeight = 0;
    setActionLift(instance, 0);
    return;
  }

  ui.sheet.hidden = false;

  // A successful plan is what flips the sheet back to the trip: the request was
  // sent from the plan pane, so the arrival of a trip *is* the answer.
  if (instance.planPending && sheet) {
    instance.planPending = false;
    instance.sheetMode = "trip";
    // The busy flag described the request, and the request is over. Left set, it
    // described a pane that was no longer asking anything (measured: still
    // data-busy="true" long after the trip arrived).
    if (ui.sheet) delete ui.sheet.dataset.busy;
  }
  if (!sheet) instance.sheetMode = "plan";
  else if (instance.sheetMode !== "plan") instance.sheetMode = "trip";

  ui.sheet.dataset.mode = instance.sheetMode;
  if (ui.planPane) ui.planPane.hidden = instance.sheetMode !== "plan";
  // While driving, the trip's paperwork leaves the panel. The driver needs the ETA
  // and the pills; what is coming next is on the map (the HUD's next-point pill),
  // and a list of totals and incident counts is a planning artefact.
  const paperwork = instance.sheetMode === "trip" && !instance.navigating;
  if (ui.tripHead) ui.tripHead.hidden = instance.sheetMode !== "trip";
  if (ui.sheetTitle) ui.sheetTitle.hidden = !paperwork;
  if (ui.sheetRows) ui.sheetRows.hidden = !paperwork;
  if (ui.edit) ui.edit.hidden = !sheet;

  if (sheet) {
    const signature = JSON.stringify(sheet);
    if (signature !== instance.sheetSignature) {
      instance.sheetSignature = signature;
      ui.sheetTitle.textContent = String(sheet.title);
      ui.sheetRows.replaceChildren();
      for (const row of sheet.rows || []) {
        const element = document.createElement("p");
        element.className = `mm-sheet__row mm-sheet__row--${row.tone || "note"}`;
        if (row.title) {
          const strong = document.createElement("strong");
          strong.textContent = `${row.title}: `;
          element.append(strong);
        }
        // textContent, never innerHTML: this text comes from OSM descriptions.
        element.append(document.createTextNode(String(row.text || "")));
        ui.sheetRows.append(element);
      }
    }
  }

  drawPlan(instance, ui, payload.plan);
  // The panel is exactly as tall as what it is showing: measure once that has
  // painted. Nothing else decides its height, which is the point of it being fixed.
  measureSheet(instance, ui);
}

// The start field has two states, and the driver's own hands decide which wins:
//
// * "Current location" — the browser gave us a fix, and the request sends its
//   coordinates rather than these words.
// * a place name — typed by the driver, or echoed back by Python.
//
// Python echoes the coordinates back after a plan, so a rerun does not turn
// "Current location" into "-26.20410, 28.04730" under the driver's eyes.
function paintPlanStart(instance, ui, start) {
  if (!ui.planStart) return;
  const text = String(start || "");
  const point = parseCoordinateText(text);
  if (point) {
    instance.startFix = point;
    ui.planStart.value = LOCATION_LABEL;
    return;
  }
  if (text) {
    // A real place name: the fix is no longer the start, and must not silently
    // become it again on the next rerun.
    instance.startFix = null;
    ui.planStart.value = text;
    return;
  }
  // Nothing stored yet. The fix, if the browser has given us one, is the best
  // answer there is — that is what makes a first visit one tap from a route.
  ui.planStart.value = instance.startFix ? LOCATION_LABEL : "";
}

// Ask where we are as soon as the panel opens, because the start of a trip is
// nearly always the phone. A driver who taps the field is overriding that, and
// the fix stops being used from that keystroke on.
//
// A refusal is permanent for the session (the browser will not ask twice), so it
// is not retried: the field simply goes back to being a text box, and says so.
function requestStartFix(instance, ui) {
  if (instance.geoAsked) return;
  const geolocation = navigator.geolocation;
  if (!geolocation || typeof geolocation.getCurrentPosition !== "function") return;
  instance.geoAsked = true;
  geolocation.getCurrentPosition(
    (fix) => {
      const point = { lat: fix.coords.latitude, lon: fix.coords.longitude };
      const showing = ui.planStart ? ui.planStart.value : "";
      // A place the driver typed, or one Python echoed, outranks the fix.
      if (instance.planDirty || (showing && showing !== LOCATION_LABEL)) {
        return;
      }
      instance.startFix = point;
      if (ui.planStart) ui.planStart.value = LOCATION_LABEL;
      // The first screen should answer the first question. "Current location" in a
      // field with a map of Southern Africa behind it showed the driver nothing;
      // the dot and one jump of the camera say where that is.
      showStart(instance, point);
      paintRail(instance, ui);
    },
    () => {
      if (ui.planStart && !instance.planDirty && !ui.planStart.value) {
        ui.planStart.placeholder = "Location off — type a start";
      }
    },
    { enableHighAccuracy: false, timeout: 10000, maximumAge: 60000 },
  );
}

// Filling the fields from the payload is only safe while the driver has not
// typed: a rerun (a stop tap, a GPS-promoted recalc) must never overwrite a
// half-typed destination. `planDirty` is cleared when a plan request is sent.
function fillPlanFields(instance, ui, plan) {
  if (!plan || instance.planDirty) return;
  paintPlanStart(instance, ui, plan.start);
  if (ui.planTo) ui.planTo.value = plan.destination || "";
  renderVias(instance, ui, plan.waypoints);
  // With a car selected, the tank and economy belong to the car, and the payload's
  // echo of the last plan must not overwrite them: switching cars then watching a
  // stale number reappear is worse than not echoing at all.
  const hasCar = Boolean(currentCar(instance));
  if (ui.planTank && !hasCar) {
    const [low, high] = (plan.limits && plan.limits.tank) || [10, 200];
    ui.planTank.min = low;
    ui.planTank.max = high;
    ui.planTank.value = String(plan.tank);
  }
  if (ui.planEconomy && !hasCar) {
    const [low, high] = (plan.limits && plan.limits.economy) || [2, 40];
    ui.planEconomy.min = low;
    ui.planEconomy.max = high;
    ui.planEconomy.value = String(plan.economy);
  }
  // Python round-trips the unit, so a replan does not silently switch the driver
  // back to km/L. The canonical figure is what the toggle converts from.
  instance.economyUnit = plan.unit === "L/100km" ? "L/100km" : "km/L";
  instance.economyKmPerL = economyToKmPerL(plan.economy, instance.economyUnit);
  paintEconomyUnit(ui, instance.economyUnit);
  if (ui.planRadius && plan.radii) {
    const options = plan.radii.map((km) => {
      const option = document.createElement("option");
      option.value = String(km);
      option.textContent = `${km} km`;
      return option;
    });
    ui.planRadius.replaceChildren(...options);
    ui.planRadius.value = String(plan.radius);
  }
  if (ui.planIncidents) ui.planIncidents.checked = Boolean(plan.incidents);
  if (ui.planAvoid) ui.planAvoid.checked = Boolean(plan.avoid);
  paintPlanRange(instance, ui);
}

// Tank × economy, for feedback while the disclosure is open. The authoritative
// figure comes back in the payload; this only avoids a round trip to show that
// changing the tank changes the range.
// The unit button reads as the unit you are *in*, and the field's label agrees
// with it, so there is never a number whose unit has to be guessed at.
function paintEconomyUnit(ui, unit) {
  if (ui.planUnit) ui.planUnit.textContent = unit;
  if (ui.planEconomyLabel) ui.planEconomyLabel.textContent = `Economy (${unit})`;
  if (ui.planEconomy) {
    // Steps match the unit: half a km/L is ~0.05 L/100km, so 0.1 is the finer
    // step in L/100km terms.
    ui.planEconomy.step = unit === "L/100km" ? "0.1" : "0.5";
  }
}

// Convert what is in the field, not just what it is called. The typed number
// becomes canonical km/L first, so switching back and forth never drifts: type
// 15, tap, read 6.7, tap again, read 15.0.
//
// The catch is that reading the field back is lossy (6.7 → 14.925), so the field
// is only re-read when the *driver* changed it since the last toggle. A number
// this function wrote is a projection of the canonical value, and converting a
// projection again is what turned 15 into 14.9.
function toggleEconomyUnit(instance, ui) {
  if (instance.economyTyped) {
    const typed = economyToKmPerL(ui.planEconomy && ui.planEconomy.value, instance.economyUnit);
    if (typed != null) instance.economyKmPerL = typed;
  }
  instance.economyTyped = false;
  instance.economyUnit = otherEconomyUnit(instance.economyUnit);
  if (ui.planEconomy) {
    ui.planEconomy.value = economyDisplay(instance.economyKmPerL, instance.economyUnit);
  }
  paintEconomyUnit(ui, instance.economyUnit);
  // The unit is part of the request, so the sheet counts as edited.
  instance.planDirty = true;
  paintPlanRange(instance, ui);
}

function paintPlanRange(instance, ui) {
  if (!ui.planRange) return;
  const tank = Number(ui.planTank && ui.planTank.value);
  // The canonical figure, not the rounded one on screen: otherwise switching
  // units changes the range (900 km becomes 896 km), which looks like a bug
  // because it is one.
  const economy =
    instance.economyKmPerL != null
      ? instance.economyKmPerL
      : economyToKmPerL(ui.planEconomy && ui.planEconomy.value, instance.economyUnit);
  ui.planRange.textContent =
    tank && economy
      ? `About ${Math.round(tank * economy)} km on a full tank.`
      : "";
}

// Opening the editor is a decision taken *now*, so it cancels "a plan is in
// flight": an answer the driver has already moved on from must not close the
// form under their hands. It is the one way in — the Edit button and a
// suggestion both come through here.
function openPlanEditor(instance, ui) {
  instance.planPending = false;
  if (instance.planTimer != null) {
    window.clearTimeout(instance.planTimer);
    instance.planTimer = null;
  }
  if (ui.planGo) ui.planGo.dataset.busy = "false";
  if (ui.sheet) delete ui.sheet.dataset.busy;
  instance.sheetMode = "plan";
  instance.sheetDirty = false;
  drawSheet(instance, ui, instance.payload || {});
}

function drawPlan(instance, ui, plan) {
  if (!ui.planPane) return;
  if (!plan) {
    ui.planPane.hidden = true;
    return;
  }
  fillPlanFields(instance, ui, plan);
  paintSuggestions(instance, ui, plan.suggestions);
  if (ui.planError) {
    const message = plan.error || "";
    ui.planError.textContent = message;
    ui.planError.hidden = !message;
  }
  if (ui.planGo) ui.planGo.dataset.busy = instance.planPending ? "true" : "false";
}

// ---------------------------------------------------------------------------
// The stops between From and To.
//
// Each row is a text field with a handle and a remove button, and the list is
// ordered because order *is* the meaning: Johannesburg → Bloemfontein → Durban is a
// different trip from Johannesburg → Durban → Bloemfontein. The "+" sits on the
// destination field, where a driver looks when they want to go somewhere else first.
// ---------------------------------------------------------------------------

// Mirrors plan_inputs.MAX_WAYPOINTS: the browser is advice, Python is enforcement.
const MAX_VIAS = 5;
const VIA_LONG_PRESS_MS = 450;
// A finger that has moved further than this is scrolling the sheet, not holding.
const VIA_DRAG_SLOP_PX = 6;

function viaRows(ui) {
  if (!ui.planVias) return [];
  return [...ui.planVias.querySelectorAll('[data-role="via"]')];
}

// A row comes from the form's own template, cloned — so the labels live in the
// markup with everything else, and the island cannot invent a control the app's
// stylesheet has never seen. Scoped from the container, not `document`: the island
// runs in a shadow root under Streamlit.
function createViaRow(ui) {
  const template =
    ui.planVias &&
    ui.planVias.parentElement.querySelector('template[data-role="via-template"]');
  if (!template || !template.content) return null;
  return template.content.firstElementChild.cloneNode(true);
}

// The number is the only thing that says which stop is which, so it is rewritten
// after every structural change rather than stored on the row.
function relabelVias(ui) {
  viaRows(ui).forEach((row, index) => {
    const span = row.querySelector("span");
    if (span) span.textContent = `Stop ${index + 1}`;
    const input = row.querySelector('[data-role="via-input"]');
    if (input) input.setAttribute("aria-label", `Stop ${index + 1}`);
  });
}

function readVias(ui) {
  return viaRows(ui)
    .map((row) => {
      const input = row.querySelector('[data-role="via-input"]');
      return input ? input.value.trim() : "";
    })
    .filter(Boolean);
}

// Rebuilt from the payload only when the list actually differs: a rerun after a
// stop tap must not redraw a list the driver is halfway through typing into.
function renderVias(instance, ui, names) {
  if (!ui.planVias) return;
  const wanted = (names || []).map(String).slice(0, MAX_VIAS);
  const signature = JSON.stringify(wanted);
  if (instance.viaSignature === signature) return;
  instance.viaSignature = signature;
  ui.planVias.replaceChildren();
  for (const name of wanted) {
    const row = createViaRow(ui);
    if (!row) return;
    const input = row.querySelector('[data-role="via-input"]');
    if (input) input.value = name;
    ui.planVias.append(row);
  }
  relabelVias(ui);
}

function addVia(instance, ui) {
  if (!ui.planVias) return;
  const rows = viaRows(ui);
  if (rows.length >= MAX_VIAS) {
    if (ui.planError) {
      ui.planError.textContent = `Up to ${MAX_VIAS} stops.`;
      ui.planError.hidden = false;
    }
    return;
  }
  if (ui.planError) ui.planError.hidden = true;
  const row = createViaRow(ui);
  if (!row) return;
  ui.planVias.append(row);
  relabelVias(ui);
  instance.planDirty = true;
  instance.viaSignature = null;
  const input = row.querySelector('[data-role="via-input"]');
  if (input) input.focus();
}

function removeVia(instance, ui, row) {
  if (!row) return;
  const index = viaRows(ui).indexOf(row);
  row.remove();
  relabelVias(ui);
  instance.planDirty = true;
  instance.viaSignature = null;
  // Focus goes to a neighbour, not the body: deleting a row should leave the
  // keyboard up where the driver was working.
  const left = viaRows(ui);
  const next = left[Math.min(index, left.length - 1)];
  const target = next ? next.querySelector('[data-role="via-input"]') : ui.planTo;
  if (target) target.focus();
}

// Drag by the row's own box: whichever row is under the finger decides where the
// dragged one goes. The DOM is reordered as the finger moves rather than a ghost
// being animated, so what is on screen during the drag is what gets read at the end.
//
// Two ways in: the handle (immediate, for a pointer device) and holding the row for
// 450 ms (the touch affordance the request asked for — wiggle, then drag).
function installViaReorder(instance, ui) {
  const container = ui.planVias;
  if (!container || container.dataset.wired === "true") return;
  container.dataset.wired = "true";

  let drag = null;
  let press = null;
  let pressTimer = null;

  const rowUnder = (y) =>
    viaRows(ui).find((row) => {
      const box = row.getBoundingClientRect();
      return y >= box.top && y <= box.bottom;
    });

  const startDrag = (row, pointerId) => {
    drag = { row, pointerId };
    container.classList.add("is-wiggle");
    row.classList.add("is-dragging");
    instance.planDirty = true;
    instance.viaSignature = null;
  };

  const endDrag = () => {
    if (drag && drag.row) drag.row.classList.remove("is-dragging");
    container.classList.remove("is-wiggle");
    drag = null;
  };

  const cancelPress = () => {
    if (pressTimer != null) {
      window.clearTimeout(pressTimer);
      pressTimer = null;
    }
    press = null;
  };

  container.addEventListener("pointerdown", (event) => {
    const row = event.target.closest('[data-role="via"]');
    if (!row) return;
    if (event.target.closest('[data-role="via-remove"]')) return;
    if (event.target.closest('[data-role="via-handle"]')) {
      event.preventDefault();
      container.setPointerCapture?.(event.pointerId);
      startDrag(row, event.pointerId);
      return;
    }
    cancelPress();
    press = { x: event.clientX, y: event.clientY, row, pointerId: event.pointerId };
    pressTimer = window.setTimeout(() => {
      pressTimer = null;
      const held = press;
      if (!held) return;
      container.setPointerCapture?.(held.pointerId);
      startDrag(held.row, held.pointerId);
    }, VIA_LONG_PRESS_MS);
  });

  container.addEventListener("pointermove", (event) => {
    if (press && !drag) {
      const moved = Math.hypot(event.clientX - press.x, event.clientY - press.y);
      // A finger moving this far is scrolling the sheet, not holding a row.
      if (moved > VIA_DRAG_SLOP_PX) cancelPress();
      return;
    }
    if (!drag) return;
    event.preventDefault();
    const over = rowUnder(event.clientY);
    if (!over || over === drag.row) return;
    const rows = viaRows(ui);
    const from = rows.indexOf(drag.row);
    const to = rows.indexOf(over);
    if (from < 0 || to < 0) return;
    // Before the row above, after the row below: the list follows the finger
    // instead of jumping a row and fighting it back.
    if (from < to) over.after(drag.row);
    else over.before(drag.row);
    relabelVias(ui);
    instance.planDirty = true;
    instance.viaSignature = null;
  });

  const finish = () => {
    cancelPress();
    endDrag();
  };
  container.addEventListener("pointerup", finish);
  container.addEventListener("pointercancel", finish);
  // A pointer released outside the rows still has to end the drag, or the sheet
  // stays wiggling under a finger that has gone elsewhere.
  window.addEventListener("pointerup", finish);
  window.addEventListener("pointercancel", finish);
}

// ---------------------------------------------------------------------------
// Autocomplete for the destination.
//
// The driver types; the island waits for them to *stop* (three seconds of quiet),
// and only then asks. That is the whole cost control: one call per pause, not one
// per keystroke, and a shorter query than MIN_SUGGEST_CHARS never leaves the phone.
// The answer arrives in the payload (`plan.suggestions`), so this works the same
// over the component trigger as over HTTP.
// ---------------------------------------------------------------------------
const SUGGEST_IDLE_MS = 3000;
const MIN_SUGGEST_CHARS = 3;

function hideSuggestions(ui) {
  if (!ui.planSuggestions) return;
  ui.planSuggestions.hidden = true;
  ui.planSuggestions.replaceChildren();
}

function installPlaceSuggest(instance, ui) {
  if (!ui.planTo || ui.planTo.dataset.suggestWired === "true") return;
  ui.planTo.dataset.suggestWired = "true";
  if (ui.planStart) ui.planStart.dataset.suggestWired = "true";

  let timer = null;
  const cancel = () => {
    if (timer != null) {
      window.clearTimeout(timer);
      timer = null;
    }
  };

  // Both place fields ask the same way; which one asked travels with the question
  // so the answer lands under the right field.
  const watch = (field, name) => {
    if (!field) return;
    field.addEventListener("input", () => {
      // Typing invalidates whatever is on screen: an old list under a new query is
      // worse than no list.
      hideSuggestions(ui);
      cancel();
      const text = field.value.trim();
      if (text.length < MIN_SUGGEST_CHARS) return;
      timer = window.setTimeout(() => {
        timer = null;
        instance.placeSeq = (instance.placeSeq || 0) + 1;
        const setter = instance.setTriggerValue;
        if (setter) {
          setter("place_query", {
            id: instance.planId,
            seq: instance.placeSeq,
            field: name,
            text,
          });
        }
      }, SUGGEST_IDLE_MS);
    });
  };
  watch(ui.planStart, "start");
  watch(ui.planTo, "to");

  // Submitting cancels a pending question. Without this, a timer set by the last
  // keystroke fires after the plan is sent and redraws the sheet with a payload
  // from before it — which is exactly the flicker that made a plan look lost.
  instance.cancelPlaceQuery = cancel;

  for (const field of [ui.planStart, ui.planTo]) {
    if (!field) continue;
    field.addEventListener("blur", () => {
      // A tap on a suggestion blurs the input first, so the click has to win.
      window.setTimeout(() => hideSuggestions(ui), 150);
    });
  }
  window.addEventListener("keydown", (event) => {
    if (event.key === "Escape") hideSuggestions(ui);
  });
}

// Which element a suggestion belongs under: the field that asked, or the field
// whose row is open if the payload predates the `field` key.
function suggestionField(ui, answer) {
  if (answer.field === "start") return ui.planStart;
  if (answer.field === "to") return ui.planTo;
  return ui.planTo;
}

// Rendered from the payload. `seq` is what tells an answer to an old question from
// the answer to the current one: a slow first call must not overwrite a fast second.
function paintSuggestions(instance, ui, suggestions) {
  if (!ui.planSuggestions) return;
  const answer = suggestions || {};
  const target = suggestionField(ui, answer);
  if (!answer.items || !answer.items.length || answer.seq !== instance.placeSeq) {
    hideSuggestions(ui);
    return;
  }
  // Move the list under the field that asked. One list, not one per field: there is
  // only ever one answer on screen.
  const row = target && target.closest(".mm-plan__field, .mm-plan__to");
  const anchor = row ? row.closest(".mm-plan__field, .mm-plan__to") : null;
  if (anchor && anchor.parentElement) {
    anchor.after(ui.planSuggestions);
  }
  ui.planSuggestions.replaceChildren();
  for (const item of answer.items) {
    const entry = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "mm-plan__suggestion";
    button.setAttribute("role", "option");
    // textContent, not innerHTML: this text comes from a geocoder.
    button.textContent = String(item.name || "");
    button.addEventListener("pointerdown", (event) => {
      // pointerdown, not click: the input's blur fires first and would close the
      // list before the click landed.
      event.preventDefault();
      if (target) {
        target.value = String(item.name || "");
        // A chosen place is the driver's own answer, not something to be
        // overwritten by the next echo of the payload.
        instance.planDirty = true;
        if (target === ui.planStart) {
          // The start is now a place, not the phone: the fix stops being sent.
          instance.startFix = null;
        }
      }
      hideSuggestions(ui);
    });
    entry.append(button);
    ui.planSuggestions.append(entry);
  }
  ui.planSuggestions.hidden = false;
}

function planRequest(instance, ui) {
  const text = (element) => (element ? element.value.trim() : "");
  const number = (element) => (element ? Number(element.value) : NaN);
  // Where the phone is beats the words in the field, until the driver types: the
  // field reads "Current location" because it is carrying a position.
  const start = instance.startFix
    ? coordinateText(instance.startFix)
    : text(ui.planStart);
  const destination = text(ui.planTo);
  if (!(start && destination)) {
    // Answered here rather than by the server: it is the one mistake that needs
    // no network trip, and the sheet is what has the focus.
    if (ui.planError) {
      ui.planError.textContent = "Enter both a start and a destination.";
      ui.planError.hidden = false;
    }
    if (!start && ui.planStart) ui.planStart.focus();
    else if (ui.planTo) ui.planTo.focus();
    return;
  }

  instance.planPending = true;
  instance.planDirty = false;
  instance.planSeq += 1;
  hideSuggestions(ui);
  if (instance.cancelPlaceQuery) instance.cancelPlaceQuery();
  if (ui.planError) ui.planError.hidden = true;
  if (ui.planGo) ui.planGo.dataset.busy = "true";
  if (ui.sheet) ui.sheet.dataset.busy = "true";

  const setter = instance.setTriggerValue;
  if (setter) {
    setter("plan", {
      id: instance.planId,
      seq: instance.planSeq,
      start: start,
      destination: destination,
      // In the order they are on screen: the list is the meaning, so it is read
      // top to bottom after any drag rather than kept alongside.
      waypoints: readVias(ui),
      tank: number(ui.planTank),
      economy: number(ui.planEconomy),
      // Whatever the field is showing; Python converts it back to km/L.
      unit: instance.economyUnit,
      radius: number(ui.planRadius),
      incidents: ui.planIncidents ? ui.planIncidents.checked : true,
      avoid: ui.planAvoid ? ui.planAvoid.checked : true,
    });
  }

  // Python can decline (an unknown place, a provider outage). Nothing arrives
  // then, so stop showing a spinner that would never end and let the sheet take
  // input again — the real message comes back in the payload if there is one.
  if (instance.planTimer != null) window.clearTimeout(instance.planTimer);
  instance.planTimer = window.setTimeout(() => {
    if (!instance.planPending) return;
    instance.planPending = false;
    if (ui.planGo) ui.planGo.dataset.busy = "false";
    if (ui.sheet) delete ui.sheet.dataset.busy;
    if (ui.planError && ui.planError.hidden) {
      ui.planError.textContent = "No answer from the planner. Try again.";
      ui.planError.hidden = false;
    }
  }, PLAN_TIMEOUT_MS);
}

function applyFocus(map, instance, payload) {
  const focus = payload.focus || {};
  const key = JSON.stringify(focus);
  if (!key || key === "{}" || instance.focusKey === key) return;
  instance.focusKey = key;

  if (focus.center) {
    map.easeTo({ center: focus.center, zoom: focus.zoom || 11, duration: 0 });
  } else if (focus.bounds) {
    // The sheet's resting height is the map's padding (applySheetPadding), and
    // fitBounds measures against the viewport *after* that padding — so passing
    // the sheet here as well subtracts it twice. With the sheet at half that
    // left five pixels of usable map, and MapLibre answered by fitting the whole
    // world: the first trip planned in a session came up at zoom -0.25 with the
    // centre on the equator. Set the padding first, then fit into what is left.
    const sheetPad = instance.sheetHeight ? instance.sheetHeight + 12 : 120;
    const room = Math.max(0, (map.getCanvas().clientHeight || 0) - 48);
    const bottom = Math.min(sheetPad, Math.floor(room * 0.5));
    map.setPadding({ top: 0, bottom, left: 0, right: 0 });
    console.info(
      "MappyMakey map: fitting the route",
      JSON.stringify({ bottom, canvasHeight: room + 48, sheet: instance.sheetHeight }),
    );
    map.fitBounds(focus.bounds, {
      // Only the margins: the sheet is already accounted for in the padding.
      padding: { top: 48, bottom: 0, left: 32, right: 32 },
      duration: 0,
      maxZoom: 12,
    });
  }
}

