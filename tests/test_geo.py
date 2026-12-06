"""geo: a position string is a point, and everything else is a place name."""

import geo


def test_a_position_string_is_a_point():
    assert geo.parse_coords("-26.2041, 28.0473") == (-26.2041, 28.0473)
    # What the island writes (five decimals) and what a person types (none).
    assert geo.parse_coords(" -26.20410 , 28.04730 ") == (-26.2041, 28.0473)
    assert geo.parse_coords("-26, 28") == (-26.0, 28.0)


def test_a_place_name_is_not_a_position():
    """These must keep going to the geocoder, or a trip starts nowhere."""
    for text in ("Sinoville", "N1, Buccleuch", "1 Main Road", "12", "", None):
        assert geo.parse_coords(text) is None


def test_a_position_off_the_planet_is_refused():
    # A typo must not become a start point: 100° latitude is not a place.
    assert geo.parse_coords("100, 28") is None
    assert geo.parse_coords("-26.2, 200") is None
    # The edges themselves are real.
    assert geo.parse_coords("90, 180") == (90.0, 180.0)


def test_the_island_and_the_planner_agree_on_the_format():
    """ui/map_math.coordinateText writes it; this reads it.

    If either side changes shape the "start from my location" path stops working,
    and the failure looks like a geocoding error rather than a format one.
    """
    written = f"{-26.2041:.5f}, {28.0473:.5f}"  # coordinateText, by hand
    assert written == "-26.20410, 28.04730"
    assert geo.parse_coords(written) == (-26.2041, 28.0473)
