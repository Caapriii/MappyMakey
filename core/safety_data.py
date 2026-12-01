"""Area-level safety data (crime and police reports) for route planning.

South African safety data is published at an area or police-precinct level, not
as incident points, so this module is built around *cells*: a place is scored by
the area it falls in, never by a precise "a crime happened here" pin.

Phase 3 will add an ISS-backed provider. Until that licence and the data's
spatial granularity are confirmed, the default provider is an honest stub: it
reports "no data" rather than inventing a score. Everything downstream must
therefore treat safety as optional enrichment.
"""

from dataclasses import dataclass
from typing import Iterable, Protocol


@dataclass(frozen=True)
class SafetyCell:
    """One aggregated area and its normalised reported-incident score."""

    key: str  # H3 / geohash / precinct id
    score: float | None  # 0.0 (fewest) .. 1.0 (most) reported incidents
    label: str = ""  # neutral band wording
    source: str = ""
    period: str = ""  # e.g. "2025-Q4" or "night"


class SafetyProvider(Protocol):
    """Scores places for safety, area-level only.

    Implementations must never return point-level crime locations and must never
    hide a place from the user; safety only reorders options.
    """

    name: str

    def score_for(
        self,
        lat: float,
        lon: float,
        at: str | None = None,
    ) -> SafetyCell | None:
        """The cell covering (lat, lon), or None when there is no data."""

    def cells(self, bbox) -> Iterable[SafetyCell]:
        """Every cell overlapping (min_lon, min_lat, max_lon, max_lat)."""


class StubSafetyProvider:
    """No licence yet: report no data instead of fabricating a score."""

    name = "stub"

    def score_for(self, lat, lon, at=None):
        return None

    def cells(self, bbox):
        return []


_PROVIDER: SafetyProvider = StubSafetyProvider()


def get_provider() -> SafetyProvider:
    """The active safety provider (the stub until ISS data is licensed)."""
    return _PROVIDER


def set_provider(provider: SafetyProvider) -> None:
    """Swap in another provider (used by tests and, later, API startup)."""
    global _PROVIDER
    _PROVIDER = provider


def reset_provider() -> None:
    """Return to the stub. Convenience for tests and teardown."""
    set_provider(StubSafetyProvider())


def safety_band(cell: SafetyCell | None) -> str:
    """A neutral human label. Never calls a place "dangerous"."""
    if cell is None or cell.score is None:
        return "no reported-incident data"
    if cell.score >= 0.66:
        return "higher reported-incident density"
    if cell.score >= 0.33:
        return "moderate reported-incident density"
    return "lower reported-incident density"


def rank_stops_by_safety(stops, provider=None):
    """Order stops best-safety-first, keeping every one of them.

    Ranking, never filtering: a place is never hidden because of where it is.
    Stops with no data keep their original order at the end.
    """
    provider = provider or get_provider()
    scored = []
    for index, stop in enumerate(stops):
        lat, lon = stop.get("lat"), stop.get("lon")
        cell = provider.score_for(lat, lon) if lat is not None and lon is not None else None
        score = None if cell is None else cell.score
        scored.append((score, index, stop))
    scored.sort(
        key=lambda row: (
            row[0] is None,
            row[0] if row[0] is not None else 0.0,
            row[1],
        )
    )
    return [stop for _, _, stop in scored]
