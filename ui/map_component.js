// MapLibre island for MappyMakey: the trip map plus the follow view.
//
// Runs inside an st.components.v2 component, which Streamlit mounts in the app
// DOM without a sandbox, so the Map instance lives in module scope and
// survives script reruns. That is the whole reason this replaced folium:
// st_folium rebuilt the map from server HTML on every interaction, which can
// never follow a GPS dot.

// MapLibre's dist is CDN-ready: no bare specifiers, worker shipped alongside.
import * as maplibregl from "https://unpkg.com/maplibre-gl@6.20.0/dist/maplibre-gl.mjs";
// pmtiles imports "fflate" as a bare specifier, which browsers cannot resolve;
// esm.sh rewrites those to absolute URLs.
import { Protocol } from "https://esm.sh/pmtiles@4.5.0";
import { layers, namedFlavor } from "https://esm.sh/@protomaps/basemaps@5.7.2";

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
};
const ROUTE_COLOR = "#4ea1ff";
const ROUTE_GREY = "#8b95a5";

// Hover cards are a pointer-device affordance; touch devices keep tap-to-open.
const HOVER_CAPABLE =
  typeof window.matchMedia === "function" &&
  window.matchMedia("(hover: hover) and (pointer: fine)").matches;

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

let protocolReady = false;
const instances = new WeakMap();
// The most recently mounted island, so an orphaned one can be shut down rather
// than left watching GPS and drawing into a detached map.
let primary = null;

function buildStyle(tiles) {
  const config = tiles || {};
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
    layers: layers("basemap", namedFlavor("dark"), { lang: "en" }),
  };
}

function emptyCollection() {
  return { type: "FeatureCollection", features: [] };
}

