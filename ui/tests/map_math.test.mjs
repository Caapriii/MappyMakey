// Pure maths for the island. Node's built-in runner, no dependencies:
//   node --test ui/tests
//
// The point of this file is `segmentDistanceKm` and `cumulativeKm`: they drive
// off-route detection and the remaining-distance readout, and a bug there costs
// a wrong turn rather than a cosmetic glitch.

import assert from "node:assert/strict";
import test from "node:test";

import {
  arrivalClock,
  coordinateText,
  cumulativeKm,
  currentStepIndex,
  distanceAheadKm,
  distanceBetweenKm,
  distanceToRouteKm,
  escapeHtml,
  formatDistance,
  formatDuration,
  economyDisplay,
  economyToKmPerL,
  haversineKm,
  incidentLineCollection,
  inkOn,
  moveItem,
  nearestIndex,
  nextPointAhead,
  nextTurn,
  parseCoordinateText,
  routeSignature,
  segmentDistanceKm,
  spokenDistance,
  stackPoints,
  thenLine,
  trackIndex,
  turnGlyph,
  turnSentence,
  turnSpeech,
} from "../map_math.js";

const close = (actual, expected, tolerance = 0.01) =>
  assert.ok(
    Math.abs(actual - expected) <= tolerance,
    `expected ${actual} to be within ${tolerance} of ${expected}`,
  );

test("a degree is about 111 km, along either axis at the equator", () => {
  // Coordinates are [lon, lat] everywhere in the island.
  close(haversineKm([0, 0], [0, 1]), 111.19);
  close(haversineKm([0, 0], [1, 0]), 111.19);
  // Same difference at South African latitudes: a meridian is still 111 km, a
  // parallel is not.
  close(haversineKm([28, -26], [28, -27]), 111.19);
  close(haversineKm([28, -26], [29, -26]), 111.19 * Math.cos((26 * Math.PI) / 180));
});

test("the same point is zero distance", () => {
  assert.equal(haversineKm([-26.1, 28.2], [-26.1, 28.2]), 0);
});

test("distance to a segment is perpendicular, not to the nearest vertex", () => {
  // A dead-straight equator segment, with a fix 0.001° north of its middle.
  // Nearest-vertex would say ~55 km; the perpendicular answer is ~111 m.
  close(segmentDistanceKm([0, 0], [1, 0], { lon: 0.5, lat: 0.001 }), 0.111, 0.01);
});

test("a fix beyond the end of a segment measures to the end", () => {
  close(segmentDistanceKm([0, 0], [1, 0], { lon: 2, lat: 0 }), 111.32, 0.05);
});

test("a degenerate segment still measures to the point", () => {
  close(segmentDistanceKm([0, 0], [0, 0], { lon: 1, lat: 0 }), 111.32, 0.05);
});

test("distance to the route is zero on the line and ignores empty input", () => {
  const line = [
    [0, 0],
    [0, 1],
    [1, 1],
  ];
  // On the first segment (lon 0, lat 0 -> 1).
  close(distanceToRouteKm(line, { lon: 0, lat: 0.5 }), 0, 0.01);
  // Half a degree south of that segment's start.
  close(distanceToRouteKm(line, { lon: 0, lat: -0.5 }), 55.66, 0.5);
  assert.equal(distanceToRouteKm([], { lon: 1, lat: 1 }), 0);
});

test("a single-coordinate route measures to that coordinate", () => {
  close(distanceToRouteKm([[0, 0]], { lon: 1, lat: 0 }), 111.19, 0.05);
});

test("the nearest index is the closest vertex", () => {
  const line = [
    [0, 0],
    [0, 1],
    [0, 2],
  ];
  // [lon, lat]: the line runs north along lon 0.
  assert.equal(nearestIndex(line, { lon: 0.01, lat: 1.9 }), 2);
  assert.equal(nearestIndex(line, { lon: 0.05, lat: 0 }), 0);
});

// The manoeuvre table as it arrives from a router: each step's sentence
// describes the manoeuvre at its *start*, not the stretch it covers.
const STEPS = [
  {
    start: 0,
    end: 3,
    name: "Jan Smuts",
    instruction: "Head northeast on Jan Smuts",
  },
  { start: 3, end: 9, name: "N1", instruction: "Turn right onto the N1" },
  { start: 9, end: 15, name: "R513", instruction: "Turn left onto the R513" },
];

