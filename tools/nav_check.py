"""Drive the follow loop in a real browser and assert what a driver would see.

Builds the harness page (``tools/nav_harness.py``), serves it, launches headless
Chromium through Playwright, pushes fixes along the route and reads back the
banner, the progress readout, the spoken prompts and the recalc trigger.

No OS location is involved: the harness replaces ``navigator.geolocation``, so
this runs on a machine with no GPS at all. What it cannot cover is how the camera
and the screen behave on a real drive.

    python tools/nav_check.py
    python tools/nav_check.py --executable /opt/helium-browser-bin/helium
    python tools/nav_check.py --cdp http://127.0.0.1:9222

``--cdp`` drives the *visible* window started by ``tools/dev_browser.sh`` instead
of launching an unseen browser: a failure is then on screen as it happens, and
MapLibre is composited by real hardware rather than by headless's software path.
Attaching never closes that window — it opens a tab and closes the tab.

Exits 0 when every check passes, 1 when one fails, 2 when Playwright is missing.
"""

import argparse
import functools
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import nav_harness

# 0.002 degrees of latitude per vertex: 222 m.
STEP = nav_harness.STEP_DEG
LAT0 = nav_harness.LAT0
LON = nav_harness.LON


def lat_of(index):
    return LAT0 + STEP * index


def run(port, executable, cdp=None):
    from playwright.sync_api import sync_playwright

    target = nav_harness.build()
    handler = functools.partial(SimpleHTTPRequestHandler, directory=str(target))
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    results = []

    def check(label, actual, expected):
        ok = actual == expected
        results.append((ok, label, expected, actual))
        print(("PASS " if ok else "FAIL ") + label)
        if not ok:
            print(f"   expected: {expected!r}")
            print(f"   actual  : {actual!r}")

    attached = cdp is not None
    try:
        with sync_playwright() as playwright:
            if attached:
                browser = playwright.chromium.connect_over_cdp(cdp)
                page = browser.contexts[0].new_page()
                # Emulated, not real: the window keeps the size the user gave it,
                # so the phone-sized layout is what the assertions see.
                page.set_viewport_size({"width": 430, "height": 900})
            else:
                browser = playwright.chromium.launch(
                    executable_path=executable, args=["--disable-gpu-sandbox"]
                )
                page = browser.new_page(viewport={"width": 430, "height": 900})
            page.goto(f"http://127.0.0.1:{port}/", wait_until="domcontentloaded")
            page.wait_for_function("() => window.__mounted === true", timeout=30000)
            page.wait_for_selector(".mm-map canvas", timeout=60000)
            # Start is only un-hidden once the style has loaded and the route is
            # drawn, so this is also the "the map came up" assertion.
            page.wait_for_function(
                "() => { const b = window.__q('[data-role=\"start\"]');"
                " return b && !b.hidden; }",
                timeout=120000,
            )
            drive(page, check)
            # Closing a CDP-attached browser closes the user's window.
            if attached:
                page.close()
            else:
                browser.close()
    finally:
        server.shutdown()

    failed = [row for row in results if not row[0]]
    print(f"{len(results) - len(failed)}/{len(results)} checks passed")
    return 1 if failed else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8902)
    parser.add_argument(
        "--executable",
        default=None,
        help="browser binary for Playwright (default: its bundled Chromium)",
    )
    parser.add_argument(
        "--cdp",
        default=None,
        help="attach to a running browser, e.g. http://127.0.0.1:9222 "
        "(the visible window from tools/dev_browser.sh)",
    )
    args = parser.parse_args(argv)
    try:
        import playwright  # noqa: F401
    except ImportError:
        print("playwright is not installed: pip install playwright")
        return 2
    return run(args.port, args.executable, args.cdp)


