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

let protocolReady = false;
// Marker -> popup, so a marker removed by a replan takes its card with it.
const POPUPS = new WeakMap();
// At most one card open at a time: tapping or hovering a second dot replaces
// the first rather than stacking cards on top of each other.
let activeCard = null;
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

function ensureProtocol() {
  if (protocolReady) return;
  maplibregl.addProtocol("pmtiles", new Protocol().tile);
  protocolReady = true;
}

