// ----------------------------------------------------------------------------
// The bottom sheet: how tall it rests, how it drags, the trip's pane, the
// trip's *editor* (the plan pane), and the camera fit above it.
// ----------------------------------------------------------------------------

// A plan that has not come back in this long is not coming: the sheet says so
// and takes input again, rather than spinning through a drive.
const PLAN_TIMEOUT_MS = 45000;
function sheetHeightAvailable(instance) {
  const map = instance.map;
  const container = map ? map.getContainer() : null;
  return Math.round(
    container && container.clientHeight
      ? container.clientHeight
      : visibleViewportHeight(),
  );
}

// The camera keeps the route above the sheet: padding is how MapLibre lets you
// say "this much of the screen is covered".
function applySheetPadding(instance) {
  const map = instance.map;
  if (!map || !instance.sheetHeights || !instance.sheetSnap) return;
  map.easeTo({
    padding: {
      top: 0,
      bottom: instance.sheetHeights[instance.sheetSnap] + 12,
      left: 0,
      right: 0,
    },
    duration: 200,
  });
}

// The pill buttons and the progress readout are map chrome, but the sheet is
// also on the map, and at rest its peek height lands exactly on top of them: the
// sheet painted over Start, Stop and Recalculate and swallowed every tap. Lifting
// them clear of the *resting* height fixes reachability without making the
// controls jump around while the driver drags the sheet open (a sheet dragged
// open still covers them — that is what an open sheet is for).
function setActionLift(instance, peek) {
  const root = instance.root;
  if (!root) return;
  const lift = Math.max(0, Math.round((Number(peek) || 0) + 12));
  root.style.setProperty("--mm-lift", `${lift}px`);
}

function paintSheet(instance, ui, snapName) {
  if (!ui.sheet || ui.sheet.hidden) return;
  const heights = snapHeights(sheetHeightAvailable(instance));

  // "auto" is the plan pane's resting state: size to the form rather than to a
  // fraction of the screen. A half-height sheet with a short form in it reads as
  // a panel with a hole in it, which is the thing this phase set out to remove.
  if (snapName === "auto") {
    ui.sheet.dataset.snap = "auto";
    ui.sheet.style.height = "auto";
    const measured = Math.round(ui.sheet.getBoundingClientRect().height);
    instance.sheetHeights = { ...heights, auto: measured };
    instance.sheetSnap = "auto";
    setActionLift(instance, measured);
    applySheetPadding(instance);
    return;
  }

  const snap = heights[snapName] ? snapName : "peek";
  instance.sheetHeights = heights;
  instance.sheetSnap = snap;
  ui.sheet.dataset.snap = snap;
  ui.sheet.style.height = `${heights[snap]}px`;
  setActionLift(instance, heights.peek);
  applySheetPadding(instance);
}

function drawSheet(instance, ui, payload) {
  if (!ui.sheet) return;
  const sheet = payload.sheet;
  // The sheet is also the trip's editor now, so "no route" no longer means "no
  // sheet": the plan pane is what a first-time visitor sees.
  if (!sheet && !payload.plan) {
    ui.sheet.hidden = true;
    instance.sheetSnap = null;
    instance.sheetHeights = null;
    setActionLift(instance, 0);
    return;
  }

  ui.sheet.hidden = false;

  // A successful plan is what flips the sheet back to the trip: the request was
  // sent from the plan pane, so the arrival of a trip *is* the answer.
  if (instance.planPending && sheet) {
    instance.planPending = false;
    instance.sheetMode = "trip";
  }
  if (!sheet) instance.sheetMode = "plan";
  else if (instance.sheetMode !== "plan") instance.sheetMode = "trip";

  ui.sheet.dataset.mode = instance.sheetMode;
  if (ui.planPane) ui.planPane.hidden = instance.sheetMode !== "plan";
  if (ui.tripHead) ui.tripHead.hidden = instance.sheetMode !== "trip";
  if (ui.sheetRows) ui.sheetRows.hidden = instance.sheetMode !== "trip";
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
  // Editing sizes itself to the form; the trip can rest at the peek. A height the
  // driver chose always wins.
  paintSheet(
    instance,
    ui,
    instance.sheetTouched
      ? instance.sheetSnap || "peek"
      : instance.sheetMode === "plan"
        ? "auto"
        : instance.sheetSnap || "peek",
  );
}

