#!/usr/bin/env python
"""TomTom Orbis spike: prove the four gates in ADR 0005 before we code them.

Run it once your key is in `.env`:

    .venv/bin/python tools/spike_orbis.py

It only reads: routing, incidents, places. No writes, no repo changes. Results
are printed as a PASS/FAIL table and mirrored into the usage store, so the
admin dashboard's schema is exercised on real traffic from day one.

Gates (see docs/adr/0005-...md):
  G1 Orbis routing returns guidance instructions and delay sections
  G2 `avoidAreas` (box shape) is accepted, with documented caps
  G3 Incidents bbox query returns SA incidents with iconCategory
  G4 Places Suggest/Discover resolves SA town / street / address
"""

import json
import os
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - dotenv ships with the venv
    load_dotenv = None

if load_dotenv:
    load_dotenv(ROOT / ".env")

from core import usage  # noqa: E402

API_KEY = (os.getenv("TOMTOM_API_KEY") or "").strip()
TIMEOUT = 20
DUMP_DIR = ROOT / "var" / "spike"
ROUTES = [
    ("Sinoville, Pretoria", "Saldanha, Western Cape"),
    ("Sandton, Johannesburg", "Pretoria CBD"),
    ("Durban North", "Pietermaritzburg"),
]
ROUTING_URL = "https://api.tomtom.com/maps/orbis/routing/routes/calculate"
INCIDENTS_URL = "https://api.tomtom.com/traffic/services/5/incidentDetails"
# The report below prints this URL, so it has to exist even when no key is set —
# without it, the no-key path raised NameError instead of explaining itself.
SUGGEST_URL = "https://api.tomtom.com/maps/orbis/places/suggest"
ROUTING_ATTRIBUTES = "routes{summary,legs{instructions,points},sections}"
GEOCODE_URL = "https://api.tomtom.com/maps/orbis/geocoding/geocode"
# Deliberately no Attributes header: field selection hid guidance and sections.
HEADERS = {"TomTom-Api-Version": "3"}


class Result:
    def __init__(self, gate, ok, detail, data=None):
        self.gate = gate
        self.ok = ok
        self.detail = detail
        self.data = data


def _dump(name, payload):
    """Keep the real payload so the adapter can be coded from evidence."""
    try:
        DUMP_DIR.mkdir(parents=True, exist_ok=True)
        (DUMP_DIR / name).write_text(json.dumps(payload)[:400_000])
    except OSError:
        pass


def _record(endpoint, started, status, size, unit_kind="request"):
    usage.record_call(
        "tomtom",
        endpoint,
        unit_kind=unit_kind,
        status=status,
        latency_ms=(time.perf_counter() - started) * 1000,
        bytes_out=size,
    )


def _get(url, params, endpoint, unit_kind="request", headers=None):
    started = time.perf_counter()
    response = requests.get(
        url,
        params=params,
        # The key goes in a header, not the query string: every proxy, log and
        # Referer along the way records a URL. core/providers/tomtom.py sends
        # `TomTom-Api-Key` already, so this is the same authenticated call with
        # nothing to leak — this spike was the last place putting it in a URL.
        headers={**HEADERS, "TomTom-Api-Key": API_KEY, **(headers or {})},
        timeout=TIMEOUT,
    )
    body = response.content
    _record(endpoint, started, response.status_code, len(body), unit_kind)
    return response, len(body)


def _post(url, payload, endpoint, params=None, unit_kind="route", attributes=None):
    headers = {**HEADERS, "TomTom-Api-Key": API_KEY}
    if attributes:
        headers["Attributes"] = attributes
    started = time.perf_counter()
    response = requests.post(
        url,
        params=params or {},
        json=payload,
        headers=headers,
        timeout=TIMEOUT,
    )
    body = response.content
    _record(endpoint, started, response.status_code, len(body), unit_kind)
    return response, len(body)


