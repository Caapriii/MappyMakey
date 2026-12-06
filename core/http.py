"""HTTP calls with one connection pool per thread.

Every provider call used to be a bare ``requests.get``/``requests.post``, which
opens a fresh TCP connection and a fresh TLS handshake — 250-350 ms to Europe,
twenty-odd times per plan, on a 21-second cold plan (ADR 0019). A ``Session``
keeps the connection alive, so the second call to the same host skips the
handshake entirely.

Per *thread* rather than shared: ``requests.Session`` is not thread-safe, and the
plan pipeline now fans out across a small pool.

Tests patch ``core.http.get``/``core.http.post`` — our seam, not the library's.
"""

from __future__ import annotations

import threading

import requests

# One connection per concurrent call, plus headroom: a plan fans out to at most
# MAX_WORKERS calls at once (core/parallel.py).
POOL_SIZE = 8

_local = threading.local()


def session():
    """The calling thread's session, created on first use."""
    current = getattr(_local, "session", None)
    if current is None:
        current = requests.Session()
        adapter = requests.adapters.HTTPAdapter(
            pool_connections=POOL_SIZE,
            pool_maxsize=POOL_SIZE,
            # Retries belong to the callers: they know which requests are safe to
            # repeat, and a blind retry of a metered POST is a bill.
            max_retries=0,
        )
        current.mount("https://", adapter)
        current.mount("http://", adapter)
        _local.session = current
    return current


def get(url, **kwargs):
    return session().get(url, **kwargs)


def post(url, **kwargs):
    return session().post(url, **kwargs)


def reset():
    """Close and forget this thread's session.

    For tests and for a clean shutdown: a worker thread that ends leaves its
    session to the garbage collector, but a long-lived thread holding a dead
    pooled connection is worth being able to reset.
    """
    current = getattr(_local, "session", None)
    if current is not None:
        current.close()
        _local.session = None
