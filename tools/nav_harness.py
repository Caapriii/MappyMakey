"""Build (and optionally serve) a standalone page for the navigation loop.

The follow loop is the one part of the app no Python test can reach: it needs a
Map, a GPS stream and a live DOM. Rather than invent a mock of all three, this
mounts the **real** component — the same `map_math.js` + `map_component.js`
concatenation that ``map_view.component_js()`` produces — against a synthetic
route, with ``navigator.geolocation`` and ``speechSynthesis`` replaced by stubs a
test can drive (``window.__fix(lat, lon)``, ``window.__spoken``).

That isolates the decisions from the hardware: a fix is pushed, the banner and
the spoken prompts are read back, and no OS location permission is involved.

    python tools/nav_harness.py --serve --port 8901
    # then open http://127.0.0.1:8901/ and call window.__fix(...) in the console

``tools/nav_check.py`` drives it automatically.
"""

import argparse
import functools
import json
import pathlib
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import map_view  # noqa: E402
import plan_inputs  # noqa: E402
import sheet_model  # noqa: E402
from incident_view import incident_icon  # noqa: E402
from map_payload import build_payload  # noqa: E402

OUT = pathlib.Path("var/nav-harness")

# 0.002 degrees of latitude is 222 m: dense enough that a "turn in 170 m" prompt
# is reachable, coarse enough to keep the payload small.
STEP_DEG = 0.002
POINTS = 300
LAT0 = -25.0
LON = 28.0

TILES = "pmtiles://https://data.source.coop/protomaps/openstreetmap/v4.pmtiles"


def route():
    """A straight 66 km run with three named manoeuvres.

    The sentences sit at the *start* of each span, exactly as every provider
    sends them, so the harness exercises the off-by-one the client has to get
    right rather than a convenient shape invented here.
    """
    points = [(LAT0 + STEP_DEG * index, LON) for index in range(POINTS + 1)]
    # Two things to pass on the way: an incident at km ~33 and a fuel stop at km
    # ~56. The next-point card should name the incident first, the stop after it,
    # and never a point the car has already passed.
    incident_at, stop_at = 150, 250
    return {
        "points": points,
        "start": points[0],
        "end": points[-1],
        "stops": [
            {
                "id": "stop-1",
                "name": "Engen",
                "lat": points[stop_at][0],
                "lon": LON,
                "km": round(stop_at * STEP_DEG * 111.195, 1),
            }
        ],
        "incidents": [
            {
                "id": "incident-1",
                "category": "closure",
                "content": "Closed for repairs",
                "lat": points[incident_at][0],
                "lon": LON,
                "tier": "exact",
                "magnitude": 2,
                # A surveyed stretch, as a vendor closure has: this is what makes
                # the incident a *bubble* on the road rather than a dot, and it is
                # the thing a thumb tries to tap (ADR 0026). The dot sits at the
                # start of the queue, as a reported position usually does.
                "line": [
                    (points[incident_at - 5][0], LON),
                    (points[incident_at + 35][0], LON),
                ],
            },
            # A second report on the same junction, which is what a pile looks like:
            # two dots on one pixel, and the top one owning every tap (ADR 0028).
            # Same category on purpose, so the next-point pill still says "Closure
            # in 33 km" and the existing checks keep their meaning.
            {
                "id": "incident-2",
                "category": "closure",
                "content": "Second closure report",
                "lat": points[incident_at][0],
                "lon": LON,
                "tier": "exact",
                "magnitude": 2,
            },
        ],
        "distance_km": POINTS * STEP_DEG * 111.195,
        "duration_h": 0.9,
        "economy": 12.0,
        "steps": [
            {
                "start": 0,
                "end": 100,
                "name": "R101",
                "instruction": "Head north on the R101",
                "maneuver": "depart",
            },
            {
                "start": 100,
                "end": 200,
                "name": "N1",
                "instruction": "Turn right onto the N1",
                "maneuver": "turn",
            },
            {
                "start": 200,
                "end": 300,
                "name": "R513",
                "instruction": "Turn left onto the R513",
                "maneuver": "turn",
            },
        ],
    }



