# The island payload

One JSON object crosses from Python to JavaScript per render. It is the whole
contract between the tested planning layer and the map (ADR 0013), so it is
versioned and documented here rather than discovered by reading `build_payload`.

`schema_version` bumps when a field is **removed or changes meaning**. Adding a
field does not need a bump: the client tolerates keys it does not know.

## Fields

| Field | Type | Meaning |
|---|---|---|
| `mode` | `"plan"` | Which screen the island is. `"follow"` reuses the same payload. |
| `schema_version` | int | See above. |
| `empty` | `true` | Only when there is no route yet — everything else is absent. |
| `line` | GeoJSON `Feature<LineString>` \| `null` | The route, `[lng, lat]` order. |
| `start`, `end` | `{lat, lon, label}` \| `null` | Trip endpoints. |
| `stops` | `[{id, name, lat, lon, km, selected, html}]` | Planned fuel stops. |
| `incidents` | `[{lat, lon, color, icon, solid, magnitude, line, html}]` | `solid` false means approximate; `icon` is a glyph **token** (`closure`, `traffic`, `accident`, `protest`, `hazard`, `roadworks`, `incident`) that the island draws, never markup; `line` is the surveyed road stretch (`[[lng,lat],…]`) or `null`; `magnitude` 0–4 widens it. |
| `alternatives` | `[{id, name, lat, lon, hovered, html}]` | Nearby stations, only while a stop is open. |
| `steps` | `[{start, end, name, instruction, maneuver}]` | Manoeuvres; `start`/`end` are route point indices. `instruction` and `name` describe the manoeuvre **at `start`**, not the stretch it covers — so a client announcing the turn ahead while inside span `i` reads `steps[i + 1]` and measures to `steps[i].end` (ADR 0015). |
| `totals` | `{distance_km, duration_h}` | For the follow view's arithmetic. |
| `focus` | `{bounds}` \| `{center, zoom}` | Where to look; `center/zoom` wins when a stop is open. |
| `radius` | `{polygon, km, center}` | Alternatives search circle, when a stop is open. |
| `sheet` | `{title, rows}` | The bottom sheet's content: `rows` are `{text, tone, title}` with tone `heading`/`note`/`info`/`warn`. Built by `sheet_model.py`, so the sheet and the page cannot drift. There are no `actions`: the island navigates the trip itself, so there is no external directions link to hand off (ADR 0015). |
| `plan` | `{start, destination, tank, economy, unit, units, radius, radii, incidents, avoid, error, range_km, limits}` | The sheet's own trip form (ADR 0013 phase 3). Sent even when `sheet` is present, so the trip can be edited without a round trip; `error` is the sentence the last attempt was refused with, and `radii`/`limits` are what the island is allowed to offer. **`economy` is in `unit`** — the sheet shows km/L or L/100km, so Python round-trips whichever the driver chose and converts to canonical km/L at the edge. Without a route the sheet shows only this. |
| `suggestion` | `{seq, ack}` \| `{seq, error}` | The answer to the Suggestions box (ADR 0021): the acknowledgement, or the reason a submission was refused. `seq` is echoed from the trigger so the island can match an answer to the idea it actually sent, rather than re-showing one from an earlier rerun. |
| `frame_px` | int | The height the page has given the island (Streamlit's component height). The island fills the frame or the visible screen, whichever is smaller, and pins itself to the screen only when it reaches the bottom — so a page that reserves room below the map for something else (the open stop's panel) needs no separate reserve. `0` means "no frame": fill the screen. |
| `failure` | see below | Only when the fuel range is short. |

`failure` carries `{limit: {lat, lon, label}, nearest: [{lat, lon, html}],
reachable: <GeoJSON LineString>, full_line: <the whole route>}` — the blue
reachable prefix drawn over a greyed-out remainder.

Every marker carries `html`: the popup body, built in Python so the wording is
tested (`station_view.py`, `incident_view.py`). The island never formats text.

## Triggers (island → Python)

The island writes these into component state; `app.py` reads them after the rerun.
**GPS fixes never write state** — that would rerun the script per fix (ADR 0006).

| Trigger | Payload | Meaning |
|---|---|---|
| `stop_click` | station id string | A stop marker was tapped; toggles selection. |
| `recalc` | `{lat, lon, id, seq}` | The driver left the route and asked to re-plan. `id:seq` is unique per request so a stale value cannot fire twice. |
| `plan` | `{id, seq, start, destination, tank, economy, unit, radius, incidents, avoid}` | The sheet's Plan button (ADR 0013 phase 3). `id:seq` again, same reason. Every number is re-validated and clamped in `plan_inputs.normalise` — the sheet's `<input min/max>` is advice, not enforcement. |
| `suggest` | `{id, seq, text}` | The Suggestions box's Send button (ADR 0021). Exactly these three keys: no trip, no position, nothing about the device travels with it. Text is trimmed in the browser (an empty box never leaves it) and re-validated server-side, which files one JSON record in the inbox and answers with `suggestion`. |

## Invariants

1. **JSON only.** No callables, no datetimes; `build_payload` is unit-tested for
   serialisability.
2. **`[lng, lat]` for geometry, `{lat, lon}` for markers.** The one place that
   flips is `map_payload.lnglat`, covered by tests — getting it backwards drops
   the route into the Gulf of Guinea.
3. **The island computes no plans.** Distances and budgets come from Python; the
   client only measures along the line it was given.