test("the current step is the first span not yet passed", () => {
  assert.equal(currentStepIndex(STEPS, 0), 0);
  assert.equal(currentStepIndex(STEPS, 2), 0);
  assert.equal(currentStepIndex(STEPS, 3), 1);
  assert.equal(currentStepIndex(STEPS, 14), 2);
  assert.equal(currentStepIndex(STEPS, 15), -1);
  assert.equal(currentStepIndex([], 0), -1);
});

test("the turn ahead is the manoeuvre at the end of the span, not its start", () => {
  // This is the bug this function exists to prevent: a driver inside the first
  // span has already performed "Head northeast on Jan Smuts", so announcing that
  // sentence while counting down to the next turn names the wrong road.
  const turn = nextTurn(STEPS, 1);

  assert.equal(turn.at, 3);
  assert.equal(turn.instruction, "Turn right onto the N1");
  assert.equal(turn.name, "N1");
  assert.equal(turn.arrive, false);
  assert.notEqual(turn.instruction, STEPS[0].instruction);
});

test("the turn ahead advances with the fix", () => {
  assert.equal(nextTurn(STEPS, 4).instruction, "Turn left onto the R513");
  assert.equal(nextTurn(STEPS, 4).at, 9);
});

test("the last span ends at the destination, not at a manoeuvre", () => {
  const turn = nextTurn(STEPS, 12);

  assert.equal(turn.at, 15);
  assert.equal(turn.arrive, true);
  assert.equal(turn.instruction, "");
});

test("past the last span there is no turn ahead", () => {
  assert.equal(nextTurn(STEPS, 15), null);
  assert.equal(nextTurn([], 0), null);
});

test("a manoeuvre reads as a banner without a full stop", () => {
  assert.equal(
    turnSentence({ instruction: "Turn right onto the N1.", name: "N1" }),
    "Turn right onto the N1",
  );
  assert.equal(turnSentence({ name: "R513" }), "R513");
  assert.equal(turnSentence({}), "Continue");
  assert.equal(turnSentence(null), "");
});

test("a manoeuvre is spoken as a sentence", () => {
  assert.equal(turnSpeech({ instruction: "Turn right onto the N1" }), "Turn right onto the N1");
  // A bare road name needs the verb the provider did not give.
  assert.equal(turnSpeech({ name: "R513" }), "Continue on R513");
  // Geoapify has no road names and puts its whole sentence in `name`.
  assert.equal(
    turnSpeech({ name: "Drive south on Paul Kruger Street/M1." }),
    "Drive south on Paul Kruger Street/M1.",
  );
  assert.equal(turnSpeech({}), "Continue");
});

test("the glyph comes from the sentence, not the vendor's token", () => {
  // `maneuver` is words on TomTom, numbers on ORS and absent on Geoapify, so the
  // only thing all three share is the instruction text.
  assert.equal(turnGlyph({ instruction: "Turn right onto the N1" }), "right");
  assert.equal(turnGlyph({ instruction: "Turn left onto the R513" }), "left");
  assert.equal(turnGlyph({ instruction: "Head north on the R101" }), "straight");
  assert.equal(turnGlyph({ instruction: "", name: "R513" }), "straight");
  assert.equal(turnGlyph({ arrive: true }), "arrive");
  assert.equal(turnGlyph(null), "straight");
});

test("keeping left or right is a gentle move, not a turn", () => {
  assert.equal(turnGlyph({ instruction: "Keep left to stay on the N1" }), "slight-left");
  assert.equal(turnGlyph({ instruction: "Bear right onto the M1" }), "slight-right");
  // "keep left" must not be read as a plain left turn.
  assert.notEqual(turnGlyph({ instruction: "Keep left to take the R101" }), "left");
});

test("a roundabout or a U-turn wins over the word turn", () => {
  assert.equal(turnGlyph({ instruction: "At the roundabout, take the 2nd exit" }), "roundabout");
  assert.equal(turnGlyph({ instruction: "Make a U-turn onto the N1" }), "uturn");
});

test("the then line names the manoeuvre after this one", () => {
  assert.equal(
    thenLine({ instruction: "Turn right onto the N1" }, 1.2),
    "Then 1.2 km · Turn right onto the N1",
  );
  assert.equal(thenLine({ arrive: true }, 6.4), "Then 6.4 km to your destination");
  assert.equal(thenLine(null, 1), "");
});

