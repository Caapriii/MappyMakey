/**
 * Pure navigation maths for the island: no DOM, no MapLibre, no Streamlit.
 *
 * Kept separate so it can be unit-tested with `node --test` — there is no browser
 * here, and off-route detection is the one piece of client logic where a bug costs
 * a wrong turn. map_view.py prepends this file to map_component.js, so both share a
 * module scope and `export` is inert at runtime.
 *
 * Order matters: everything below `toRadians` uses it.
 */

/**
 * The nearest marked thing still ahead on the line, or null.
 *
 * "Ahead" is strict: a stop the car has already passed is behind it, and naming it
 * would be a wrong instruction rather than a stale one. `km` is how far along the
 * route the driver is; each candidate carries the `km` it sits at.
 *
 * Ties go to the earlier point, which is the one that arrives first.
 */
export function nextPointAhead(points, km) {
  let best = null;
  for (const point of points || []) {
    const ahead = Number(point.km) - Number(km);
    if (!(ahead > 0)) continue;
    if (!best || ahead < best.ahead) best = { ...point, ahead };
  }
  return best;
}

/**
 * A position as the text the planner reads back: "lat, lon".
 *
 * This is how the sheet sends "start from where I am" — the one shape a router
 * can take without a geocode round trip or a street address. Fixed decimals keep
 * the payload stable, so the same fix is never two different strings.
 */
export function coordinateText(point) {
  if (!point) return "";
  const lat = Number(point.lat);
  const lon = Number(point.lon);
  if (!Number.isFinite(lat) || !Number.isFinite(lon)) return "";
  return `${lat.toFixed(5)}, ${lon.toFixed(5)}`;
}

/**
 * The reverse: a place string that is really a position, or null.
 *
 * Anything else is a place name. The bounds check is what stops a typo like
 * "100, 28" from becoming a trip that starts in space — the failure a driver
 * would not see until the route came back on the wrong continent.
 */
export function parseCoordinateText(text) {
  const match = /^\s*(-?\d{1,3}(?:\.\d+)?)\s*,\s*(-?\d{1,3}(?:\.\d+)?)\s*$/.exec(
    String(text == null ? "" : text),
  );
  if (!match) return null;
  const lat = Number(match[1]);
  const lon = Number(match[2]);
  if (Math.abs(lat) > 90 || Math.abs(lon) > 180) return null;
  return { lat, lon };
}

export function toRadians(value) {
  return (value * Math.PI) / 180;
}

export function haversineKm(a, b) {
  const earthRadius = 6371.0088;
  // a and b are GeoJSON [lon, lat], like every coordinate in the island. Reading
  // index 0 as latitude here swapped the axes in every distance the client
  // computed: ~12 % short north-south, ~11 % long east-west at SA latitudes.
  const deltaLon = toRadians(b[0] - a[0]);
  const deltaLat = toRadians(b[1] - a[1]);
  const h =
    Math.sin(deltaLat / 2) ** 2 +
    Math.cos(toRadians(a[1])) *
      Math.cos(toRadians(b[1])) *
      Math.sin(deltaLon / 2) ** 2;
  return 2 * earthRadius * Math.asin(Math.min(1, Math.sqrt(h)));
}

// Shared metric: degrees, with longitude scaled so a degree of it is worth what
// it is at this latitude. The global scan and the windowed one must measure the
// same way, or "is this window where the driver is?" would mean nothing.
function flatDistanceSq(coordinates, index, position, cos) {
  const deltaLon = (coordinates[index][0] - position.lon) * cos;
  const deltaLat = coordinates[index][1] - position.lat;
  return deltaLon * deltaLon + deltaLat * deltaLat;
}

// Which bit of the route am I on? Nearest-vertex lookup over the geometry.
export function nearestIndex(coordinates, position) {
  const cos = Math.cos(toRadians(position.lat));
  let bestIndex = 0;
  let bestDistance = Infinity;
  for (let index = 0; index < coordinates.length; index += 1) {
    const distance = flatDistanceSq(coordinates, index, position, cos);
    if (distance < bestDistance) {
      bestDistance = distance;
      bestIndex = index;
    }
  }
  return bestIndex;
}

