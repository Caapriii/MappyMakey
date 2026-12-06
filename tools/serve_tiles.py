"""Dev-only static server for PMTiles: HTTP Range plus CORS, nothing else.

PMTiles reads arbitrary byte ranges out of one large file. Python's stdlib
``http.server`` does not implement Range at all, so a local tileset cannot be
served with ``python -m http.server`` — every tile request would come back as
the whole 232 MB file. This is the smallest correct thing that can.

Streamlit will also serve the archive itself, with Range, if it sits under
``static/tiles/`` — which is the default setup, and the only one that works on a
phone without a second tunnel (ADR 0025). This server is for the other cases: a
separate host, a production-style split, or tiles kept out of the app's static root.

Not for production: no TLS, no auth, one range per request, no compression.
Use Caddy or nginx there (see ``docs/tiles.md``).

    python tools/serve_tiles.py --root static/tiles --port 8085
"""

import argparse
import re
from email.utils import formatdate
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

RANGE_PATTERN = re.compile(r"bytes=(\d*)-(\d*)$")
CHUNK = 64 * 1024
CONTENT_TYPES = {
    ".pmtiles": "application/octet-stream",
    ".json": "application/json",
    ".mvt": "application/vnd.mapbox-vector-tile",
}


def parse_range(header, size):
    """(start, end) inclusive byte range for a ``Range`` header.

    Handles the three forms real clients send: ``bytes=a-b``, ``bytes=a-`` and
    the suffix form ``bytes=-n``. Raises ValueError when the range cannot be
    satisfied, which the handler turns into a 416.
    """
    if not header:
        return 0, size - 1

    match = RANGE_PATTERN.match(header.strip())
    if not match:
        raise ValueError(f"unsupported Range header: {header!r}")

    first, last = match.groups()
    if not first and not last:
        raise ValueError("Range header with no bounds")

    if first:
        start = int(first)
        end = int(last) if last else size - 1
    else:
        # Suffix form: the last N bytes.
        start = max(size - int(last), 0)
        end = size - 1

    if start > end or start >= size:
        raise ValueError(f"range {start}-{end} outside 0-{size - 1}")
    return start, min(end, size - 1)


class TileRequestHandler(BaseHTTPRequestHandler):
    """Serves one directory with Range and CORS; logs like a web server."""

    server_version = "MappyMakeyTiles/1.0"
    root = Path(".")

    def do_HEAD(self):
        self._respond(send_body=False)

    def do_GET(self):
        self._respond(send_body=True)

    def _respond(self, send_body):
        target = self._target()
        if target is None:
            self._plain(HTTPStatus.NOT_FOUND, "not found\n")
            return

        stat = target.stat()
        size = stat.st_size
        etag = f'"{int(stat.st_mtime)}-{size}"'

        if self.headers.get("If-None-Match") == etag:
            self.send_response(HTTPStatus.NOT_MODIFIED)
            self.send_header("ETag", etag)
            self._cors_headers()
            self.end_headers()
            return

        try:
            start, end = parse_range(self.headers.get("Range"), size)
        except ValueError:
            self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
            self.send_header("Content-Range", f"bytes */{size}")
            self._cors_headers()
            self.end_headers()
            return

        partial = bool(self.headers.get("Range"))
        length = end - start + 1

        self.send_response(
            HTTPStatus.PARTIAL_CONTENT if partial else HTTPStatus.OK
        )
        self.send_header(
            "Content-Type",
            CONTENT_TYPES.get(target.suffix, "application/octet-stream"),
        )
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("ETag", etag)
        self.send_header("Last-Modified", formatdate(stat.st_mtime, usegmt=True))
        self.send_header("Cache-Control", "public, max-age=86400")
        if partial:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self._cors_headers()
        self.end_headers()

        if not send_body:
            return
        with target.open("rb") as handle:
            handle.seek(start)
            remaining = length
            while remaining > 0:
                chunk = handle.read(min(CHUNK, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def _target(self):
        """The requested file, or None if missing or outside the root."""
        path = unquote(urlparse(self.path).path).lstrip("/")
        if not path:
            return None
        candidate = (self.root / path).resolve()
        root = self.root.resolve()
        if candidate != root and root not in candidate.parents:
            return None
        if not candidate.is_file():
            return None
        return candidate

    def _cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header(
            "Access-Control-Expose-Headers",
            "ETag, Content-Length, Content-Range, Accept-Ranges",
        )
        self.send_header("Access-Control-Allow-Headers", "*")

    def _plain(self, status, body):
        payload = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self._cors_headers()
        self.end_headers()
        self.wfile.write(payload)


def serve(root, host="127.0.0.1", port=8085):
    """Run the server until interrupted."""
    TileRequestHandler.root = Path(root)
    httpd = ThreadingHTTPServer((host, port), TileRequestHandler)
    print(f"serving {TileRequestHandler.root.resolve()} on http://{host}:{port}/")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        httpd.server_close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", default="static/tiles", help="directory to serve"
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8085)
    args = parser.parse_args(argv)
    serve(args.root, args.host, args.port)


if __name__ == "__main__":
    main()