def drive_incident_taps(page, check):
    """A closure's road stretch is a *canvas* line, and a thumb aims at the line.

    It used to have no listener at all: the only tappable part was the dot at one
    end, so on a phone the bubble did nothing (ADR 0026). These are the checks that
    would have caught it — they aim by projecting real coordinates through the
    island's own map, not at guessed pixels, and they click with the mouse rather
    than dispatching an event, so the browser's own hit-testing is part of what is
    under test.
    """

    def at(lat, lon=LON):
        return page.evaluate(
            "(args) => window.__project(args.lat, args.lon)",
            {"lat": lat, "lon": lon},
        )

    def covered(point):
        return page.evaluate(
            "(args) => window.__q(args.map).__mmInstance.map"
            ".queryRenderedFeatures([args.x, args.y], { layers: [args.layer] })"
            ".length",
            {"x": point[0], "y": point[1], "map": ".mm-map", "layer": "mm-incident-hit"},
        )

    def tap(point):
        page.mouse.click(point[0], point[1])
        page.wait_for_timeout(300)
        return page.evaluate("window.__popup()")

    # The canvas *is* the map's hit-test surface. MapLibre stamps `.maplibregl-map`
    # on the element it is handed, and that rule's `position: relative` used to beat
    # our `position: absolute` on equal specificity, collapsing the container to
    # 430x0 and leaving a 300 px canvas inside an 892 px frame: every tap inside it
    # became a 1 px drag. Asserting the size is asserting that taps can land at all.
    size = page.evaluate(
        """() => {
          const root = window.__q('.mm-map');
          const holder = window.__q('.mm-map__canvas');
          return [
            root.clientWidth, root.clientHeight,
            holder.clientWidth, holder.clientHeight,
          ];
        }"""
    )
    check("the canvas fills the map it is drawn in", size[2:], size[:2])

    # The map's own credit — "© OpenStreetMap · Protomaps" and the ⓘ that expands
    # it — is docked bottom-right, which is where the panel is. It used to be
    # painted under the sheet: on screen, unreadable, untappable. Measured, not
    # eyeballed, because the overlap is the thing that has to not happen.
    credit = page.evaluate(
        """() => {
          const box = (selector) => {
            const element = window.__q(selector);
            if (!element) return null;
            const rect = element.getBoundingClientRect();
            return [Math.round(rect.top), Math.round(rect.bottom),
                    Math.round(rect.left), Math.round(rect.right)];
          };
          const sheet = box('[data-role="sheet"]');
          const rail = box('.mm-rail');
          return {
            credit: box('.maplibregl-ctrl-attrib'),
            // A hidden panel would measure 0,0,0,0 and "under the panel" would be
            // vacuously false; the map's own bottom edge is the real limit then.
            sheet: sheet && sheet[1] > sheet[0] ? sheet : null,
            map: box('.mm-map'),
            // Same for the rail: it is driving chrome, and before a drive it may
            // hold nothing at all.
            rail: rail && rail[1] > rail[0] ? rail : null,
          };
        }"""
    )
    floor = credit["sheet"][0] if credit["sheet"] else credit["map"][1]
    check(
        "the map's credit is not under the panel",
        credit["credit"] is not None and credit["credit"][1] <= floor,
        True,
    )
    # The rail sits above the credit, so these two must not overlap — vertical
    # separation is the design, not horizontal (ADR 0030).
    overlaps = (
        credit["credit"] is not None
        and credit["rail"] is not None
        and credit["credit"][0] < credit["rail"][1]
        and credit["credit"][1] > credit["rail"][0]
        and credit["credit"][2] < credit["rail"][3]
        and credit["credit"][3] > credit["rail"][2]
    )
    check("and it does not sit under the rail", overlaps, False)
    # A dot in the corner, not a 202 px band across the map's bottom edge (ADR 0030).
    check(
        "the map's credit is a dot, and sits in the corner",
        credit["credit"] is not None
        and credit["credit"][3] - credit["credit"][2] <= 40
        and credit["map"][3] - credit["credit"][3] <= 24,
        True,
    )

    # The stretch carries a tap target at all: the layer exists and the projected
    # point is inside it. This is the half that was missing before.
    check(
        "a closure's road stretch has a tap target",
        covered(at(lat_of(175))),
        1,
    )

    # The bubble carries a glyph, not just a colour: a closure is an X, a queue is
    # stacked vehicles, a crash is the hazard triangle (ADR 0032).
    glyphs = page.evaluate(
        "(args) => window.__qAll(args.sel).map((dot) => dot.dataset.icon || '')",
        {"sel": ".mm-dot--incident"},
    )
    check("incidents carry a glyph as well as a colour", glyphs, ["closure", "closure"])
    route_icons = page.evaluate(
        """() => {
          const icon = (selector) => {
            const element = window.__q(selector);
            return element ? element.dataset.icon || "" : "";
          };
          return [
            icon(".mm-dot--start"),
            icon(".mm-dot--stop"),
            icon(".mm-dot--end"),
          ];
        }"""
    )
    check(
        "the route's own markers are a pin, a pump and a flag",
        route_icons,
        ["pin", "fuel", "flag"],
    )

    opened = tap(at(lat_of(175)))  # on the stretch, well clear of the dot
    check(
        "tapping it opens the closure's card",
        "Closed for repairs" in opened,
        True,
    )

    card_x = page.evaluate(
        "(args) => { const el = window.__q(args.sel);"
        " if (!el) return null;"
        " const box = el.getBoundingClientRect();"
        " return Math.round(box.x + box.width / 2); }",
        {"sel": ".maplibregl-popup"},
    )
    dot_x = at(lat_of(150))[0]
    # The card is anchored on the incident's dot, not on the finger: a card under the
    # thumb that just covered it is a card nobody can read.
    check(
        "and it is anchored on the incident's dot",
        card_x is not None and abs(card_x - dot_x) <= 60,
        True,
    )

    still = page.evaluate(
        "(args) => { const dot = window.__q(args.sel);"
        " if (!dot) return null; dot.click(); return window.__popup(); }",
        {"sel": ".mm-dot--incident"},
    )
    check("the dot still opens the same card", "Closed for repairs" in still, True)

    # The card has to stay readable where the driver can see it. Pan so the dot sits
    # by an edge, tap it there, and the island has to pull the card back inside
    # (ADR 0030) rather than let it hang off the map.
    page.evaluate(
        "() => window.__q('.mm-map').__mmInstance.map.panBy([-170, 0],"
        " { duration: 0 })"
    )
    page.wait_for_timeout(400)
    edge = page.evaluate(
        """() => {
          const root = window.__q(".mm-map");
          const map = root.__mmInstance.map;
          const point = map.project(root.__mmInstance.markers.incidents[0]
            .getLngLat());
          return [Math.round(point.x), Math.round(point.y)];
        }"""
    )
    tap(edge)
    inside = page.evaluate(
        """() => {
          const card = window.__q(".maplibregl-popup");
          const map = window.__q(".mm-map");
          if (!card || !map) return null;
          const a = card.getBoundingClientRect();
          const b = map.getBoundingClientRect();
          return [a.left >= b.left - 1, a.right <= b.right + 1,
                  a.top >= b.top - 1, a.bottom <= b.bottom + 1];
        }"""
    )
    check("a card opened at the edge stays inside the map", inside, [True] * 4)
    # Back to where the rest of the checks expect to be.
    page.evaluate(
        "() => window.__q('.mm-map').__mmInstance.map.panBy([170, 0],"
        " { duration: 0 })"
    )
    page.wait_for_timeout(400)

    # A pile. Two reports on one junction draw as two dots on one pixel, and the
    # top one owns every tap, so the lower one is unreachable unless something says
    # so and something else shows both. (ADR 0028.)
    badges = page.evaluate(
        "(args) => window.__qAll(args.sel).map((dot) => dot.dataset.count || '')",
        {"sel": ".mm-dot--incident"},
    )
    check("a junction with two incidents says how many", badges, ["2", "2"])
    pile = tap(at(lat_of(150)))  # the dot itself, in the middle of the pile
    check(
        "and one tap opens a card listing both",
        ["Closed for repairs" in pile, "Second closure report" in pile],
        [True, True],
    )

    # A tap on the road elsewhere dismisses it (closeOnClick is off, so this is the
    # island's own responsibility). Somewhere on bare map: clear of the card, above
    # the sheet, and off the rail and the suggestions button.
    def bare_points():
        return page.evaluate(
            """() => {
              const root = window.__q('.mm-map');
              const map = root.getBoundingClientRect();
              const sheet = window.__q('[data-role="sheet"]');
              const sheetTop = sheet
                ? sheet.getBoundingClientRect().top
                : map.bottom;
              const card = window.__q('.maplibregl-popup');
              const cardBox = card ? card.getBoundingClientRect() : null;
              const points = [];
              for (const fx of [0.5, 0.15, 0.85]) {
                for (const fy of [0.3, 0.5]) {
                  const x = Math.round(map.left + map.width * fx);
                  const y = Math.round(map.top + map.height * fy);
                  if (y > sheetTop - 24) continue;
                  if (cardBox && x >= cardBox.left - 8 && x <= cardBox.right + 8
                      && y >= cardBox.top - 8 && y <= cardBox.bottom + 8) continue;
                  points.push([x, y]);
                }
              }
              return points;
            }"""
        )

    closed = "not clicked"
    for point in bare_points():
        closed = tap(point)
        if not closed:
            break
    check("a tap on the road elsewhere closes it", closed, "")