test("the gap between two manoeuvres is read off the cumulative array", () => {
  const cum = [0, 10, 25, 40];

  assert.equal(distanceBetweenKm(cum, 0, 2), 25);
  assert.equal(distanceBetweenKm(cum, 1, 3), 30);
  // Out-of-range indices clamp rather than producing NaN or a negative.
  assert.equal(distanceBetweenKm(cum, 2, 99), 15);
  assert.equal(distanceBetweenKm(cum, 5, 1), 0);
  assert.equal(distanceBetweenKm([], 0, 1), 0);
});

test("the route signature notices a different line", () => {
  const line = { geometry: { coordinates: [[0, 0], [1, 1]] } };
  assert.equal(routeSignature(line), "2:0:0:1:1");
  assert.equal(routeSignature(null), "empty");
  assert.notEqual(
    routeSignature(line),
    routeSignature({ geometry: { coordinates: [[0, 0], [1, 1], [2, 2]] } }),
  );
});

test("cumulative distance starts at zero and never decreases", () => {
  const cumulative = cumulativeKm([
    [0, 0],
    [0, 1],
    [0, 2],
  ]);

  assert.equal(cumulative.length, 3);
  assert.equal(cumulative[0], 0);
  close(cumulative[1], 111.19);
  close(cumulative[2], 222.39);
  assert.ok(cumulative[1] < cumulative[2]);
});

test("distance ahead measures from the fix, not from the vertex behind it", () => {
  const line = [
    [0, 0],
    [0, 1],
    [0, 2],
  ];
  const cum = cumulativeKm(line);
  const position = { lon: 0, lat: 0 };

  // Standing on vertex 0: one degree of line left.
  close(distanceAheadKm(line, cum, position, 0, 2), 222.39);
  // Halfway between 0 and 1, the nearest vertex is still 0 — but the distance to
  // the end is 1.5 degrees, not 2.
  const halfway = { lon: 0, lat: 0.5 };
  close(distanceAheadKm(line, cum, halfway, 0, 2), 166.79);
  // No target index means nothing to measure to.
  assert.equal(distanceAheadKm(line, cum, position, 0, null), 0);
  // Without cumulative distances the straight hop is still useful.
  close(distanceAheadKm(line, null, position, 0, 2), 111.19);
});

test("distances read the way a driver says them", () => {
  assert.equal(formatDistance(5.24), "5.2 km");
  assert.equal(formatDistance(10.4), "10 km");
  assert.equal(formatDistance(123.6), "124 km");
});

test("durations drop the hours when there are none", () => {
  assert.equal(formatDuration(0), "0 min");
  assert.equal(formatDuration(0.5), "30 min");
  assert.equal(formatDuration(1.5), "1 h 30 min");
  assert.equal(formatDuration(2), "2 h");
});

test("the next thing ahead is the nearest one still in front", () => {
  const points = [
    { km: 55.6, label: "Fuel stop", kind: "stop" },
    { km: 33.4, label: "Closure", kind: "incident" },
    { km: 90, label: "Crash", kind: "incident" },
  ];

  const next = nextPointAhead(points, 10);
  assert.equal(next.label, "Closure");
  assert.equal(next.kind, "incident");
  assert.ok(Math.abs(next.ahead - 23.4) < 1e-9);
});

test("a point the car has passed is behind it, not ahead", () => {
  const points = [
    { km: 12, label: "Closure", kind: "incident" },
    { km: 40, label: "Fuel stop", kind: "stop" },
  ];

  // At exactly km 12 the closure has been reached, so the stop is what is next —
  // naming the thing under the wheels as "3 m ahead" would be wrong.
  assert.equal(nextPointAhead(points, 12).label, "Fuel stop");
  // Nothing ahead at all: the card says nothing rather than "0 m".
  assert.equal(nextPointAhead(points, 40), null);
  assert.equal(nextPointAhead(points, 500), null);
  assert.equal(nextPointAhead([], 5), null);
  assert.equal(nextPointAhead(null, 5), null);
});

test("a position becomes text the planner can read, and back again", () => {
  const text = coordinateText({ lat: -26.2041, lon: 28.0473 });

  assert.equal(text, "-26.20410, 28.04730");
  // The round trip has to survive: the sheet sends this, Python echoes it back.
  assert.deepEqual(parseCoordinateText(text), { lat: -26.2041, lon: 28.0473 });
});

