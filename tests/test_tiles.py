"""Tests for the dev tile server's range arithmetic and the tileset config.

The handler itself is thin; the part that breaks bit-range serving is
`parse_range`, so that is what gets pinned down here.
"""

import pytest

from map_view import DEFAULT_TILES, TILES_ENV, tiles_config
from tools.serve_tiles import parse_range


def test_no_range_header_means_the_whole_file():
    assert parse_range(None, 1000) == (0, 999)


def test_closed_range_is_returned_inclusive():
    assert parse_range("bytes=0-99", 1000) == (0, 99)


def test_open_ended_range_runs_to_the_last_byte():
    assert parse_range("bytes=900-", 1000) == (900, 999)


def test_suffix_range_returns_the_tail():
    assert parse_range("bytes=-100", 1000) == (900, 999)


def test_suffix_longer_than_the_file_clamps_to_the_start():
    assert parse_range("bytes=-5000", 1000) == (0, 999)


def test_end_past_the_file_is_clamped():
    assert parse_range("bytes=990-99999", 1000) == (990, 999)


@pytest.mark.parametrize(
    "header",
    ["bytes=1000-1010", "bytes=500-400", "bytes=-", "items=0-10", "bytes=abc"],
)
def test_unsatisfiable_or_malformed_ranges_raise(header):
    with pytest.raises(ValueError):
        parse_range(header, 1000)


def test_tiles_config_defaults_to_the_public_mirror(monkeypatch):
    monkeypatch.delenv(TILES_ENV, raising=False)

    config = tiles_config()

    assert config["url"] == f"pmtiles://{DEFAULT_TILES}"
    assert config["self_hosted"] is False


def test_tiles_config_accepts_a_self_hosted_url(monkeypatch):
    monkeypatch.setenv(TILES_ENV, "http://127.0.0.1:8085/za.pmtiles")

    config = tiles_config()

    assert config["url"] == "pmtiles://http://127.0.0.1:8085/za.pmtiles"
    assert config["self_hosted"] is True


def test_tiles_config_does_not_double_prefix(monkeypatch):
    monkeypatch.setenv(TILES_ENV, "pmtiles://http://localhost/za.pmtiles")

    assert tiles_config()["url"] == "pmtiles://http://localhost/za.pmtiles"
