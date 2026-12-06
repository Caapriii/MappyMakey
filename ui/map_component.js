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
const VENDOR_BASE = new URL("/app/static/vendor/", window.location.origin);
const vendored = (name) => import(new URL(name, VENDOR_BASE).href);

// Dynamic rather than static `import`: a static specifier resolves against this
// module's own base URL, which is Streamlit's component CDN — not the app origin
// the files are served from. An absolute URL sidesteps the base entirely.
const maplibregl = await vendored("maplibre-gl.mjs");
const { Protocol } = await vendored("pmtiles.mjs");
const { layers, namedFlavor } = await vendored("basemaps.mjs");

// build.protomaps.com sends no CORS headers; Source Cooperative does.
// Both are only defaults: `payload.tiles.url` wins, so a self-hosted extract
// (see docs/tiles.md) needs no code change.
const DEFAULT_TILESET =
  "pmtiles://https://data.source.coop/protomaps/openstreetmap/v4.pmtiles";
const GLYPHS =
  "https://protomaps.github.io/basemaps-assets/fonts/{fontstack}/{range}.pbf";
const SPRITE = "https://protomaps.github.io/basemaps-assets/sprites/v4/dark";
const ATTRIBUTION =
  '© <a href="https://openstreetmap.org">OpenStreetMap</a> · Protomaps';

const SOURCE = {
  route: "mm-route",
  reachable: "mm-reachable",
  radius: "mm-radius",
  incidents: "mm-incidents",
};
const ROUTE_COLOR = "#4ea1ff";
const ROUTE_GREY = "#8b95a5";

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

function glyphSvg(kind) {
  const path = TURN_GLYPHS[kind] || TURN_GLYPHS.straight;
  // Static strings only: nothing here is ever built from payload text.
  return (
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
    `stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">` +
    `<path d="${path}"/></svg>`
  );
}

// Hover cards are a pointer-device affordance; touch devices keep tap-to-open.
const HOVER_CAPABLE =
  typeof window.matchMedia === "function" &&
  window.matchMedia("(hover: hover) and (pointer: fine)").matches;
// One line, at load, so a browser console can answer "why does hover not work
// here?" without guessing: a touchscreen laptop with no mouse reports false.
console.info("MappyMakey map: hover capable =", HOVER_CAPABLE);

// Off-route detection. 80 m clears town GPS noise but is far narrower than any
// real wrong turn, so a bad fix cannot cost a routing call on its own.
const OFF_ROUTE_KM = 0.08;
// Stay this far off the line before recalculating by itself, and never
// recalculate twice inside the cooldown however far off the line you go.
const OFF_ROUTE_GRACE_MS = 8000;
const RECALC_COOLDOWN_MS = 30000;
const RECALC_TIMEOUT_MS = 25000;
// A plan that has not come back in this long is not coming: the sheet says so
// and takes input again, rather than spinning through a drive.
const PLAN_TIMEOUT_MS = 45000;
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

let protocolReady = false;
const instances = new WeakMap();
// Marker -> popup, so a marker removed by a replan takes its card with it.
const POPUPS = new WeakMap();
// At most one card open at a time: tapping or hovering a second dot replaces
// the first rather than stacking cards on top of each other.
let activeCard = null;
// The most recently mounted island, so an orphaned one can be shut down rather
// than left watching GPS and drawing into a detached map.
let primary = null;

// The self-hosted extract covers South Africa (docs/tiles.md). Panning past its
// edge used to fill the screen with the style's default grey, which reads as a
// rendering bug; constraining the camera keeps the map where the data is.
const EXTRACT_BOUNDS = [
  [15.0, -36.2],
  [34.2, -21.0],
];

// The app's own background shows wherever the tileset has no data, because the
// style's background layer is dropped in buildStyle().

function buildStyle(tiles) {
  const config = tiles || {};
  const paint = (base) => base.filter((layer) => layer.type !== "background");
  return {
    version: 8,
    glyphs: config.glyphs || GLYPHS,
    sprite: config.sprite || SPRITE,
    sources: {
      basemap: {
        type: "vector",
        url: config.url || DEFAULT_TILESET,
        attribution: ATTRIBUTION,
      },
    },
    layers: paint(layers("basemap", namedFlavor("dark"), { lang: "en" })),
  };
}

function emptyCollection() {
  return { type: "FeatureCollection", features: [] };
}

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

function lineCollection(feature) {
  return {
    type: "FeatureCollection",
    features: feature ? [feature] : [],
  };
}

