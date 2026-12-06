# Self-hosting the basemap

The app reads its basemap straight from a PMTiles archive in the browser (no tile
proxy, no key). By default it points at the public Protomaps mirror on Source
Cooperative, and that mirror is why a cold map load takes twelve seconds: every
range request waits on a **~1.2 s** backend before a byte arrives (measured; see the
table at the end). A local extract answers the same request in **2 ms**.

So: extract once, and the app prefers it automatically (ADR 0025).

## 1. Extract a region — into `static/tiles/`

Grab the CLI (single Go binary, no root needed):

```bash
mkdir -p ~/.local/bin /tmp/pmtiles
cd /tmp/pmtiles
curl -sL -o p.tgz https://github.com/protomaps/go-pmtiles/releases/download/v1.31.2/go-pmtiles_1.31.2_Linux_x86_64.tar.gz
tar xzf p.tgz && install -m 755 pmtiles ~/.local/bin/pmtiles
```

Cut South Africa out of the planet build:

```bash
mkdir -p static/tiles
pmtiles extract \
  https://data.source.coop/protomaps/openstreetmap/v4.pmtiles \
  static/tiles/za.pmtiles \
  --bbox=16.3,-35.0,33.0,-22.0 \
  --maxzoom=12
```

**`--maxzoom=12` is not a typo, and it is the number that matters.** Streamlit will
not serve a static file larger than **200 MiB** — it answers `404 File is too large`
(`MAX_APP_STATIC_FILE_SIZE`) — and this bbox at `--maxzoom=13` is 232 MiB:

| extract | size | served by Streamlit? |
|---|---|---|
| SA, `--maxzoom=12` | 105 MiB | **yes** |
| SA, `--maxzoom=13` | 232 MiB | no — 404, use step 3 |

If you already have a z13 archive, cut a z12 from it **locally** — no download:

```bash
pmtiles extract var/tiles/za.pmtiles static/tiles/za.pmtiles --maxzoom=12
```

That reads the local file at ~950 MB/s and finished in **0.18 s** here. `var/` and
`static/tiles/` are both gitignored, so no archive ever lands in the repo.

## 2. Streamlit serves it — Range and all

Nothing to run. With `static/tiles/za.pmtiles` in place the app points at it
automatically (`map_view.tiles_config`), same-origin, root-relative:

```
pmtiles:///app/static/tiles/za.pmtiles
```

Root-relative is the whole trick for phones: the URL resolves against whatever origin
served the page, so the tunnel that already carries the app carries the tiles too —
no second hostname, no CORS, no mixed content.

Verify it is really answering partial content:

```bash
curl -sI -r 0-1023 http://127.0.0.1:8501/app/static/tiles/za.pmtiles \
  | grep -iE 'accept-ranges|content-range'
```

```
accept-ranges: bytes
content-range: bytes 0-1023/110616891
```

If that returns `404`, check the size (step 1) before anything else — that is the
single failure mode worth ruling out first.

## 3. When you need the bigger archive, or a separate host

`tools/serve_tiles.py` is a range-capable server for the cases Streamlit cannot
cover: an archive over the 200 MiB cap, a z13 extract for street-level detail, or
tiles deliberately outside the app's static root.

```bash
python tools/serve_tiles.py --root var/tiles --port 8085
MAPPYMAKEY_TILES_URL=http://127.0.0.1:8085/za.pmtiles streamlit run app.py
```

It serves single-range `GET`/`HEAD` with `ETag`, `Content-Range`, CORS and a
path-traversal guard, and nothing else — no TLS, no auth. `python -m http.server` is
not a substitute: it ignores `Range`, so every tile request would return the whole
file.

For production, Caddy (Range and TLS out of the box):

```caddy
tiles.example.com {
    root * /srv/mappymakey/var/tiles
    file_server
    header Access-Control-Allow-Origin "*"
    header Access-Control-Expose-Headers "ETag, Content-Length, Content-Range, Accept-Ranges"
    header Cache-Control "public, max-age=86400"
}
```

## 4. Which one wins

`map_view.tiles_config()`, in order:

1. `MAPPYMAKEY_TILES_URL`, if set — any URL or path, normalised to a `pmtiles://` URL.
2. `static/tiles/za.pmtiles`, if it exists **and** is under 200 MiB. No configuration.
3. The public mirror.

## Measured, on this machine

Map ready means the island's MapLibre instance fired `load`; same browser, same
build, only the tileset differing:

| tileset | cold | warm | slowest tile request |
|---|---|---|---|
| Source Cooperative mirror | 12.2 s | 2.3 s | **4.4 s**, and four more over 3 s |
| `static/tiles/za.pmtiles` (z12) | **5.2 s** | **1.1 s** | 52 ms |

The CDN also sends `cache-control: no-cache`, so even a warm load revalidates every
range. What is left after self-hosting is not the basemap: it is MapLibre's own
init, Streamlit's bootstrap, and — the one remaining remote dependency — the style's
glyph and sprite endpoint (`dark.json`, `dark.png` from the Protomaps host, ~320 ms
cold). Self-hosting those is a separate job; the basemap itself is now ours.
