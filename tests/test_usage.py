"""Usage accounting must be cheap, batched, and never able to break a plan."""

import sqlite3

import pytest

from core import usage


@pytest.fixture()
def db(tmp_path):
    return tmp_path / "usage.db"


def _event(**overrides):
    fields = {"provider": "tomtom", "endpoint": "routing"}
    fields.update(overrides)
    return usage.UsageEvent(**fields)


def test_schema_is_created_once_and_reused(db):
    first = usage.connect(db)
    first.close()
    second = usage.connect(db)

    tables = {
        row[0]
        for row in second.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }

    assert {"usage_events", "usage_daily", "price_list"} <= tables
    second.close()


def test_record_batches_events_in_one_call(db):
    written = usage.record(
        [_event(endpoint="routing"), _event(endpoint="geocode")],
        path=db,
        now="2026-12-01T10:00:00Z",
    )

    with usage.connect(db) as connection:
        rows = connection.execute(
            "SELECT endpoint, ts_utc FROM usage_events ORDER BY endpoint"
        ).fetchall()

    assert written == 2
    assert rows == [("geocode", "2026-12-01T10:00:00Z"),
                    ("routing", "2026-12-01T10:00:00Z")]


def test_record_never_raises_when_the_store_is_unusable(tmp_path):
    broken = tmp_path / "not-a-dir" / "usage.db"
    broken.parent.write_text("i am a file, not a directory")

    assert usage.record([_event()], path=broken) == 0


def test_coordinates_are_rounded_for_privacy(db):
    usage.record(
        [_event(bbox=(-26.204123, 28.047123, -26.100987, 28.200456))],
        path=db,
        now="2026-12-01T10:00:00Z",
    )

    with usage.connect(db) as connection:
        stored = connection.execute(
            "SELECT bbox_rounded FROM usage_events"
        ).fetchone()[0]

    assert stored == "-26.20,28.05,-26.10,28.20"


def test_price_list_starts_empty_and_accepts_admin_prices(db):
    assert usage.price_for("tomtom", "routing", path=db) is None

    usage.set_price("tomtom", "routing", "route", 750, 20_000, path=db)

    assert usage.price_for("tomtom", "routing", "route", path=db) == 750


def test_rollup_aggregates_a_day_and_is_idempotent(db):
    events = [
        _event(endpoint="routing", units=1),
        _event(endpoint="routing", units=1, status=500),
        _event(endpoint="routing", units=1, cached=True),
        _event(provider="trafficlive", endpoint="feed", unit_kind="feed"),
    ]
    usage.record(events, path=db, now="2026-12-01T09:00:00Z")

    first = usage.rollup("2026-12-01", path=db)
    again = usage.rollup("2026-12-01", path=db)

    routing = {row["endpoint"]: row for row in again}["routing"]
    assert routing["units"] == 3
    assert routing["calls"] == 2  # cached hits are not billed calls
    assert routing["cache_hits"] == 1
    assert routing["errors"] == 1
    assert [row["units"] for row in first] == [3, 1]


def test_summary_reports_free_tier_headroom(db):
    usage.record(
        [_event(units=5_000)], path=db, now="2026-12-01T09:00:00Z"
    )
    usage.rollup("2026-12-01", path=db)

    row = usage.summary(day="2026-12-01", path=db)[0]

    assert row["free_units_month"] == 20_000
    assert row["headroom_pct"] == pytest.approx(75.0)
    assert row["price_known"] is False


def test_prune_keeps_only_the_retention_window(db):
    usage.record(
        [_event()], path=db, now="2026-01-01T00:00:00Z"
    )
    usage.record(
        [_event(provider="ors")], path=db, now="2026-12-01T00:00:00Z"
    )

    # Five days after the December event: the January one is past retention.
    usage.prune(path=db, today=1_796_515_200)

    with usage.connect(db) as connection:
        remaining = connection.execute(
            "SELECT provider FROM usage_events"
        ).fetchall()

    assert remaining == [("ors",)]


def test_bad_rows_are_skipped_not_fatal(db):
    written = usage.record([_event(), "not an event", None], path=db)

    assert written == 1