# Everything a real component gets from the browser, replaced by something a test
# can observe. defineProperty, not assignment: speechSynthesis is a read-only
# accessor on Window, so a plain assignment is silently ignored and nothing is
# recorded.
STUBS = """
  window.__spoken = [];
  window.__wakeRequests = 0;
  window.__geoRequests = 0;
  Object.defineProperty(window, "SpeechSynthesisUtterance", {
    configurable: true,
    value: function (text) { this.text = text; },
  });
  Object.defineProperty(window, "speechSynthesis", {
    configurable: true,
    value: {
      cancel() {},
      getVoices() { return []; },
      speak(utterance) { window.__spoken.push(utterance.text); },
    },
  });
  Object.defineProperty(navigator, "wakeLock", {
    configurable: true,
    value: {
      request: async () => {
        window.__wakeRequests += 1;
        return { release: async () => {}, addEventListener() {} };
      },
    },
  });
  // Where a coordinate lands on screen, from the island's own map: a test aims at
  // what the driver sees rather than at a guessed pixel.
  window.__project = (lat, lon) => {
    const host = window.__q(".mm-map");
    const instance = host && host.__mmInstance;
    if (!instance || !instance.map) return null;
    const point = instance.map.project([lon, lat]);
    return [Math.round(point.x), Math.round(point.y)];
  };
  // The open card, as a driver reads it ("" when there is none).
  window.__popup = () => {
    const card = window.__q(".maplibregl-popup");
    return card ? card.textContent.trim() : "";
  };
  window.__triggers = [];
  // Every match, across shadow boundaries: the pile badge is a property of a set
  // of dots, so a test has to see them all at once.
  window.__qAll = (selector) => {
    const found = [];
    const walk = (root) => {
      found.push(...root.querySelectorAll(selector));
      for (const element of root.querySelectorAll("*")) {
        if (element.shadowRoot) walk(element.shadowRoot);
      }
    };
    walk(document);
    return found;
  };
  // The island is mounted in a shadow root (see page_html), exactly as Streamlit
  // mounts it, so a test that wants the HUD has to walk the boundaries too.
  window.__q = (selector) => {
    const walk = (root) => {
      const hit = root.querySelector(selector);
      if (hit) return hit;
      for (const element of root.querySelectorAll("*")) {
        if (element.shadowRoot) {
          const found = walk(element.shadowRoot);
          if (found) return found;
        }
      }
      return null;
    };
    return walk(document);
  };
  window.__fix = (lat, lon, speed) => {
    if (!window.__fixSink) throw new Error("no geolocation watch is running");
    window.__fixSink({
      coords: {
        latitude: lat,
        longitude: lon,
        accuracy: 5,
        heading: null,
        speed: speed === undefined ? null : speed,
      },
      timestamp: Date.now(),
    });
  };
  // The HUD, as a driver would read it: the big distance, the instruction under
  // it, the "then" line, and the sheet's own numbers.
  window.__nav = () => {
    const pick = (role) => window.__q('[data-role="' + role + '"]');
    const text = (role) => {
      const el = pick(role);
      return el && !el.hidden ? el.textContent : "";
    };
    const nav = pick("nav");
    const glyph = pick("glyph");
    const nextPoint = pick("next-point");
    const rows = pick("sheet-rows");
    const title = pick("sheet-title");
    return {
      distance: text("distance"),
      instruction: text("banner"),
      then: text("then"),
      eta: text("eta"),
      etaSub: text("eta-sub"),
      speed: text("speed-value"),
      glyph: glyph && !glyph.hidden ? glyph.innerHTML : "",
      tone: nav ? nav.dataset.tone : "",
      hidden: nav ? nav.hidden : true,
      // What is coming, and whether the trip's paperwork is in the way.
      nextPoint: text("next-point"),
      nextPointKind: nextPoint ? nextPoint.dataset.kind : "",
      // WCAG 4.1.3: the status region is armed only while the app's own voice is
      // off (ADR 0029), so a test has to be able to read the gate.
      live: nav ? nav.getAttribute("aria-live") : null,
      // The action row is a small state machine (ADR 0030): planning, driving,
      // paused. These are the four things it can say.
      paused: (() => {
        const root = window.__q(".mm-map");
        return root && root.__mmInstance ? root.__mmInstance.paused : null;
      })(),
      startLabel: (() => {
        const button = pick("start");
        return button && !button.hidden ? button.textContent : "";
      })(),
      cancelHidden: (() => {
        const button = pick("cancel");
        return button ? button.hidden : null;
      })(),
      recalcHidden: (() => {
        const button = pick("recalc");
        return button ? button.hidden : null;
      })(),
      rowsHidden: rows ? rows.hidden : null,
      titleHidden: title ? title.hidden : null,
      sheetHeight: (() => {
        const sheet = pick("sheet");
        return sheet ? Math.round(sheet.getBoundingClientRect().height) : null;
      })(),
    };
  };
"""


# Geolocation is generated rather than written into STUBS because the one-shot fix
# that fills the start field has to answer with a *position*, and the harness's own
# route constants are what make that position meaningful here.
GEO_STUB = f"""
  Object.defineProperty(navigator, "geolocation", {{
    configurable: true,
    value: {{
      // Asked for as soon as the panel opens: this is where "Current location"
      // gets its coordinates, and why the check can count the request.
      getCurrentPosition(success) {{
        window.__geoRequests += 1;
        success({{
          coords: {{
            latitude: {LAT0}, longitude: {LON},
            accuracy: 8, heading: null, speed: null,
          }},
          timestamp: Date.now(),
        }});
      }},
      watchPosition(success) {{ window.__fixSink = success; return 7; }},
      clearWatch() {{ window.__fixSink = null; }},
    }},
  }});
"""


