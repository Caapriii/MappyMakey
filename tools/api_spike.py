"""Serve the island's payload over HTTP, from the same code Streamlit calls.

Not a shipped API — a spike that tests the seam (ADR 0033). If the island renders
and drives from bytes that crossed a socket, the backend is proven
renderer-agnostic and the APK estimate is real rather than promised.

Standard library on purpose: no dependency is added to prove something a hundred
lines can prove, and nothing here is on the path the app ships on.

    python tools/api_spike.py --port 8910
    curl -s localhost:8910/payload | head -c 400
    curl -s -X POST localhost:8910/plan \
        -d '{"start":"Johannesburg","destination":"Durban","tank":60,
             "economy":12,"unit":"km/L","radius":5,"incidents":true,"avoid":true}'

`POST /plan` takes the body the sheet's trigger already carries and runs the real
planner through `trip_planning.plan_route` — the half with no session state in it.
That is the whole port: replace `setTriggerValue` with a fetch.
"""

import argparse
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import nav_harness  # noqa: E402
import page_model  # noqa: E402
import plan_inputs  # noqa: E402
import trip_planning  # noqa: E402
from stop_view import resolve_selection  # noqa: E402

# What the page tells the island it has today, so the payload matches byte for byte.
FRAME_PX = 900
INPUTS = {
    "start": "",
    "destination": "Saldanha",
    "tank_size": 60,
    "economy_km_per_l": 12.0,
    "alternatives_radius": 5.0,
    "show_incidents": True,
    "avoid_blocked": True,
}


def synthetic_payload():
    """The real assembly over a synthesised route: no provider, no network."""
    trip = nav_harness.route()
    inputs = plan_inputs.stored_inputs({plan_inputs.INPUTS_KEY: dict(INPUTS)})
    return page_model.build_map_payload(
        trip,
        resolve_selection(trip, None, inputs.alternatives_radius),
        inputs,
        FRAME_PX,
    )


def live_payload(request):
    """The real planner, then the real assembly. Both halves of ADR 0019."""
    inputs = plan_inputs.normalise(request, plan_inputs.stored_inputs({}))
    route, error = trip_planning.plan_route(
        start=inputs.start,
        destination=inputs.destination,
        tank_size=inputs.tank_size,
        economy_km_per_l=inputs.economy_km_per_l,
        show_incidents=inputs.show_incidents,
        avoid_blocked=inputs.avoid_blocked,
    )
    if error or not route:
        return {"error": error or "No route", "plan": plan_inputs.plan_payload(
            inputs, error=error)}
    payload = page_model.build_map_payload(
        route, resolve_selection(route, None, inputs.alternatives_radius),
        inputs, FRAME_PX,
    )
    if route.get("plan_pending"):
        try:
            finished = trip_planning.finish_plan(route)
            if finished:
                route = finished
                payload = page_model.build_map_payload(
                    route, resolve_selection(route, None, inputs.alternatives_radius),
                    inputs, FRAME_PX,
                )
        except Exception as failure:  # noqa: BLE001 - the first half is still good
            payload["second_phase_error"] = f"{type(failure).__name__}: {failure}"
    return payload


class Handler(BaseHTTPRequestHandler):
    server_version = "MappyMakeySpike/1.0"

    def _send(self, body, status=200):
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        # The APK is another origin, and a webview is still a browser.
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith("/healthz"):
            self._send({"ok": True})
        elif self.path.startswith("/payload"):
            try:
                self._send(synthetic_payload())
            except Exception as error:  # noqa: BLE001 - a spike reports, never crashes
                self._send({"error": f"{type(error).__name__}: {error}"}, 500)
        else:
            self._send({"error": "not found"}, 404)

    def do_POST(self):
        if not self.path.startswith("/plan"):
            self._send({"error": "not found"}, 404)
            return
        length = int(self.headers.get("Content-Length") or 0)
        try:
            request = json.loads(self.rfile.read(length) or b"{}")
        except ValueError as error:
            self._send({"error": f"bad json: {error}"}, 400)
            return
        try:
            self._send(live_payload(request))
        except Exception as error:  # noqa: BLE001
            self._send({"error": f"{type(error).__name__}: {error}"}, 500)

    def log_message(self, fmt, *args):
        sys.stderr.write("api_spike: " + (fmt % args) + "\n")


def in_thread(port=0):
    """A server on a free port, for tests: returns ``(server, thread)``."""
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8910)
    args = parser.parse_args(argv)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"api spike on http://127.0.0.1:{args.port}/  (GET /payload, POST /plan)")
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
