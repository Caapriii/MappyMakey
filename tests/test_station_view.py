"""Station popups: the fee wording a driver actually reads.

"Public toilets — fee: No" is an OSM tag with a colon in it, not an answer, and
two unnamed toilets both reading "Public toilets" look like a bug.
"""

from station_view import (
    TOILETS_FEE,
    TOILETS_FREE,
    TOILETS_UNKNOWN,
    station_popup_html,
)


def station(osm=None):
    details = {"name": "TotalEnergies", "lat": -26.0, "lon": 28.0}
    if osm is not None:
        details["osm"] = osm
    return details


def toilet(**tags):
    feature = {"category": "Public toilets", "name": "", "fee": None}
    feature.update(tags)
    return feature


def test_a_free_toilet_says_so_in_words():
    html = station_popup_html(
        station({"nearby_toilets": [toilet(fee="no")]}),
        "Route km 316.3",
    )

    assert TOILETS_FREE in html
    assert "fee: No" not in html


def test_a_paid_toilet_says_a_fee_is_required():
    html = station_popup_html(
        station({"nearby_toilets": [toilet(fee="yes")]}),
        "Route km 316.3",
    )

    assert TOILETS_FEE in html
    assert "fee: Yes" not in html


def test_a_toilet_without_a_fee_tag_claims_nothing():
    """Unknown must not be dressed up as free, which is the expensive mistake."""
    html = station_popup_html(
        station({"nearby_toilets": [toilet()]}),
        "Route km 316.3",
    )

    assert TOILETS_UNKNOWN in html
    assert "Free to use" not in html
    assert "Fee required" not in html


def test_a_named_toilet_keeps_its_name():
    html = station_popup_html(
        station({"nearby_toilets": [toilet(fee="no", name="Engen Garage")]}),
        "Route km 316.3",
    )

    assert f"{TOILETS_FREE} — Engen Garage" in html


def test_identical_toilet_lines_are_collapsed():
    html = station_popup_html(
        station({"nearby_toilets": [toilet(fee="no"), toilet(fee="no")]}),
        "Route km 316.3",
    )

    assert html.count(TOILETS_FREE) == 1


def test_the_station_row_answers_the_fee_question_not_the_tag():
    free = station_popup_html(
        station({"toilets": "yes", "toilets_fee": "no"}),
        "Route km 1",
    )
    paid = station_popup_html(
        station({"toilets": "yes", "toilets_fee": "yes"}),
        "Route km 1",
    )
    none = station_popup_html(station({"toilets": "no"}), "Route km 1")

    assert "<strong>Toilets:</strong> free to use" in free
    assert "Toilet fee" not in free
    assert "<strong>Toilets:</strong> fee required" in paid
    assert "<strong>Toilets:</strong> none" in none


def test_a_station_with_no_toilet_tags_says_nothing_about_toilets():
    html = station_popup_html(station({"fuel_types": []}), "Route km 1")

    assert "Toilets" not in html