function installLayers(map) {
  map.addSource(SOURCE.radius, { type: "geojson", data: emptyCollection() });
  map.addSource(SOURCE.route, { type: "geojson", data: emptyCollection() });
  map.addSource(SOURCE.reachable, { type: "geojson", data: emptyCollection() });
  map.addSource(SOURCE.incidents, { type: "geojson", data: emptyCollection() });

  map.addLayer({
    id: "mm-radius-line",
    type: "line",
    source: SOURCE.radius,
    paint: {
      "line-color": ROUTE_GREY,
      "line-width": 1.5,
      "line-dasharray": [5, 6],
    },
  });
  map.addLayer({
    id: "mm-route-casing",
    type: "line",
    source: SOURCE.route,
    paint: { "line-color": "#07121d", "line-width": 9 },
  });
  map.addLayer({
    id: "mm-route-line",
    type: "line",
    source: SOURCE.route,
    paint: { "line-color": ROUTE_COLOR, "line-width": 5 },
  });
  // The stretch you can actually reach, drawn over the greyed-out remainder.
  map.addLayer({
    id: "mm-reachable-line",
    type: "line",
    source: SOURCE.reachable,
    paint: { "line-color": "#1e88e5", "line-width": 6 },
  });

  // Incident stretches sit above the route, because a closure marks part of the
  // road itself. Two layers rather than a data-driven dash: line-dasharray is
  // not reliably expression-driven across MapLibre builds, and a filter is
  // exact. Width follows TomTom's magnitudeOfDelay (0 unknown .. 4 long queues).
  const incidentWidth = ["+", 3, ["get", "magnitude"]];
  map.addLayer({
    id: "mm-incident-line",
    type: "line",
    source: SOURCE.incidents,
    filter: ["==", ["get", "solid"], true],
    layout: { "line-cap": "round", "line-join": "round" },
    paint: {
      "line-color": ["get", "color"],
      "line-width": incidentWidth,
    },
  });
  map.addLayer({
    id: "mm-incident-line-approx",
    type: "line",
    source: SOURCE.incidents,
    filter: ["==", ["get", "solid"], false],
    layout: { "line-cap": "butt", "line-join": "round" },
    paint: {
      "line-color": ["get", "color"],
      "line-width": incidentWidth,
      "line-dasharray": [2, 2],
    },
  });
}

function markerElement(kind, extra, color) {
  const element = document.createElement("div");
  element.className = `mm-dot mm-dot--${kind}${extra ? ` ${extra}` : ""}`;
  // Data-driven colour: incident severity arrives from Python.
  if (color) element.style.setProperty("--mm-dot-color", color);
  return element;
}

function addPoint(map, position, kind, options) {
  const { html, extra, onTap, color, clickPopup = true } = options || {};
  const element = markerElement(kind, extra, color);
  const marker = new maplibregl.Marker({ element, anchor: "center" })
    .setLngLat([position.lon, position.lat])
    .addTo(map);

  if (html) {
    const popup = new maplibregl.Popup({ offset: 18, maxWidth: "320px" })
      .setHTML(html);
    POPUPS.set(marker, popup);

    // The card is positioned and opened here, deliberately, instead of via
    // marker.setPopup(). Two reasons, both verified in maplibre-gl 6.20:
    //
    //  * setPopup() never sets the popup's lngLat — only the marker's own click
    //    path does, through togglePopup(). Hover used to call addTo() without a
    //    position, so the card never appeared.
    //  * that path is driven by the *map's* click handler and only toggles, so
    //    a click opened the card and the popup's closeOnClick shut it again;
    //    the second click (which also zooms) was the only one that stuck.
    const openCard = () => {
      if (activeCard && activeCard !== popup) activeCard.remove();
      activeCard = popup;
      popup.setLngLat(marker.getLngLat());
      if (!popup.isOpen()) popup.addTo(map);
    };
    popup.on("close", () => {
      if (activeCard === popup) activeCard = null;
    });

    // Stops set clickPopup: false. Their tap selects the stop, which reruns the
    // script and rebuilds the markers — a click popup would open and vanish.
    if (clickPopup) {
      // One tap is enough: the dot consumes its own click, so it neither
      // toggles the card shut (closeOnClick) nor pans the map underneath.
      const handleTap = (event) => {
        event.preventDefault();
        event.stopPropagation();
        openCard();
      };
      element.addEventListener("click", handleTap);
      // A double click on a dot must not zoom the map out from under the card.
      element.addEventListener("dblclick", (event) => {
        event.preventDefault();
        event.stopPropagation();
        openCard();
      });

      // Mobile browsers do not reliably synthesise `click` for a tap inside a
      // map container, so a tap is also read from the pointer sequence: down
      // and up on the same dot, barely moved, is a tap rather than a drag.
      // openCard() is idempotent, so a device that fires both costs nothing.
      let tapStart = null;
      element.addEventListener("pointerdown", (event) => {
        tapStart = {
          x: event.clientX,
          y: event.clientY,
          at: Date.now(),
        };
      });
      element.addEventListener("pointerup", (event) => {
        if (!tapStart) return;
        const moved = Math.hypot(
          event.clientX - tapStart.x,
          event.clientY - tapStart.y,
        );
        const held = Date.now() - tapStart.at;
        tapStart = null;
        if (moved > 10 || held > 800) return; // a drag or a long press
        event.preventDefault();
        event.stopPropagation();
        openCard();
      });
    }

    // folium showed these on hover, so match that — but only on devices that
    // actually hover. On a touch screen a synthesized mouseenter would open a
    // card the driver never asked for, and the tap that follows is already
    // handled above.
    if (HOVER_CAPABLE) {
      let closeTimer = null;
      let cardWired = false;
      const cancelClose = () => {
        if (closeTimer) {
          clearTimeout(closeTimer);
          closeTimer = null;
        }
      };
      const scheduleClose = () => {
        cancelClose();
        // Grace period so the pointer can travel from the dot onto the card.
        closeTimer = setTimeout(() => {
          if (popup.isOpen()) popup.remove();
        }, 160);
      };
      element.addEventListener("mouseenter", () => {
        cancelClose();
        openCard();
      });
      element.addEventListener("mouseleave", scheduleClose);
      popup.on("open", () => {
        if (cardWired) return;
        const card = popup.getElement();
        if (!card) return;
        card.addEventListener("mouseenter", cancelClose);
        card.addEventListener("mouseleave", scheduleClose);
        cardWired = true;
      });
    }
  }
  if (onTap) element.addEventListener("click", onTap);
  return marker;
}

