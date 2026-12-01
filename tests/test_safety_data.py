"""Tests for the area-safety provider interface and its honest stub."""

from core.safety_data import (
    SafetyCell,
    get_provider,
    rank_stops_by_safety,
    reset_provider,
    safety_band,
    set_provider,
)


class _FakeProvider:
    name = "fake"

    def __init__(self, scores):
        self._scores = scores

    def score_for(self, lat, lon, at=None):
        return SafetyCell("cell", self._scores.get(lon))

    def cells(self, bbox):
        return []


def test_default_provider_is_the_honest_stub():
    reset_provider()
    provider = get_provider()

    assert provider.name == "stub"
    assert provider.score_for(-26.2, 28.0) is None
    assert provider.cells((27.0, -27.0, 29.0, -25.0)) == []


def test_set_provider_swaps_and_reset_restores():
    fake = _FakeProvider({})
    set_provider(fake)
    try:
        assert get_provider() is fake
    finally:
        reset_provider()

    assert get_provider().name == "stub"


def test_safety_band_is_neutral_and_handles_missing_data():
    assert safety_band(None) == "no reported-incident data"
    assert safety_band(SafetyCell("a", None)) == "no reported-incident data"
    assert safety_band(SafetyCell("a", 0.1)) == "lower reported-incident density"
    assert safety_band(SafetyCell("a", 0.5)) == "moderate reported-incident density"
    assert safety_band(SafetyCell("a", 0.9)) == "higher reported-incident density"


def test_rank_stops_keeps_every_stop_and_puts_no_data_last():
    stops = [
        {"name": "no-data", "lat": -26.0, "lon": 99.0},
        {"name": "risky", "lat": -26.0, "lon": 40.0},
        {"name": "safe", "lat": -26.0, "lon": 28.5},
    ]
    provider = _FakeProvider({40.0: 0.9, 28.5: 0.0})

    ranked = rank_stops_by_safety(stops, provider=provider)

    assert [stop["name"] for stop in ranked] == ["safe", "risky", "no-data"]
    assert len(ranked) == len(stops)
