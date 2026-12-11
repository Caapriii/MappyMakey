"""Drive the APK's client through the API: plan a trip, start, get a fix.

This is the gate for the web bundle an Android wrapper will ship. It starts the real
API, serves the real bundle (`tools/build_web.py`), opens it in a browser with
geolocation, plans a real trip through the island's own form, starts navigation and
pushes a fix. If it passes, the app works without Streamlit — which is the whole
claim (ADR 0033).

    python tools/apk_check.py --executable /opt/helium-browser-bin/helium

Needs a routing provider for the plan, so it is a release gate, not a unit test.
"""

import argparse
import functools
import socket
import sys
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import api.server as api  # noqa: E402
import build_web  # noqa: E402

START = (-26.2041, 28.0473)
DESTINATION = "Durban"


def _closed_port():
    """A port nothing listens on: yesterday's tunnel, or a typo."""
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


def run(executable=None):
    from playwright.sync_api import sync_playwright

    target = build_web.build(ROOT / "var" / "web" / "check")
    handler = functools.partial(SimpleHTTPRequestHandler, directory=str(target))
    page_server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=page_server.serve_forever, daemon=True).start()
    api_server, _ = api.in_thread(0)
    api_port = api_server.server_address[1]
    page_port = page_server.server_address[1]

    results = []

    def check(label, actual, expected):
        ok = actual == expected
        results.append(ok)
        print(("PASS " if ok else "FAIL ") + label)
        if not ok:
            print(f"   expected: {expected!r}")
            print(f"   actual  : {actual!r}")

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                executable_path=executable, args=["--disable-gpu-sandbox"]
            )
            context = browser.new_context(
                viewport={"width": 430, "height": 900}, has_touch=True
            )
            context.grant_permissions(
                ["geolocation", "clipboard-read", "clipboard-write"],
                origin=f"http://127.0.0.1:{page_port}",
            )
            context.set_geolocation({"latitude": START[0], "longitude": START[1]})
            page = context.new_page()
            page.set_default_timeout(180000)
            page.goto(
                f"http://127.0.0.1:{page_port}/?api=http://127.0.0.1:{api_port}",
                wait_until="domcontentloaded",
            )

            # The island is mounted against the API's bootstrap payload.
            page.wait_for_selector('[data-role="plan-to"]')
            page.wait_for_timeout(2500)
            state = page.evaluate("() => !!document.querySelector('.mm-map')")
            check("the island mounts with no Streamlit", state, True)

            # First launch asks which car, before anything else is usable. Fresh
            # browser context, so this is a genuine first launch.
            page.wait_for_selector('[data-role="car-form"]:not([hidden])')
            check(
                "first launch asks which car",
                page.is_visible('[data-role="car-name"]'),
                True,
            )
            page.fill('[data-role="car-name"]', "Bakkie")
            page.fill('[data-role="car-tank"]', "60")
            page.fill('[data-role="car-economy"]', "12")
            page.click('[data-role="car-save"]')
            stored_cars = page.evaluate(
                "() => localStorage.getItem('mappyMakey.cars') || ''"
            )
            check("and keeps the car on the device", "Bakkie" in stored_cars, True)
            check(
                "the question closes once answered",
                page.is_visible('[data-role="car-name"]'),
                False,
            )

            # A second car, and switching between them: the selector is the switch.
            # The picker lives in the fuel disclosure, so that has to be open.
            page.evaluate(
                "() => { const more = document.querySelector('.mm-plan__more');"
                " if (more) more.open = true; }"
            )
            page.click('[data-role="car-add"]')
            page.wait_for_selector('[data-role="car-form"]:not([hidden])')
            page.fill('[data-role="car-name"]', "Runabout")
            page.fill('[data-role="car-tank"]', "40")
            page.fill('[data-role="car-economy"]', "16")
            page.click('[data-role="car-save"]')
            options = page.evaluate(
                """() => [...document.querySelectorAll('[data-role="car-select"] option')]
                         .map((option) => option.textContent)"""
            )
            check("a second car is one form away", len(options), 2)
            page.select_option('[data-role="car-select"]', index=0)
            tank_now = page.evaluate(
                "() => (document.querySelector('[data-role=\"plan-tank\"]') || {}).value"
            )
            check("switching cars swaps the numbers", tank_now, "60")

            # Everything the server is ever sent, so the privacy claim is checked
            # rather than merely asserted.
            plan_bodies = []
            page.on(
                "request",
                lambda request: plan_bodies.append(request.post_data or "")
                if request.method == "POST" and request.url.endswith("/plan")
                else None,
            )

            def field(role):
                """The visible copy of a plan field.

                The island renders the plan pane more than once (the sheet and the
                fallback layout), so a plain selector can land on the hidden one.
                """
                return page.locator(f'[data-role="{role}"]:visible').first

            field("plan-to").fill(DESTINATION)
            # "Fuel & options" is a collapsed disclosure, and the tank lives inside it.
            # Opening it directly rather than tapping the summary keeps the check about
            # the values, not about where a thumb lands.
            page.evaluate(
                "() => { const more = document.querySelector('.mm-plan__more');"
                " if (more) more.open = true; }"
            )
            # A tank that cannot reach Durban needs a fuel stop, and a stop is the only
            # way to check the tap. At the default 60 L × 12 km/L (720 km) this 570 km
            # trip is one tank and the planner correctly finds no stop — which is
            # exactly how a crashing second phase stayed invisible.
            field("plan-tank").fill("30")
            field("plan-radius").select_option("10")
            field("plan-go").click()
            page.wait_for_selector('[data-role="sheet"][data-mode="trip"]')

            def instance():
                return page.evaluate(
                    """() => {
                      const found = document.querySelector(".mm-map");
                      const i = found && found.__mmInstance;
                      if (!i) return null;
                      const text = (role) => {
                        const el = document.querySelector(`[data-role="${role}"]`);
                        return el ? el.textContent : "";
                      };
                      return {
                        coordinates: (i.coordinates || []).length,
                        incidents: i.markers.incidents.length,
                        stops: ((i.payload && i.payload.stops) || []).length,
                        navigating: i.navigating,
                        position: Boolean(i.position),
                        token: i.payload && i.payload.token,
                        title: text("sheet-title"),
                        banner: text("banner"),
                        distance: text("distance"),
                      };
                    }"""
                )

            trip = instance()
            check("a real plan arrives over HTTP", trip and trip["coordinates"] > 100, True)
            check("and it carries a token for the next call", bool(trip["token"]), True)
            check("the sheet is the trip's now", (trip["title"] or "").startswith("5"), True)
            check(
                "the car's name never leaves the device",
                any("Bakkie" in body for body in plan_bodies),
                False,
            )

            # The fuel half is a second request, seconds after the road (ADR 0019).
            # Sampling before it lands is how "0 stops" looked like a plan, so this
            # waits — and a timeout is itself the finding.
            try:
                page.wait_for_function(
                    "() => { const i = document.querySelector('.mm-map').__mmInstance;"
                    " return Boolean(i && i.payload && (i.payload.stops || []).length); }",
                    timeout=180000,
                )
                stops_arrived = True
            except Exception:  # noqa: BLE001 - a timeout here is the answer
                stops_arrived = False
            trip = instance()
            check("the second phase delivers fuel stops", stops_arrived, True)
            print(f"   stops: {trip['stops']}")

            # ---- Stops between start and destination ------------------------------
            # "Harrismith" and "Estcourt" both sit on the N3 between Johannesburg and
            # Durban, so a route through them is a route that visibly detours by
            # nothing — and the assertion is geometric, not "the server said yes".
            HARRISMITH = (-28.2727, 29.1299)

            def open_editor():
                """Back to the form, when a planned trip has left the sheet showing the trip.

                Idempotent: in plan mode the Edit button is inside the trip header, which
                is hidden, so clicking it then is a click on nothing.
                """
                if page.locator('[data-role="plan-pane"]:not([hidden])').count():
                    return
                page.click('[data-role="edit"]')
                page.wait_for_selector('[data-role="plan-pane"]:not([hidden])')

            open_editor()

            # From offers suggestions too, and picking one stops the phone being the
            # start — but until it is touched, "Current location" is what is sent.
            page.fill('[data-role="plan-start"]', "joha")
            page.wait_for_selector(
                '[data-role="plan-suggestions"]:not([hidden])', timeout=45000
            )
            check(
                "the from field offers suggestions too",
                page.locator(".mm-plan__suggestion").count() > 0,
                True,
            )
            page.locator(".mm-plan__suggestion").first.click()
            page.wait_for_timeout(200)
            from_value = page.evaluate(
                "() => (document.querySelector('[data-role=\"plan-start\"]') || {}).value"
            )
            check("and picking one replaces Current location", from_value == "Current location", False)

            # Autocomplete: type three letters, stop, and the island asks once — then
            # the answer arrives through the payload like everything else.
            page.fill('[data-role="plan-to"]', "durb")
            page.wait_for_selector(
                '[data-role="plan-suggestions"]:not([hidden])', timeout=45000
            )
            suggestion_count = page.locator(".mm-plan__suggestion").count()
            check("typing a place offers suggestions", suggestion_count > 0, True)
            first_suggestion = page.locator(".mm-plan__suggestion").first.inner_text()
            page.locator(".mm-plan__suggestion").first.click()
            picked = page.evaluate(
                """() => ({
                  value: (document.querySelector('[data-role="plan-to"]') || {}).value || "",
                  open: !document.querySelector('[data-role="plan-suggestions"]').hidden,
                })"""
            )
            check("tapping one fills the field", picked["value"], first_suggestion.strip())
            check("and closes the list", picked["open"], False)

            page.fill('[data-role="plan-to"]', DESTINATION)

            page.click('[data-role="plan-add-via"]')
            rows = page.locator('[data-role="via"]')
            check("the + adds a stop row", rows.count(), 1)
            page.locator('[data-role="via-input"]').first.fill("Harrismith")
            page.click('[data-role="plan-go"]')
            page.wait_for_selector('[data-role="sheet"][data-mode="trip"]')
            page.wait_for_function(
                # The echo is the proof the server took the stop: the payload's plan
                # pane is rebuilt from validated inputs, not from the request.
                "() => { const i = document.querySelector('.mm-map').__mmInstance;"
                " const plan = (i && i.payload && i.payload.plan) || {};"
                " return Boolean(plan.waypoints && plan.waypoints.length); }",
                timeout=180000,
            )

            def route_state():
                return page.evaluate(
                    """() => {
                      const island = document.querySelector(".mm-map").__mmInstance;
                      const data = island.payload || {};
                      return {
                        waypoints: (data.plan || {}).waypoints || [],
                        rows: [...document.querySelectorAll('[data-role="via-input"]')]
                          .map((input) => input.value),
                        coordinates: (island.coordinates || []).length,
                        line: ((data.line || {}).geometry || {}).coordinates || [],
                      };
                    }"""
                )

            with_stop = route_state()
            check("the stop survives the round trip", with_stop["waypoints"], ["Harrismith"])
            check("and its row is still there", with_stop["rows"], ["Harrismith"])

            def nearest_km(line, point):
                """Closest approach of the route to a point, in km (haversine)."""
                import math

                def km(a, b):
                    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
                    h = (
                        math.sin((lat2 - lat1) / 2) ** 2
                        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
                    )
                    return 2 * 6371 * math.asin(math.sqrt(h))

                return min(
                    (km((lon, lat), (point[1], point[0])) for lon, lat in line),
                    default=float("inf"),
                )

            approach = nearest_km(with_stop["line"], HARRISMITH)
            check("the route goes through the stop", approach < 20, True)
            print(f"   closest approach to the stop: {approach:.1f} km")

            # Removing a stop is one tap on its row, and the next plan is direct again.
            open_editor()
            page.click('[data-role="via-remove"]')
            check("× removes the row", page.locator('[data-role="via"]').count(), 0)

            # Two stops, dragged into each other: order is the meaning, so the payload
            # has to come back in the order the rows are in, not the order typed.
            open_editor()
            page.click('[data-role="plan-add-via"]')
            page.click('[data-role="plan-add-via"]')
            inputs = page.locator('[data-role="via-input"]')
            inputs.nth(0).fill("Harrismith")
            inputs.nth(1).fill("Estcourt")
            page.wait_for_timeout(200)
            handles = page.locator('[data-role="via-handle"]')
            first_box = handles.nth(0).bounding_box()
            second_box = handles.nth(1).bounding_box()
            page.mouse.move(first_box["x"] + 20, first_box["y"] + 20)
            page.mouse.down()
            page.mouse.move(second_box["x"] + 20, second_box["y"] + 30, steps=10)
            page.mouse.up()
            page.wait_for_timeout(200)
            dragged = route_state()["rows"]
            check("dragging a stop swaps the order", dragged, ["Estcourt", "Harrismith"])
            check(
                "and the wiggle is only while dragging",
                page.locator('[data-role="plan-vias"].is-wiggle').count(),
                0,
            )

            page.click('[data-role="plan-go"]')
            page.wait_for_selector('[data-role="sheet"][data-mode="trip"]')
            page.wait_for_function(
                "() => { const i = document.querySelector('.mm-map').__mmInstance;"
                " return Boolean(i && i.payload && (i.payload.plan || {}).waypoints"
                "   && i.payload.plan.waypoints.length === 2); }",
                timeout=180000,
            )
            check(
                "the plan is sent in the order on screen",
                route_state()["waypoints"],
                ["Estcourt", "Harrismith"],
            )

            # The fuel half of *this* plan, before anything taps a fuel dot: the road
            # arrives first and the stops follow a moment later (ADR 0019).
            page.wait_for_function(
                "() => { const i = document.querySelector('.mm-map').__mmInstance;"
                " return Boolean(i && i.payload && (i.payload.stops || []).length); }",
                timeout=180000,
            )

            # A tap on a fuel stop: the island posts it, the API resolves the stop and
            # its alternatives, and answers with a payload. This was a no-op in the
            # first APK build. The dot can sit under the sheet at this viewport, and
            # hit-testing is `ui_audit`'s job, so the tap is dispatched directly.
            page.evaluate(
                "() => { const dot = document.querySelector('.mm-dot--stop');"
                " if (dot) dot.click(); }"
            )
            page.wait_for_selector(".mm-dot--stop.is-selected")
            opened = page.evaluate(
                """() => {
                  const island = document.querySelector(".mm-map").__mmInstance;
                  const data = island.payload || {};
                  return {
                    selected: (data.stops || []).filter((s) => s.selected).length,
                    alternatives: (data.alternatives || []).length,
                  };
                }"""
            )
            check("a stop tap opens it", opened["selected"], 1)
            check("and its alternatives arrive", opened["alternatives"] > 0, True)
            print(f"   alternatives: {opened['alternatives']}")

            page.evaluate(
                "() => document.querySelector('.mm-dot--stop.is-selected')?.click()"
            )
            page.wait_for_function(
                "() => !document.querySelector('.mm-dot--stop.is-selected')",
                timeout=60000,
            )
            closed = page.evaluate(
                """() => {
                  const island = document.querySelector(".mm-map").__mmInstance;
                  const data = island.payload || {};
                  return {
                    selected: (data.stops || []).filter((s) => s.selected).length,
                    alternatives: (data.alternatives || []).length,
                  };
                }"""
            )
            check("a second tap closes it", closed["selected"], 0)
            check("and the alternatives go with it", closed["alternatives"], 0)

            page.click('[data-role="start"]')
            page.wait_for_timeout(2500)
            # A fix from the device: the follow loop has to react to it with no rerun.
            context.set_geolocation(
                {"latitude": START[0] + 0.02, "longitude": START[1] + 0.02}
            )
            page.wait_for_timeout(3000)
            driving = instance()
            check("start drives without a rerun", driving["navigating"], True)
            check("and the guidance card is up", bool(driving["banner"]), True)
            check("and a device fix reaches the map", driving["position"], True)
            print(f"   distance: {driving['distance']!r}   banner: {driving['banner'][:48]!r}")

            # The launch textbox. A trycloudflare address changes every time the
            # tunnel restarts, so the app asks on *every* launch and keeps the old
            # value only as a pre-fill.
            setup = context.new_page()
            setup.set_default_timeout(60000)
            setup.goto(
                f"http://127.0.0.1:{page_port}/?setup=1", wait_until="domcontentloaded"
            )
            setup.wait_for_selector('input[name="api"]')
            check(
                "with no tunnel the app asks for one",
                setup.is_visible('input[name="api"]'),
                True,
            )
            setup.fill('input[name="api"]', f"http://127.0.0.1:{api_port}")
            setup.click("#mm-tunnel-save")
            # Mounted is not drawn: the island mounts first and the sheet paints after.
            setup.wait_for_function(
                "() => { const m = document.querySelector('.mm-map');"
                " return Boolean(m && m.__mmInstance); }",
                timeout=60000,
            )
            setup.wait_for_selector('[data-role="sheet"][data-mode="plan"]')
            booted = setup.evaluate(
                """() => {
                  const tos = [...document.querySelectorAll('[data-role="plan-to"]')];
                  return {
                    mounted: Boolean(document.querySelector(".mm-map").__mmInstance),
                    asked: Boolean(document.querySelector("#mm-tunnel-save")),
                    reachable: tos.some((el) => el.getClientRects().length > 0),
                  };
                }"""
            )
            check("and boots against the tunnel it was given", booted["mounted"], True)
            check("the box goes away once it is connected", booted["asked"], False)
            check("and the plan inputs are reachable", booted["reachable"], True)

            # A relaunch asks again: the address is a launch fact, not a setting. This
            # is a fresh page with the same storage, which is what tapping the icon
            # after the tunnel has restarted looks like.
            relaunch = context.new_page()
            relaunch.set_default_timeout(60000)
            relaunch.goto(f"http://127.0.0.1:{page_port}/", wait_until="domcontentloaded")
            relaunch.wait_for_selector("#mm-tunnel-save")
            asked_again = relaunch.evaluate(
                """() => ({
                  box: Boolean(document.querySelector("#mm-tunnel-save")),
                  mounted: Boolean(
                    (document.querySelector(".mm-map") || {}).__mmInstance
                  ),
                  prefilled: (document.querySelector('input[name="api"]') || {}).value || "",
                })"""
            )
            check("a relaunch asks for the tunnel again", asked_again["box"], True)
            check("and does not guess at it", bool(asked_again["prefilled"]), True)
            check("and shows no map until it has one", asked_again["mounted"], False)

            # The shortcut that makes asking every launch reasonable: copy the link
            # from the cloudflared output, tap once.
            relaunch.evaluate(
                "(value) => navigator.clipboard.writeText(value)",
                f"http://127.0.0.1:{api_port}",
            )
            relaunch.click("#mm-tunnel-paste")
            relaunch.wait_for_function(
                "() => Boolean((document.querySelector('.mm-map') || {}).__mmInstance)",
                timeout=60000,
            )
            pasted = relaunch.evaluate(
                """() => ({
                  box: Boolean(document.querySelector("#mm-tunnel-save")),
                  mounted: Boolean(
                    (document.querySelector(".mm-map") || {}).__mmInstance
                  ),
                })"""
            )
            check("a pasted link connects in one tap", pasted["mounted"], True)
            check("and the box closes", pasted["box"], False)

            # A dead address is the failure a driver actually hits: yesterday's link.
            # It has to say so, and it must not boot a map with no UI behind it.
            dead = _closed_port()
            stale = context.new_page()
            stale.set_default_timeout(60000)
            stale.goto(
                f"http://127.0.0.1:{page_port}/?api=http://127.0.0.1:{dead}",
                wait_until="domcontentloaded",
            )
            stale.wait_for_selector("#mm-tunnel-error")
            stale_state = stale.evaluate(
                """() => {
                  const error = document.querySelector("#mm-tunnel-error");
                  return {
                    box: Boolean(document.querySelector("#mm-tunnel-save")),
                    said: Boolean(error && !error.hidden && error.textContent.length > 20),
                    // The page ships the island's markup as a shell, so "not mounted"
                    // is the instance, not the class: a shell is the same either way.
                    mounted: Boolean(
                      (document.querySelector(".mm-map") || {}).__mmInstance
                    ),
                  };
                }"""
            )
            check("a dead tunnel puts the box back", stale_state["box"], True)
            check("and says why", stale_state["said"], True)
            check("and mounts no map behind it", stale_state["mounted"], False)

            # And a wrong paste is refused at the door rather than after a reload.
            stale.fill('input[name="api"]', f"http://127.0.0.1:{dead}")
            stale.click("#mm-tunnel-save")
            stale.wait_for_function(
                "() => { const e = document.querySelector('#mm-tunnel-error');"
                " return Boolean(e && !e.hidden"
                " && /Nothing answered/.test(e.textContent)); }",
                timeout=60000,
            )
            refused = stale.evaluate(
                """() => ({
                  box: Boolean(document.querySelector("#mm-tunnel-save")),
                  mounted: Boolean(
                    (document.querySelector(".mm-map") || {}).__mmInstance
                  ),
                })"""
            )
            check("a wrong address is refused, not loaded", refused["box"], True)
            check("and still mounts nothing", refused["mounted"], False)
            browser.close()
    finally:
        page_server.shutdown()
        api_server.shutdown()

    failed = results.count(False)
    print(f"{len(results) - failed}/{len(results)} checks passed")
    return 1 if failed else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--executable", default=None)
    args = parser.parse_args(argv)
    try:
        import playwright  # noqa: F401
    except ImportError:
        print("playwright is not installed: pip install playwright")
        return 2
    return run(args.executable)


if __name__ == "__main__":
    raise SystemExit(main())