function clearMarkers(list) {
  for (const marker of list) {
    const popup = POPUPS.get(marker);
    if (popup) {
      if (popup.isOpen()) popup.remove();
      POPUPS.delete(marker);
    }
    marker.remove();
  }
  list.length = 0;
}

function drawRoute(map, payload) {
  const routeSource = map.getSource(SOURCE.route);
  if (!routeSource) return;

  const failure = payload.failure;
  routeSource.setData(lineCollection(payload.line));

  const reachableSource = map.getSource(SOURCE.reachable);
  if (reachableSource) {
    reachableSource.setData(
      failure && failure.reachable
        ? lineCollection(failure.reachable)
        : emptyCollection(),
    );
  }

  // With a fuel gap the whole route greys out and only the reachable prefix
  // stays blue, matching what the folium version showed.
  map.setPaintProperty(
    "mm-route-line",
    "line-color",
    failure ? ROUTE_GREY : ROUTE_COLOR,
  );
  map.setPaintProperty("mm-route-line", "line-width", failure ? 3 : 5);
  map.setPaintProperty(
    "mm-route-line",
    "line-dasharray",
    failure ? [3, 4] : [1, 0],
  );

  const radiusSource = map.getSource(SOURCE.radius);
  if (radiusSource) {
    radiusSource.setData(
      payload.radius ? lineCollection(payload.radius.polygon) : emptyCollection(),
    );
  }
}

function drawIncidentLines(map, instance, payload) {
  const source = map.getSource(SOURCE.incidents);
  if (!source) return;
  const data = incidentLineCollection(payload.incidents);
  // Same idea as syncGroup: a rerun that changes nothing about the incidents
  // must not push identical data and rebuild tiles on the phone.
  const signature = JSON.stringify(data.features);
  if (signature === instance.incidentLines) return;
  instance.incidentLines = signature;
  source.setData(data);
}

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

function syncGroup(instance, name, signature, rebuild) {
  if (instance.signatures[name] === signature) return;
  clearMarkers(instance.markers[name]);
  rebuild(instance.markers[name]);
  instance.signatures[name] = signature;
}

