"""The API the APK talks to. Standard library, no framework, no session.

Three things make this stateless enough to be a real endpoint:

* a plan answers with a **token**, because a plan arrives in two phases (ADR 0019)
  and a recalculation needs the route the driver is on. The token maps to one stored
  route, and nothing else lives server-side.
* every trigger's message is already a small JSON body — the client's `id:seq` was
  designed for exactly this (docs/payload.md).
* the payload builder is the page's own (`page_model.build_map_payload`), so the
  island needs no changes to run against it.

    python -m api --port 8912        # or: python tools/api_spike.py (the old spike)
    curl -s localhost:8912/healthz
    curl -s -X POST localhost:8912/plan -d '{"start":"Johannesburg",
        "destination":"Durban","tank":60,"economy":12,"unit":"km/L",
        "radius":5,"incidents":true,"avoid":true}'

`MAPPYMAKEY_API_KEY` turns on the `X-Api-Key` check; unset means open, which is what
a phone on a desk wants while it is being built.
"""

import argparse
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import plan_inputs  # noqa: E402
import suggestions  # noqa: E402
import trip_planning  # noqa: E402
from basemap import tiles_config  # noqa: E402
from page_model import build_map_payload  # noqa: E402
from stop_view import resolve_selection  # noqa: E402

# The frame the island is told it has. In the APK the webview hands over its real
# height through `?frame=`; this is the fallback.
FRAME_PX = 900
# A route is kept for a drive, not a session: long enough for a recalculation three
# hours in, short enough that a dead phone does not pin memory for a day.
TOKEN_TTL_S = 12 * 3600
MAX_ROUTES = 16
# One client, one quota. The providers bill per request, so a runaway loop has to
# meet a wall before it meets TomTom.
RATE_LIMIT = 120
RATE_WINDOW_S = 60

STORE = {}
STORE_LOCK = threading.Lock()
CALLS = {}


def _now():
    return time.monotonic()


class TokenStore:
    """Token → (route, inputs), bounded and expiring. The API's only state."""

    def put(self, token, route, inputs):
        with STORE_LOCK:
            STORE[token] = (route, inputs, _now() + TOKEN_TTL_S)
            while len(STORE) > MAX_ROUTES:
                oldest = min(STORE, key=lambda key: STORE[key][2])
                STORE.pop(oldest, None)

    def get(self, token):
        with STORE_LOCK:
            entry = STORE.get(token)
            if not entry:
                return None
            route, inputs, expires = entry
            if expires <= _now():
                STORE.pop(token, None)
                return None
            return route, inputs


TOKENS = TokenStore()


def rate_limited(key):
    """A fixed window per caller. Enough to stop a loop, not a load balancer."""
    now = _now()
    with STORE_LOCK:
        window = CALLS.get(key)
        if not window or now - window[0] > RATE_WINDOW_S:
            CALLS[key] = (now, 1)
            return False
        count = window[1] + 1
        CALLS[key] = (window[0], count)
        return count > RATE_LIMIT


def _tiled(payload):
    """Every answer carries the tileset, the way `render_map` does for the page.

    A payload without `tiles` builds a style with no source: the map mounts, loads,
    and draws nothing. That failure looked exactly like a broken bridge.
    """
    if isinstance(payload, dict):
        payload.setdefault("tiles", tiles_config())
    return payload


def bootstrap_payload(frame_px=FRAME_PX):
    """The screen before a plan: the sheet's form, nothing on the map."""
    inputs = plan_inputs.stored_inputs({})
    return _tiled(
        build_map_payload(None, resolve_selection(None, None, 0), inputs, frame_px)
    )


def plan_payload(request, frame_px=FRAME_PX):
    """Plan the road, hand back the payload and the token for its second half."""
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
    token = os.urandom(9).hex()
    TOKENS.put(token, route, inputs)
    payload = build_map_payload(
        route, resolve_selection(route, None, inputs.alternatives_radius),
        inputs, frame_px,
    )
    payload["token"] = token
    return payload



def finish_payload(token, frame_px=FRAME_PX):
    """The second half of a plan: fuel stops and incidents, then the payload.

    A separate request because a plan arrives in two phases (ADR 0019) and the client
    is the thing that draws the road while this runs.
    """
    found = TOKENS.get(token)
    if not found:
        return {"error": "unknown or expired token", "expired": True}
    route, inputs = found
    if route.get("plan_pending"):
        trip_planning.finish_plan(route)
    payload = build_map_payload(
        route, resolve_selection(route, None, inputs.alternatives_radius),
        inputs, frame_px,
    )
    payload["token"] = token
    return payload


