# Self-hosting the basemap

The app reads its basemap straight from a PMTiles archive in the browser (no tile
proxy, no key). By default it points at the public Protomaps mirror on Source
Cooperative, which is fine for development — but Protomaps discourages hotlinking
and it is somebody else's bucket. This is how to run your own.

## 1. Extract a region

Grab the CLI (single Go binary, no root needed):

```bash
mkdir -p ~/.local/bin /tmp/pmtiles
cd /tmp/pmtiles
curl -sL -o p.tgz https://github.com/protomaps/go-pmtiles/releases/download/v1.31.2/go-pmtiles_1.31.2_Linux_x86_64.tar.gz
tar xzf p.tgz && install -m 755 pmtiles ~/.local/bin/pmtiles
```

Cut South Africa out of the planet build:

```bash
mkdir -p var/tiles
pmtiles extract \
  https://data.source.coop/protomaps/openstreetmap/v4.pmtiles \
  var/tiles/za.pmtiles \
  --bbox=16.3,-35.0,33.0,-22.0 \
  --maxzoom=13
```

Measured: **232 MB** for that bbox at `--maxzoom=13`, extracted in about 15 s on a
decent line (the CLI range-reads only the chunks it needs). Each extra zoom level
roughly doubles the file, so `--maxzoom=14` is ~2× — worth it for street-level
labels, not necessary for a route overview.

`var/` is gitignored, so the archive never lands in the repo.

## 2. Serve it — Range is mandatory

PMTiles reads arbitrary byte ranges out of that one file. **`python -m http.server`
does not implement Range**, so every tile request would return the whole 232 MB.
Neither does Streamlit's static handler.

Development, no dependencies:

```bash
python tools/serve_tiles.py --root var/tiles --port 8085
```

That server exists only for this: single-range `GET`/`HEAD`, `ETag`,
`Content-Range`, CORS, and a path-traversal guard. It has no TLS and no auth.

Production, plain Caddy (Range works out of the box):

```caddy
tiles.example.com {
    root * /srv/mappymakey/var/tiles
    file_server
    header Access-Control-Allow-Origin "*"
    header Access-Control-Expose-Headers "ETag, Content-Length, Content-Range, Accept-Ranges"
    header Cache-Control "public, max-age=86400"
}
```

## 3. Point the app at it

```bash
MAPPYMAKEY_TILES_URL=http://127.0.0.1:8085/za.pmtiles
```

The value is normalised to a `pmtiles://` URL by `map_view.tiles_config()` and
shipped to the island in the payload, so no JavaScript change is needed. Leaving
the variable unset keeps the public mirror.

**On a phone the URL must be reachable from the phone and served over HTTPS** — a
plain `http://127.0.0.1:8085` resolves to the phone's own loopback, and an
`https://` page will block a `http://` subresource as mixed content. Put the tile
host behind the same kind of tunnel or TLS terminator as the app.

## Verify

```bash
curl -sI http://127.0.0.1:8085/za.pmtiles | grep -i accept-ranges   # bytes
curl -s -r 0-1023 -o /dev/null -w '%{http_code}\n' \
  http://127.0.0.1:8085/za.pmtiles                                  # 206
```

If that returns `200` instead of `206`, the server is ignoring Range and the map
will be unusably slow — that is the single failure mode worth checking first.
