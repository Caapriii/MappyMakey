"""Cross-source incident merging: one marker per real event, nothing lost.

The merge is deliberately strict in both directions. Merging too eagerly hides
a genuine second closure; merging too timidly puts two dots on one closure,
which reads as a bug on the map.
"""

import pytest

from incident_merge import merge_incidents
from incident_text import TIER_EXACT, TIER_LANDMARK


def item(**overrides):
    base = {
        "id": "x",
        "category": "closure",
        "road": "N1",
        "region": "",
        "direction": "",
        "content": "",
        "timestamp": "",
        "verified": True,
        "user_post": False,
        "lat": -26.0,
        "lon": 28.0,
        "landmark": None,
        "tier": TIER_EXACT,
        "approx": False,
        "cleared": False,
        "trusted": True,
        "blocking": True,
        "delay_s": 0.0,
    }
    base.update(overrides)
    return base


def test_the_same_closure_from_two_sources_becomes_one_marker():
    vendor = item(id="tomtom-1", content="Closed between R513 and R80")
    community = item(
        id="live-1",
        content="Taxi blockade, avoid",
        lat=-26.002,
        lon=28.001,
        tier=TIER_LANDMARK,
        approx=True,
    )

    merged = merge_incidents([("tomtom", [vendor]), ("trafficlive", [community])])

    assert len(merged) == 1
    assert merged[0]["sources"] == ["tomtom", "trafficlive"]


def test_merged_item_keeps_both_descriptions():
    merged = merge_incidents(
        [
            ("tomtom", [item(content="Closed between R513 and R80")]),
            ("trafficlive", [item(content="Taxi blockade, avoid")]),
        ]
    )

    assert merged[0]["content"] == "Closed between R513 and R80 · Taxi blockade, avoid"


def test_the_more_precise_coordinates_win():
    """A surveyed vendor point beats one geocoded from prose."""
    merged = merge_incidents(
        [
            ("tomtom", [item(lat=-26.0, lon=28.0, tier=TIER_EXACT)]),
            (
                "trafficlive",
                [
                    item(
                        lat=-26.004,
                        lon=28.004,
                        tier=TIER_LANDMARK,
                        approx=True,
                    )
                ],
            ),
        ]
    )

    assert (merged[0]["lat"], merged[0]["lon"]) == (-26.0, 28.0)
    assert merged[0]["approx"] is False


def test_geometry_is_kept_when_the_source_without_it_comes_first():
    """Only the vendor surveys the road; a merge must not lose that."""
    stretch = [(-26.0, 28.0), (-26.02, 28.02)]
    merged = merge_incidents(
        [
            ("trafficlive", [item(id="live-1")]),
            ("tomtom", [item(id="tomtom-1", line=stretch)]),
        ]
    )

    assert merged[0]["line"] == stretch


def test_two_surveyed_stretches_do_not_stack():
    """Same precision on both sides: keep one stretch, never a list of them."""
    first = [(-26.0, 28.0), (-26.01, 28.01)]
    second = [(-26.0, 28.0), (-26.02, 28.02)]
    merged = merge_incidents(
        [
            ("tomtom", [item(id="tomtom-1", line=first)]),
            ("trafficlive", [item(id="live-1", line=second)]),
        ]
    )

    assert merged[0]["line"] == first


def test_events_outside_the_radius_stay_separate():
    merged = merge_incidents(
        [
            ("tomtom", [item(lat=-26.0, lon=28.0)]),
            ("trafficlive", [item(lat=-26.2, lon=28.2)]),
        ]
    )

    assert len(merged) == 2


def test_two_specific_categories_apart_stay_separate():
    """Closure and roadworks 500 m apart are two things; at one point they are one."""
    merged = merge_incidents(
        [
            ("tomtom", [item(category="closure", lat=-26.0, lon=28.0)]),
            (
                "trafficlive",
                [item(category="roadworks", lat=-26.0045, lon=28.0)],
            ),
        ]
    )

    assert len(merged) == 2


