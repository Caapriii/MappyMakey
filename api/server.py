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
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import plan_inputs  # noqa: E402
import place_suggest  # noqa: E402
import stop_view  # noqa: E402
import suggestions  # noqa: E402
import trip_planning  # noqa: E402
from basemap import TILES_ENV, tiles_config  # noqa: E402
from page_model import build_map_payload  # noqa: E402
from stop_view import resolve_selection  # noqa: E402

# The API serves the extract itself, so a phone behind a cloudflared tunnel gets plans
# and tiles from one address. Range requests from disk are ~2 ms — the reason ADR 0025
# is fast (ADR 0033).
TILES_ROUTE = "/tiles/za.pmtiles"
TILES_FILE = Path(__file__).resolve().parent.parent / "static" / "tiles" / "za.pmtiles"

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
    """Token → (route, inputs, open stop), bounded and expiring. The API's only state."""

    def put(self, token, route, inputs, selected=None):
        with STORE_LOCK:
            STORE[token] = (route, inputs, _now() + TOKEN_TTL_S, selected)
            while len(STORE) > MAX_ROUTES:
                oldest = min(STORE, key=lambda key: STORE[key][2])
                STORE.pop(oldest, None)

    def entry(self, token):
        """Everything held for a token, or None once it has expired."""
        with STORE_LOCK:
            entry = STORE.get(token)
            if not entry:
                return None
            route, inputs, expires, selected = entry
            if expires <= _now():
                STORE.pop(token, None)
                return None
            return route, inputs, expires, selected

    def get(self, token):
        found = self.entry(token)
        return found[:2] if found else None

    def selection(self, token):
        """Which stop the driver has open, so a second tap on it closes it."""
        found = self.entry(token)
        return found[3] if found else None

    def select(self, token, selected):
        with STORE_LOCK:
            found = STORE.get(token)
            if not found:
                return
            route, inputs, expires, _ = found
            STORE[token] = (route, inputs, expires, selected)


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
        payload.setdefault("tiles", tiles_for_phone())
    return payload


def tiles_for_phone():
    """The tileset as a URL a webview can resolve.

    A webview is not Streamlit, so `/app/static/tiles/` is not a thing it can fetch.
    When the extract is present the API serves it itself and answers with a
    **root-relative** pmtiles URL (`pmtiles:///tiles/...`); the client resolves that
    against whatever address it was pointed at, which is what lets one cloudflared
    tunnel serve both plans and tiles. `MAPPYMAKEY_TILES_URL` still overrides, for a
    CDN or a mirror.
    """
    configured = (os.getenv(TILES_ENV) or "").strip()
    if configured:
        url = configured if configured.startswith("pmtiles://") else (
            f"pmtiles://{configured}"
        )
        return {"url": url, "self_hosted": True}
    if TILES_FILE.is_file():
        return {"url": f"pmtiles://{TILES_ROUTE}", "self_hosted": True}
    return tiles_config()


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
        waypoints=inputs.waypoints,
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
        # `finish_plan` returns the finished route; a live detour means it is a
        # different dict, so the store has to take the answer rather than hope the
        # one it passed in was mutated (it is not).
        finished = trip_planning.finish_plan(route)
        if finished:
            route = finished
            TOKENS.put(token, route, inputs, TOKENS.selection(token))
    payload = build_map_payload(
        route, resolve_selection(route, None, inputs.alternatives_radius),
        inputs, frame_px,
    )
    payload["token"] = token
    return payload


def places_payload(query):
    """Autocomplete for a half-typed place name.

    Deliberately cheap on a miss: no key, a query too short, or a provider that is
    down all answer ``{"items": []}`` with ``available`` saying which — the island
    then simply never shows a list, instead of showing an error under a field the
    driver is still typing into.
    """
    text = unquote(str(query or "")).strip()
    return {
        "items": place_suggest.suggest(text),
        "available": place_suggest.available(),
        "query": text,
    }