// The component's wrapper height is authoritative when it has one; otherwise
// fall back to a share of the viewport. Without an explicit pixel height the
// canvas collapses to its `min-height`, which is what happened on first run.
function applyHeight(root, parentElement) {
  const host = parentElement && parentElement.host ? parentElement.host : null;
  const hostHeight = host ? host.clientHeight : 0;
  const fallback = Math.max(
    340,
    Math.min(Math.round(window.innerHeight * 0.6), 640),
  );
  const height = hostHeight > 120 ? hostHeight : fallback;
  const next = `${height}px`;
  if (root.style.height !== next) root.style.height = next;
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
    // Stops set clickPopup: false. Their tap selects the stop, which reruns the
    // script and rebuilds the markers — a click popup would open and vanish.
    if (clickPopup) marker.setPopup(popup);

    // folium showed these on hover, so match that — but only on devices that
    // actually hover. On touch, a synthesized mouseenter would open the popup
    // and the tap would toggle it straight back closed.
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
        if (!popup.isOpen()) popup.addTo(map);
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
  for (const marker of list) marker.remove();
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
          html: failure.limit.label
            ? `<strong>${failure.limit.label}</strong>`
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
    map.fitBounds(focus.bounds, {
      padding: { top: 48, bottom: 120, left: 32, right: 32 },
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

function toRadians(value) {
  return (value * Math.PI) / 180;
}

function haversineKm(a, b) {
  const earthRadius = 6371.0088;
  const deltaLat = toRadians(b[1] - a[1]);
  const deltaLon = toRadians(b[0] - a[0]);
  const h =
    Math.sin(deltaLat / 2) ** 2 +
    Math.cos(toRadians(a[1])) *
      Math.cos(toRadians(b[1])) *
      Math.sin(deltaLon / 2) ** 2;
  return 2 * earthRadius * Math.asin(Math.min(1, Math.sqrt(h)));
}

// Which bit of the route am I on? Nearest-vertex lookup over the geometry,
// scaled by cos(latitude) so a degree of longitude is not overweighted.
function nearestIndex(coordinates, position) {
  let bestIndex = 0;
  let bestDistance = Infinity;
  const cos = Math.cos(toRadians(position.lat));
  for (let index = 0; index < coordinates.length; index += 1) {
    const lon = coordinates[index][0];
    const lat = coordinates[index][1];
    const deltaLon = (lon - position.lon) * cos;
    const deltaLat = lat - position.lat;
    const distance = deltaLon * deltaLon + deltaLat * deltaLat;
    if (distance < bestDistance) {
      bestDistance = distance;
      bestIndex = index;
    }
  }
  return bestIndex;
}

function stepAhead(steps, index) {
  for (const step of steps) {
    if (step.end > index) return step;
  }
  return null;
}

// Perpendicular distance from a fix to one route segment, in km, using a local
// equirectangular projection centred on the fix. TomTom geometry lands a point
// roughly every 160 m, so measuring to the nearest *vertex* would report up to
// 80 m of error on a dead-straight road and produce phantom "off route" hits.
function segmentDistanceKm(a, b, position) {
  const cos = Math.cos(toRadians(position.lat));
  const ax = (a[0] - position.lon) * cos;
  const ay = a[1] - position.lat;
  const bx = (b[0] - position.lon) * cos;
  const by = b[1] - position.lat;
  const dx = bx - ax;
  const dy = by - ay;
  const lengthSq = dx * dx + dy * dy;
  let t = 0;
  if (lengthSq > 0) {
    t = -(ax * dx + ay * dy) / lengthSq;
    t = Math.max(0, Math.min(1, t));
  }
  const x = ax + t * dx;
  const y = ay + t * dy;
  return Math.sqrt(x * x + y * y) * 111.32;
}

function distanceToRouteKm(coordinates, position) {
  if (!coordinates || coordinates.length === 0) return 0;
  if (coordinates.length === 1) {
    return haversineKm(coordinates[0], [position.lon, position.lat]);
  }
  let best = Infinity;
  for (let index = 1; index < coordinates.length; index += 1) {
    const km = segmentDistanceKm(
      coordinates[index - 1],
      coordinates[index],
      position,
    );
    if (km < best) best = km;
  }
  return best;
}

// Enough to notice that the route itself changed underneath us, which is how a
// finished recalculation is recognised without Python having to say so.
function routeSignature(line) {
  const coordinates =
    (line && line.geometry && line.geometry.coordinates) || [];
  if (!coordinates.length) return "empty";
  const first = coordinates[0];
  const last = coordinates[coordinates.length - 1];
  return [
    coordinates.length,
    first[0],
    first[1],
    last[0],
    last[1],
  ].join(":");
}

function remainingKm(coordinates, fromIndex, toIndex, position) {
  if (toIndex == null || coordinates.length < 2) return 0;
  const limit = Math.min(toIndex, coordinates.length - 1);
  let total = 0;
  let previous = [position.lon, position.lat];
  for (let index = fromIndex; index <= limit; index += 1) {
    total += haversineKm(previous, coordinates[index]);
    previous = coordinates[index];
  }
  return total;
}

function formatKm(km) {
  return km >= 10 ? `${Math.round(km)} km` : `${km.toFixed(1)} km`;
}

function formatDuration(hours) {
  const totalMinutes = Math.round(hours * 60);
  const h = Math.floor(totalMinutes / 60);
  const m = totalMinutes % 60;
  if (h <= 0) return `${m} min`;
  return m ? `${h} h ${m} min` : `${h} h`;
}

// Distance along the route for every point, computed once per route rather than
// re-summed on each fix: TomTom geometry runs to thousands of points.
function cumulativeKm(coordinates) {
  const cumulative = [0];
  for (let index = 1; index < coordinates.length; index += 1) {
    cumulative.push(
      cumulative[index - 1] +
        haversineKm(coordinates[index - 1], coordinates[index]),
    );
  }
  return cumulative;
}

function speak(instance, text) {
  if (instance.muted || !text) return;
  if (!("speechSynthesis" in window)) return;
  try {
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = "en-ZA";
    window.speechSynthesis.speak(utterance);
  } catch (error) {
    /* voice guidance is best-effort */
  }
}

async function keepAwake(instance) {
  if (!("wakeLock" in navigator)) return;
  try {
    instance.wakeLock = await navigator.wakeLock.request("screen");
  } catch (error) {
    instance.wakeLock = null;
  }
}

function releaseAwake(instance) {
  if (!instance.wakeLock) return;
  instance.wakeLock.release().catch(() => {});
  instance.wakeLock = null;
}

function setBanner(ui, text, alert) {
  if (!ui.banner) return;
  ui.banner.textContent = text || "";
  ui.banner.hidden = !text;
  if (alert) ui.banner.dataset.alert = "true";
  else delete ui.banner.dataset.alert;
}

function offRouteCountdown(instance) {
  const waited = Date.now() - (instance.offRouteSince || Date.now());
  return Math.max(0, Math.ceil((OFF_ROUTE_GRACE_MS - waited) / 1000));
}

function updateBanner(instance, ui, position) {
  const coordinates = instance.coordinates || [];
  const steps = instance.steps || [];

  // Being off the route outranks every instruction, because the instruction
  // describes a road the driver is no longer on.
  if (instance.recalcPending) {
    setBanner(ui, "Recalculating from your position…", true);
    return;
  }
  if (instance.offRoute) {
    const cooling =
      Date.now() - (instance.lastRecalcAt || 0) < RECALC_COOLDOWN_MS;
    setBanner(
      ui,
      cooling
        ? "Off route · tap Recalculate"
        : `Off route · recalculating in ${offRouteCountdown(instance)}…`,
      true,
    );
    if (instance.spokenStep !== OFF_ROUTE_KEY) {
      instance.spokenStep = OFF_ROUTE_KEY;
      speak(instance, "Off route");
    }
    return;
  }

  if (coordinates.length < 2) {
    setBanner(ui, "Following your position.");
    return;
  }
  if (!steps.length) {
    setBanner(ui, "No turn-by-turn data for this route.");
    return;
  }

  const index = nearestIndex(coordinates, position);
  const step = stepAhead(steps, index);
  if (!step) {
    setBanner(ui, "Arriving at your destination.");
    return;
  }

  const km = remainingKm(coordinates, index, step.end, position);
  // The router's own sentence beats a bare road name: "Turn left onto the R513"
  // rather than "R513 · 12 km in". Older payloads have no instruction.
  const phrasing = step.instruction
    ? step.instruction.replace(/\.$/, "")
    : "";
  const label = phrasing || step.name || "Next";
  setBanner(ui, `${label} · ${formatKm(km)} in`);

  const stepKey = `${step.start}:${step.end}`;
  if (instance.spokenStep !== stepKey) {
    instance.spokenStep = stepKey;
    speak(instance, phrasing || (step.name ? `Continue on ${step.name}` : "Continue"));
  }
}

// How much of the trip is left. One array lookup per fix instead of a fresh
// sum over thousands of points.
function updateRemaining(instance, ui, position) {
  if (!ui.remaining) return;
  if (!instance.navigating || (instance.cum || []).length < 2) {
    ui.remaining.hidden = true;
    return;
  }
  const index = nearestIndex(instance.coordinates, position);
  const doneKm = instance.cum[index] || 0;
  const totalKm = instance.totalKm || 0;
  const leftKm = Math.max(0, totalKm - doneKm);
  const totalH = (instance.totals && instance.totals.duration_h) || 0;
  const fraction = totalKm > 0 ? Math.min(1, doneKm / totalKm) : 0;
  const parts = [formatKm(leftKm)];
  // The router's own duration, scaled by how much of the line is behind us.
  // A jam ahead makes that optimistic; it is not a live re-estimate.
  const leftH = totalH * (1 - fraction);
  if (leftH >= 0.02) parts.push(formatDuration(leftH));
  ui.remaining.textContent = `${parts.join(" · ")} to go`;
  ui.remaining.hidden = false;
}

// Off route, or not? Measured against the line rather than the nearest point,
// and only acted on once it has persisted — one bad fix in a tunnel must not
// spend a routing call.
function updateOffRoute(instance, ui, position) {
  if (!instance.navigating) return;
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
    if (ui.recalc) ui.recalc.hidden = true;
    return;
  }

  if (instance.offRouteSince == null) instance.offRouteSince = now;
  instance.offRoute = true;
  if (ui.recalc) ui.recalc.hidden = false;

  const cooled =
    now - (instance.lastRecalcAt || 0) >= RECALC_COOLDOWN_MS;
  if (now - instance.offRouteSince >= OFF_ROUTE_GRACE_MS && cooled) {
    requestRecalc(instance, ui, "auto");
  }
}

function requestRecalc(instance, ui, reason) {
  if (!instance.position || instance.recalcPending) return;
  instance.recalcPending = true;
  instance.lastRecalcAt = Date.now();
  instance.recalcSeq += 1;
  setBanner(ui, "Recalculating from your position…", true);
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
    setBanner(ui, "Could not recalculate · tap Recalculate", true);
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

  updateOffRoute(instance, ui, position);
  updateBanner(instance, ui, position);
  updateRemaining(instance, ui, position);
}

function startNavigation(instance, ui) {
  if (instance.watchId != null) return;
  if (!navigator.geolocation) {
    setBanner(ui, "This browser has no GPS access.");
    return;
  }

  instance.navigating = true;
  instance.followCamera = true;
  instance.spokenStep = null;
  instance.offRoute = false;
  instance.offRouteSince = null;
  instance.offRouteKm = 0;
  instance.recalcPending = false;
  instance.lastRecalcAt = 0;
  if (ui.recalc) ui.recalc.hidden = true;
  if (ui.start) {
    ui.start.textContent = "Stop";
    ui.start.dataset.active = "true";
  }
  setBanner(ui, "Waiting for GPS…");
  keepAwake(instance);

  instance.watchId = navigator.geolocation.watchPosition(
    (fix) => onFix(instance, ui, fix),
    (error) => setBanner(ui, `GPS unavailable: ${error.message}`),
    GEO_OPTIONS,
  );

  // The countdown has to tick while the car is stopped, when no fixes arrive.
  if (instance.ticker != null) window.clearInterval(instance.ticker);
  instance.ticker = window.setInterval(() => {
    if (!instance.position) return;
    if (instance.offRoute || instance.recalcPending) {
      updateBanner(instance, ui, instance.position);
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
  if (ui.recalc) ui.recalc.hidden = true;
  if (ui.remaining) ui.remaining.hidden = true;
  releaseAwake(instance);
  if (ui.start) {
    ui.start.textContent = "Start";
    delete ui.start.dataset.active;
  }
  setBanner(ui, "");
  if ("speechSynthesis" in window) window.speechSynthesis.cancel();
}

function redraw(instance, ui, payload, setTriggerValue) {
  if (!instance.ready) {
    instance.pending = payload;
    return;
  }
  const map = instance.map;
  drawRoute(map, payload);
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
    if (instance.recalcTimer != null) {
      window.clearTimeout(instance.recalcTimer);
      instance.recalcTimer = null;
    }
    if (ui.recalc) ui.recalc.hidden = true;
    // While parked no fix arrives to flush the "recalculating" banner, so the
    // new route has to speak for itself.
    if (instance.navigating && instance.position) {
      updateBanner(instance, ui, instance.position);
      updateRemaining(instance, ui, instance.position);
    }
  }

  if (ui.start) ui.start.hidden = instance.coordinates.length < 2;
}

export default function (component) {
  const { data, parentElement, setTriggerValue } = component;
  const root = parentElement.querySelector(".mm-map");
  if (!root) return;

  const canvas = root.querySelector(".mm-map__canvas");
  const ui = {
    banner: root.querySelector('[data-role="banner"]'),
    remaining: root.querySelector('[data-role="remaining"]'),
    start: root.querySelector('[data-role="start"]'),
    recalc: root.querySelector('[data-role="recalc"]'),
    recenter: root.querySelector('[data-role="recenter"]'),
    mute: root.querySelector('[data-role="mute"]'),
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
      ticker: null,
    };
    instances.set(root, instance);
    instance.setTriggerValue = setTriggerValue;
    instance.root = root;
    instance.ui = ui;
    // Streamlit keeps a component's DOM node across reruns, which is what lets
    // the Map and the GPS watch survive. If that ever stops being true, tear the
    // orphan down instead of leaving it driving a map nobody can see.
    if (primary && primary !== instance && !primary.root.isConnected) {
      stopNavigation(primary, primary.ui);
      if (primary.map) primary.map.remove();
    }
    primary = instance;
    ensureProtocol();
    applyHeight(root, parentElement);

    const map = new maplibregl.Map({
      container: canvas,
      style: buildStyle(payload.tiles),
      center: [24.5, -29.0],
      zoom: 5,
      attributionControl: { compact: true },
    });
    instance.map = map;

    map.on("load", () => {
      installLayers(map);
      instance.ready = true;
      redraw(instance, ui, instance.pending || payload, setTriggerValue);
    });

    // Streamlit sizes the component after mount and phones rotate: without
    // this the canvas keeps its first dimensions and looks cropped.
    const refit = () => {
      applyHeight(root, parentElement);
      map.resize();
    };
    if (typeof ResizeObserver !== "undefined") {
      instance.resizeObserver = new ResizeObserver(refit);
      instance.resizeObserver.observe(root);
    }
    window.addEventListener("resize", refit);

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
        ui.mute.textContent = instance.muted ? "🔇" : "🔊";
        if (instance.muted && "speechSynthesis" in window) {
          window.speechSynthesis.cancel();
        }
      });
    }
  }

  redraw(instance, ui, payload, setTriggerValue);
}