def drive(page, check):
    """Push one scripted drive through the island and assert the readouts."""
    mute = page.locator('[data-role="mute"]')

    # Guidance is off until it is asked for. The button is the state, so it reads
    # as muted, and nothing has been spoken yet — but there is nothing to mute
    # before a drive, so it waits for one rather than sitting there inert.
    check(
        "voice guidance starts muted",
        [
            mute.evaluate("el => el.dataset.active"),
            page.evaluate("window.__spoken.length"),
        ],
        ["true", 0],
    )
    check("and the mute button waits for the drive", mute.is_hidden(), True)
    # The live region is the channel while the app is silent: 4.1.3 asks that a
    # status message be programmatically determinable, and the app's own speech is
    # the other channel (ADR 0029).
    check(
        "a muted app announces through the live region",
        page.evaluate("window.__nav()")["live"],
        "polite",
    )

    planning_height = page.evaluate("window.__nav()")["sheetHeight"]

    # Before the drive: the map is drawn, so the incident stretches can be tapped.
    drive_incident_taps(page, check)

    page.click('[data-role="start"]')
    page.wait_for_timeout(300)
    check(
        "navigation asks for a wake lock",
        page.evaluate("window.__wakeRequests >= 1"),
        True,
    )
    # One tap is all it takes, and the rest of this drive depends on it being on.
    check("and the mute button arrives with the drive", mute.is_hidden(), False)
    mute.click()
    page.wait_for_timeout(100)
    check(
        "one tap turns guidance on",
        mute.evaluate("el => el.dataset.active"),
        "false",
    )
    # ...and with the app speaking, the live region stands down: two engines reading
    # the same turn over one speaker is worse than either alone.
    check(
        "and the live region stands down once the app can speak",
        page.evaluate("window.__nav()")["live"],
        "off",
    )
    # Driving is not planning: the trip's totals and counts leave the panel, and
    # what is coming next goes on the map with the turn card instead.
    nav = page.evaluate("window.__nav()")
    check(
        "the trip's paperwork leaves the panel",
        [nav["rowsHidden"], nav["titleHidden"]],
        [True, True],
    )
    # And the panel is genuinely shorter, not just emptier: the map gets the room.
    check(
        "and the panel gives the map its room back",
        nav["sheetHeight"] < planning_height,
        True,
    )

    page.evaluate(f"window.__fix({lat_of(0)}, {LON}, 25)")
    page.wait_for_timeout(200)
    nav = page.evaluate("window.__nav()")
    check("the distance is the loudest element, on its own", nav["distance"], "22 km")
    check(
        "the instruction sits under it, not merged with it",
        nav["instruction"],
        "Turn right onto the N1",
    )
    check(
        "the glyph is a right turn, drawn",
        "a4 4 0 0 1 4-4h7" in nav["glyph"],
        True,
    )
    check(
        "the next one is announced too",
        nav["then"],
        "Then 22 km · Turn left onto the R513",
    )
    check("the sheet leads with the ETA", nav["eta"], "54 min")
    check(
        "and carries distance and arrival clock",
        nav["etaSub"].startswith("67 km · arrive "),
        True,
    )
    check("current speed comes from the fix", nav["speed"], "90")
    # The camera has to chase the car, not the route. This assertion was missing,
    # and its absence is why a follow regression could pass every other check here
    # (ADR 0031). The glide is 500 ms, so wait it out before reading the centre.
    page.wait_for_timeout(700)

    def camera():
        return page.evaluate(
            """() => {
              const instance = window.__q(".mm-map").__mmInstance;
              const center = instance.map.getCenter();
              return {
                following: instance.followCamera,
                lat: center.lat, lon: center.lng, zoom: instance.map.getZoom(),
              };
            }"""
        )

    shot = camera()
    check(
        "the camera follows the car",
        [round(shot["lat"], 4), round(shot["lon"], 4)],
        [round(lat_of(0), 4), round(LON, 4)],
    )
    check("and it knows it is following", shot["following"], True)
    check("at a driving zoom", shot["zoom"] >= 12.5, True)

    # A deliberate drag means "let me look elsewhere", and recentre is the way back.
    frame = page.evaluate(
        "() => { const r = window.__q('.mm-map').getBoundingClientRect();"
        " return [r.left, r.top, r.width, r.height]; }"
    )
    mid_x = frame[0] + frame[2] / 2
    mid_y = frame[1] + frame[3] * 0.45
    page.mouse.move(mid_x, mid_y)
    page.mouse.down()
    page.mouse.move(mid_x - 130, mid_y, steps=8)
    page.mouse.up()
    page.wait_for_timeout(500)
    check("a deliberate pan stops the chase", camera()["following"], False)
    page.click('[data-role="recenter"]')
    page.wait_for_timeout(700)
    restored = camera()
    check("and recentre starts it again", restored["following"], True)
    check(
        "with the car back at the centre",
        [round(restored["lat"], 4), round(restored["lon"], 4)],
        [round(lat_of(0), 4), round(LON, 4)],
    )
    # The next thing on the road, named with how far it is: an incident at km 33
    # comes before the fuel stop at km 56.
    check("the card names the next thing on the road", nav["nextPoint"], "Closure in 33 km")
    check("and says what kind it is", nav["nextPointKind"], "incident")
    check(
        "the long prompt carries its distance",
        page.evaluate("window.__spoken[window.__spoken.length - 1]"),
        "In 22 kilometres, Turn right onto the N1",
    )

    page.evaluate(f"window.__fix({lat_of(95)}, {LON}, 25)")
    page.wait_for_timeout(200)
    nav = page.evaluate("window.__nav()")
    check("the distance counts down in kilometres", nav["distance"], "1.1 km")
    # The panel is a readout, not a receipt: 21 of 67 km are behind, so what is
    # left is 46 km and 37 min of the plan's 54. A frozen copy of the plan's
    # numbers would still say "54 min".
    check("and the panel counts down with it", nav["eta"], "37 min")
    check(
        "down to the kilometres left",
        nav["etaSub"].startswith("46 km · arrive "),
        True,
    )
    spoken_before = page.evaluate("window.__spoken.length")

    page.evaluate(f"window.__fix({lat_of(99) + STEP * 0.25}, {LON}, 25)")
    page.wait_for_timeout(200)
    nav = page.evaluate("window.__nav()")
    check("inside a kilometre the card switches to metres", nav["distance"], "170 m")
    check(
        "the near prompt speaks the instruction alone",
        page.evaluate("window.__spoken[window.__spoken.length - 1]"),
        "Turn right onto the N1",
    )
    check(
        "exactly one extra prompt, not a stream",
        page.evaluate("window.__spoken.length"),
        spoken_before + 1,
    )

    page.evaluate(f"window.__fix({lat_of(150)}, {LON}, 25)")
    page.wait_for_timeout(200)
    nav = page.evaluate("window.__nav()")
    check(
        "after the turn the next manoeuvre is announced",
        [nav["distance"], nav["instruction"]],
        ["11 km", "Turn left onto the R513"],
    )
    check(
        "and the glyph turned left with it",
        "a4 4 0 0 0-4-4H6" in nav["glyph"],
        True,
    )
    check(
        "the destination is the 'then' line",
        nav["then"],
        "Then 22 km to your destination",
    )
    # Past the incident now, so the card moves on to the fuel stop — and never
    # names a point the car has already passed.
    check("and the next stop on the road is named", nav["nextPoint"], "Fuel stop in 22 km")
    check("as a place to stop", nav["nextPointKind"], "stop")

    # --- arrival -----------------------------------------------------------
    page.evaluate(f"window.__fix({lat_of(300)}, {LON}, 0)")
    page.wait_for_timeout(300)
    nav = page.evaluate("window.__nav()")
    check("arrival is stated, with the number gone", nav["instruction"], "You have arrived.")
    check("the distance is cleared for it", nav["distance"], "")
    check("arrival has its own tone", nav["tone"], "done")
    check("the ETA says arrived", nav["eta"], "Arrived")
    # Nothing is ahead: the pill goes rather than saying "0 m".
    check("and nothing is coming any more", nav["nextPoint"], "")
    check(
        "arrival is spoken",
        page.evaluate("window.__spoken[window.__spoken.length - 1]"),
        "You have arrived at your destination",
    )

    # --- pause first, cancel second ---------------------------------------
    # The top button is the reversible one, so a thumb that lands on it mid-drive
    # never ends the trip (ADR 0030).
    check("the driving pill offers Pause", nav["startLabel"], "Pause")
    check("and no cancel until the drive is paused", nav["cancelHidden"], True)
    page.click('[data-role="start"]')  # pause
    page.wait_for_timeout(300)
    nav = page.evaluate("window.__nav()")
    check(
        "pausing says so, and keeps the drive alive",
        [nav["instruction"], nav["paused"], nav["hidden"]],
        ["Paused", True, False],
    )
    check(
        "and offers the way back and the way out",
        [nav["startLabel"], nav["cancelHidden"]],
        ["Resume", False],
    )
    # A paused drive is not listening: the watch is released, which is the whole
    # point of pausing on a phone in a cradle.
    check(
        "and the GPS watch is released while paused",
        page.evaluate("window.__fixSink === null"),
        True,
    )
    page.click('[data-role="start"]')  # resume
    page.wait_for_timeout(300)
    nav = page.evaluate("window.__nav()")
    check(
        "resuming drives again",
        [nav["startLabel"], nav["paused"], nav["cancelHidden"]],
        ["Pause", False, True],
    )
    check(
        "and it listens again",
        page.evaluate("window.__fixSink !== null"),
        True,
    )
    page.click('[data-role="start"]')  # pause once more, then cancel
    page.wait_for_timeout(200)

    page.click('[data-role="cancel"]')
    page.wait_for_timeout(300)
    nav = page.evaluate("window.__nav()")
    check("cancelling clears the card", nav["hidden"], True)
    check("and puts the plan's ETA back", nav["eta"], "54 min")
    # Planning again, so the trip's paperwork comes back with the map.
    check("and the paperwork comes back", nav["rowsHidden"], False)
    check(
        "and the row is planning again",
        [nav["startLabel"], nav["cancelHidden"]],
        ["Start navigation", True],
    )

    page.click('[data-role="start"]')  # and start again
    page.wait_for_timeout(300)
    page.evaluate(f"window.__fix({lat_of(150)}, {LON + 0.006}, 20)")  # ~600 m east
    page.wait_for_timeout(400)
    nav = page.evaluate("window.__nav()")
    check(
        "leaving the line is announced with a countdown",
        nav["instruction"],
        "Off route · recalculating in 8…",
    )
    check("the countdown has no distance to point at", nav["distance"], "")
    check("and no glyph", nav["glyph"], "")
    check("it reads as an alert", nav["tone"], "alert")

    page.wait_for_timeout(9000)
    recalc = [
        item
        for item in page.evaluate("window.__triggers")
        if item["name"] == "recalc"
    ]
    check("the grace period ends in one recalc trigger", len(recalc), 1)
    if recalc:
        check(
            "the trigger carries the driver's position",
            [
                round(recalc[0]["value"]["lat"], 3),
                round(recalc[0]["value"]["lon"], 3),
            ],
            [round(lat_of(150), 3), 28.006],
        )
    check(
        "the card says what it is doing",
        page.evaluate("window.__nav()")["instruction"],
        "Recalculating from your position…",
    )

    # --- suggestions are for planning, not for driving ----------------------
    suggest = page.locator('[data-role="suggest"]')
    check("suggestions keep out of a drive's way", suggest.is_hidden(), True)
    page.click('[data-role="start"]')  # pause: the driver is done
    page.wait_for_timeout(200)
    page.click('[data-role="cancel"]')  # and then ends the drive
    page.wait_for_timeout(300)
    check("and come back when the drive ends", suggest.is_hidden(), False)

    drive_plan_form(page, check)