// Which span of the manoeuvre table the fix is inside, or -1 once the last one
// is behind it.
//
// A span's `instruction` describes the manoeuvre at its *start*, so being inside
// span i means the driver has already performed that instruction. The banner
// therefore wants `nextTurn`; this is the primitive underneath it.
export function currentStepIndex(steps, index) {
  for (let position = 0; position < steps.length; position += 1) {
    if (steps[position].end > index) return position;
  }
  return -1;
}

/**
 * The manoeuvre the driver is approaching, and what to call it.
 *
 * Every provider attaches its sentence to the manoeuvre at the step's *start*:
 * TomTom's `message`, ORS's `instruction`, Geoapify's step text. So while a
 * driver is inside span i, the turn ahead sits at `steps[i].end` and is described
 * by `steps[i + 1]`.
 *
 * Reading `steps[i]` instead — which is what this replaced — announced the turn
 * the driver had just taken, at the distance to the next one: the right distance
 * attached to the wrong turn, so a driver was told to "turn left onto the R513"
 * at the point where the road actually required a right turn onto the N2.
 *
 * `arrive` is true when that boundary is the end of the route: there is no
 * manoeuvre there, only the destination. Returns null once the last span is
 * behind the fix, which is arrival.
 */
export function nextTurn(steps, index) {
  const position = currentStepIndex(steps, index);
  if (position === -1) return null;
  const step = steps[position];
  const following = steps[position + 1] || null;
  return {
    at: step.end,
    instruction: (following && following.instruction) || "",
    name: (following && following.name) || "",
    arrive: !following,
  };
}

/**
 * The banner's words for a manoeuvre: the router's own sentence when it has one,
 * else the road name, else something honest.
 *
 * Geoapify publishes no road names and puts the whole sentence in `name`, so its
 * sentence must not be prefixed with "Continue on".
 */
export function turnSentence(turn) {
  if (!turn) return "";
  // The router's sentence ends in a full stop, which reads as a typo once it is
  // quoted inside a banner line ("In 300 m · Turn right onto the N1.").
  const instruction = String(turn.instruction || "").trim().replace(/\.$/, "");
  if (instruction) return instruction;
  return String(turn.name || "").trim() || "Continue";
}

// The same manoeuvre, phrased to be heard rather than read.
export function turnSpeech(turn) {
  if (!turn) return "";
  const instruction = String(turn.instruction || "").trim();
  if (instruction) return instruction;
  const name = String(turn.name || "").trim();
  if (!name) return "Continue";
  const readsLikeASentence = name.split(/\s+/).length > 2 || /\.$/.test(name);
  return readsLikeASentence ? name : `Continue on ${name}`;
}

/**
 * Which arrow to draw for a manoeuvre.
 *
 * Taken from the sentence rather than from `maneuver`: that field is a vendor
 * token (TomTom sends words, ORS sends numeric types, Geoapify sends nothing), so
 * it is not something a shared client can switch on. The words are always
 * English because that is what every provider's instruction text is.
 *
 * Ordered from most to least specific — "keep right" must not fall through to
 * the "right" rule, and a roundabout contains the word "turn" in most sentences.
 */
export function turnGlyph(turn) {
  if (!turn) return "straight";
  if (turn.arrive) return "arrive";
  const text = `${turn.instruction || ""} ${turn.name || ""}`.toLowerCase();
  if (/roundabout|rotary|traffic circle|exit \d/.test(text)) return "roundabout";
  if (/u-?turn|turn around|make a u/.test(text)) return "uturn";
  if (/(slight|bear|keep|stay) (left|right)|keep (left|right)/.test(text)) {
    return /right/.test(text) ? "slight-right" : "slight-left";
  }
  if (/sharp (left|hard left)/.test(text)) return "left";
  if (/sharp (right|hard right)/.test(text)) return "right";
  if (/left/.test(text)) return "left";
  if (/right/.test(text)) return "right";
  return "straight";
}

