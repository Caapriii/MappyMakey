"""The incident popup is handed to the island's Popup.setHTML, so it is a sink.

Python escapes the text it interpolates; the `sources` join was the one that
didn't, and those names come from a community feed.
"""

from incident_view import incident_color, incident_popup_html, incident_summary

SCRIPT = "<script>alert(1)</script>"


def test_a_reporter_name_cannot_inject_markup():
    html = incident_popup_html(
        {
            "category": "crash",
            "road": "N1",
            "sources": ["Community", SCRIPT],
        }
    )
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_a_road_name_cannot_inject_markup():
    html = incident_popup_html({"category": "closure", "road": SCRIPT})
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_a_description_cannot_inject_markup():
    html = incident_popup_html(
        {"category": "hazard", "road": "R21", "content": f"debris {SCRIPT}"}
    )
    assert "<script>" not in html


def test_one_source_is_not_attributed():
    """"Reported by X" alone is noise: a single report needs no provenance."""
    html = incident_popup_html({"category": "crash", "road": "N1", "sources": ["Community"]})
    assert "Reported by" not in html


def test_two_sources_are_joined_and_named():
    html = incident_popup_html(
        {"category": "crash", "road": "N1", "sources": ["Community", "TomTom"]}
    )
    assert "Reported by Community + TomTom" in html


def test_the_summary_says_what_and_where():
    summary = incident_summary({"category": "fatal_crash", "road": "N1", "approx": True})
    assert summary == "Fatal Crash · N1 (approx.)"


def test_an_unknown_category_still_gets_a_colour():
    assert incident_color({"category": "meteor"}) == "#607d8b"
