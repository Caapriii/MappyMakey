"""Autocomplete for the destination field, and the budget it is allowed.

The default places provider is OpenRouteService, whose ``suggest()`` is a deliberate
no-op, so suggestions come from **Geoapify** regardless of ``PLACES_PROVIDER``: it is
already in the project for fuel stations, it has an autocomplete product, and it is a
key this machine already pays for.

Cost is the whole design of this module:

* the island waits for the driver to *stop typing* (three seconds), so a five-letter
  town is one call rather than five;
* anything shorter than :data:`MIN_CHARS` never reaches the network;
* results are cached per normalised query for a day, because towns do not move;
* any failure returns ``[]`` — a keystroke handler is not allowed to break the sheet.
"""

import os

import requests

import routing
from core.cache import ttl_cache
from core.providers.base import ProviderUnavailable
from core.providers.geoapify import GeoapifyPlacesProvider

MIN_CHARS = 3
MAX_RESULTS = 5
CACHE_SECONDS = 24 * 3600
KEY_ENV = "GEOAPI_API_KEY"


def available():
    """Whether there is a key to ask with — the island hides the list without one."""
    return bool((os.getenv(KEY_ENV) or "").strip())


@ttl_cache(seconds=CACHE_SECONDS, maxsize=512)
def _suggest(query, limit, providers):
    return GeoapifyPlacesProvider().suggest(query, limit=limit)


def suggest(text, limit=MAX_RESULTS):
    """Up to ``limit`` places matching ``text``, or ``[]`` when there is nothing to do.

    ``providers`` in the cache key is ``routing.provider_fingerprint()``: the same
    reasoning as every other cache in this project — a cache keys on arguments alone,
    and an answer fetched while a provider was misconfigured must not outlive it.
    """
    query = " ".join(str(text or "").split()).lower()
    if len(query) < MIN_CHARS or not available():
        return []
    try:
        found = _suggest(query, limit, routing.provider_fingerprint())
    except (requests.RequestException, ProviderUnavailable, ValueError):
        return []
    return list(found or [])
