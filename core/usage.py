"""Provider usage accounting: what we called, what it cost, what it cost us.

Everything the engine asks a paid provider for passes through
``core/providers``, so this module is the single place that records it. The
admin dashboard reads these tables; nothing here is on the request path's
critical path — a failed write must never fail a plan.

Design notes (see ADR 0005):
* stdlib ``sqlite3`` only, WAL journal, no daemon to operate;
* events are written in one transaction per batch, never one per call;
* ``usage_daily`` keeps the dashboard cheap to query for months of history;
* coordinates are stored rounded, which is enough to attribute cost without
  tracking people.
"""

import json
import os
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

DB_ENV = "MAPPYMAKEY_USAGE_DB"
DEFAULT_DB_PATH = Path("var") / "usage.db"
RAW_RETENTION_DAYS = 30
ROLLUP_RETENTION_DAYS = 395

# Free monthly allowances published per API (TomTom pricing, 2026-12-01). Used
# only to show headroom on the dashboard; the money maths lives in price_list.
DEFAULT_FREE_TIERS = {
    ("tomtom", "routing"): 20_000,
    ("tomtom", "traffic_incidents"): 2_500,
    ("tomtom", "traffic_flow_segment"): 20_000,
    ("tomtom", "map_display_vector"): 200_000,
    ("tomtom", "traffic_tiles"): 200_000,
    ("tomtom", "places_suggest"): 10_000,
    ("tomtom", "places_discover"): 5_000,
    ("tomtom", "places_details"): 5_000,
    ("tomtom", "geocode"): 20_000,
    ("tomtom", "matrix"): 2_500,
    ("tomtom", "reachable_range"): 2_500,
    ("ors", "routing"): 2_000,
    ("geoapify", "places"): 3_000,
    ("trafficlive", "feed"): 0,
}


def db_path(path=None):
    """Where the usage DB lives; overridable for tests and deployments."""
    if path is not None:
        return Path(path)
    return Path(os.getenv(DB_ENV) or DEFAULT_DB_PATH)


SCHEMA = """
CREATE TABLE IF NOT EXISTS usage_events (
    id INTEGER PRIMARY KEY,
    ts_utc TEXT NOT NULL,
    key_id TEXT NOT NULL DEFAULT 'anonymous',
    plan_id TEXT,
    provider TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    units INTEGER NOT NULL DEFAULT 1,
    unit_kind TEXT NOT NULL DEFAULT 'request',
    cached INTEGER NOT NULL DEFAULT 0,
    status INTEGER,
    latency_ms INTEGER,
    bytes_in INTEGER,
    bytes_out INTEGER,
    cost_micros INTEGER,
    route_hash TEXT,
    bbox_rounded TEXT
);
CREATE INDEX IF NOT EXISTS usage_events_day
    ON usage_events (ts_utc, provider, endpoint);
CREATE TABLE IF NOT EXISTS usage_daily (
    day TEXT NOT NULL,
    provider TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    units INTEGER NOT NULL DEFAULT 0,
    calls INTEGER NOT NULL DEFAULT 0,
    cache_hits INTEGER NOT NULL DEFAULT 0,
    errors INTEGER NOT NULL DEFAULT 0,
    cost_micros INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, provider, endpoint)
);
CREATE TABLE IF NOT EXISTS price_list (
    provider TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    unit_kind TEXT NOT NULL,
    price_micros INTEGER NOT NULL DEFAULT 0,
    free_units_month INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (provider, endpoint, unit_kind)
);
"""


@dataclass(frozen=True)
class UsageEvent:
    """One billable (or free) provider interaction."""

    provider: str
    endpoint: str
    units: int = 1
    unit_kind: str = "request"
    cached: bool = False
    status: int | None = None
    latency_ms: int | None = None
    bytes_in: int | None = None
    bytes_out: int | None = None
    key_id: str = "anonymous"
    plan_id: str | None = None
    route_hash: str | None = None
    bbox: tuple[float, float, float, float] | None = None
    cost_micros: int | None = None
    ts: str = field(default="", compare=False)

    def bbox_rounded(self):
        """Rounded bbox text, so cost attribution cannot locate a person."""
        if not self.bbox:
            return None
        return ",".join(f"{float(value):.2f}" for value in self.bbox)


def connect(path=None):
    """Open the usage DB, creating the schema on first use."""
    target = db_path(path)
    if str(target.parent) not in ("", "."):
        target.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(target), timeout=5)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA synchronous=NORMAL")
    connection.executescript(SCHEMA)
    return connection


def _row(event, stamp):
    return (
        event.ts or stamp,
        event.key_id,
        event.plan_id,
        event.provider,
        event.endpoint,
        int(event.units),
        event.unit_kind,
        1 if event.cached else 0,
        event.status,
        None if event.latency_ms is None else int(event.latency_ms),
        event.bytes_in,
        event.bytes_out,
        event.cost_micros,
        event.route_hash,
        event.bbox_rounded(),
    )


def record(events, path=None, now=None):
    """Write a batch of events. Never raises: metrics must not break a plan."""
    events = [event for event in events if isinstance(event, UsageEvent)]
    if not events:
        return 0
    stamp = now or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    try:
        with closing(connect(path)) as connection:
            with connection:
                connection.executemany(
                    "INSERT INTO usage_events (ts_utc, key_id, plan_id,"
                    " provider, endpoint, units, unit_kind, cached, status,"
                    " latency_ms, bytes_in, bytes_out, cost_micros,"
                    " route_hash, bbox_rounded)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    [_row(event, stamp) for event in events],
                )
    except (sqlite3.Error, OSError, ValueError):
        return 0
    return len(events)


