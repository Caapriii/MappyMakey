"""Run independent provider calls at once, bounded and with the errors intact.

A cold plan is a chain of fan-outs: eight traffic boxes along the corridor, six
corridor chunks, up to twelve landmark geocodes, one details lookup per fuel
stop. Every one of those calls is independent of its siblings, and every one is a
round trip to Europe — in series they were the 21 seconds of a cold plan, with
the corridor alone taking 12.7 (ADR 0019).

Three properties make this safe to drop into a pipeline that used to be a loop:

* **Order is preserved.** The result list lines up with the input list, so callers
  keep their `zip`-style merging and their debug indices.
* **Failures come back as values.** A loop that caught `requests.RequestException`
  per item and carried on still can: one dead corridor chunk must leave
  `fuel_corridor_incomplete` set, not lose the plan.
* **The pool is deliberately small.** Providers rate-limit, and sixteen
  simultaneous requests is how a fast plan becomes a 429. `deadline_s` stops new
  work from starting once a fan-out has taken too long.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

# Six: enough to collapse eight traffic boxes or six corridor chunks into one
# wave, few enough to look like a browser to a provider.
MAX_WORKERS = 6


class Deadline(RuntimeError):
    """The fan-out ran out of time before this item could start."""


def _attempt(function, item):
    """Call one item, returning the exception instead of raising it."""
    try:
        return function(item)
    except Exception as error:  # noqa: BLE001 - the caller inspects failures
        return error


def pmap(function, items, workers=MAX_WORKERS, deadline_s=None):
    """``[function(item) for item in items]``, in order, with the calls at once.

    Each element is either a result or the exception that item raised.
    """
    items = list(items)
    if len(items) <= 1 or workers <= 1:
        return [_attempt(function, item) for item in items]

    started = time.monotonic()

    def run(item):
        if deadline_s is not None and time.monotonic() - started > deadline_s:
            raise Deadline(f"gave up after {deadline_s:.0f} s")
        return function(item)

    with ThreadPoolExecutor(max_workers=min(workers, len(items))) as pool:
        futures = [pool.submit(_attempt, run, item) for item in items]
        return [future.result() for future in futures]


def failures(results):
    """The exceptions from a :func:`pmap` result, in order."""
    return [result for result in results if isinstance(result, BaseException)]
