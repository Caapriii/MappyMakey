"""Time one cold route plan, phase by phase.

The app's usage table records each provider call, but a plan is a pipeline of
phases and only some of them were measured (the corridor search, its slowest
part, recorded nothing at all — ADR 0019). This runs the real pipeline once,
cold, and prints where the wall clock went.

    python tools/plan_timing.py                       # Pretoria -> Cape Town
    python tools/plan_timing.py --from Durban --to Bloemfontein
    python tools/plan_timing.py --repeat 3            # median of three cold runs

Each run costs real provider calls (~20), so one run is the default: this is a
measuring instrument, not a test. It never writes to the app's session: it calls
the same `_planned_route` the Plan button does, and prints the phases that
pipeline records.

Exit codes: 0 measured, 1 the plan failed, 2 a provider is not configured.
"""

import argparse
import os
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import trip_data  # noqa: E402
import trip_planning  # noqa: E402

# The order phases run in, so the report reads like the pipeline rather than
# like a dictionary.
PHASE_ORDER = (
    "geocode",
    "route",
    "incidents",
    "fuel",
    "route_through_stops",
    "station_details",
)


def _clear_caches(keep_chunks=False):
    """A cold plan is the number that matters; cached phases hide the cost.

    ``keep_chunks`` leaves the per-chunk corridor cache alone, which is what a
    recalculation or a shifted route actually keeps (ADR 0019) — so the second
    measurement is the replan cost, not a fantasy.
    """
    names = [
        "cached_geocode",
        "cached_route",
        "corridor_stations",
        "cached_station_details",
        "cached_incidents",
        "cached_vendor_incidents",
    ]
    if not keep_chunks:
        names.append("_cached_chunk")
    for name in names:
        function = getattr(trip_data, name, None)
        clear = getattr(function, "clear", None)
        if callable(clear):
            clear()


def measure(start, destination, tank_size, economy):
    timings = {}
    started = time.perf_counter()
    route = trip_planning._planned_route(
        start,
        destination,
        tank_size,
        economy,
        True,
        True,
        timings=timings,
    )
    total = (time.perf_counter() - started) * 1000
    return route, timings, total


def report(timings, total):
    measured = sum(timings.get(name, 0.0) for name in PHASE_ORDER)
    print(f"\n  {'phase':<22}{'ms':>9}   share")
    print(f"  {'-' * 22}{'-' * 9}   -----")
    for name in PHASE_ORDER:
        elapsed = timings.get(name)
        if elapsed is None:
            continue
        share = (elapsed / total * 100) if total else 0
        bar = "#" * int(round(share / 4))
        print(f"  {name:<22}{elapsed:>9,.0f}   {share:>4.0f}% {bar}")
    other = total - measured
    share = (other / total * 100) if total else 0
    print(f"  {'(unaccounted)':<22}{other:>9,.0f}   {share:>4.0f}%")
    print(f"  {'TOTAL':<22}{total:>9,.0f}   100%")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--from", dest="start", default="Pretoria")
    parser.add_argument("--to", dest="destination", default="Cape Town")
    parser.add_argument("--tank", type=int, default=60)
    parser.add_argument("--economy", type=float, default=12.0)
    parser.add_argument(
        "--repeat",
        type=int,
        default=1,
        help="cold runs to take the median of (each costs provider calls)",
    )
    args = parser.parse_args(argv)

    if not (os.getenv("GEOAPI_API_KEY") and os.getenv("ORS_API_KEY")):
        print("GEOAPI_API_KEY / ORS_API_KEY are not set: nothing to measure.")
        return 2

    print(f"Planning {args.start} -> {args.destination}, "
          f"{args.tank} L at {args.economy:g} km/L")

    runs = []
    for attempt in range(args.repeat):
        _clear_caches()
        if args.repeat > 1:
            print(f"\nrun {attempt + 1}/{args.repeat}")
        try:
            route, timings, total = measure(
                args.start, args.destination, args.tank, args.economy
            )
        except Exception as error:  # noqa: BLE001 - the whole point is the report
            print(f"plan failed: {type(error).__name__}: {error}")
            return 1
        runs.append((timings, total))
        print(f"  planned {route['distance_km']:.0f} km, "
              f"{len(route.get('stops') or [])} fuel stop(s)")

    if len(runs) > 1:
        timings = {
            name: round(statistics.median([run[0].get(name, 0) for run in runs]), 1)
            for name in PHASE_ORDER
            if any(name in run[0] for run in runs)
        }
        total = statistics.median([run[1] for run in runs])
        print(f"\nmedian of {len(runs)} cold runs")
        report(timings, total)
        return 0

    timings, total = runs[0]
    print("\ncold (nothing cached)")
    report(timings, total)

    # A replan keeps the corridor chunks: that is what a shifted route or a
    # recalculation actually costs now.
    _clear_caches(keep_chunks=True)
    try:
        _, timings, total = measure(
            args.start, args.destination, args.tank, args.economy
        )
    except Exception as error:  # noqa: BLE001
        print(f"\nreplan failed: {type(error).__name__}: {error}")
        return 1
    print("\nreplan (corridor chunks kept)")
    report(timings, total)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