def drive_plan_form(page, check):
    """The sheet's own trip form (ADR 0013 phase 3).

    Everything above the map is gone, so these are the interactions a first-time
    user makes: find the form, see the trip echoed back, refuse an empty
    destination, and send exactly one plan trigger.
    """
    start = page.locator('[data-role="plan-start"]')
    to = page.locator('[data-role="plan-to"]')
    go = page.locator('[data-role="plan-go"]')
    edit = page.locator('[data-role="edit"]')

    check("the sheet offers the trip for editing", edit.is_hidden(), False)
    edit.dispatch_event("click")
    page.wait_for_timeout(250)
    check("editing reveals the plan form", start.is_hidden(), False)
    # The settings sit above the action: opening them pushes the button down, and
    # the thumb ends where the one thing to press is.
    stack = page.evaluate(
        """() => {
          const go = window.__q('[data-role="plan-go"]');
          const more = window.__q('[data-role="plan-more"]');
          if (!go || !more) return null;
          const FOLLOWING = 4;  // Node.DOCUMENT_POSITION_FOLLOWING
          return Boolean(more.compareDocumentPosition(go) & FOLLOWING);
        }"""
    )
    check("the fuel settings come before the plan button", stack, True)
    # The trip starts where the phone is: the field says so in words, and what it
    # sends is the position behind those words.
    check("the start defaults to where you are", start.input_value(), "Current location")
    check(
        "and it was asked for as the panel opened",
        page.evaluate("window.__geoRequests"),
        1,
    )
    check("and its destination", to.input_value(), "Saldanha")
    # The trip's own pane steps out of the way while the form is open.
    check(
        "the trip's ETA is hidden while editing",
        page.locator('[data-role="eta"]').is_hidden(),
        True,
    )

    # An empty destination is answered in the sheet: no rerun, no trigger.
    before = page.evaluate("window.__triggers.length")
    to.fill("")
    go.dispatch_event("click")
    page.wait_for_timeout(250)
    check(
        "an empty destination is refused without a round trip",
        page.evaluate("window.__triggers.length"),
        before,
    )
    check(
        "and the sheet says what is missing",
        page.locator('[data-role="plan-error"]').inner_text(),
        "Enter both a start and a destination.",
    )

    to.fill("Cape Town")
    go.dispatch_event("click")
    page.wait_for_timeout(400)
    plans = [
        item
        for item in page.evaluate("window.__triggers")
        if item["name"] == "plan"
    ]
    check("pressing Plan sends one plan trigger", len(plans), 1)
    if plans:
        value = plans[0]["value"]
        # The words "Current location" never leave the browser: the position
        # behind them does, so the planner has a point rather than a phrase.
        check(
            "the trigger carries the places",
            [value["start"], value["destination"]],
            ["-25.00000, 28.00000", "Cape Town"],
        )
        # id:seq is the protocol's guard against a stale value replanning twice.
        check("the trigger is discrete", bool(value.get("id")) and value.get("seq"), True)
        check(
            "it carries the vehicle settings",
            [value["tank"], value["unit"], value["radius"], value["incidents"]],
            [60, "km/L", 5.0, True],
        )

    drive_economy_unit(page, check)
    drive_feedback(page, check)


