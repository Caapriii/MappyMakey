"""The local incident feed, kept as a supplementary traffic source (ADR 0005).

Commercial feeds lag on protests, taxi blockades and informal closures; this
one is community-sourced and flagged as such by `incident_text.normalize_item`.
"""

from incidents import fetch_incidents

from .base import timed


class LocalTrafficProvider:
    """trafficlive.co.za incidents, normalised by `incidents.py`.

    The feed publishes everything, so ``route_points`` is accepted and ignored.
    """

    name = "local"

    def incidents(self, route_points=None, plan_id=None):
        return timed(
            "trafficlive",
            "feed",
            fetch_incidents,
            unit_kind="feed",
            plan_id=plan_id,
        )