test("a place name is not a position", () => {
  // The whole point of the parse: these must keep going to the geocoder.
  for (const text of ["Sinoville", "N1, Buccleuch", "1 Main Road", "", "   "]) {
    assert.equal(parseCoordinateText(text), null, `${JSON.stringify(text)} parsed as a position`);
  }
  assert.equal(parseCoordinateText(null), null);
});

test("coordinates outside the planet are refused, not clipped", () => {
  // A typo that slipped through as a position would plan a trip from nowhere.
  assert.equal(parseCoordinateText("100, 28"), null);
  assert.equal(parseCoordinateText("-26.2, 200"), null);
  // The edges themselves are real places.
  assert.deepEqual(parseCoordinateText("90, 180"), { lat: 90, lon: 180 });
});

test("an incomplete position is not text", () => {
  assert.equal(coordinateText(null), "");
  assert.equal(coordinateText({ lat: NaN, lon: 28 }), "");
});

test("only incidents with a real road stretch become lines", () => {
  const collection = incidentLineCollection([
    { line: [[1, 2], [3, 4]], color: "#abc", solid: true, magnitude: 2 },
    { line: [[1, 2]] },
    { line: null },
    {},
  ]);

  assert.equal(collection.type, "FeatureCollection");
  assert.equal(collection.features.length, 1);
  const [feature] = collection.features;
  assert.deepEqual(feature.geometry, {
    type: "LineString",
    coordinates: [[1, 2], [3, 4]],
  });
  assert.equal(feature.properties.color, "#abc");
  assert.equal(feature.properties.solid, true);
  assert.equal(feature.properties.magnitude, 2);
});

/**
 * A tap on the coloured stretch is a *canvas* event: there is no marker to ask, so
 * the feature has to carry everything the card needs. This is the bug that made
 * closures untappable on a phone — the line had no html and no anchor at all.
 */
test("a line carries what its tap needs: which incident, where its dot is, and the card", () => {
  const incidents = [
    {
      line: [[28, -26], [28, -25.99]],
      lat: -26,
      lon: 28,
      html: "<b>Closure</b>",
      label: "closure",
    },
    // No stretch: a point incident, drawn as a dot only.
    { line: null, lat: -26.5, lon: 28, html: "<b>Point</b>" },
    {
      line: [[28, -25], [28, -24.99]],
      lat: -25,
      lon: 28,
      html: "<b>Crash</b>",
      label: "crash",
    },
  ];

  const [first, second] = incidentLineCollection(incidents).features;

  // The dot's position, not the stretch's: the card opens where the dot is, so it
  // never lands under the thumb that just tapped.
  assert.deepEqual([first.properties.lat, first.properties.lon], [-26, 28]);
  assert.equal(first.properties.html, "<b>Closure</b>");
  assert.equal(first.properties.label, "closure");
  // The index is into payload.incidents, so a client can find the marker that owns
  // this stretch even when an earlier incident had no geometry.
  assert.equal(first.properties.index, 0);
  assert.equal(second.properties.index, 2);
});

test("a line with no popup html is still a line", () => {
  const [feature] = incidentLineCollection([{ line: [[0, 0], [1, 1]] }]).features;

  assert.equal(feature.properties.html, "");
  assert.equal(feature.properties.label, "");
});

test("a line with no colour or magnitude still renders safely", () => {
  const [feature] = incidentLineCollection([{ line: [[0, 0], [1, 1]] }])
    .features;

  // A null line-color is a MapLibre style error, so both must be concrete.
  assert.equal(feature.properties.color, "#607d8b");
  assert.equal(feature.properties.solid, false);
  assert.equal(feature.properties.magnitude, 0);
});

// --- tracking along the line -------------------------------------------------

// 0.01 degrees of latitude is 1.11 km, so every step below is one point per
// 1.11 km and "40 km ahead" is about 36 points.
const STEP_DEG = 0.01;

function straightLine(points) {
  const route = [];
  for (let step = 0; step <= points; step += 1) {
    route.push([28, -25 + step * STEP_DEG]);
  }
  return route;
}