def stop_payload(request, frame_px=FRAME_PX):
    """A tap on a fuel stop: open it, or close it when it is already open.

    The open stop lives here because the alternatives do: opening one costs a
    provider call, so it cannot be rebuilt on every payload. The toggle is the page's
    own rule (`app._handle_stop_click`) kept per token — tap the same stop twice and
    it closes.
    """
    token = str(request.get("token") or "")
    found = TOKENS.get(token)
    if not found:
        return {"error": "unknown or expired token", "expired": True}
    route, inputs = found
    clicked = str(request.get("station_id") or "")
    wanted = None if TOKENS.selection(token) == clicked else clicked
    selection = stop_view.selection_for_stop(
        route, wanted, inputs.alternatives_radius
    )
    # An id that is not on this route opens nothing: a replan can remove a stop.
    opened = wanted if selection.index is not None else None
    TOKENS.select(token, opened)
    payload = build_map_payload(
        route, selection, inputs, frame_px, selected_stop_id=opened,
    )
    payload["token"] = token
    payload["stop_selected"] = opened is not None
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
    TOKENS.put(token, refreshed, inputs, TOKENS.selection(token))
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

    def serve_tiles(self):
        """The extract itself, with Range — what Streamlit's static route did for us.

        A phone cannot fetch `/app/static/tiles/`, and pushing a 232 MB archive through
        a cloudflared tunnel once per range request is exactly what PMTiles is designed
        to avoid: the client asks for the byte ranges it needs.
        """
        if not TILES_FILE.is_file():
            self._send({"error": "no tiles on this host"}, 404)
            return
        size = TILES_FILE.stat().st_size
        start, end, status = 0, size - 1, 200
        header = self.headers.get("Range") or ""
        if header.startswith("bytes="):
            first, _, last = header[len("bytes="):].partition("-")
            try:
                start = max(0, int(first)) if first else 0
                end = min(int(last), size - 1) if last else size - 1
            except ValueError:
                self._send({"error": "bad range"}, 416)
                return
            if start > end:
                self._send({"error": "bad range"}, 416)
                return
            status = 206

        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header(
            "Access-Control-Expose-Headers",
            "Content-Range, Content-Length, Accept-Ranges",
        )
        self.end_headers()
        with TILES_FILE.open("rb") as archive:
            archive.seek(start)
            remaining = length
            while remaining > 0:
                chunk = archive.read(min(1 << 20, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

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
        # Tiles are open on purpose: a PMTiles client cannot carry an API key header,
        # and the archive is public map data. Everything else is gated.
        if self.path.startswith("/tiles/"):
            self.serve_tiles()
            return
        if not self._allowed():
            return
        path, _, query = self.path.partition("?")
        params = dict(
            part.split("=", 1) for part in query.split("&") if "=" in part
        )
        if path.startswith("/healthz"):
            self._send({"ok": True})
            return

        def work(_request):
            if path.startswith("/bootstrap"):
                self._send(bootstrap_payload())
            elif path.startswith("/places"):
                self._send(places_payload(params.get("q", "")))
            elif path.startswith("/traffic"):
                self._send(traffic_payload(params.get("token", "")))
            elif path.startswith("/plan/"):
                self._send(finish_payload(path[len("/plan/"):]))
            else:
                self._send({"error": "not found"}, 404)

        self._answer(work, None)

    def _answer(self, work, request):
        """Answer even when the work raises.

        A traceback used to close the socket with no body at all: the client saw
        `Failed to fetch`, the map kept the route it already had, and a plan with no
        fuel stops looked like a plan the driver had not asked for. A JSON error is
        the difference between "something broke" and nothing.
        """
        try:
            work(request)
        except Exception as error:  # noqa: BLE001 - the point is not to drop the socket
            sys.stderr.write(f"api: {type(error).__name__}: {error}\n")
            self._send(
                {"error": "the server could not finish that",
                 "detail": f"{type(error).__name__}: {error}"[:200]},
                500,
            )

    def do_POST(self):
        if not self._allowed():
            return
        body = self._body()
        if body is None:
            self._send({"error": "bad json"}, 400)
            return
        path, _, _ = self.path.partition("?")

        def work(request):
            if path.startswith("/plan"):
                self._send(plan_payload(request))
            elif path.startswith("/recalc"):
                self._send(recalc_payload(request))
            elif path.startswith("/stop"):
                self._send(stop_payload(request))
            elif path.startswith("/suggest"):
                self._send(suggest_payload(request))
            else:
                self._send({"error": "not found"}, 404)

        self._answer(work, body)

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
          " GET /traffic?token=, POST /recalc, POST /stop, POST /suggest,"
          " GET /bootstrap)")
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