/**
 * The "then" line: the manoeuvre *after* the one being announced.
 *
 * Knowing the next turn is what lets a driver pick a lane now instead of after
 * the turn, which is the whole reason a navigation screen shows two of them.
 */
export function thenLine(turn, km) {
  if (!turn) return "";
  const distance = formatDistance(km);
  if (turn.arrive) return `Then ${distance} to your destination`;
  return `Then ${distance} · ${turnSentence(turn)}`;
}

// Distance between two route indices, from the cumulative array the client
// already holds. Used for the "then" line, which spans a whole manoeuvre.
export function distanceBetweenKm(cumulative, fromIndex, toIndex) {
  if (!Array.isArray(cumulative) || cumulative.length < 2) return 0;
  const last = cumulative.length - 1;
  const from = Math.max(0, Math.min(fromIndex, last));
  const to = Math.max(0, Math.min(toIndex, last));
  return Math.max(0, cumulative[to] - cumulative[from]);
}

// Perpendicular distance from a fix to one route segment, in km, using a local
// equirectangular projection centred on the fix. TomTom geometry lands a point
// roughly every 160 m, so measuring to the nearest *vertex* would report up to
// 80 m of error on a dead-straight road and produce phantom "off route" hits.
export function segmentDistanceKm(a, b, position) {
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

export function distanceToRouteKm(coordinates, position) {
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

// How far the window looks, and when it stops trusting itself.
//
// The window is what keeps the fix on the stretch the driver is actually on: a
// route that reuses its own geometry — an out-and-back, a fuel detour that
// doubles back, the return carriageway of a dual road — makes a global nearest
// scan ambiguous, and it resolves ties to the *earlier* pass. Tracking progress
// and looking 40 km ahead of the last fix (and 5 km behind, so a U-turn is still
// followable) resolves it to the right one.
const TRACK_AHEAD_KM = 40;
const TRACK_BACK_KM = 5;
// A window that is more than a kilometre from the fix is not where the driver
// is: a jumped fix, navigation started mid-route, or a genuine detour. Fall back
// to the whole line rather than insisting on the wrong stretch.
const TRACK_REANCHOR_KM = 1;
// Bounds the scan on a pathological geometry, whatever the cumulative distances
// say. 4000 points is tens of kilometres of road.
const TRACK_MAX_POINTS = 4000;

/**
 * Where the driver is along the route, given where they were a moment ago.
 *
 * `previous` is null on the first fix (or after a replan), which is the only
 * time a full scan is the right answer. `cumulative` is the same array
 * `cumulativeKm` produces — passing it is what lets the window be measured in
 * kilometres rather than in points, whose spacing varies by provider.
 */
export function trackIndex(
  coordinates,
  cumulative,
  position,
  previous,
  options = {},
) {
  const total = Array.isArray(coordinates) ? coordinates.length : 0;
  if (!total) return 0;
  const cum =
    Array.isArray(cumulative) && cumulative.length === total ? cumulative : null;
  if (
    !cum ||
    !Number.isInteger(previous) ||
    previous < 0 ||
    previous >= total
  ) {
    return nearestIndex(coordinates, position);
  }

  const aheadKm = options.aheadKm ?? TRACK_AHEAD_KM;
  const backKm = options.backKm ?? TRACK_BACK_KM;
  const reanchorKm = options.reanchorKm ?? TRACK_REANCHOR_KM;
  const maxPoints = options.maxPoints ?? TRACK_MAX_POINTS;

  let low = previous;
  while (
    low > 0 &&
    previous - low < maxPoints &&
    cum[previous] - cum[low - 1] <= backKm
  ) {
    low -= 1;
  }

  let high = previous;
  while (
    high < total - 1 &&
    high - previous < maxPoints &&
    cum[high + 1] - cum[previous] <= aheadKm
  ) {
    high += 1;
  }

  const cos = Math.cos(toRadians(position.lat));
  let bestIndex = previous;
  let bestDistance = Infinity;
  for (let index = low; index <= high; index += 1) {
    const distance = flatDistanceSq(coordinates, index, position, cos);
    if (distance < bestDistance) {
      bestDistance = distance;
      bestIndex = index;
    }
  }

  // sqrt of the scaled degrees, in km: 1 degree of latitude is 111.32 km.
  if (Math.sqrt(bestDistance) * 111.32 > reanchorKm) {
    return nearestIndex(coordinates, position);
  }
  return bestIndex;
}
// Enough to notice that the route itself changed underneath us, which is how a
// finished recalculation is recognised without Python having to say so.
export function routeSignature(line) {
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

/**
 * Distance from the fix to a route index, measured along the line.
 *
 * The fix sits between two vertices, and `fromIndex` is the *nearest* one, so it
 * may be behind the driver. Summing from the fix to `fromIndex` first would
 * therefore walk backwards and overstate the distance to the next manoeuvre by up
 * to half a vertex spacing — which is what made "In 300 m" unreachable on a
 * 160 m-spaced TomTom line: the figure could never fall below one spacing.
 *
 * So: straight to the next vertex, then along the cumulative distances after it.
 */
export function distanceAheadKm(
  coordinates,
  cumulative,
  position,
  fromIndex,
  toIndex,
) {
  if (toIndex == null || !coordinates || coordinates.length < 2) return 0;
  const target = Math.min(toIndex, coordinates.length - 1);
  const next = Math.min(fromIndex + 1, target);
  const head = haversineKm([position.lon, position.lat], coordinates[next]);
  const cum =
    Array.isArray(cumulative) && cumulative.length === coordinates.length
      ? cumulative
      : null;
  const tail = cum ? Math.max(0, cum[target] - cum[next]) : 0;
  return Math.max(0, head + tail);
}

export function formatDuration(hours) {
  const totalMinutes = Math.round(hours * 60);
  const h = Math.floor(totalMinutes / 60);
  const m = totalMinutes % 60;
  if (h <= 0) return `${m} min`;
  return m ? `${h} h ${m} min` : `${h} h`;
}

/**
 * A distance to a manoeuvre, the way a navigation banner states it.
 *
 * Under a kilometre the unit is metres, because "0.3 km" is not a distance a
 * driver can act on. Rounded to 10 m so the figure does not flicker, and never
 * rounded up into a "1000 m" that should have been a kilometre.
 */
export function formatDistance(km) {
  if (!Number.isFinite(km) || km <= 0) return "0 m";
  if (km < 1) {
    const metres = Math.max(10, Math.round((km * 1000) / 10) * 10);
    return metres < 1000 ? `${metres} m` : "1.0 km";
  }
  if (km < 10) return `${km.toFixed(1)} km`;
  return `${Math.round(km)} km`;
}

// The same distance, spelled out: "300 m" read aloud is "three hundred em".
export function spokenDistance(km) {
  if (!Number.isFinite(km) || km <= 0) return "0 metres";
  if (km < 0.95) {
    const metres = Math.max(50, Math.round((km * 1000) / 50) * 50);
    return `${metres} metres`;
  }
  if (km < 10) return `${km.toFixed(1)} kilometres`;
  return `${Math.round(km)} kilometres`;
}

/**
 * Clock time at the end of a drive that has `hours` left.
 *
 * A driver plans around "arrive 18:42", not around "3 h 20 min to go", and the
 * two together are what make the remaining readout worth glancing at.
 */
export function arrivalClock(hours, now) {
  const base =
    now instanceof Date ? now : new Date(now == null ? Date.now() : now);
  const at = new Date(base.getTime() + Math.max(0, hours) * 3600 * 1000);
  const pad = (value) => String(value).padStart(2, "0");
  return `${pad(at.getHours())}:${pad(at.getMinutes())}`;
}

// Distance along the route for every point, computed once per route rather than
// re-summed on each fix: TomTom geometry runs to thousands of points.
export function cumulativeKm(coordinates) {
  const cumulative = [0];
  for (let index = 1; index < coordinates.length; index += 1) {
    cumulative.push(
      cumulative[index - 1] +
        haversineKm(coordinates[index - 1], coordinates[index]),
    );
  }
  return cumulative;
}

/**
 * Escape text for insertion into HTML.
 *
 * The island builds marker popups by handing markup to MapLibre's
 * `Popup.setHTML`, and almost all of that markup is escaped in Python first
 * (`incident_view`, the stop cards). This is for the parts the *client*
 * interpolates on its own — and the reason it exists is that those strings are
 * not ours: road names come from OpenStreetMap and incident labels from a
 * community feed, so "attacker-influenced" is the accurate description, not
 * "unlikely".
 */
export function escapeHtml(value) {
  // A literal map rather than a chain of replaces: one pass, no chance of
  // double-escaping the ampersands the previous step introduced.
  const ENTITIES = {
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  };
  return String(value ?? "").replace(/[&<>"']/g, (char) => ENTITIES[char]);
}

/**
 * Fuel economy in the other unit, and back.
 *
 * The app speaks km/L everywhere inside (the fuel planner, the payload's
 * distance-and-fuel maths), so `L/100km` is a *display* unit: the sheet may show
 * either, and this is the only place the two meet. 15 km/L and 6.7 L/100km are
 * the same car, and 100/value is exact in both directions — which is why the
 * canonical figure is never rounded, only what is shown.
 */
export function economyToKmPerL(value, unit) {
  const number = Number(value);
  if (!Number.isFinite(number) || number <= 0) return null;
  return unit === "L/100km" ? 100 / number : number;
}

export function economyDisplay(kmPerL, unit) {
  const number = Number(kmPerL);
  if (!Number.isFinite(number) || number <= 0) return "";
  // One decimal: the field's steps are 0.5 and 0.1, so more would be noise the
  // driver cannot act on. Toggling reads the canonical value, never this.
  return (unit === "L/100km" ? 100 / number : number).toFixed(1);
}

export function otherEconomyUnit(unit) {
  return unit === "L/100km" ? "km/L" : "L/100km";
}

// One Feature per incident that knows the road stretch it affects. Only a
// vendor incident has geometry; the community feed publishes a point, so its
// dot stays the only thing drawn for it.
//
// Each feature also carries what a *tap on the line* needs, because that tap is a
// canvas event with no marker to ask: which incident it is, where that incident's
// dot sits (the card opens there, so it never lands under the thumb), and the popup
// HTML, which is built and tested in Python.
export function incidentLineCollection(incidents) {
  const features = [];
  (incidents || []).forEach((incident, index) => {
    // A `return` rather than a `continue`: this is a callback, and `continue` is a
    // syntax error here (which the island reports as nothing working at all).
    if (!Array.isArray(incident.line) || incident.line.length < 2) return;
    features.push({
      type: "Feature",
      geometry: { type: "LineString", coordinates: incident.line },
      properties: {
        // Never null: it is fed to map["line-color"], and a null there is a
        // style error rather than a missing colour.
        color: incident.color || "#607d8b",
        solid: Boolean(incident.solid),
        magnitude: Number(incident.magnitude ?? 0),
        // Index into payload.incidents, so the line and its dot agree on which
        // incident they are.
        index,
        lat: Number(incident.lat),
        lon: Number(incident.lon),
        html: String(incident.html || ""),
        label: String(incident.label || ""),
      },
    });
  });

  return { type: "FeatureCollection", features };
}

/**
 * Which ink a filled marker needs: black or white.
 *
 * Marker colours come from Python, and a glyph drawn in white on the amber hazard
 * fill measures about 2:1 — unreadable — while the same glyph on the closure red is
 * fine. 0.179 is the relative-luminance crossover where 4.5:1 against white meets
 * 4.5:1 against black, so one threshold serves every future colour (ADR 0032).
 */
export function inkOn(color) {
  const hex = String(color || "").trim().replace(/^#/, "");
  if (!/^[0-9a-fA-F]{6}$/.test(hex)) return "#ffffff";
  const channel = (pair) => {
    const unit = parseInt(pair, 16) / 255;
    return unit <= 0.03928 ? unit / 12.92 : ((unit + 0.055) / 1.055) ** 2.4;
  };
  const luminance =
    0.2126 * channel(hex.slice(0, 2)) +
    0.7152 * channel(hex.slice(2, 4)) +
    0.0722 * channel(hex.slice(4, 6));
  return luminance > 0.179 ? "#0b1320" : "#ffffff";
}

/**
 * Group points that share a thumb's reach on screen.
 *
 * Two incidents on one junction project to the same pixel, and markers paint in
 * insertion order, so whichever was added last owns every tap — the ones under it
 * are unreachable, not merely hard to hit (ADR 0028). This is the grouping, kept
 * here because it is pure arithmetic and because it has to stay cheap.
 *
 * Expected O(n): points are bucketed into cells one `radiusPx` wide, and each point
 * only compares against the nine cells around it, so a dense city feed costs a
 * fixed amount per incident instead of a comparison against every other one.
 *
 * Single-linkage on purpose: A-B-C where A is near B and B near C puts all three in
 * one group even when A and C are further apart than the radius. That is what a
 * pile looks like to a thumb, and splitting it would need a distance a caller
 * cannot know.
 *
 * Points carry whatever the caller needs (a marker, an id); `x`/`y` are the only
 * fields read, and everything is returned in the groups untouched. A point with no
 * finite `x`/`y` gets a group of its own rather than being dropped.
 */
export function stackPoints(points, radiusPx = 16) {
  const measured = Math.max(1, Number(radiusPx) || 16);
  const radiusSq = measured * measured;
  const buckets = new Map();
  const groups = [];

  for (const point of points || []) {
    const x = Number(point.x);
    const y = Number(point.y);
    if (!Number.isFinite(x) || !Number.isFinite(y)) {
      groups.push([point]);
      continue;
    }
    const cellX = Math.floor(x / measured);
    const cellY = Math.floor(y / measured);
    let group = null;
    for (let dx = -1; dx <= 1 && !group; dx += 1) {
      for (let dy = -1; dy <= 1 && !group; dy += 1) {
        const bucket = buckets.get(`${cellX + dx},${cellY + dy}`);
        if (!bucket) continue;
        for (const other of bucket) {
          const offX = x - other.x;
          const offY = y - other.y;
          if (offX * offX + offY * offY <= radiusSq) {
            group = other.group;
            break;
          }
        }
      }
    }
    if (group) {
      group.push(point);
    } else {
      group = [point];
      groups.push(group);
    }
    const key = `${cellX},${cellY}`;
    const bucket = buckets.get(key);
    if (bucket) bucket.push({ x, y, group });
    else buckets.set(key, [{ x, y, group }]);
  }
  return groups;
}

// Move one item to a new position, without mutating the input.
//
// The reorder case this exists for is the driver's stop list, where order is the
// whole meaning: moving the third stop above the first is a different trip, and it
// has to come out of the drag identically to how it went in. `to` is the index the
// item ends up at *after* removal, which is what a drop between two rows means.
export function moveItem(items, from, to) {
  const list = [...items];
  if (from < 0 || from >= list.length) return list;
  const target = Math.max(0, Math.min(list.length - 1, Math.trunc(to)));
  if (target === from) return list;
  const [moved] = list.splice(from, 1);
  list.splice(target, 0, moved);
  return list;
}