def test_different_categories_at_the_same_spot_become_one_marker():
    """Two dots at one point are indistinguishable, so they are one event."""
    merged = merge_incidents(
        [
            ("tomtom", [item(category="traffic", content="Queueing traffic")]),
            (
                "trafficlive",
                [item(category="roadworks", content="Lane closed for repairs")],
            ),
        ]
    )

    assert len(merged) == 1
    assert merged[0]["category"] == "roadworks"
    assert "Queueing traffic" in merged[0]["content"]
    assert "Lane closed for repairs" in merged[0]["content"]


def test_different_roads_at_the_same_spot_become_one_marker():
    """A junction roadworks reported once per road is one hole in the ground."""
    merged = merge_incidents(
        [
            ("tomtom", [item(category="roadworks", road="N3 (Eastern Bypass)")]),
            ("tomtom", [item(category="roadworks", road="M1")]),
        ]
    )

    assert len(merged) == 1
    # Both names are kept: the base keeps the road field, the second joins the
    # description, so nothing about the junction is lost.
    retained = f"{merged[0]['road']} · {merged[0]['content']}"
    assert "N3 (Eastern Bypass)" in retained
    assert "M1" in retained


def test_different_roads_nearby_stay_separate():
    """500 m apart on different roads is two events, not one junction."""
    merged = merge_incidents(
        [
            ("tomtom", [item(category="roadworks", road="N1")]),
            (
                "trafficlive",
                [item(category="roadworks", road="M45", lat=-26.0045)],
            ),
        ]
    )

    assert len(merged) == 2


def test_a_vague_category_adopts_the_specific_one():
    merged = merge_incidents(
        [
            ("tomtom", [item(category="traffic")]),
            ("trafficlive", [item(category="closure")]),
        ]
    )

    assert len(merged) == 1
    assert merged[0]["category"] == "closure"
    assert merged[0]["blocking"] is True


def test_both_sources_must_agree_before_a_closure_reads_as_cleared():
    """A stale feed lagging a reopening must not un-block a live report."""
    merged = merge_incidents(
        [
            ("tomtom", [item(cleared=True)]),
            ("trafficlive", [item(cleared=False)]),
        ]
    )

    assert merged[0]["cleared"] is False
    assert merged[0]["blocking"] is True


def test_merging_takes_the_longer_delay():
    merged = merge_incidents(
        [
            ("tomtom", [item(delay_s=90.0)]),
            ("trafficlive", [item(delay_s=600.0)]),
        ]
    )

    assert merged[0]["delay_s"] == 600.0


def test_a_single_source_is_passed_through_with_its_label():
    merged = merge_incidents([("tomtom", [item()])])

    assert len(merged) == 1
    assert merged[0]["sources"] == ["tomtom"]
    assert not merged[0].get("merged")


def test_empty_groups_are_ignored():
    assert merge_incidents([]) == []
    assert merge_incidents([("tomtom", []), ("trafficlive", [])]) == []


def test_inputs_are_not_mutated():
    vendor = item(content="vendor text")
    community = item(content="community text")

    merge_incidents([("tomtom", [vendor]), ("trafficlive", [community])])

    assert vendor["content"] == "vendor text"
    assert community["content"] == "community text"
    assert "sources" not in vendor


def test_items_without_coordinates_never_merge():
    """An unplaced item cannot be compared by distance, so it stands alone."""
    merged = merge_incidents(
        [
            ("tomtom", [item(lat=None, lon=None)]),
            ("trafficlive", [item(lat=None, lon=None)]),
        ]
    )

    assert len(merged) == 2


@pytest.mark.parametrize("radius", [0.3, 1.0, 2.5])
def test_radius_is_honoured(radius):
    merged = merge_incidents(
        [
            ("tomtom", [item(lat=-26.0, lon=28.0)]),
            # 0.008° south is ~0.89 km: inside a 1 km radius, outside 0.3 km.
            ("trafficlive", [item(lat=-26.008, lon=28.0)]),
        ],
        radius_km=radius,
    )

    assert len(merged) == (1 if radius >= 1.0 else 2)
