// ----------------------------------------------------------------------------
// The map itself: the basemap style, the sources and layers, the markers
// and the popups they open. Nothing here knows about sheets or driving.
// ----------------------------------------------------------------------------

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
// The invisible thumb target over an incident's road stretch. The painted line is
// ~5 px wide — a pointer can hit that, a thumb cannot — so taps land on this
// instead, and the visible style never has to be widened to be usable.
const INCIDENT_HIT = "mm-incident-hit";
const INCIDENT_HIT_WIDTH = 30;

let protocolReady = false;
// Marker -> popup, so a marker removed by a replan takes its card with it.
const POPUPS = new WeakMap();
// Stored per popup so a stacked card can be taken back down when the zoom
// separates its incidents again.
const CARD_HTML = new WeakMap();

// The glyphs a marker can carry. Inline SVG for the same reason the rail's icons
// are: no icon font, no second request, and `currentColor` lets the ink follow the
// fill the data chose (ADR 0032). Every path is drawn for a 24x24 box and stroked,
// except the flag's chequer, which is filled.
const MARKER_GLYPHS = {
  // A closure: the road is shut.
  closure: '<path d="M6 6l12 12"/><path d="M18 6L6 18"/>',
  // Traffic: a queue — two vehicles, offset, so it reads as "more than one".
  traffic:
    '<rect x="3" y="4.5" width="11" height="7" rx="2.6"/>' +
    '<rect x="10" y="12.5" width="11" height="7" rx="2.6"/>',
  // A crash: the hazard triangle every driver already knows.
  accident:
    '<path d="M12 4.2 20.6 19H3.4z"/><path d="M12 9.4v4.2"/>' +
    '<path d="M12 16.6h.01"/>',
  // Anything else the feeds report: a warning ring.
  hazard:
    '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.4v5.4"/>' +
    '<path d="M12 16.2h.01"/>',
  incident:
    '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.4v5.4"/>' +
    '<path d="M12 16.2h.01"/>',
  protest: '<path d="M3.5 11v2l10.5 4.8V6.2z"/><path d="M17.5 9.4a3.4 3.4 0 0 1 0 5.2"/>',
  roadworks: '<path d="M9.4 19.4h5.2L12 7z"/><path d="M6.6 19.4h10.8"/>',
  // A fuel stop: a pump, with the hose off its side.
  fuel: '<path d="M6 20V7a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v13"/>' +
    '<path d="M5 20h10"/><path d="M14 9h2.6l2 2v6.4"/>',
  // The start: a pin.
  pin: '<path d="M12 20.6s6-6 6-10.6a6 6 0 1 0-12 0c0 4.6 6 10.6 6 10.6z"/>' +
    '<circle cx="12" cy="9.8" r="2.3"/>',
  // The finish: a chequered flag, filled in alternate squares.
  flag:
    '<path d="M6.6 21V3.4"/><rect x="6.6" y="3.4" width="12" height="10"/>' +
    '<path d="M6.6 3.4h6v5h-6z" fill="currentColor" stroke="none"/>' +
    '<path d="M12.6 8.4h6v5h-6z" fill="currentColor" stroke="none"/>',
};

// Markers whose glyph follows from what they *are*, rather than from the data.
const KIND_ICON = { stop: "fuel", start: "pin", end: "flag" };
// At most one card open at a time: tapping or hovering a second dot replaces
// the first rather than stacking cards on top of each other.
let activeCard = null;
// How close two incident dots have to be, in pixels, before one tap has to serve
// both. Slightly under the incident dot's own 48 px ring: at this distance the
// rings overlap, so the top one owns every tap.
const STACK_PX = 16;
// The card's own offset above the dot, and the margin it must keep from the map's
// edge. Both are reapplied per open: a correction earned at one edge must not
// follow the card to the next dot (ADR 0030).
const CARD_OFFSET = 18;
const CARD_MARGIN = 8;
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

  // The tap target: same geometry as both stretches above, wide enough for a
  // thumb, and all but invisible. Opacity is 0.01 rather than 0 because a layer
  // that paints nothing is not always hit-tested, and "usually tappable" is the
  // bug this layer exists to fix.
  map.addLayer({
    id: INCIDENT_HIT,
    type: "line",
    source: SOURCE.incidents,
    layout: { "line-cap": "round", "line-join": "round" },
    paint: {
      "line-color": "#000000",
      "line-width": INCIDENT_HIT_WIDTH,
      "line-opacity": 0.01,
    },
  });
}