def recalc_payload(request, frame_px=FRAME_PX):
    """Re-plan from the driver's position. The token names the route to replace."""
    token = str(request.get("token") or "")
    found = TOKENS.get(token)
    if not found:
        return {"error": "unknown or expired token", "expired": True}
    route, inputs = found
    planned, error = trip_planning.recalc_route(
        request, route, inputs.show_incidents, inputs.avoid_blocked,
    )
    if error or not planned:
        payload = build_map_payload(
            route, resolve_selection(route, None, inputs.alternatives_radius),
            inputs, frame_px,
        )
        payload["token"] = token
        payload["recalc_error"] = error or "Could not recalculate"
        return payload
    TOKENS.put(token, planned, inputs)
    payload = build_map_payload(
        planned, resolve_selection(planned, None, inputs.alternatives_radius),
        inputs, frame_px,
    )
    payload["token"] = token
    payload["replanned"] = True
    return payload


def traffic_payload(token):
    """The live poll: fresh incidents for the route the driver is on (ADR 0033).

    Deliberately small — the client already holds the line — and in the payload's own
    shape, so a client merges it instead of learning a second format.
    """
    found = TOKENS.get(token)
    if not found:
        return {"error": "unknown or expired token", "expired": True}
    route, inputs = found
    refreshed = trip_planning.with_live_incidents(
        route,
        route.get("start"),
        route.get("end"),
        inputs.show_incidents,
        inputs.avoid_blocked,
        trip_planning.stop_positions(route.get("stops") or ()),
    )
    TOKENS.put(token, refreshed, inputs)
    rebuilt = build_map_payload(
        refreshed, resolve_selection(refreshed, None, inputs.alternatives_radius),
        inputs, FRAME_PX,
    )
    return {"incidents": rebuilt.get("incidents") or [], "token": token}


def suggest_payload(request):
    """One idea from the driver, filed on the machine that serves the app."""
    seq = request.get("seq")
    try:
        record = suggestions.record(
            request.get("text"),
            seq=seq,
            context={"has_route": bool(request.get("has_route"))},
        )
    except suggestions.SuggestionRejected as error:
        return {"seq": seq, "error": str(error)}
    except OSError:
        return {"seq": seq, "error": "Could not save that just now. Try again."}
    return {
        "seq": seq,
        "id": record["id"],
        "ack": "Thank you — the developer reads every one of these.",
    }


class Api(BaseHTTPRequestHandler):
    """The routes, one per thing the island can ask for."""

    server_version = "MappyMakey/1.0"

    def _send(self, body, status=200):
        # Every answer carries the tileset (see `_tiled`): one place, so no route can
        # forget it and hand the client a map with no source.
        body = _tiled(body)
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        # The APK is another origin, and a webview is still a browser.
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Api-Key")
        self.end_headers()
        self.wfile.write(data)

    def _key(self):
        return self.headers.get("X-Api-Key") or self.client_address[0]

    def _allowed(self):
        """The key check and the quota, in the order that costs least first."""
        expected = os.getenv("MAPPYMAKEY_API_KEY")
        if expected and self.headers.get("X-Api-Key") != expected:
            self._send({"error": "unauthorised"}, 401)
            return False
        if rate_limited(self._key()):
            self._send({"error": "too many requests"}, 429)
            return False
        return True

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        try:
            return json.loads(self.rfile.read(length) or b"{}") if length else {}
        except ValueError:
            return None

    def do_OPTIONS(self):
        # The preflight a webview sends before the first POST with a key header.
        self._send({})

    def do_GET(self):
        if not self._allowed():
            return
        path, _, query = self.path.partition("?")
        params = dict(
            part.split("=", 1) for part in query.split("&") if "=" in part
        )
        if path.startswith("/healthz"):
            self._send({"ok": True})
        elif path.startswith("/bootstrap"):
            self._send(bootstrap_payload())
        elif path.startswith("/traffic"):
            self._send(traffic_payload(params.get("token", "")))
        elif path.startswith("/plan/"):
            self._send(finish_payload(path[len("/plan/"):]))
        else:
            self._send({"error": "not found"}, 404)

    def do_POST(self):
        if not self._allowed():
            return
        body = self._body()
        if body is None:
            self._send({"error": "bad json"}, 400)
            return
        path, _, _ = self.path.partition("?")
        if path.startswith("/plan"):
            self._send(plan_payload(body))
        elif path.startswith("/recalc"):
            self._send(recalc_payload(body))
        elif path.startswith("/suggest"):
            self._send(suggest_payload(body))
        else:
            self._send({"error": "not found"}, 404)

    def log_message(self, fmt, *args):
        sys.stderr.write("api: " + (fmt % args) + "\n")


def in_thread(port=0):
    """A server on a free port, for tests: returns ``(server, thread)``."""
    server = ThreadingHTTPServer(("127.0.0.1", port), Api)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def main(argv=None):
    parser = argparse.ArgumentParser(description="The MappyMakey API.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8912)
    args = parser.parse_args(argv)
    server = ThreadingHTTPServer((args.host, args.port), Api)
    print(f"api on http://{args.host}:{args.port}/  (POST /plan, GET /plan/<token>,"
          " GET /traffic?token=, POST /recalc, POST /suggest, GET /bootstrap)")
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