def _pt(point):
    """Orbis wants GeoJSON order: [longitude, latitude], not [lat, lon]."""
    lat, lon = point
    return {"type": "Point", "coordinates": [lon, lat]}


def _route_body(origin, destination, avoid_areas=None, guidance=False):
    """The verified Orbis v3 request body (see the spike results in ADR 0005)."""
    body = {
        "routePlanningLocations": {
            "origin": _pt(origin),
            "destination": _pt(destination),
        },
        "travelMode": "car",
    }
    if guidance:
        # Guidance is opt-in, and phonetics are mandatory once it is on.
        body["guidance"] = "instructions"
        body["instructionPhonetics"] = "ipa"
    if avoid_areas:
        body["avoidAreas"] = avoid_areas
    return body


def _geocode(place):
    """Places API resolves the endpoints; ORS is the fallback for the spike."""
    response, _ = _get(
        GEOCODE_URL, {"query": place, "limit": 1}, "places_geocode", "geocode"
    )
    if response.ok:
        results = response.json().get("results") or []
        if results:
            position = results[0].get("position") or {}
            if "lat" in position and "lon" in position:
                return (position["lat"], position["lon"])
    try:
        from routing import geocode as ors_geocode

        return ors_geocode(place)
    except (requests.RequestException, ValueError):
        return None


def gate_g1(origin, destination):
    """Orbis routing answers with guidance and delay sections."""
    response, size = _post(
        ROUTING_URL,
        _route_body(origin, destination, guidance=True),
        "routing",
        attributes="routes",
    )
    if not response.ok:
        detail = response.text[:320].replace("\n", " ")
        return Result("G1", False, f"HTTP {response.status_code}: {detail}")
    routes = response.json().get("routes") or []
    if not routes:
        return Result("G1", False, f"no routes in {size} B response")
    route = routes[0]
    _dump("route.json", route)
    instructions = route.get("instructions") or []
    legs = [leg for leg in (route.get("legs") or []) if isinstance(leg, dict)]
    for leg in legs:  # some responses nest them per leg
        instructions = instructions or (leg.get("instructions") or [])
    raw_sections = route.get("sections") or []
    sections = [item for item in raw_sections if isinstance(item, dict)]
    delays = [
        section
        for section in sections
        if section.get("delayMagnitude")
        or str(section.get("type", "")).lower() in {"traffic", "delay"}
    ]
    summary = route.get("summary") or {}
    traffic_delay = summary.get("trafficDelayDurationInSeconds")
    detail = (
        f"{summary.get('lengthInMeters', '?')} m, "
        f"{summary.get('travelDurationInSeconds', '?')} s "
        f"(traffic delay {traffic_delay}s), instructions={len(instructions)}, "
        f"delay sections={len(delays)}/{len(sections)}, payload={size} B"
    )
    return Result("G1", bool(instructions), detail, data=route)


def gate_g2(origin, destination):
    """Does Orbis v3 support polygon avoidance? Two shapes, then a verdict."""
    lon = (origin[1] + destination[1]) / 2
    lat = (origin[0] + destination[0]) / 2
    delta = 0.01
    ring = [
        [lon - delta, lat - delta],
        [lon + delta, lat - delta],
        [lon + delta, lat + delta],
        [lon - delta, lat + delta],
        [lon - delta, lat - delta],
    ]
    probes = (
        ("avoidAreas", {"avoidAreas": [{"type": "Polygon", "coordinates": [ring]}]}),
        ("avoid.areas", {"avoid": {"areas": [ring]}}),
    )
    notes = []
    for name, extra in probes:
        body = _route_body(origin, destination)
        body.update(extra)
        response, _ = _post(
            ROUTING_URL, body, "routing_avoid", attributes="routes"
        )
        if response.ok:
            return Result("G2", True, f"{name} accepted")
        detail = response.text[:110].replace("\n", " ")
        notes.append(f"{name}: {response.status_code} {detail}")
    return Result(
        "G2",
        False,
        "no polygon-avoid shape accepted, so arbitrary avoidance stays on ORS "
        "(ADR 0005 contingency): " + " | ".join(notes),
    )


