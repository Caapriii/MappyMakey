// MapLibre island for MappyMakey: the trip map plus the follow view.
//
// Runs inside an st.components.v2 component, which Streamlit mounts in the app
// DOM without a sandbox, so the Map instance lives in module scope and
// survives script reruns. That is the whole reason this replaced folium:
// st_folium rebuilt the map from server HTML on every interaction, which can
// never follow a GPS dot.

// Vendored, same-origin, pinned (ADR 0018). The island runs in the app's own DOM
// without a sandbox, so anything it imports holds full page privileges — a CDN
// that can swap the module graph would own the app, and it could swap it per
// request (which is why esm.sh made SRI impossible). tools/vendor_ui.py fetches
// these once, checks them against the hash npm publishes, and Streamlit serves
// static/ at /app/static.
// Where the vendored libraries live. Streamlit serves them at `/app/static/vendor/`;
// an APK ships them beside the page, so the host declares it in a meta tag rather
// than the island guessing (ADR 0033). Same files, same hashes, one source.
const VENDOR_BASE = new URL(
  (document.querySelector('meta[name="mm-vendor"]') || {}).content
    || "/app/static/vendor/",
  window.location.origin,
);
const vendored = (name) => import(new URL(name, VENDOR_BASE).href);

// Dynamic rather than static `import`: a static specifier resolves against this
// module's own base URL, which is Streamlit's component CDN — not the app origin
// the files are served from. An absolute URL sidesteps the base entirely.
const maplibregl = await vendored("maplibre-gl.mjs");
const { Protocol } = await vendored("pmtiles.mjs");
const { layers, namedFlavor } = await vendored("basemaps.mjs");

// Hover cards are a pointer-device affordance; touch devices keep tap-to-open.
const HOVER_CAPABLE =
  typeof window.matchMedia === "function" &&
  window.matchMedia("(hover: hover) and (pointer: fine)").matches;
// One line, at load, so a browser console can answer "why does hover not work
// here?" without guessing: a touchscreen laptop with no mouse reports false.
console.info("MappyMakey map: hover capable =", HOVER_CAPABLE);

// Motion is an affordance, not decoration: a driver who has asked the system for
// less of it gets jumps instead of glides. Read per call, because the setting can
// change while the app is open. The CSS half is a @media block in the island's
// stylesheet — a pulse is not something JavaScript can be asked to stop.
function motionMs(ms) {
  if (typeof window.matchMedia !== "function") return ms;
  const query = window.matchMedia("(prefers-reduced-motion: reduce)");
  return query && query.matches ? 0 : ms;
}

const instances = new WeakMap();
// The most recently mounted island, so an orphaned one can be shut down rather
// than left watching GPS and drawing into a detached map.
let primary = null;

// The component's wrapper height is authoritative when it has one; otherwise
// fall back to a share of the viewport. Without an explicit pixel height the
// canvas collapses to its `min-height`, which is what happened on first run.
function visibleViewportHeight() {
  // iOS shrinks the *visual* viewport when the keyboard opens; innerHeight does
  // not change, which is how a canvas ends up half under the keyboard.
  const viewport = window.visualViewport;
  return Math.round(viewport ? viewport.height : window.innerHeight);
}

