// ----------------------------------------------------------------------------
// Suggestions: the trips this device has already planned, offered back.
//
// Where they come from matters more than how they look. The island keeps its own
// short log in localStorage — no server, no account, no request — because a
// suggestion the phone cannot make in a car park with no signal is not a
// suggestion. Nothing about a trip leaves the device to build this list, and
// clearing site data forgets it.
//
// The button lives top left and is hidden while driving: the top of the screen
// belongs to the next turn then, and a driver does not need destination ideas.
// ----------------------------------------------------------------------------

const SUGGESTION_KEY = "mm-recent-trips";
const SUGGESTION_LIMIT = 5;

// Never throws: storage can be disabled (private mode, a locked-down browser) and
// a suggestion list is not worth an exception in the middle of a redraw.
function readRecentTrips() {
  try {
    const raw = window.localStorage.getItem(SUGGESTION_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter((trip) => trip && typeof trip.destination === "string" && trip.destination)
      .slice(0, SUGGESTION_LIMIT);
  } catch (error) {
    return [];
  }
}

// Called when a plan is sent, not when it succeeds: a trip that failed on a typo
// is still a trip you were planning, and it is the one you want back to correct.
function rememberTrip(start, destination) {
  const from = String(start || "").trim();
  const to = String(destination || "").trim();
  if (!to) return;
  const trips = readRecentTrips().filter(
    (trip) => !(trip.start === from && trip.destination === to),
  );
  trips.unshift({ start: from, destination: to, at: Date.now() });
  try {
    window.localStorage.setItem(
      SUGGESTION_KEY,
      JSON.stringify(trips.slice(0, SUGGESTION_LIMIT)),
    );
  } catch (error) {
    /* storage full or disabled: the log is a convenience, not a record */
  }
}

// A start that is really a position reads as words, exactly as the plan field does.
function tripStartLabel(start) {
  return parseCoordinateText(start) ? LOCATION_LABEL : String(start || "");
}

function suggestionRow(trip, index) {
  const row = document.createElement("button");
  row.type = "button";
  row.className = "mm-suggest__trip";
  row.dataset.trip = String(index);
  // textContent, never innerHTML: place names are typed by people.
  row.append(document.createTextNode(trip.destination));
  const from = document.createElement("span");
  const label = tripStartLabel(trip.start);
  from.textContent = label ? ` from ${label}` : "";
  row.append(from);
  return row;
}

function paintSuggestions(ui) {
  if (!ui.suggestRows) return;
  const trips = readRecentTrips();
  if (!trips.length) {
    const empty = document.createElement("p");
    empty.className = "mm-suggest__empty";
    empty.textContent = "Trips you plan show up here.";
    ui.suggestRows.replaceChildren(empty);
    return;
  }
  ui.suggestRows.replaceChildren(
    ...trips.map((trip, index) => suggestionRow(trip, index)),
  );
}

function closeSuggestions(ui) {
  if (!ui.suggestions) return;
  ui.suggestions.hidden = true;
  if (ui.suggest) {
    ui.suggest.dataset.open = "false";
    ui.suggest.setAttribute("aria-expanded", "false");
  }
}

function toggleSuggestions(instance, ui) {
  if (!ui.suggestions) return;
  if (!ui.suggestions.hidden) {
    closeSuggestions(ui);
    return;
  }
  // Painted from storage on every open: a trip planned in another tab is here.
  paintSuggestions(ui);
  ui.suggestions.hidden = false;
  if (ui.suggest) {
    ui.suggest.dataset.open = "true";
    ui.suggest.setAttribute("aria-expanded", "true");
  }
}

// A suggestion fills the form; it does not send it. The driver still presses
// Plan, which is the same confirmation every other trip gets. The editor opens on
// top of that, because a filled-in form the driver cannot see is not a suggestion.
function useSuggestion(instance, ui, trip) {
  if (!trip) return;
  const point = parseCoordinateText(trip.start);
  instance.startFix = point;
  if (ui.planStart) {
    ui.planStart.value = point ? LOCATION_LABEL : String(trip.start || "");
  }
  if (ui.planTo) ui.planTo.value = String(trip.destination || "");
  // The fields are the driver's from this moment: a rerun must not overwrite them.
  instance.planDirty = true;
  // The editor opens so the filled form is visible — and opening it cancels any
  // plan still in flight.
  openPlanEditor(instance, ui);
  closeSuggestions(ui);
  if (ui.planTo) ui.planTo.focus();
}

// Hidden while navigating — the guidance column owns the top of the screen — and
// closed if the drive starts with it open.
function drawSuggest(instance, ui) {
  if (!ui.suggest) return;
  ui.suggest.hidden = Boolean(instance.navigating);
  if (instance.navigating) closeSuggestions(ui);
}

function installSuggestions(instance, ui) {
  if (ui.suggest) {
    ui.suggest.addEventListener("click", () => toggleSuggestions(instance, ui));
  }
  if (ui.suggestions) {
    ui.suggestions.addEventListener("click", (event) => {
      const row = event.target.closest ? event.target.closest("[data-trip]") : null;
      if (!row) return;
      const trips = readRecentTrips();
      useSuggestion(instance, ui, trips[Number(row.dataset.trip)]);
    });
  }
  // Tapping anywhere else closes it: a popover over a map should not need aiming.
  //
  // The path, not the target: Streamlit mounts the island in a shadow root, so a
  // click inside it is retargeted to the host element by the time it reaches
  // document, and `target.contains(...)` would call every tap "outside" — which
  // closed the panel on the very click that opened it.
  document.addEventListener("click", (event) => {
    if (!ui.suggestions || ui.suggestions.hidden) return;
    const path = typeof event.composedPath === "function" ? event.composedPath() : [];
    const inside =
      path.includes(ui.suggest) ||
      path.includes(ui.suggestions) ||
      (ui.suggest && ui.suggest.contains(event.target)) ||
      ui.suggestions.contains(event.target);
    if (!inside) closeSuggestions(ui);
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeSuggestions(ui);
  });
}