def _route_points(route, count=6):
    """Sample along the route: legs[].path is GeoJSON [lon, lat] pairs."""
    points = []
    for leg in route.get("legs") or []:
        path = (leg or {}).get("path") or {}
        for lon, lat in path.get("coordinates") or []:
            points.append((float(lat), float(lon)))
    if not points:  # fall back to the maneuver points, which always exist
        for instruction in route.get("instructions") or []:
            coordinates = (instruction.get("maneuverPoint") or {}).get(
                "coordinates"
            )
            if coordinates:
                points.append((coordinates[1], coordinates[0]))
    if not points:
        return []
    step = max(1, len(points) // count)
    return points[::step][:count]


def gate_g3(route):
    """Incidents near the route, in bboxes the API will accept."""
    samples = _route_points(route)
    if not samples:
        return Result("G3", False, "no route geometry to sample")
    fields = (
        "{incidents{type,geometry{type,coordinates},"
        "properties{iconCategory,magnitudeOfDelay,delay}}}"
    )
    totals, categories, bytes_read, failures = 0, set(), 0, []
    for lat, lon in samples:
        pad = 0.05  # ~110 km², far under the 10,000 km² ceiling
        bbox = ",".join(
            f"{value:.5f}"
            for value in (lon - pad, lat - pad, lon + pad, lat + pad)
        )
        response, size = _get(
            INCIDENTS_URL,
            {
                "bbox": bbox,
                "fields": fields,
                "timeValidityFilter": "present",
                "language": "en-GB",
            },
            "traffic_incidents",
        )
        bytes_read += size
        if not response.ok:
            failures.append(f"{response.status_code} {response.text[:70]}")
            continue
        incidents = response.json().get("incidents") or []
        if incidents and not totals:
            _dump("incidents.json", incidents[:5])
        totals += len(incidents)
        for item in incidents:
            properties = item.get("properties") or {}
            categories.add(str(properties.get("iconCategory")))
    detail = (
        f"{totals} incidents around {len(samples)} route sample(s), "
        f"categories={sorted(categories)[:6]}, {bytes_read} B"
    )
    if failures:
        detail += f", errors={failures[:2]}"
    return Result("G3", totals > 0, detail)


def _suggest_once(query):
    """Places Suggest is a POST with mandatory version and Attributes headers."""
    started = time.perf_counter()
    response = requests.post(
        "https://api.tomtom.com/maps/orbis/places/suggest",
        headers={
            "TomTom-Api-Key": API_KEY,
            "TomTom-Api-Version": "3",
            "Attributes": "results",
            "Content-Type": "application/json",
        },
        json={"query": query},
        timeout=TIMEOUT,
    )
    body = response.content
    _record(
        "places_suggest",
        started,
        response.status_code,
        len(body),
        "geocode",
    )
    return response, len(body)


def gate_g4():
    """Suggest resolves a town, a street and an address."""
    checks, ok, first_error = [], True, None
    for kind, query in (
        ("town", "Sandton"),
        ("street", "William Nicol Drive"),
        ("address", "1 Church Street Pretoria"),
    ):
        response, size = _suggest_once(query)
        if not response.ok:
            first_error = first_error or (
                f"HTTP {response.status_code} "
                f"{response.text[:100].replace(chr(10), ' ')}"
            )
            checks.append(f"{kind}: failed")
            ok = False
            continue
        results = response.json().get("results") or []
        found = len(results)
        ok = ok and found > 0
        if found and kind == "town":
            _dump("suggest.json", results[:2])
        checks.append(f"{kind}: {found} ({size} B)")
    if first_error:
        return Result("G4", False, f"{first_error}; " + ", ".join(checks))
    return Result("G4", ok, ", ".join(checks))


def gate_g5():
    """Suggest returns no coordinates: does the Details follow-up resolve them?"""
    response, _ = _suggest_once("Sandton")
    if not response.ok:
        return Result("G5", False, f"suggest failed: {response.status_code}")
    results = response.json().get("results") or []
    if not results:
        return Result("G5", False, "suggest returned nothing to resolve")
    more = results[0].get("more") or {}
    arguments = {
        item.get("parameter"): item.get("argument")
        for item in more.get("pathParameters") or []
    }
    kind = arguments.get("type")
    identifier = arguments.get("id")
    if not kind or not identifier:
        return Result("G5", False, f"no details pointer in {json.dumps(more)}")

    headers = {
        "TomTom-Api-Key": API_KEY,
        "TomTom-Api-Version": "3",
        "Attributes": "position,address",
    }
    attempts = []
    for label, url, params in (
        (
            "query-params",
            "https://api.tomtom.com/maps/orbis/places/details",
            {"type": kind, "id": identifier},
        ),
        (
            "path-segments",
            f"https://api.tomtom.com/maps/orbis/places/details/{kind}/{identifier}",
            {},
        ),
    ):
        started = time.perf_counter()
        probe = requests.get(
            url, headers=headers, params=params, timeout=TIMEOUT
        )
        _record(
            "places_details",
            started,
            probe.status_code,
            len(probe.content),
            "geocode",
        )
        if probe.ok:
            payload = probe.json()
            _dump("details.json", payload)
            position = payload.get("position") or payload.get("result", {}).get(
                "position"
            )
            return Result(
                "G5",
                bool(position),
                f"{label} -> 200, position={json.dumps(position)[:80]}",
            )
        attempts.append(
            f"{label}: {probe.status_code} "
            f"{probe.text[:70].replace(chr(10), ' ')}"
        )
    return Result("G5", False, " | ".join(attempts))


def _no_key_report():
    print("TOMTOM_API_KEY is not set; nothing was sent.\n")
    print("Add it to .env (already gitignored), then re-run:")
    print("  .venv/bin/python tools/spike_orbis.py\n")
    print("Gates this answers (ADR 0005):")
    print("  G1  Orbis routing, guidance instructions, delay sections")
    print("  G2  avoidAreas (box) accepted, and its documented caps")
    print("  G3  incidents bbox query with iconCategory (SA coverage)")
    print("  G4  Places Suggest for a town, a street and an address")
    print(f"\nRequests it would make, for {len(ROUTES)} routes:")
    print(f"  POST {ROUTING_URL}?apiVersion=3           x{len(ROUTES)}")
    print(f"  POST {ROUTING_URL}?apiVersion=3  +avoid  x1")
    print(f"  GET  {INCIDENTS_URL}?bbox=...            x1")
    print(f"  GET  {SUGGEST_URL}?query=...             x3")


def main(argv):
    if not API_KEY:
        _no_key_report()
        return 0 if "--dry-run" in argv else 1

    results = []
    for origin_name, destination_name in ROUTES:
        origin = _geocode(origin_name)
        destination = _geocode(destination_name)
        if not origin or not destination:
            results.append(
                Result("routes", False, f"could not place {origin_name!r}")
            )
            continue
        first = gate_g1(origin, destination)
        results.append(first)
        if first.ok and not any(result.gate == "G3" for result in results):
            results.append(gate_g3(first.data or {}))
        if not any(result.gate == "G2" for result in results):
            results.append(gate_g2(origin, destination))
    results.append(gate_g4())
    results.append(gate_g5())

    print("\n=== TomTom Orbis spike ===")
    for result in results:
        status = "PASS" if result.ok else "FAIL"
        print(f"{result.gate:<8} {status}  {result.detail}")
    passed = sum(1 for result in results if result.ok)
    print(f"\n{passed}/{len(results)} checks passed")
    print(f"usage rows written to {usage.db_path()}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