function markerElement(kind, extra, color, icon) {
  const element = document.createElement("div");
  element.className = `mm-dot mm-dot--${kind}${extra ? ` ${extra}` : ""}`;
  // Data-driven colour: incident severity arrives from Python. The ink is derived
  // from that colour, because white on the amber hazard fill is unreadable.
  if (color) {
    element.style.setProperty("--mm-dot-color", color);
    element.style.setProperty("--mm-icon-ink", inkOn(color));
  }
  // A glyph by kind (a stop is a pump, the finish is a flag) or by token from the
  // payload (an incident says which). No glyph means the plain dot stays.
  const token = icon || KIND_ICON[kind] || "";
  const glyph = token && MARKER_GLYPHS[token];
  if (glyph) {
    element.dataset.icon = token;
    const wrap = document.createElement("div");
    wrap.className = "mm-dot__glyph";
    wrap.innerHTML =
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"' +
      ' stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"' +
      ` aria-hidden="true">${glyph}</svg>`;
    element.append(wrap);
  }
  return element;
}

// MapLibre places a card at its marker with a fixed offset, which near an edge
// puts it off the map — unreadable, and (because the tip points away) unreachable.
// Measure it and shift it back inside by correcting the popup's own offset. The
// base offset is reapplied by the caller, so this is a correction, never a state.
function clampCard(map, popup) {
  if (!map || !popup || typeof popup.getElement !== "function") return;
  const element = popup.getElement();
  if (!element) return;
  const box = element.getBoundingClientRect();
  const frame = map.getContainer().getBoundingClientRect();
  let dx = 0;
  let dy = 0;
  if (box.left < frame.left + CARD_MARGIN) {
    dx = frame.left + CARD_MARGIN - box.left;
  } else if (box.right > frame.right - CARD_MARGIN) {
    dx = frame.right - CARD_MARGIN - box.right;
  }
  if (box.top < frame.top + CARD_MARGIN) {
    dy = frame.top + CARD_MARGIN - box.top;
  } else if (box.bottom > frame.bottom - CARD_MARGIN) {
    dy = frame.bottom - CARD_MARGIN - box.bottom;
  }
  if (!dx && !dy) return;
  const offset = popup.getOffset ? popup.getOffset() : { x: 0, y: CARD_OFFSET };
  popup.setOffset([offset.x + dx, offset.y + dy]);
}

// The driver's own position, drawn as an arrow rather than a circle: a white-ringed
// blue circle is exactly what a congestion incident looks like, and congestion is
// the most common incident on a busy route. Inline SVG for the same reason the rail
// uses it — no icon font, no second request.
const ME_ARROW =
  '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4"' +
  ' stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
  '<path d="M12 20V5"/><path d="M5 12l7-7 7 7"/></svg>';

function meElement() {
  const element = markerElement("me", "is-live");
  const arrow = document.createElement("div");
  arrow.className = "mm-me__arrow";
  arrow.innerHTML = ME_ARROW;
  element.append(arrow);
  return element;
}