// Out along one line and back along the very same vertices: the case a global
// nearest-vertex scan cannot resolve, because every point of the return leg has
// an identical twin earlier in the array.
function outAndBack(legs) {
  const route = [];
  for (let step = 0; step <= legs; step += 1) {
    route.push([28, -25 + step * STEP_DEG]);
  }
  for (let step = 1; step <= legs; step += 1) {
    route.push([28, -25 + (legs - step) * STEP_DEG]);
  }
  return route;
}

test("the first fix falls back to a full scan", () => {
  const line = straightLine(100);
  const cum = cumulativeKm(line);
  const position = { lon: 28, lat: -25 + 50 * STEP_DEG };

  assert.equal(trackIndex(line, cum, position, null), nearestIndex(line, position));
  assert.equal(trackIndex(line, cum, position, null), 50);
});

test("tracking advances with the driver", () => {
  const line = straightLine(100);
  const cum = cumulativeKm(line);
  const position = { lon: 28, lat: -25 + 3 * STEP_DEG + 0.0004 };

  assert.equal(trackIndex(line, cum, position, 2), 3);
});

test("a short reverse is still followed", () => {
  const line = straightLine(100);
  const cum = cumulativeKm(line);
  // 4.4 km behind the last fix, inside the 5 km look-back.
  const position = { lon: 28, lat: -25 + 6 * STEP_DEG };

  assert.equal(trackIndex(line, cum, position, 10), 6);
});

test("a route that reuses its own geometry tracks the pass the driver is on", () => {
  const route = outAndBack(45);
  const cum = cumulativeKm(route);
  // The turn is index 45; index 65 on the way back sits exactly on top of index
  // 25 on the way out, so both are zero metres away.
  const position = { lon: 28, lat: -25 + 25 * STEP_DEG };

  // The naive scan resolves the tie to the earlier pass, which is 40 km behind
  // and on the wrong side of the turn: this is the bug, demonstrated.
  assert.equal(nearestIndex(route, position), 25);
  // Tracking from index 64 keeps the fix on the return leg.
  assert.equal(trackIndex(route, cum, position, 64), 65);
});

test("a fix that is nowhere near the window re-anchors on the whole line", () => {
  const line = straightLine(100);
  const cum = cumulativeKm(line);
  const position = { lon: 28, lat: -25 + 90 * STEP_DEG };

  // From index 1 the window stops ~40 km ahead, so the best point inside it is
  // still 50 km short of the fix: the answer has to come from a full scan.
  assert.equal(trackIndex(line, cum, position, 1), 90);
});

test("without usable cumulative distances the full scan is used", () => {
  const line = straightLine(20);
  const position = { lon: 28, lat: -25 + 12 * STEP_DEG };

  assert.equal(trackIndex(line, [], position, 2), 12);
  assert.equal(trackIndex(line, null, position, 2), 12);
  assert.equal(trackIndex([], [], position, 0), 0);
});

test("a previous index outside the line is ignored", () => {
  const line = straightLine(20);
  const cum = cumulativeKm(line);
  const position = { lon: 28, lat: -25 + 12 * STEP_DEG };

  assert.equal(trackIndex(line, cum, position, 99), 12);
  assert.equal(trackIndex(line, cum, position, -1), 12);
});

// --- how a guidance distance is written --------------------------------------

test("distance to a turn switches to metres below a kilometre", () => {
  assert.equal(formatDistance(0.3), "300 m");
  assert.equal(formatDistance(0.006), "10 m");
  // Rounded to 10 m, but never up into a "1000 m" that should read as a km.
  assert.equal(formatDistance(0.999), "1.0 km");
  assert.equal(formatDistance(1.04), "1.0 km");
  assert.equal(formatDistance(4.26), "4.3 km");
  assert.equal(formatDistance(12.6), "13 km");
  assert.equal(formatDistance(0), "0 m");
  assert.equal(formatDistance(-1), "0 m");
  assert.equal(formatDistance(Number.NaN), "0 m");
});

test("the spoken distance says the unit, not its abbreviation", () => {
  assert.equal(spokenDistance(0.3), "300 metres");
  assert.equal(spokenDistance(0.006), "50 metres");
  assert.equal(spokenDistance(2.4), "2.4 kilometres");
  assert.equal(spokenDistance(12.6), "13 kilometres");
  assert.equal(spokenDistance(0), "0 metres");
});

