"""The suggestion inbox: what it stores, what it refuses, and what it never keeps.

The delivery decision is ADR 0021 — one JSON file per idea, on the machine serving
the app. These tests pin the properties that make that safe to read: the filename
is never derived from what was written, the text is the only payload, and one
corrupt file cannot hide the rest of the inbox.
"""

import json
from datetime import datetime, timezone

import pytest

import suggestions


def test_a_suggestion_is_one_file_in_the_inbox(tmp_path):
    entry = suggestions.record(
        "Let me pin a stop I always use.", seq=1, directory=tmp_path
    )

    files = list(tmp_path.glob("*.json"))
    assert len(files) == 1
    stored = json.loads(files[0].read_text(encoding="utf-8"))
    assert stored == entry
    assert stored["text"] == "Let me pin a stop I always use."
    assert stored["schema_version"] == suggestions.SCHEMA_VERSION
    # The filename is the id, so a suggestion can be pointed at by name.
    assert files[0].stem == entry["id"]


def test_the_inbox_never_names_a_file_after_what_was_written(tmp_path):
    """A suggestion is text, not a path — however it is spelled."""
    entry = suggestions.record("../../etc/passwd and a holiday", directory=tmp_path)

    assert [path.name for path in tmp_path.iterdir()] == [f"{entry['id']}.json"]
    assert "passwd" not in entry["id"]


def test_an_empty_or_enormous_suggestion_is_refused(tmp_path):
    for text in ("", "   ", "ab", None):
        with pytest.raises(suggestions.SuggestionRejected):
            suggestions.record(text, directory=tmp_path)
    with pytest.raises(suggestions.SuggestionRejected):
        suggestions.record("x" * (suggestions.MAX_CHARS + 1), directory=tmp_path)

    # Nothing was written on the way to the refusal.
    assert list(tmp_path.iterdir()) == []


def test_only_text_is_kept(tmp_path):
    """Control characters are dropped: they are invisible at best, hostile at worst."""
    entry = suggestions.record(
        "  fix the\x00 glow\t\n  \n it blinds me  ", directory=tmp_path
    )

    assert entry["text"] == "fix the glow\n\n it blinds me"


def test_the_context_is_a_boolean_and_nothing_else(tmp_path):
    entry = suggestions.record(
        "the map is blank",
        context={"has_route": True, "lat": -26.2, "trip": "Pretoria to Cape Town"},
        directory=tmp_path,
    )

    # Where the driver was is none of the inbox's business.
    assert entry["context"] == {"has_route": True}


def test_the_inbox_reads_newest_first(tmp_path):
    early = suggestions.record(
        "first idea",
        now=datetime(2026, 12, 6, 8, 0, tzinfo=timezone.utc),
        directory=tmp_path,
    )
    late = suggestions.record(
        "second idea",
        now=datetime(2026, 12, 6, 9, 30, tzinfo=timezone.utc),
        directory=tmp_path,
    )

    assert [entry["id"] for entry in suggestions.entries(tmp_path)] == [
        late["id"],
        early["id"],
    ]


def test_one_broken_file_does_not_hide_the_rest(tmp_path):
    suggestions.record("a real one", directory=tmp_path)
    (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")
    (tmp_path / "empty.json").write_text('{"id": "x"}', encoding="utf-8")

    assert [entry["text"] for entry in suggestions.entries(tmp_path)] == ["a real one"]


def test_an_empty_inbox_is_empty_not_an_error(tmp_path):
    assert suggestions.entries(tmp_path / "never-written") == []


def test_the_inbox_can_be_pointed_somewhere_else(tmp_path, monkeypatch):
    """A hosted deployment reads its inbox where it says, not where the repo is."""
    elsewhere = tmp_path / "deployment"
    monkeypatch.setenv(suggestions.ENV_DIR, str(elsewhere))

    entry = suggestions.record("hosted idea")

    assert (elsewhere / f"{entry['id']}.json").exists()
    assert suggestions.inbox_dir() == elsewhere