function drawMarkers(map, instance, payload, onStopTap) {
  const stops = payload.stops || [];
  const incidents = payload.incidents || [];
  const alternatives = payload.alternatives || [];
  const failure = payload.failure || null;

  syncGroup(instance, "stops", JSON.stringify(stops), (bucket) => {
    for (const stop of stops) {
      bucket.push(
        addPoint(map, stop, "stop", {
          html: stop.html,
          extra: stop.selected ? "is-selected" : "",
          clickPopup: false,
          onTap: onStopTap ? () => onStopTap(stop.id) : null,
        }),
      );
    }
  });

  syncGroup(instance, "incidents", JSON.stringify(incidents), (bucket) => {
    for (const incident of incidents) {
      bucket.push(
        addPoint(map, incident, "incident", {
          html: incident.html,
          color: incident.color,
          extra: incident.solid ? "" : "is-approx",
        }),
      );
    }
  });

  syncGroup(instance, "alternatives", JSON.stringify(alternatives), (bucket) => {
    for (const alternative of alternatives) {
      bucket.push(
        addPoint(map, alternative, "alt", {
          html: alternative.html,
          extra: alternative.hovered ? "is-hovered" : "",
        }),
      );
    }
  });

  syncGroup(
    instance,
    "endpoints",
    JSON.stringify([payload.start, payload.end]),
    (bucket) => {
      if (payload.start) {
        bucket.push(addPoint(map, payload.start, "start"));
      }
      if (payload.end) {
        bucket.push(addPoint(map, payload.end, "end"));
      }
    },
  );

  syncGroup(instance, "failure", JSON.stringify(failure), (bucket) => {
    if (!failure) return;
    if (failure.limit) {
      bucket.push(
        addPoint(map, failure.limit, "limit", {
          // Escaped on the way in: the label carries a road name from the
          // router, and this is the one place the island builds HTML itself
          // rather than receiving it already escaped from Python.
          html: failure.limit.label
            ? `<strong>${escapeHtml(failure.limit.label)}</strong>`
            : "",
        }),
      );
    }
    for (const station of failure.nearest || []) {
      bucket.push(addPoint(map, station, "nearest", { html: station.html }));
    }
  });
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

function ensureProtocol() {
  if (protocolReady) return;
  maplibregl.addProtocol("pmtiles", new Protocol().tile);
  protocolReady = true;
}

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

function onFix(instance, ui, fix) {
  const position = { lat: fix.coords.latitude, lon: fix.coords.longitude };
  instance.position = position;

  if (!instance.me) {
    instance.me = new maplibregl.Marker({
      element: markerElement("me", "is-live"),
      anchor: "center",
    })
      .setLngLat([position.lon, position.lat])
      .addTo(instance.map);
  } else {
    instance.me.setLngLat([position.lon, position.lat]);
  }

  if (instance.followCamera) {
    instance.map.easeTo({
      center: [position.lon, position.lat],
      zoom: Math.max(instance.map.getZoom(), 13),
      duration: 500,
    });
  }

  // Progress first: arrival, the card and the sheet's stats all read it.
  trackPosition(instance, position);
  updateSpeed(instance, ui, fix);
  if (updateArrival(instance, ui)) {
    updateStats(instance, ui);
    return;
  }
  updateOffRoute(instance, ui, position);
  updateBanner(instance, ui);
  updateStats(instance, ui);
}

// Current speed, straight off the fix. Nothing else in the app knows it, and a
// driver glancing down should not have to leave the map for it.
function updateSpeed(instance, ui, fix) {
  if (!ui.speed || !ui.speedValue) return;
  const metresPerSecond = fix && fix.coords ? fix.coords.speed : null;
  const kmh = Number.isFinite(metresPerSecond)
    ? Math.round(metresPerSecond * 3.6)
    : 0;
  const show = instance.navigating && kmh > 0;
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
  if (instance.watchId != null) return;
  if (!navigator.geolocation) {
    setNav(ui, {
      instruction: "This browser has no GPS access.",
      tone: "alert",
    });
    return;
  }

  instance.navigating = true;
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
  if (ui.recalc) ui.recalc.hidden = false;
  if (ui.start) {
    ui.start.textContent = "End";
    ui.start.dataset.active = "true";
  }
  setNav(ui, { instruction: "Waiting for GPS…" });
  setThen(ui, "");
  keepAwake(instance);

  instance.watchId = navigator.geolocation.watchPosition(
    (fix) => onFix(instance, ui, fix),
    (error) => onGeoError(instance, ui, error),
    GEO_OPTIONS,
  );

  // The countdown has to tick while the car is stopped, when no fixes arrive,
  // and a fix that stops arriving has to be noticed without one.
  if (instance.ticker != null) window.clearInterval(instance.ticker);
  instance.ticker = window.setInterval(() => {
    if (!instance.navigating) return;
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

  speak(instance, "Navigation started");
}

function stopNavigation(instance, ui) {
  if (instance.watchId != null) {
    navigator.geolocation.clearWatch(instance.watchId);
    instance.watchId = null;
  }
  if (instance.ticker != null) {
    window.clearInterval(instance.ticker);
    instance.ticker = null;
  }
  if (instance.recalcTimer != null) {
    window.clearTimeout(instance.recalcTimer);
    instance.recalcTimer = null;
  }
  instance.navigating = false;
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
  if (ui.start) {
    ui.start.textContent = "Start navigation";
    delete ui.start.dataset.active;
  }
  // Guidance is over: clear the card rather than leaving the last turn on
  // screen, and put the plan's own numbers back in the sheet.
  setNav(ui, {});
  setThen(ui, "");
  updateStats(instance, ui);
  if ("speechSynthesis" in window) window.speechSynthesis.cancel();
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
  drawMarkers(map, instance, payload, (stationId) => {
    setTriggerValue("stop_click", stationId);
  });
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
    }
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
    eta: root.querySelector('[data-role="eta"]'),
    etaSub: root.querySelector('[data-role="eta-sub"]'),
    speed: root.querySelector('[data-role="speed"]'),
    speedValue: root.querySelector('[data-role="speed-value"]'),
    start: root.querySelector('[data-role="start"]'),
    recalc: root.querySelector('[data-role="recalc"]'),
    recenter: root.querySelector('[data-role="recenter"]'),
    mute: root.querySelector('[data-role="mute"]'),
    sheet: root.querySelector('[data-role="sheet"]'),
    grip: root.querySelector('[data-role="sheet-grip"]'),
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
      totalKm: 0,
      totals: {},
      navigating: false,
      followCamera: true,
      watchId: null,
      wakeLock: null,
      muted: false,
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
      sheetSnap: null,
      sheetHeights: null,
      sheetSignature: null,
      // Which pane the sheet is showing. "plan" survives until a route arrives;
      // "trip" is the resting state once there is something to drive.
      sheetMode: null,
      // Set once the driver has dragged the sheet, so the plan pane's default of
      // "half" stops overriding their choice on the next paint.
      sheetTouched: false,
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
      attributionControl: { compact: true },
      // Only when the tiles come from our own extract: a public/global tileset
      // has data everywhere, so there would be nothing to constrain to.
      maxBounds: payload.tiles && payload.tiles.self_hosted
        ? EXTRACT_BOUNDS
        : undefined,
    });
    instance.map = map;

    map.on("load", () => {
      installLayers(map);
      instance.ready = true;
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
      // A rotation or a keyboard changes what a snap is worth in pixels.
      paintSheet(instance, ui, instance.sheetSnap || "peek");
    };
    if (typeof ResizeObserver !== "undefined") {
      instance.resizeObserver = new ResizeObserver(refit);
      instance.resizeObserver.observe(root);
      // The page above the map changes height when the plan form opens or closes,
      // and nothing else tells us: without this the map keeps the height it
      // computed while the form was open, leaving the bottom of the screen empty.
      instance.resizeObserver.observe(document.body);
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

    map.on("error", (event) => {
      console.warn(
        "map error",
        event && event.error ? event.error.message : event,
      );
    });

    installSheetDrag(instance, ui);

    // Icons are set here, not in the markup: they are inline SVG so the rail
    // needs no icon font, and a muted driver should see the state, not a glyph
    // that means "sound is available".
    if (ui.mute) ui.mute.innerHTML = ICON_SOUND;
    if (ui.recenter) ui.recenter.innerHTML = ICON_TARGET;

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
        if (instance.navigating) stopNavigation(instance, ui);
        else startNavigation(instance, ui);
      });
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
        if (instance.position) {
          instance.map.easeTo({
            center: [instance.position.lon, instance.position.lat],
            zoom: 14,
            duration: 500,
          });
        }
      });
    }

    if (ui.mute) {
      ui.mute.addEventListener("click", () => {
        instance.muted = !instance.muted;
        // The icon shows the state you are in, not the action available: a muted
        // rail reads as muted at a glance.
        ui.mute.innerHTML = instance.muted ? ICON_MUTED : ICON_SOUND;
        ui.mute.dataset.active = instance.muted ? "true" : "false";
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
      }
      if (ui.planUnit) {
        ui.planUnit.addEventListener("click", () => toggleEconomyUnit(instance, ui));
      }
    }

    // Back to the form without a round trip: the sheet keeps whatever Python
    // last sent, so reopening it shows the trip you are on.
    if (ui.edit) {
      ui.edit.addEventListener("click", () => {
        instance.sheetMode = "plan";
        instance.sheetDirty = false;
        instance.sheetTouched = false;
        instance.sheetSnap = "half";
        drawSheet(instance, ui, instance.payload || {});
      });
    }
  }

  // Re-measure on every render, not just on creation: a Streamlit rerun can
  // change how much page sits above the map (the plan panel collapsing after a
  // route is calculated, for instance), and that fires no resize event.
  applyHeight(root, parentElement, payload.frame_px);
  redraw(instance, ui, payload, setTriggerValue);
}