def record_call(provider, endpoint, **fields):
    """Convenience wrapper for a single call; deliberately returns nothing."""
    record([UsageEvent(provider=provider, endpoint=endpoint, **fields)])


def price_for(provider, endpoint, unit_kind="request", path=None):
    """Micro-units per unit, or None when the admin has not entered a price."""
    try:
        with closing(connect(path)) as connection:
            row = connection.execute(
                "SELECT price_micros FROM price_list"
                " WHERE provider=? AND endpoint=? AND unit_kind=?",
                (provider, endpoint, unit_kind),
            ).fetchone()
    except (sqlite3.Error, OSError):
        return None
    return None if row is None else int(row[0])


def set_price(
    provider,
    endpoint,
    unit_kind,
    price_micros,
    free_units_month=None,
    path=None,
):
    """Admin action: record what one unit costs, in micro-units of currency."""
    with closing(connect(path)) as connection:
        with connection:
            connection.execute(
                "INSERT INTO price_list (provider, endpoint, unit_kind,"
                " price_micros, free_units_month, updated_at)"
                " VALUES (?,?,?,?,?,?)"
                " ON CONFLICT(provider, endpoint, unit_kind) DO UPDATE SET"
                " price_micros=excluded.price_micros,"
                " free_units_month=excluded.free_units_month,"
                " updated_at=excluded.updated_at",
                (
                    provider,
                    endpoint,
                    unit_kind,
                    int(price_micros),
                    int(free_units_month or 0),
                    time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                ),
            )


def rollup(day, path=None):
    """Fold one day of raw events into usage_daily (idempotent)."""
    with closing(connect(path)) as connection:
        with connection:
            connection.execute("DELETE FROM usage_daily WHERE day=?", (day,))
            connection.execute(
                """
                INSERT INTO usage_daily
                    (day, provider, endpoint, units, calls, cache_hits,
                     errors, cost_micros)
                SELECT substr(ts_utc, 1, 10), provider, endpoint,
                       SUM(units),
                       SUM(CASE WHEN cached = 0 THEN 1 ELSE 0 END),
                       SUM(CASE WHEN cached = 1 THEN 1 ELSE 0 END),
                       SUM(CASE WHEN status IS NULL OR status < 400
                                THEN 0 ELSE 1 END),
                       COALESCE(SUM(cost_micros), 0)
                FROM usage_events
                WHERE substr(ts_utc, 1, 10) = ?
                GROUP BY provider, endpoint
                """,
                (day,),
            )
    return summary(day=day, path=path)


def prune(path=None, today=None):
    """Drop data past its retention window (cheap; run weekly)."""
    now = float(today if today is not None else time.time())
    raw_cutoff = time.strftime(
        "%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - RAW_RETENTION_DAYS * 86400)
    )
    rollup_cutoff = time.strftime(
        "%Y-%m-%d", time.gmtime(now - ROLLUP_RETENTION_DAYS * 86400)
    )
    with closing(connect(path)) as connection:
        with connection:
            connection.execute(
                "DELETE FROM usage_events WHERE ts_utc < ?", (raw_cutoff,)
            )
            connection.execute(
                "DELETE FROM usage_daily WHERE day < ?", (rollup_cutoff,)
            )
    return raw_cutoff


def summary(day=None, days=None, path=None):
    """Usage rows for the dashboard, with free-tier headroom per endpoint."""
    where, params = [], []
    if day:
        where.append("day = ?")
        params.append(day)
    if days:
        where.append("day >= ?")
        params.append(
            time.strftime(
                "%Y-%m-%d", time.gmtime(time.time() - int(days) * 86400)
            )
        )
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    with closing(connect(path)) as connection:
        rows = connection.execute(
            "SELECT day, provider, endpoint, SUM(units), SUM(calls),"
            " SUM(cache_hits), SUM(errors), SUM(cost_micros)"
            f" FROM usage_daily{clause}"
            " GROUP BY day, provider, endpoint ORDER BY day DESC, units DESC",
            params,
        ).fetchall()
        prices = {
            (provider, endpoint): (price, free)
            for provider, endpoint, price, free in connection.execute(
                "SELECT provider, endpoint, price_micros, free_units_month"
                " FROM price_list"
            )
        }
    return [
        _summary_row(row, prices) for row in rows
    ]


def _summary_row(row, prices):
    day_, provider, endpoint, units, calls, hits, errors, cost = row
    price, free = prices.get((provider, endpoint), (None, None))
    if free is None:
        free = DEFAULT_FREE_TIERS.get((provider, endpoint))
    units = int(units or 0)
    return {
        "day": day_,
        "provider": provider,
        "endpoint": endpoint,
        "units": units,
        "calls": int(calls or 0),
        "cache_hits": int(hits or 0),
        "errors": int(errors or 0),
        "cost_micros": int(cost or 0),
        "price_known": price is not None,
        "free_units_month": free,
        "headroom_pct": (
            None if not free else round(100 * (1 - units / free), 1)
        ),
    }

