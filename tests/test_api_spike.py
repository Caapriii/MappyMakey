"""The API spike's payload is the island's payload, byte for byte.

The point of `tools/api_spike.py` is to prove the backend is renderer-agnostic
(ADR 0033), so what is asserted here is the *contract*: the shape the island reads,
serialised as JSON, produced by the same assembly the page calls.
"""

import json
import pathlib
import sys

import pytest

# `tools/` is a directory of scripts, not a package: the same path the scripts add
# for themselves, added once here so the spike is testable.
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "tools"))

from api_spike import live_payload, synthetic_payload  # noqa: E402


def test_the_synthetic_payload_is_a_real_payload():
    """Same assembly as the page: route, sheet, plan, schema."""
    payload = synthetic_payload()
    assert payload["schema_version"] >= 1
    assert payload["line"]["geometry"]["type"] == "LineString"
    # The wording that the island never formats itself comes through Python.
    assert payload["sheet"]["rows"]
    assert payload["plan"]["destination"]
    # Glyphs and colours travel as tokens, not markup (ADR 0032).
    icons = {incident["icon"] for incident in payload["incidents"]}
    assert icons and all(icon for icon in icons)


def test_it_serialises_without_help():
    """No datetimes, no callables, no NaN — an HTTP body has to be JSON as-is."""
    body = json.dumps(synthetic_payload())
    assert '"schema_version"' in body
    assert "NaN" not in body


def test_a_request_with_no_destination_is_refused_without_a_network_call():
    """The planner's own validation answers before any provider is touched."""
    reply = live_payload({"start": "Johannesburg", "destination": ""})
    assert reply["error"]
    assert reply["plan"]["error"]