test("economy converts to the other unit and back without drifting", () => {
  // The regression this pins: 15 km/L, tap the unit button, read 6.7 L/100km,
  // tap again — and get 15 back, not 14.9. The display is rounded, the canonical
  // value is not.
  const kmPerL = economyToKmPerL(15, "km/L");
  assert.equal(kmPerL, 15);
  assert.equal(economyDisplay(kmPerL, "L/100km"), "6.7");

  const backToKmPerL = economyToKmPerL(economyDisplay(kmPerL, "L/100km"), "L/100km");
  // Reading the rounded display back is lossy (6.7 → 14.925), which is exactly
  // why the toggle converts from the canonical figure instead.
  assert.notEqual(backToKmPerL, 15);
  assert.equal(economyDisplay(kmPerL, "km/L"), "15.0");
});

test("economy in L/100km is a thirstier number for a thirstier car", () => {
  // 10 L/100km is 10 km/L; 5 L/100km is 20 km/L. Higher is worse in one unit and
  // better in the other, so this is the pair of assertions that catches an
  // inverted conversion.
  assert.equal(economyToKmPerL(10, "L/100km"), 10);
  assert.equal(economyToKmPerL(5, "L/100km"), 20);
  assert.equal(economyDisplay(20, "L/100km"), "5.0");
});

test("a unit string nobody offered falls back to km/L", () => {
  assert.equal(economyToKmPerL(12, "mpg"), 12);
});

test("a missing or impossible economy converts to nothing, not to Infinity", () => {
  for (const value of ["", null, undefined, 0, -3, "lots", Number.NaN]) {
    assert.equal(economyToKmPerL(value, "L/100km"), null, String(value));
  }
  assert.equal(economyDisplay(null, "L/100km"), "");
  assert.equal(economyDisplay(0, "km/L"), "");
});

test("text from a feed cannot become markup", () => {
  // The island hands this to Popup.setHTML, so a road name or an incident
  // label is a place markup could be smuggled in.
  assert.equal(
    escapeHtml('<img src=x onerror="alert(1)">'),
    "&lt;img src=x onerror=&quot;alert(1)&quot;&gt;",
  );
  assert.equal(escapeHtml("R101 & N1"), "R101 &amp; N1");
  assert.equal(escapeHtml("it's"), "it&#39;s");
});

test("escaping is one pass, so entities are not double-escaped", () => {
  // "&" must become "&amp;" exactly once: a chain of replaces would turn the
  // ampersand in "&lt;" into "&amp;lt;" and the user would read the entity.
  assert.equal(escapeHtml("&lt;"), "&amp;lt;");
});

test("escaping copes with nothing to escape, and with nothing at all", () => {
  assert.equal(escapeHtml("M1 North"), "M1 North");
  assert.equal(escapeHtml(""), "");
  assert.equal(escapeHtml(null), "");
  assert.equal(escapeHtml(undefined), "");
  // Numbers reach here from payload fields; String() rather than a TypeError.
  assert.equal(escapeHtml(42), "42");
});

test("the arrival clock is the time of day the drive ends", () => {
  const start = new Date(2026, 3, 12, 10, 15);

  assert.equal(arrivalClock(1.5, start), "11:45");
  assert.equal(arrivalClock(0, start), "10:15");
  // Past midnight the clock wraps rather than producing 25:00.
  assert.equal(arrivalClock(1.5, new Date(2026, 3, 12, 23, 30)), "01:00");
  // A negative estimate cannot move the arrival into the past.
  assert.equal(arrivalClock(-2, start), "10:15");
});

test("marker ink flips to dark on a light fill", () => {
  // The closure red takes white. The amber hazard fill cannot — white on it measures
  // about 2:1 — and neither can the fuel green, which is why the ink is derived from
  // the fill rather than assumed (ADR 0032).
  assert.equal(inkOn("#b71c1c"), "#ffffff");
  assert.equal(inkOn("#1565c0"), "#ffffff");
  assert.equal(inkOn("#f9a825"), "#0b1320");
  assert.equal(inkOn("#34a853"), "#0b1320");
  // Nonsense falls back to white rather than throwing while a marker is being built.
  assert.equal(inkOn(""), "#ffffff");
  assert.equal(inkOn("not-a-colour"), "#ffffff");
  assert.equal(inkOn("#FFF"), "#ffffff");
});