def drive_economy_unit(page, check):
    """The km/L ↔ L/100km switch converts the number in place.

    A relabel would be trivial and useless: what a driver wants is to type 15 and
    read the other unit's figure without doing arithmetic at a filling station.
    """
    economy = page.locator('[data-role="plan-economy"]')
    unit = page.locator('[data-role="plan-unit"]')
    label = page.locator('[data-role="plan-economy-label"]')

    # The economy is behind "Fuel & options", so open it the way a driver would.
    if not page.locator('[data-role="plan-more"]').evaluate("el => el.open"):
        page.locator('[data-role="plan-more"] > summary').dispatch_event("click")
        page.wait_for_timeout(300)

    economy.fill("15")
    page.wait_for_timeout(150)
    check(
        "the range follows the typed economy",
        page.locator('[data-role="plan-range"]').inner_text(),
        "About 900 km on a full tank.",
    )

    unit.dispatch_event("click")
    page.wait_for_timeout(200)
    check("one tap switches the unit", unit.inner_text(), "L/100km")
    # The label is uppercased by CSS, so compare what a reader sees.
    check("and the label agrees", label.inner_text().lower(), "economy (l/100km)")
    check("the number converted with it", economy.input_value(), "6.7")
    # The range must not move when only the unit changed: it is the same car.
    check(
        "the range is unchanged by the unit",
        page.locator('[data-role="plan-range"]').inner_text(),
        "About 900 km on a full tank.",
    )

    unit.dispatch_event("click")
    page.wait_for_timeout(200)
    check("switching back restores the number, not a rounding error",
          [unit.inner_text(), economy.input_value()], ["km/L", "15.0"])

    # The unit travels with the request, because Python has to know which one the
    # number is in before it can plan.
    economy.fill("8")
    unit.dispatch_event("click")
    page.wait_for_timeout(200)
    page.locator('[data-role="plan-go"]').dispatch_event("click")
    page.wait_for_timeout(400)
    plans = [
        item
        for item in page.evaluate("window.__triggers")
        if item["name"] == "plan"
    ]
    last = plans[-1]["value"] if plans else {}
    check("the trigger carries the unit", [last.get("unit"), last.get("economy")], ["L/100km", 12.5])


