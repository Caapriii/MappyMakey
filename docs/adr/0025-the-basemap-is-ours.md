# ADR 0025 — The basemap is ours now

**Status:** Accepted, implemented, measured.

## Context

The question was whether the PWA work (ADR 0023) had made the map load faster. It
had not, and answering it properly meant measuring instead of reading the diff:

| | ready | transferred | slowest requests |
|---|---|---|---|
| Cold, fresh profile | 12.17 s | 894 KB | `v4.pmtiles` 4.4 s, 4.0 s, 3.4 s, 3.1 s |
| Warm, same build | 2.27 s | 5 KB | one `v4.pmtiles` at 1.25 s |

Same code, 5.4× apart. Everything expensive was a network fetch, and the fetch's own
terms explain why:

```
content-range: bytes 0-16383/134812420554     the archive is 134.8 GB
cache-control: no-cache, no-transform         every range is revalidated
server-timing: total;dur=1237, backend;dur=1231   the CDN needs 1.2 s to answer
```

A cold map load needs several range requests at a ~1.2 s floor, and when the backend
slips to 4 s the map appears to hang. The improvement the driver noticed was the
browser cache warming, not our code.

## Decision

**Serve the basemap from the app's own origin, and prefer it without being asked.**
`var/tiles/za.pmtiles` already existed (the documented extract), so this was a wiring
problem, not an extraction one — with one discovery that changed the shape of it.

`docs/tiles.md` said Streamlit's static handler could not do Range. **It can.**
Measured: `-r 0-1023` against `/app/static/vendor/maplibre-gl.mjs` returns `206` with
`content-range` and `accept-ranges: bytes`. A local archive therefore needs no second
server, no CORS, and no second tunnel route — the phone gets the tiles from the app
origin it already reached.

That left one hard constraint: Streamlit refuses to serve a static file over
**`MAX_APP_STATIC_FILE_SIZE` = 200 MiB** (404, "File is too large"). The existing z13
extract is 231.8 MiB — 31.8 MiB over. So:

- a **z12** extract (105.5 MiB) is what `static/tiles/` holds, cut *locally* from the
  z13 archive in 0.18 s rather than re-downloaded;
- the z13 archive stays at `var/tiles/za.pmtiles` for `tools/serve_tiles.py`, which is
  still the answer for detail over the cap or a separate host;
- `map_view.tiles_config()` resolves in order: `MAPPYMAKEY_TILES_URL`, then a local
  archive **that is under the cap**, then the public mirror. Size is checked because
  an oversized archive is a 404 on every range request, not a slow start;
- the URL is **root-relative** (`pmtiles:///app/static/tiles/za.pmtiles`), so it
  resolves against whatever origin served the page. The vendored pmtiles client
  strips the scheme with `substr(10)` and hands the result to `fetch`, which is what
  makes a relative path work.

## Consequences

Measured after the change, same machine, same probe:

| tileset | cold | warm |
|---|---|---|
| Source Cooperative mirror | 12.2 s | 2.3 s |
| local z12 through Streamlit | **5.2 s** | **1.1 s** |

- A single tile range went from **1,237 ms** (CDN) to **2.4 ms** (disk).
- The basemap is no longer a third-party dependency, which is also what Protomaps
  asks for: hotlinking their planet build is discouraged.
- `--maxzoom=12` costs street-level detail when zoomed right in. The z13 archive is
  kept and `tools/serve_tiles.py` serves it; the trade is documented rather than
  hidden, and the alternative (a 404 on every tile) is worse.
- 105 MiB is checked into no repository (`static/tiles/` is gitignored, like `var/`),
  and `tests/test_tiles.py` pins the precedence including the over-cap refusal.
- What is left of the cold load is *not* the basemap: MapLibre's init, Streamlit's
  bootstrap, and the style's glyph/sprite endpoint (`dark.json`, `dark.png` — still
  fetched from the Protomaps host, ~320 ms). Self-hosting those is the next reduction,
  and it is a separate job from this one.