// The island is pinned to the *visual* viewport rather than laid out in the page.
//
// In flow, its bottom edge is wherever the page's layout happens to end, and the
// page's layout is the *layout* viewport — which on a phone differs from what the
// driver can see by exactly the height of a browser bar. That difference is the
// empty strip the sheet floated above: the sheet is pinned to the island's
// bottom, and the island's bottom was under the chrome, or short of it.
//
// Fixed positioning with an explicit height measured from `visualViewport`
// cannot drift: `offsetTop + height` is the visible bottom in the same
// coordinates a fixed box uses, keyboard or no keyboard, scrolled or not.
function applyHeight(root, parentElement, framePx = 0) {
  const host = parentElement && parentElement.host ? parentElement.host : null;
  const viewport = window.visualViewport;
  const visible = visibleViewportHeight();
  const offset = viewport ? Math.round(viewport.offsetTop) : 0;
  const hostBox = (host || root).getBoundingClientRect();
  const above = Math.max(0, Math.round(hostBox.top));
  // How much room is actually visible from the island's top down to the bottom
  // of the screen, and how much the page has given it. The island fills the
  // smaller of the two: the frame is what reserves room for anything rendered
  // below the map (the open stop's panel), so subtracting that room here as
  // well would count it twice and leave a band of page background.
  const space = Math.max(320, offset + visible - above - 8);
  const frame = Math.round(Number(framePx) || 0);
  const height = frame > 0 ? Math.min(space, Math.max(320, frame)) : space;

  // Pinned to the visible viewport only when it reaches the screen's bottom.
  // With something rendered below it, the page owns the layout and flowing with
  // the page is what puts that thing where the page expects it.
  const pinned = height >= space;
  root.dataset.pinned = pinned ? "true" : "false";
  if (pinned) {
    root.style.top = `${above}px`;
    root.style.left = `${Math.round(hostBox.left)}px`;
    root.style.width = `${Math.round(hostBox.width)}px`;
  } else {
    root.style.top = "";
    root.style.left = "";
    root.style.width = "";
  }
  root.style.height = `${height}px`;
  if (host) host.style.height = `${height}px`;
  return height;
}

function redraw(instance, ui, payload, setTriggerValue) {
  // The payload is remembered on every render, not only the first: the resize
  // and visual-viewport handlers re-measure from it, so a stale copy would
  // re-size the island with the wrong `frame_px` — which is how the map came to
  // cover the open stop's panel.
  instance.payload = payload;
  if (!instance.ready) {
    instance.pending = payload;
    return;
  }
  const map = instance.map;
  drawRoute(map, payload);
  drawIncidentLines(map, instance, payload);
  drawSheet(instance, ui, payload);
  drawFeedback(instance, ui);
  applySuggestion(instance, ui, payload.suggestion);
  drawMarkers(map, instance, payload, (stationId) => {
    setTriggerValue("stop_click", stationId);
  });
  // Badges and combined cards for incidents that landed on the same pixel. Zoom
  // decides a pile, so this runs again when the view settles (see the listener).
  refreshStacks(map, instance);
  applyFocus(map, instance, payload);

  const signature = routeSignature(payload.line);
  instance.coordinates =
    (payload.line && payload.line.geometry && payload.line.geometry.coordinates) ||
    [];
  instance.steps = payload.steps || [];
  instance.totals = payload.totals || {};

  if (signature !== instance.routeSignature) {
    // A different line means the recalculation (or a fresh plan) has landed:
    // whatever the driver was off-route from no longer exists.
    instance.routeSignature = signature;
    instance.cum = cumulativeKm(instance.coordinates);
    instance.totalKm = instance.cum.length
      ? instance.cum[instance.cum.length - 1]
      : 0;
    instance.recalcPending = false;
    instance.offRoute = false;
    instance.offRouteSince = null;
    instance.spokenStep = null;
    // The old anchor and the arrival flag described the old line.
    instance.index = null;
    instance.arrived = false;
    instance.promptedStep = null;
    if (instance.recalcTimer != null) {
      window.clearTimeout(instance.recalcTimer);
      instance.recalcTimer = null;
    }
    if (ui.recalc) ui.recalc.hidden = !instance.navigating;
    // While parked no fix arrives to flush the "recalculating" banner, so the
    // new route has to speak for itself.
    if (instance.navigating && instance.position) {
      trackPosition(instance, instance.position);
      updateArrival(instance, ui);
      updateBanner(instance, ui);
      updateNextPoint(instance, ui);
    }
  }

  // The next-point card's data: where the fuel stops and incidents sit along this
  // line. Recomputed when the *line* changes (the km offsets are derived from it)
  // **and** when the markers do — a plan arrives in two phases, the road first and
  // incidents a rerun later (ADR 0019), so keying on the geometry alone left the
  // card permanently empty on a real plan.
  const pointsKey = [
    signature,
    JSON.stringify((payload.incidents || []).map((item) => [item.lat, item.lon])),
    (payload.stops || []).length,
  ].join("|");
  if (pointsKey !== instance.pointsKey) {
    instance.pointsKey = pointsKey;
    instance.routePoints = collectRoutePoints(instance, payload);
    updateNextPoint(instance, ui);
  }

  // The sheet's numbers are drawn on every render, not only while driving: in
  // plan mode they are the trip's own duration, distance and arrival time.
  updateStats(instance, ui);
  // Guidance chrome belongs to driving. Without this the empty card sat over the
  // map as a stray strip whenever a route existed but no drive had begun.
  if (!instance.navigating) {
    setNav(ui, {});
    setThen(ui, "");
  }
  if (ui.start) ui.start.hidden = instance.coordinates.length < 2;
  // One place decides what the action row offers, so the sheet's own draw and the
  // drive's own transitions cannot disagree about it (ADR 0030).
  paintControls(instance, ui);
}