def drive_feedback(page, check):
    """The Suggestions button: a user's idea, on its way to a file on this machine.

    The delivery is the thing under test: one `suggest` trigger carrying the words
    and nothing else, sent once — and an empty box refused in the browser, because
    a round trip to say "you typed nothing" is a wasted one.
    """
    suggest = page.locator('[data-role="suggest"]')
    panel = page.locator('[data-role="suggestions"]')
    text = page.locator('[data-role="suggestion-text"]')
    send = page.locator('[data-role="suggestion-send"]')
    note = page.locator('[data-role="suggestion-note"]')

    check("the button says what it is", suggest.inner_text(), "Suggestions")

    suggest.dispatch_event("click")
    page.wait_for_timeout(250)
    check("tapping it opens the box", panel.is_hidden(), False)
    check(
        "and the box invites an idea",
        text.get_attribute("placeholder"),
        "What would make this better?",
    )

    # An empty suggestion is refused here, with no round trip.
    before = page.evaluate("window.__triggers.length")
    send.dispatch_event("click")
    page.wait_for_timeout(200)
    check(
        "an empty suggestion is refused without a round trip",
        page.evaluate("window.__triggers.length"),
        before,
    )
    check(
        "and the box says what is missing",
        note.inner_text(),
        "Write a suggestion first.",
    )

    # A real one: exactly one trigger, carrying what was written.
    text.fill("Let me pin a stop I always use.   ")
    send.dispatch_event("click")
    page.wait_for_timeout(300)
    sent = [
        item
        for item in page.evaluate("window.__triggers")
        if item["name"] == "suggest"
    ]
    check("sending files exactly one suggestion", len(sent), 1)
    if sent:
        value = sent[0]["value"]
        # Trimmed at the browser, so the inbox does not collect stray spaces.
        check(
            "and it carries what was written",
            value["text"],
            "Let me pin a stop I always use.",
        )
        check("the trigger is discrete", bool(value.get("id")) and value.get("seq"), True)
        # Privacy, asserted rather than promised: the words, and no trip with them.
        check(
            "and nothing about the trip goes with it",
            sorted(value.keys()),
            ["id", "seq", "text"],
        )


if __name__ == "__main__":
    raise SystemExit(main())