test("incidents on one pixel become one pile, and far ones do not", () => {
  // Two reports on the same junction: 3 px apart at this zoom, so one tap has to
  // serve both (ADR 0028).
  const pile = stackPoints([
    { x: 100, y: 100 },
    { x: 103, y: 102 },
  ]);
  assert.deepEqual(
    pile.map((group) => group.length),
    [2],
  );

  // Far enough apart to be separate targets.
  const apart = stackPoints([
    { x: 100, y: 100 },
    { x: 200, y: 100 },
  ]);
  assert.deepEqual(
    apart.map((group) => group.length),
    [1, 1],
  );
});

test("grouping is single-linkage, so a chain is one pile", () => {
  // A-B and B-C are inside the radius while A-C is not. A thumb sees one cluster,
  // and splitting it would need a distance the caller cannot know.
  const groups = stackPoints(
    [
      { x: 0, y: 0 },
      { x: 10, y: 0 },
      { x: 20, y: 0 },
    ],
    16,
  );
  assert.deepEqual(
    groups.map((group) => group.length),
    [3],
  );
});

test("a point with no position still gets a group of its own", () => {
  // Nothing is dropped from the map because its projection failed.
  const groups = stackPoints([
    { x: 10, y: 10, id: "a" },
    { x: Number.NaN, y: 5, id: "b" },
  ]);
  assert.equal(groups.length, 2);
  assert.deepEqual(
    groups.flat().map((entry) => entry.id),
    ["a", "b"],
  );
});

test("grouping carries the caller's own fields through untouched", () => {
  const marker = { id: "marker-1" };
  const [group] = stackPoints([
    { x: 5, y: 5, marker },
    { x: 6, y: 6, marker: { id: "marker-2" } },
  ]);
  assert.equal(group[0].marker, marker);
  assert.equal(group[1].marker.id, "marker-2");
});

test("a dense feed groups in one pass, and keeps every incident", () => {
  // 400 piles of four reports each — 8 px between reports in a pile, 60 px between
  // piles. That is what a city feed at zoom 16 looks like. The grid is what keeps
  // this linear: pairwise comparison would be 1.6 million distance checks per view
  // settle, which is the cost this test exists to avoid reintroducing.
  const points = [];
  for (let pileX = 0; pileX < 20; pileX += 1) {
    for (let pileY = 0; pileY < 20; pileY += 1) {
      for (let dx = 0; dx < 2; dx += 1) {
        for (let dy = 0; dy < 2; dy += 1) {
          points.push({ x: pileX * 60 + dx * 8, y: pileY * 60 + dy * 8 });
        }
      }
    }
  }
  const groups = stackPoints(points, 16);
  assert.equal(groups.flat().length, points.length);
  assert.equal(groups.length, 400);
  assert.ok(groups.every((group) => group.length === 4));
});

// Reordering the stop list is the one place where a wrong index changes the trip
// rather than the layout: the third stop dragged above the first is a different
// road. These are the cases the drag can produce.
test("a stop moves down and lands where it was dropped", () => {
  assert.deepEqual(moveItem(["a", "b", "c"], 0, 2), ["b", "c", "a"]);
});

test("a stop moves up and lands where it was dropped", () => {
  assert.deepEqual(moveItem(["a", "b", "c"], 2, 0), ["c", "a", "b"]);
});

test("moving one step is the swap it looks like", () => {
  assert.deepEqual(moveItem(["a", "b", "c"], 1, 2), ["a", "c", "b"]);
});

test("a drag that goes nowhere changes nothing", () => {
  assert.deepEqual(moveItem(["a", "b", "c"], 1, 1), ["a", "b", "c"]);
});

test("the input list is not mutated", () => {
  const original = ["a", "b", "c"];
  moveItem(original, 0, 2);
  assert.deepEqual(original, ["a", "b", "c"]);
});

test("an index off either end is clamped, not dropped", () => {
  // A finger that leaves the list still ends a drag: the item must survive it.
  assert.deepEqual(moveItem(["a", "b", "c"], 0, 99), ["b", "c", "a"]);
  assert.deepEqual(moveItem(["a", "b", "c"], 2, -5), ["c", "a", "b"]);
  assert.deepEqual(moveItem(["a", "b"], 7, 0), ["a", "b"]);
});

test("an empty or single stop list survives a drag", () => {
  assert.deepEqual(moveItem([], 0, 1), []);
  assert.deepEqual(moveItem(["only"], 0, 3), ["only"]);
});
