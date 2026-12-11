"""Autocomplete is a keystroke handler with a bill attached.

Every rule here is a cost rule: what must not reach the provider, and what must not
be paid for twice.
"""

import pytest

import place_suggest
from core.providers.geoapify import GeoapifyPlacesProvider

FOUND = {"name": "Durban, KwaZulu-Natal, South Africa", "lat": -29.85, "lon": 31.02}


def test_a_query_shorter_than_the_floor_never_reaches_the_provider(monkeypatch):
    """Two letters is not a search: it is a tap, and it costs money."""
    calls = []

    def fake(self, text, limit=5, plan_id=None):
        calls.append(text)
        return [FOUND]

    monkeypatch.setenv("GEOAPI_API_KEY", "key")
    monkeypatch.setattr(place_suggest.GeoapifyPlacesProvider, "suggest", fake)
    assert place_suggest.suggest("du") == []
    assert calls == []


def test_without_a_key_there_is_nothing_to_ask(monkeypatch):
    monkeypatch.delenv("GEOAPI_API_KEY", raising=False)
    assert place_suggest.suggest("durban") == []
    assert place_suggest.available() is False


def test_the_same_query_is_paid_for_once(monkeypatch):
    """Towns do not move: a second pause over the same text costs nothing."""
    calls = []

    def fake(self, text, limit=5, plan_id=None):
        calls.append(text)
        return [FOUND]

    monkeypatch.setenv("GEOAPI_API_KEY", "key")
    monkeypatch.setattr(place_suggest.GeoapifyPlacesProvider, "suggest", fake)
    place_suggest._suggest.clear()

    first = place_suggest.suggest("Durban")
    second = place_suggest.suggest("   DURBAN  ")

    assert first == second == [FOUND]
    assert len(calls) == 1


def test_a_provider_failure_is_not_allowed_to_break_the_sheet(monkeypatch):
    """The caller is a keystroke handler: it has nowhere to put an exception."""
    import requests

    def boom(self, text, limit=5, plan_id=None):
        raise requests.HTTPError("429 Too Many Requests")

    monkeypatch.setenv("GEOAPI_API_KEY", "key")
    monkeypatch.setattr(place_suggest.GeoapifyPlacesProvider, "suggest", boom)
    place_suggest._suggest.clear()
    assert place_suggest.suggest("durban") == []


def test_both_short_queries_and_blank_ones_are_refused_by_the_provider_itself():
    """The provider repeats the floor for callers that do not go through this module."""
    provider = GeoapifyPlacesProvider()
    assert provider.suggest("") == []
    assert provider.suggest("d") == []