// Filling the fields from the payload is only safe while the driver has not
// typed: a rerun (a stop tap, a GPS-promoted recalc) must never overwrite a
// half-typed destination. `planDirty` is cleared when a plan request is sent.
function fillPlanFields(instance, ui, plan) {
  if (!plan || instance.planDirty) return;
  if (ui.planStart) ui.planStart.value = plan.start || "";
  if (ui.planTo) ui.planTo.value = plan.destination || "";
  if (ui.planTank) {
    const [low, high] = (plan.limits && plan.limits.tank) || [10, 200];
    ui.planTank.min = low;
    ui.planTank.max = high;
    ui.planTank.value = String(plan.tank);
  }
  if (ui.planEconomy) {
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

function drawPlan(instance, ui, plan) {
  if (!ui.planPane) return;
  if (!plan) {
    ui.planPane.hidden = true;
    return;
  }
  fillPlanFields(instance, ui, plan);
  if (ui.planError) {
    const message = plan.error || "";
    ui.planError.textContent = message;
    ui.planError.hidden = !message;
  }
  if (ui.planGo) ui.planGo.dataset.busy = instance.planPending ? "true" : "false";
}

function planRequest(instance, ui) {
  const text = (element) => (element ? element.value.trim() : "");
  const number = (element) => (element ? Number(element.value) : NaN);
  const start = text(ui.planStart);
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

function installSheetDrag(instance, ui) {
  const sheet = ui.sheet;
  const grip = ui.grip;
  if (!sheet || !grip) return;

  let drag = null;

  grip.addEventListener("pointerdown", (event) => {
    if (event.button) return;
    drag = {
      startY: event.clientY,
      startHeight: sheet.getBoundingClientRect().height,
      lastY: event.clientY,
      lastAt: performance.now(),
      velocity: 0,
    };
    sheet.dataset.dragging = "true";
    try {
      grip.setPointerCapture(event.pointerId);
    } catch (error) {
      /* pointer capture is an optimisation, not a requirement */
    }
    event.preventDefault();
  });

  grip.addEventListener("pointermove", (event) => {
    if (!drag) return;
    const heights =
      instance.sheetHeights || snapHeights(sheetHeightAvailable(instance));
    const now = performance.now();
    const elapsed = Math.max(8, now - drag.lastAt);
    drag.velocity = (event.clientY - drag.lastY) / elapsed;
    drag.lastY = event.clientY;
    drag.lastAt = now;
    const height = drag.startHeight - (event.clientY - drag.startY);
    sheet.style.height = `${Math.max(
      heights.peek,
      Math.min(heights.full, height),
    )}px`;
  });

  const finish = (event) => {
    if (!drag) return;
    const heights =
      instance.sheetHeights || snapHeights(sheetHeightAvailable(instance));
    const settled = settleSnap(
      sheet.getBoundingClientRect().height,
      heights,
      drag.velocity,
    );
    drag = null;
    delete sheet.dataset.dragging;
    // A height the driver chose outranks the plan pane's default of "half".
    instance.sheetTouched = true;
    try {
      grip.releasePointerCapture(event.pointerId);
    } catch (error) {
      /* already released */
    }
    paintSheet(instance, ui, settled);
  };

  grip.addEventListener("pointerup", finish);
  grip.addEventListener("pointercancel", finish);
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
    const sheetPad =
      instance.sheetHeights && instance.sheetSnap
        ? instance.sheetHeights[instance.sheetSnap] + 12
        : 120;
    const room = Math.max(0, (map.getCanvas().clientHeight || 0) - 48);
    const bottom = Math.min(sheetPad, Math.floor(room * 0.5));
    map.setPadding({ top: 0, bottom, left: 0, right: 0 });
    console.info(
      "MappyMakey map: fitting the route",
      JSON.stringify({ bottom, canvasHeight: room + 48, snap: instance.sheetSnap }),
    );
    map.fitBounds(focus.bounds, {
      // Only the margins: the sheet is already accounted for in the padding.
      padding: { top: 48, bottom: 0, left: 32, right: 32 },
      duration: 0,
      maxZoom: 12,
    });
  }
}