export default function (component) {
  const { data, parentElement, setTriggerValue } = component;
  const root = parentElement.querySelector(".mm-map");
  if (!root) return;

  const canvas = root.querySelector(".mm-map__canvas");
  const ui = {
    nav: root.querySelector('[data-role="nav"]'),
    banner: root.querySelector('[data-role="banner"]'),
    distance: root.querySelector('[data-role="distance"]'),
    glyph: root.querySelector('[data-role="glyph"]'),
    then: root.querySelector('[data-role="then"]'),
    nextPoint: root.querySelector('[data-role="next-point"]'),
    eta: root.querySelector('[data-role="eta"]'),
    etaSub: root.querySelector('[data-role="eta-sub"]'),
    speed: root.querySelector('[data-role="speed"]'),
    speedValue: root.querySelector('[data-role="speed-value"]'),
    start: root.querySelector('[data-role="start"]'),
    recalc: root.querySelector('[data-role="recalc"]'),
    cancel: root.querySelector('[data-role="cancel"]'),
    recenter: root.querySelector('[data-role="recenter"]'),
    mute: root.querySelector('[data-role="mute"]'),
    rail: root.querySelector('[data-role="rail"]'),
    suggest: root.querySelector('[data-role="suggest"]'),
    suggestions: root.querySelector('[data-role="suggestions"]'),
    suggestionText: root.querySelector('[data-role="suggestion-text"]'),
    suggestionSend: root.querySelector('[data-role="suggestion-send"]'),
    suggestionNote: root.querySelector('[data-role="suggestion-note"]'),
    sheet: root.querySelector('[data-role="sheet"]'),
    sheetTitle: root.querySelector('[data-role="sheet-title"]'),
    sheetRows: root.querySelector('[data-role="sheet-rows"]'),
    tripHead: root.querySelector('[data-role="trip-head"]'),
    edit: root.querySelector('[data-role="edit"]'),
    planPane: root.querySelector('[data-role="plan-pane"]'),
    planStart: root.querySelector('[data-role="plan-start"]'),
    planTo: root.querySelector('[data-role="plan-to"]'),
    planGo: root.querySelector('[data-role="plan-go"]'),
    planError: root.querySelector('[data-role="plan-error"]'),
    planTank: root.querySelector('[data-role="plan-tank"]'),
    planEconomy: root.querySelector('[data-role="plan-economy"]'),
    planEconomyLabel: root.querySelector('[data-role="plan-economy-label"]'),
    planVias: root.querySelector('[data-role="plan-vias"]'),
    planAddVia: root.querySelector('[data-role="plan-add-via"]'),
    planSuggestions: root.querySelector('[data-role="plan-suggestions"]'),
    carSelect: root.querySelector('[data-role="car-select"]'),
    carAdd: root.querySelector('[data-role="car-add"]'),
    carForm: root.querySelector('[data-role="car-form"]'),
    carName: root.querySelector('[data-role="car-name"]'),
    carTank: root.querySelector('[data-role="car-tank"]'),
    carEconomy: root.querySelector('[data-role="car-economy"]'),
    carEconomyLabel: root.querySelector('[data-role="car-economy-label"]'),
    carUnit: root.querySelector('[data-role="car-unit"]'),
    carError: root.querySelector('[data-role="car-error"]'),
    carCancel: root.querySelector('[data-role="car-cancel"]'),
    planUnit: root.querySelector('[data-role="plan-unit"]'),
    planRadius: root.querySelector('[data-role="plan-radius"]'),
    planIncidents: root.querySelector('[data-role="plan-incidents"]'),
    planAvoid: root.querySelector('[data-role="plan-avoid"]'),
    planRange: root.querySelector('[data-role="plan-range"]'),
  };
  const payload = data || {};

  let instance = instances.get(root);
  if (!instance) {
    instance = {
      map: null,
      ready: false,
      pending: null,
      markers: {
        stops: [],
        incidents: [],
        alternatives: [],
        endpoints: [],
        failure: [],
      },
      signatures: {},
      focusKey: null,
      coordinates: [],
      steps: [],
      cum: [],
      // Every marked thing on this route — fuel stops and incidents — measured
      // along it once per route (collectRoutePoints in map_nav.js).
      routePoints: [],
      pointsKey: null,
      nextPointKey: null,
      totalKm: 0,
      totals: {},
      // Haptic/state anchor: the drive is alive until the driver cancels it.
      navigating: false,
      // Paused: navigating, but not listening to GPS and not paying for a wake lock.
      paused: false,
      followCamera: true,
      watchId: null,
      wakeLock: null,
      // Guidance starts muted: a driver on a cradle in a meeting, or with a
      // sleeping passenger, is not talked at until they ask for it. The button
      // shows the state (it reads as muted), never the action.
      muted: true,
      me: null,
      position: null,
      spokenStep: null,
      // Where the fix sits on the line, how far along, and whether the trip is
      // over. One run of navigation owns all three.
      index: null,
      promptedStep: null,
      arrived: false,
      lastFixAt: 0,
      startedAt: 0,
      geoError: null,
      // Off-route watch. `recalcId` makes one recalculation request
      // distinguishable from the next, so Python can ignore a trigger value
      // that is still sitting there from the previous rerun.
      offRoute: false,
      offRouteSince: null,
      offRouteKm: 0,
      recalcPending: false,
      recalcSeq: 0,
      recalcId: Math.random().toString(36).slice(2, 9),
      recalcTimer: null,
      lastRecalcAt: 0,
      routeSignature: null,
      incidentLines: null,
      // The panel's measured height in pixels. It follows the content, so this is
      // a reading, not a setting (see measureSheet in map_sheet.js).
      sheetHeight: 0,
      sheetSignature: null,
      // Which pane the sheet is showing. "plan" survives until a route arrives;
      // "trip" is the resting state once there is something to drive.
      sheetMode: null,
      // Where the browser says we are, while the start field is carrying it. The
      // request sends its coordinates; typing in the field clears it.
      startFix: null,
      // True once the camera has jumped to the start fix. One jump, not a follow.
      startCentred: false,
      geoAsked: false,
      // The Suggestions panel: one id per island so the page can tell two
      // submissions apart, and a `seq` so this panel can match an answer to the
      // suggestion it actually sent.
      suggestionId: Math.random().toString(36).slice(2, 9),
      suggestionSeq: 0,
      suggestionPending: false,
      suggestionTimer: null,
      suggestionAnswered: 0,
      // Trip inputs are the browser's until they are sent: `planDirty` stops a
      // rerun from overwriting a half-typed destination.
      planDirty: false,
      planPending: false,
      planTimer: null,
      planSeq: 0,
      planId: Math.random().toString(36).slice(2, 9),
      // The unit the sheet is showing, and the same figure in km/L — the one
      // number everything else uses. The toggle converts between them without
      // going through the rounded display, so it cannot drift.
      economyUnit: "km/L",
      economyKmPerL: null,
      // True once the driver has edited the economy since the last toggle: only
      // then is the field's number more recent than the canonical figure.
      economyTyped: false,
      ticker: null,
    };
    instances.set(root, instance);
    instance.setTriggerValue = setTriggerValue;
    instance.root = root;
    instance.ui = ui;
    // A handle for the dev browser and the probe scripts: the map, the sheet's
    // measured heights and the last payload, readable from the outside without
    // guessing. One property on the island's own element, nothing global.
    root.__mmInstance = instance;
    // Streamlit keeps a component's DOM node across reruns, which is what lets
    // the Map and the GPS watch survive. If that ever stops being true, tear the
    // orphan down instead of leaving it driving a map nobody can see.
    if (primary && primary !== instance && !primary.root.isConnected) {
      stopNavigation(primary, primary.ui);
      if (primary.map) primary.map.remove();
    }
    primary = instance;
    ensureProtocol();
    applyHeight(root, parentElement, payload.frame_px);

    const map = new maplibregl.Map({
      container: canvas,
      style: buildStyle(payload.tiles),
      center: [24.5, -29.0],
      zoom: 5,
      attributionControl: false,
      // Only when the tiles come from our own extract: a public/global tileset
      // has data everywhere, so there would be nothing to constrain to.
      maxBounds: payload.tiles && payload.tiles.self_hosted
        ? EXTRACT_BOUNDS
        : undefined,
    });
    instance.map = map;

    // The credit is one 28 px dot in the corner that expands when it is asked to,
    // which is what `compact` is for — added explicitly rather than as a
    // constructor option, because that option was silently producing the full
    // 202 px pill here (measured), and a legal credit that eats a fifth of a phone
    // screen is a legal credit the driver resents.
    map.addControl(
      new maplibregl.AttributionControl({ compact: true }),
      "bottom-right",
    );
    // MapLibre's compact form still arrives *expanded* — it adds
    // `maplibregl-compact-show` the moment the first credit lands, and the measured
    // result was a 190 px band, not a dot. The island owns the open/closed state:
    // the dot is the default, the summary button toggles it, and CSS honours
    // `data-mm-open` rather than MapLibre's class (ADR 0030).
    const credit = map.getContainer().querySelector(".maplibregl-ctrl-attrib");
    if (credit) {
      credit.setAttribute("data-mm-open", "false");
      const summary = credit.querySelector(".maplibregl-ctrl-attrib-button");
      if (summary) {
        summary.addEventListener("click", () => {
          const open = credit.getAttribute("data-mm-open") === "true";
          credit.setAttribute("data-mm-open", open ? "false" : "true");
        });
      }
    }

    map.on("load", () => {
      installLayers(map);
      // The incident stretches need their own tap path: they are canvas, and a
      // thumb aims at the bubble rather than at the dot at one end of it.
      installIncidentTaps(map, instance);
      instance.ready = true;
      // A load-time mark, so "the map came up in N ms" is measured rather than
      // remembered. tools/ui_audit.py reads it; nothing in the app depends on it.
      if (typeof performance !== "undefined" && performance.mark) {
        performance.mark("mm-ready");
      }
      redraw(instance, ui, instance.pending || payload, setTriggerValue);
      // Streamlit animates the plan form opening and closing, so the space above
      // the map keeps changing for a moment after load. Settle the height again
      // once the layout has stopped moving.
      for (const delay of [120, 400, 900]) {
        window.setTimeout(() => {
          applyHeight(root, parentElement, payload.frame_px);
          map.resize();
        }, delay);
      }
    });

    // Streamlit sizes the component after mount and phones rotate: without
    // this the canvas keeps its first dimensions and looks cropped.
    const refit = () => {
      // The reserve travels with the payload, so a rerun that opens a stop's
      // panel re-measures with the panel's room taken off the top of the map.
      const current = instance.payload || instance.pending || payload;
      applyHeight(root, parentElement, current.frame_px);
      map.resize();
      // A rotation or a keyboard changes what the panel is worth in pixels.
      measureSheet(instance, ui);
    };
    if (typeof ResizeObserver !== "undefined") {
      instance.resizeObserver = new ResizeObserver(refit);
      instance.resizeObserver.observe(root);
      // The page above the map changes height when the plan form opens or closes,
      // and nothing else tells us: without this the map keeps the height it
      // computed while the form was open, leaving the bottom of the screen empty.
      instance.resizeObserver.observe(document.body);
      // The *panel* can change height with no redraw at all — a web font landing,
      // a row wrapping at a different width, the keyboard narrowing the column —
      // and the rail's lift, the camera padding and the map's credit all follow
      // its measured height. Measured in the nav harness: a 203 px panel with a
      // 161 px lift, so the credit sat 32 px under it. measureSheet is idempotent
      // (it returns early when the height has not changed), so this cannot loop.
      if (ui.sheet) {
        instance.sheetObserver = new ResizeObserver(() => measureSheet(instance, ui));
        instance.sheetObserver.observe(ui.sheet);
      }
    }
    window.addEventListener("resize", refit);
    // Opening or closing Streamlit's plan form changes the space above the map
    // and fires no resize: it is a client-side toggle. Measure *after* the
    // animation, because the click itself sees the layout it is about to change.
    document.addEventListener("click", () => window.setTimeout(refit, 350), true);
    // The keyboard changes the visual viewport without firing `resize`.
    if (window.visualViewport) {
      window.visualViewport.addEventListener("resize", refit);
      // A keyboard or a browser bar can also *shift* the visual viewport without
      // changing its size. The pin has to follow that offset; the canvas does
      // not need resizing for it, so this is the cheap half of refit.
      window.visualViewport.addEventListener("scroll", () => {
        const current = instance.payload || instance.pending || payload;
        applyHeight(root, parentElement, current.frame_px);
      });
    }

    // A deliberate pan means the driver wants to look elsewhere: stop chasing.
    map.on("dragstart", () => {
      instance.followCamera = false;
    });

    // Zoom is what decides whether two incidents share a pixel, so the stack
    // badges and combined cards are recomputed when the view settles — and an open
    // card is shifted back inside if the pan pushed it off the edge.
    map.on("moveend", () => {
      refreshStacks(map, instance);
      if (activeCard) {
        if (activeCard.setOffset) activeCard.setOffset([0, CARD_OFFSET]);
        clampCard(map, activeCard);
      }
    });

    map.on("error", (event) => {
      console.warn(
        "map error",
        event && event.error ? event.error.message : event,
      );
    });

    // Icons are set here, not in the markup: they are inline SVG so the rail
    // needs no icon font. The mute icon is the *state* — guidance starts muted,
    // so the rail reads as muted from the first frame.
    paintMute(ui, instance);
    if (ui.recenter) ui.recenter.innerHTML = ICON_TARGET;
    // The rail shows only what can be pressed: nothing at all until there is a
    // position to recentre on (or a drive to mute).
    paintRail(instance, ui);

    // Where we are, asked for as soon as the panel opens: the start of a trip is
    // nearly always the phone. Suggestions come from this device's own trip log.
    requestStartFix(instance, ui);
    installSuggestions(instance, ui);

    // A screen wake lock is dropped whenever the page is hidden, so coming back
    // to the tab has to ask for it again — otherwise the phone sleeps mid-drive
    // and every fix after that is worth nothing. The card is refreshed too,
    // because the tab may have been hidden long enough to go stale.
    document.addEventListener("visibilitychange", () => {
      if (!instance.navigating) return;
      if (document.visibilityState !== "visible") return;
      keepAwake(instance);
      updateBanner(instance, ui);
    });

    if (ui.start) {
      ui.start.addEventListener("click", () => {
        // Pause first, cancel second (ADR 0030): the top button is the reversible
        // one, so a thumb that lands there mid-drive never ends the trip by accident.
        if (!instance.navigating) startNavigation(instance, ui);
        else if (instance.paused) resumeNavigation(instance, ui);
        else pauseNavigation(instance, ui);
      });
    }

    // Ending a drive is deliberate, so it gets its own button — and it only exists
    // while the drive is paused, where "I am done" is a decision rather than a fumble.
    if (ui.cancel) {
      ui.cancel.addEventListener("click", () => stopNavigation(instance, ui));
    }

    // The manual escape hatch: a driver who is lost does not wait for the
    // grace period, and a driver who declined the automatic attempt gets
    // another go without touching Start/Stop.
    if (ui.recalc) {
      ui.recalc.addEventListener("click", () => {
        instance.lastRecalcAt = 0;
        requestRecalc(instance, ui, "manual");
      });
    }

    if (ui.recenter) {
      ui.recenter.addEventListener("click", () => {
        instance.followCamera = true;
        // Before a drive there is no watch position, only the start fix — and a
        // recentre that does nothing after the driver panned away is the kind of
        // dead control this rail was just cleaned of.
        const target = instance.position || instance.startFix;
        if (!target) return;
        instance.map.easeTo({
          center: [target.lon, target.lat],
          zoom: 14,
          duration: motionMs(500),
        });
      });
    }

    if (ui.mute) {
      ui.mute.addEventListener("click", () => {
        instance.muted = !instance.muted;
        paintMute(ui, instance);
        if (instance.muted && "speechSynthesis" in window) {
          window.speechSynthesis.cancel();
        }
      });
    }

    // The sheet's plan form. Submitting is the only thing that talks to Python:
    // typing is local, which is what keeps a keystroke from rerunning the page
    // (invariant #1 in ADR 0013 applies to the keyboard as much as to GPS).
    if (ui.planPane) {
      ui.planPane.addEventListener("submit", (event) => {
        event.preventDefault();
        planRequest(instance, ui);
      });
      for (const field of [
        ui.planStart,
        ui.planTo,
        ui.planTank,
        ui.planEconomy,
      ]) {
        if (!field) continue;
        field.addEventListener("input", () => {
          instance.planDirty = true;
        });
      }
      // Typing in the start field is the driver taking the start point back from
      // the browser, so the fix stops being sent from that keystroke on.
      if (ui.planStart) {
        ui.planStart.addEventListener("input", () => {
          instance.startFix = null;
        });
        // Tapping "Current location" selects the words, so typing replaces them
        // instead of appending to a place the driver did not choose.
        ui.planStart.addEventListener("focus", () => {
          if (instance.startFix && ui.planStart.value === LOCATION_LABEL) {
            ui.planStart.select();
          }
        });
      }
      for (const field of [ui.planRadius, ui.planIncidents, ui.planAvoid]) {
        if (!field) continue;
        field.addEventListener("change", () => {
          instance.planDirty = true;
          paintPlanRange(instance, ui);
        });
      }
      for (const field of [ui.planTank]) {
        if (!field) continue;
        field.addEventListener("input", () => paintPlanRange(instance, ui));
        // The numbers belong to the selected car, so an edit here is an edit to it.
        field.addEventListener("change", () => saveCarFromFields(instance, ui));
      }
      if (ui.planEconomy) {
        // One listener for the economy field, in the order that matters: the
        // canonical figure first, then the range that is drawn from it. Splitting
        // these into two listeners left the range a keystroke behind.
        ui.planEconomy.addEventListener("input", () => {
          const typed = economyToKmPerL(ui.planEconomy.value, instance.economyUnit);
          if (typed != null) {
            instance.economyKmPerL = typed;
            instance.economyTyped = true;
          }
          paintPlanRange(instance, ui);
        });
        ui.planEconomy.addEventListener("change", () =>
          saveCarFromFields(instance, ui),
        );
      }
      if (ui.planUnit) {
        ui.planUnit.addEventListener("click", () => toggleEconomyUnit(instance, ui));
      }

      // The stop rows. "+" adds one, each row removes itself, and typing in one
      // counts as editing the form just like typing in To (so a rerun cannot
      // overwrite a half-typed stop). Reordering lives in map_sheet.
      if (ui.planAddVia) {
        ui.planAddVia.addEventListener("click", () => addVia(instance, ui));
      }
      // Autocomplete: the island asks three seconds after the driver stops typing.
      installPlaceSuggest(instance, ui);
      // Cars: the first-launch question, and the picker that replaces retyping a
      // tank size every trip. Stored on the device only.
      installCars(instance, ui);
      if (ui.planVias) {
        ui.planVias.addEventListener("input", (event) => {
          if (event.target.closest('[data-role="via-input"]')) {
            instance.planDirty = true;
          }
        });
        ui.planVias.addEventListener("click", (event) => {
          const remove = event.target.closest('[data-role="via-remove"]');
          if (remove) removeVia(instance, ui, remove.closest('[data-role="via"]'));
        });
        installViaReorder(instance, ui);
      }
    }

    // Back to the form without a round trip: the sheet keeps whatever Python
    // last sent, so reopening it shows the trip you are on.
    if (ui.edit) {
      ui.edit.addEventListener("click", () => {
        openPlanEditor(instance, ui);
      });
    }
  }

  // Re-measure on every render, not just on creation: a Streamlit rerun can
  // change how much page sits above the map (the plan panel collapsing after a
  // route is calculated, for instance), and that fires no resize event.
  applyHeight(root, parentElement, payload.frame_px);
  redraw(instance, ui, payload, setTriggerValue);
}