def page_html():
    """The harness page: real island markup, real styles, stubbed devices."""
    trip = route()
    # The sheet is where the Start pill lives, so the harness must mount one —
    # built by the same Python that builds the app's, not a hand-written copy.
    payload = build_payload(
        trip,
        sheet=sheet_model.trip_sheet(trip),
        # The incident needs a card and a surveyed stretch, or the harness cannot
        # exercise the tap path at all — which is how "closures are not tappable on
        # a phone" survived 71 passing checks (ADR 0026).
        incident_html=lambda incident: (
            f"<strong>{incident.get('category', 'Incident')}</strong>"
            f"<br>{incident.get('content', '')}"
        ),
        exact_tier="exact",
        # The glyph token too: the harness should exercise the real icons, not a
        # fallback, because a marker with no glyph is the regression ADR 0032 fixed.
        icon_of=incident_icon,
        # The sheet carries the trip's own form now (ADR 0013 phase 3), so the
        # harness has to send one or the island has nothing to edit with.
        plan=plan_inputs.plan_payload(
            plan_inputs.stored_inputs(
                {
                    plan_inputs.INPUTS_KEY: {
                        # No start: the harness opens as a first-time visitor, so
                        # the island fills it from the (stubbed) device — the
                        # behaviour a phone actually sees.
                        "start": "",
                        "destination": "Saldanha",
                        "tank_size": 60,
                        "economy_km_per_l": 12.0,
                        "alternatives_radius": 5.0,
                        "show_incidents": True,
                        "avoid_blocked": True,
                    }
                }
            )
        ),
    )
    payload["tiles"] = {"url": TILES}
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>MappyMakey follow-loop harness</title>
</head>
<body style="margin:0;background:#000">
<div id="host" style="width:430px;height:900px"></div>
<!-- The island's own markup, as markup rather than a string: what a browser
     sees here is exactly what Streamlit mounts. -->
<template id="island">{map_view._MAP_HTML}</template>
<script>{STUBS}{GEO_STUB}</script>
<script type="module">
  import mount from "./bundle.mjs";
  const host = document.getElementById("host");
  // Where the payload comes from. By default it is the one baked into this page; with
  // `?api=http://host:port` it is fetched instead, so the *real* assembly can be
  // tested over HTTP without a Streamlit rerun (ADR 0033).
  const api = new URLSearchParams(location.search).get("api");
  const data = api
    ? await (await fetch(api.replace(/\\/$/, "") + "/payload")).json()
    : {json.dumps(payload)};
  // A shadow root, because that is how Streamlit mounts a component. The styles
  // belong inside it, and a click that crosses the boundary arrives at `document`
  // retargeted to `host` — a harness in the light DOM passes tests the app fails,
  // which is exactly what the suggestions popover did.
  const shadow = host.attachShadow({{ mode: "open" }});
  const styles = document.createElement("style");
  styles.textContent = {json.dumps(map_view.component_css())};
  shadow.append(styles);
  // A ShadowRoot has no insertAdjacentHTML: parse into a plain node, move the
  // children in.
  const parsed = document.createElement("div");
  parsed.innerHTML = document.getElementById("island").innerHTML;
  shadow.append(...parsed.childNodes);
  mount({{
    data,
    parentElement: shadow,
    setTriggerValue: (name, value) => window.__triggers.push({{ name, value }}),
  }});
  window.__mounted = true;
</script>
</body>
</html>
"""



def build(directory=OUT):
    """Write the page and the component bundle; returns the directory.

    The island imports its libraries from ``/app/static/vendor/`` — an absolute
    path, because a module in the app has no reliable base URL. The harness is a
    different origin serving a different root, so it mirrors that path rather
    than inventing a second way to find the files.
    """
    import shutil

    target = pathlib.Path(directory)
    target.mkdir(parents=True, exist_ok=True)
    (target / "index.html").write_text(page_html(), encoding="utf-8")
    (target / "bundle.mjs").write_text(map_view.component_js(), encoding="utf-8")
    shutil.copytree(
        pathlib.Path(__file__).resolve().parent.parent / "static" / "vendor",
        target / "app" / "static" / "vendor",
        dirs_exist_ok=True,
    )
    return target


def serve(directory=OUT, port=8901):
    """Serve the harness directory on 127.0.0.1 until interrupted."""
    handler = functools.partial(SimpleHTTPRequestHandler, directory=str(directory))
    print(f"harness on http://127.0.0.1:{port}/  (ctrl-c to stop)")
    ThreadingHTTPServer(("127.0.0.1", port), handler).serve_forever()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dir", default=str(OUT), help="where to write the page")
    parser.add_argument("--port", type=int, default=8901)
    parser.add_argument("--serve", action="store_true", help="serve until stopped")
    args = parser.parse_args(argv)

    target = build(args.dir)
    print(f"wrote {target / 'index.html'} and {target / 'bundle.mjs'}")
    if args.serve:
        serve(target, args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
