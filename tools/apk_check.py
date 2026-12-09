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
            context.grant_permissions(["geolocation"], origin=f"http://127.0.0.1:{page_port}")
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

            # The launch textbox: with no tunnel configured, the app asks for one and
            # then boots against whatever was pasted (the only way a phone behind a
            # cloudflared tunnel is ever pointed anywhere).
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
            check("the box does not come back", booted["asked"], False)
            check("and the plan inputs are reachable", booted["reachable"], True)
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