function addPoint(map, position, kind, options) {
  const { html, extra, onTap, color, icon, clickPopup = true } = options || {};
  const element = markerElement(kind, extra, color, icon);
  const marker = new maplibregl.Marker({ element, anchor: "center" })
    .setLngLat([position.lon, position.lat])
    .addTo(map);

  if (html) {
    const popup = new maplibregl.Popup({
      offset: CARD_OFFSET,
      maxWidth: "320px",
      // Closing is done explicitly (see installIncidentTaps): a tap on an incident's
      // road stretch *is* a map click, so MapLibre's own closeOnClick would shut the
      // card on the very click that opened it.
      closeOnClick: false,
    })
      .setHTML(html);
    POPUPS.set(marker, popup);
    CARD_HTML.set(marker, html);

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
      // Back to the neutral position first: the correction the last open needed at
      // one edge must not be inherited by this one.
      if (popup.setOffset) popup.setOffset([0, CARD_OFFSET]);
      if (!popup.isOpen()) popup.addTo(map);
      clampCard(map, popup);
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

// A tap on the coloured stretch is a canvas event, so there is no marker to ask:
// the feature carries which incident it is (map_math.incidentLineCollection).
//
// The card it opens is the *dot's own popup* — same content, same anchor — so
// tapping the bubble and tapping the dot can never show different things, and the
// card never lands under the thumb that just covered it.
function installIncidentTaps(map, instance) {
  if (instance.incidentTaps) return;
  instance.incidentTaps = true;

  const incidentPopup = (index) => {
    const marker = (instance.markers.incidents || [])[index];
    return marker ? POPUPS.get(marker) : null;
  };

  map.on("click", INCIDENT_HIT, (event) => {
    const feature = event.features && event.features[0];
    if (!feature) return;
    const popup = incidentPopup(Number(feature.properties.index));
    if (!popup) return;
    if (activeCard && activeCard !== popup) activeCard.remove();
    activeCard = popup;
    popup.setLngLat([
      Number(feature.properties.lon),
      Number(feature.properties.lat),
    ]);
    if (!popup.isOpen()) popup.addTo(map);
  });

  // Dismissal is ours because closeOnClick is off: a tap that lands on the map
  // rather than on a stretch closes whatever card is open. A tap *on* the stretch
  // is left to the handler above — hence the query rather than a flag, which would
  // depend on which listener MapLibre happens to call first.
  map.on("click", (event) => {
    if (!activeCard || !activeCard.isOpen()) return;
    const hit =
      map.getLayer(INCIDENT_HIT) &&
      map.queryRenderedFeatures(event.point, { layers: [INCIDENT_HIT] });
    if (hit && hit.length) return;
    activeCard.remove();
  });

  // A pointer device gets the same affordance a dot has: somewhere to aim.
  if (HOVER_CAPABLE) {
    map.on("mouseenter", INCIDENT_HIT, () => {
      map.getCanvas().style.cursor = "pointer";
    });
    map.on("mouseleave", INCIDENT_HIT, () => {
      map.getCanvas().style.cursor = "";
    });
  }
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
          icon: incident.icon,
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

// Which incident dots share a thumb's reach at this zoom. Two incidents on one
// junction are two circles on the same pixel, and because markers paint in
// insertion order the top one owns every tap — the lower one is not merely hard to
// hit, it is unreachable. "The same pixel" is a property of the zoom, not of the
// data, so this is recomputed when the view settles rather than baked at build time.
// The arithmetic lives in map_math.stackPoints (pure, and node-tested for both
// correctness and cost): a dense city feed must not cost a comparison per pair.
function stackGroups(map, markers) {
  const placed = markers.map((marker) => {
    const point = map.project(marker.getLngLat());
    return { marker, x: point.x, y: point.y };
  });
  return stackPoints(placed, STACK_PX);
}

// The card a pile deserves: every incident in it. The driver aimed at a *place*,
// not at one of the three things a vendor reported there.
function stackedCard(group) {
  const items = group
    .map((entry) => `<div class="mm-stack">${CARD_HTML.get(entry.marker) || ""}</div>`)
    .join("");
  return `<strong>${group.length} incidents here</strong>${items}`;
}

// Badges for piles, and the combined card on top of each one. Called after a draw
// and whenever the view settles, because zoom is what decides a pile.
function refreshStacks(map, instance) {
  const markers = (instance.markers && instance.markers.incidents) || [];
  if (!map || !markers.length) return;
  for (const group of stackGroups(map, markers)) {
    for (const entry of group) {
      const element = entry.marker.getElement();
      if (group.length > 1) element.dataset.count = String(group.length);
      else delete element.dataset.count;
    }
    // The last marker added is the one painted on top, so it is the one a tap
    // reaches: it carries the list.
    const top = group[group.length - 1];
    const popup = POPUPS.get(top.marker);
    if (!popup) continue;
    popup.setHTML(
      group.length > 1 ? stackedCard(group) : CARD_HTML.get(top.marker) || "",
    );
  }
}

function ensureProtocol() {
  if (protocolReady) return;
  maplibregl.addProtocol("pmtiles", new Protocol().tile);
  protocolReady = true;
}

