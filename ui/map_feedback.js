// ----------------------------------------------------------------------------
// Suggestions: the way out of the app.
//
// Not a feature of the trip — a channel for whoever is using it to tell the
// developer what is wrong or missing. Where it goes is a delivery decision
// (ADR 0021): the Streamlit server writes it into an inbox on the machine it runs
// on, and `tools/suggestions.py` reads that inbox. No account to create, no token
// in this file, and the note rides the request the map is already making, so a bad
// signal delays it instead of losing it.
//
// The button sits top left and is hidden while driving: the top of the screen is
// the next turn's then, and nobody should be invited to type at a hundred.
// ----------------------------------------------------------------------------

const SUGGESTION_TIMEOUT_MS = 20000;
// The server refuses anything shorter; saying so here saves a round trip.
const SUGGESTION_MIN_CHARS = 3;

function suggestionNote(ui, text, tone) {
  if (!ui.suggestionNote) return;
  ui.suggestionNote.textContent = text || "";
  ui.suggestionNote.hidden = !text;
  ui.suggestionNote.dataset.tone = tone || "info";
}

function setSuggestionBusy(ui, busy) {
  const working = Boolean(busy);
  if (ui.suggestionSend) {
    ui.suggestionSend.disabled = working;
    ui.suggestionSend.dataset.busy = working ? "true" : "false";
  }
  // Read-only rather than disabled: a disabled field loses its text on some
  // Android keyboards, and the whole point is not to lose what was written.
  if (ui.suggestionText) ui.suggestionText.readOnly = working;
}

function closeSuggestions(ui) {
  if (!ui.suggestions) return;
  ui.suggestions.hidden = true;
  if (ui.suggest) {
    ui.suggest.dataset.open = "false";
    ui.suggest.setAttribute("aria-expanded", "false");
  }
}

function openSuggestions(ui) {
  if (!ui.suggestions) return;
  ui.suggestions.hidden = false;
  if (ui.suggest) {
    ui.suggest.dataset.open = "true";
    ui.suggest.setAttribute("aria-expanded", "true");
  }
  if (ui.suggestionText && !ui.suggestionText.readOnly) ui.suggestionText.focus();
}

function sendSuggestion(instance, ui) {
  if (!ui.suggestionText) return;
  const text = ui.suggestionText.value.trim();
  if (text.length < SUGGESTION_MIN_CHARS) {
    suggestionNote(ui, "Write a suggestion first.", "error");
    ui.suggestionText.focus();
    return;
  }

  instance.suggestionSeq += 1;
  instance.suggestionPending = true;
  setSuggestionBusy(ui, true);
  suggestionNote(ui, "Sending…", "info");
  if (instance.setTriggerValue) {
    instance.setTriggerValue("suggest", {
      id: instance.suggestionId,
      seq: instance.suggestionSeq,
      text: text,
    });
  }

  // A submission the page never answers must not leave the box spinning with the
  // driver's words locked inside it.
  if (instance.suggestionTimer != null) {
    window.clearTimeout(instance.suggestionTimer);
  }
  instance.suggestionTimer = window.setTimeout(() => {
    if (!instance.suggestionPending) return;
    instance.suggestionPending = false;
    setSuggestionBusy(ui, false);
    suggestionNote(ui, "No answer from the app. Try again.", "error");
  }, SUGGESTION_TIMEOUT_MS);
}

// The answer, when it comes back in the payload. `seq` is how this panel knows an
// acknowledgement belongs to the suggestion it just sent, rather than to one it
// has already shown on an earlier rerun.
function applySuggestion(instance, ui, suggestion) {
  if (!suggestion || typeof suggestion !== "object") return;
  const seq = Number(suggestion.seq);
  if (!Number.isFinite(seq) || seq !== instance.suggestionSeq) return;
  if (instance.suggestionAnswered === seq) return;
  instance.suggestionAnswered = seq;
  instance.suggestionPending = false;
  if (instance.suggestionTimer != null) {
    window.clearTimeout(instance.suggestionTimer);
    instance.suggestionTimer = null;
  }
  setSuggestionBusy(ui, false);

  if (suggestion.error) {
    // The words stay in the box: a refusal is something to fix, not to retype.
    suggestionNote(ui, String(suggestion.error), "error");
    return;
  }
  if (ui.suggestionText) ui.suggestionText.value = "";
  suggestionNote(ui, String(suggestion.ack || "Thank you."), "done");
}

// Hidden while navigating, and closed if it is open when the drive starts.
function drawFeedback(instance, ui) {
  if (!ui.suggest) return;
  ui.suggest.hidden = Boolean(instance.navigating);
  if (instance.navigating) closeSuggestions(ui);
}

function toggleSuggestions(instance, ui) {
  if (!ui.suggestions) return;
  if (!ui.suggestions.hidden) {
    closeSuggestions(ui);
    return;
  }
  // A thank-you from the last one is not an answer to the next one.
  if (!instance.suggestionPending) suggestionNote(ui, "", "info");
  openSuggestions(ui);
}

function installSuggestions(instance, ui) {
  if (ui.suggest) {
    ui.suggest.addEventListener("click", () => toggleSuggestions(instance, ui));
  }
  if (ui.suggestionSend) {
    ui.suggestionSend.addEventListener("click", () => sendSuggestion(instance, ui));
  }
  if (ui.suggestionText) {
    ui.suggestionText.addEventListener("keydown", (event) => {
      // Ctrl/Cmd+Enter sends. Plain Enter is a newline: this is a textarea, and a
      // phone keyboard's Enter belongs to the prose.
      if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
        event.preventDefault();
        sendSuggestion(instance, ui);
      }
    });
    ui.suggestionText.addEventListener("input", () => {
      // Typing replaces whatever the last attempt said about the last one.
      if (ui.suggestionNote && !ui.suggestionNote.hidden) {
        suggestionNote(ui, "", "info");
      }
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
