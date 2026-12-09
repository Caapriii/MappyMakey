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

            page.fill('[data-role="plan-to"]', DESTINATION)
            page.click('[data-role="plan-go"]')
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
