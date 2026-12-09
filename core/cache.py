"""A TTL cache that is not Streamlit's.

``st.cache_data`` was doing three jobs: memoising, expiring, and keying on the
arguments. Only the first is Streamlit's; the other two are what any server needs.
This is the same contract in a hundred lines, so the backend can be served by
something that is not a Streamlit script (ADR 0033) — and so the TTLs are testable
without a browser.

Same behaviour as the decorator it replaces: process-wide, keyed on the arguments,
per-entry TTL, bounded with least-recently-used eviction, and a ``.clear()`` on the
wrapper because callers use it (``corridor_stations`` retries a thin corridor on the
next run rather than caching it for a day).

Two callers asking for the same missing key at once may both compute it: the value
is computed outside the lock, because these calls are provider round trips and
holding a lock across one would serialise the whole app.
"""

import functools
import threading
import time

# Every cache this process created, so a caller can forget all of them at once: the
# test suite does (see tests/conftest.py), and a long-lived server would do it on a
# provider switch.
_CACHES = []


def clear_all():
    """Clear every ``ttl_cache`` in this process."""
    for wrapper in list(_CACHES):
        wrapper.clear()


def _key(argument):
    """A hashable, order-stable key for the shapes these caches are given.

    Dicts are sorted by key, so ``{"a": 1, "b": 2}`` and ``{"b": 2, "a": 1}`` are
    one entry — otherwise a caller that rebuilt a dict in a different order would
    miss a cache that should have hit.
    """
    if isinstance(argument, dict):
        return ("dict", tuple((key, _key(value)) for key, value in sorted(argument.items())))
    if isinstance(argument, (list, tuple)):
        return ("seq", tuple(_key(item) for item in argument))
    if isinstance(argument, (set, frozenset)):
        return ("set", tuple(sorted(_key(item) for item in argument)))
    if isinstance(argument, float):
        # repr keeps 0.1 == 0.1 and keeps -0.0 out of the way of 0.0.
        return ("float", repr(argument))
    return (type(argument).__name__, argument)


def ttl_cache(seconds, maxsize=128, clock=time.monotonic):
    """Memoise a function for ``seconds``, keeping at most ``maxsize`` entries."""

    def decorate(function):
        store = {}
        lock = threading.Lock()

        @functools.wraps(function)
        def wrapper(*args, **kwargs):
            key = (_key(args), _key(kwargs))
            now = clock()
            with lock:
                entry = store.get(key)
                if entry is not None:
                    value, expires = entry
                    if expires > now:
                        # Touch it: dict order is the recency order used for eviction.
                        store.pop(key)
                        store[key] = entry
                        return value
                    store.pop(key)
            value = function(*args, **kwargs)
            with lock:
                store[key] = (value, clock() + seconds)
                while len(store) > maxsize:
                    store.pop(next(iter(store)))
            return value

        def clear():
            """Drop everything. Callers use it to retry a thin answer next run."""
            with lock:
                store.clear()

        wrapper.clear = clear
        _CACHES.append(wrapper)
        return wrapper

    return decorate
