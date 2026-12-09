"""Where the basemap comes from — deployment config, not UI.

Lives apart from `map_view` because it is the one part of the map's setup the HTTP API
also needs: a page that cannot reach a tileset is a blank map, and the API has to say
the same thing the Streamlit page says (ADR 0033). Nothing here imports Streamlit.

Precedence, in order:

1. ``MAPPYMAKEY_TILES_URL``, if set — any URL or path.
2. A local extract the app can serve itself (``static/tiles/za.pmtiles``, under the
   size Streamlit will serve). The fast path: same origin, Range requests answered in
   ~2 ms from disk, no CDN, and it works on a phone through the tunnel the app already
   uses (ADR 0025).
3. The public Protomaps mirror, which is somebody else's bucket and takes ~1.2 s per
   range request before the first byte arrives.
"""

import os
from pathlib import Path

TILES_ENV = "MAPPYMAKEY_TILES_URL"
DEFAULT_TILES = "https://data.source.coop/protomaps/openstreetmap/v4.pmtiles"
LOCAL_TILES_DIR = Path(__file__).resolve().parent / "static" / "tiles"
LOCAL_TILES_NAME = "za.pmtiles"
LOCAL_TILES_URL = f"/app/static/tiles/{LOCAL_TILES_NAME}"
# Streamlit will not serve a static file larger than this (MAX_APP_STATIC_FILE_SIZE
# in streamlit/web/server/starlette/starlette_server_config.py) — it answers 404
# "File is too large". Choosing a local archive past the cap would be a 404 on every
# range request, so the size is part of the decision, not an afterthought.
MAX_STATIC_BYTES = 200 * 1024 * 1024


def local_tiles_available(directory=None):
    """True when a local extract exists and the app would actually serve it."""
    candidate = Path(directory or LOCAL_TILES_DIR) / LOCAL_TILES_NAME
    try:
        return candidate.is_file() and candidate.stat().st_size <= MAX_STATIC_BYTES
    except OSError:
        return False


def tiles_config(local_dir=None):
    """The tileset the island should read, normalised to a pmtiles:// URL.

    A phone reaching an API needs tiles it can reach too: ``MAPPYMAKEY_TILES_URL`` is
    how a self-hosted extract is pointed at from outside the machine.
    """
    configured = (os.getenv(TILES_ENV) or "").strip()
    if configured:
        url, self_hosted = configured, True
    elif local_tiles_available(local_dir):
        url, self_hosted = LOCAL_TILES_URL, True
    else:
        url, self_hosted = DEFAULT_TILES, False
    if not url.startswith("pmtiles://"):
        url = f"pmtiles://{url}"
    return {"url": url, "self_hosted": self_hosted}
