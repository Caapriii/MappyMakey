"""Geoapify adapters: the continuity path when HeiGIT is unreachable.

Payload shapes here are trimmed copies of a live response captured on
2026-12-04 (two legs, 2145 + 10960 points), because the per-leg step indices are
the part that is easy to get wrong and hard to notice.
"""

import pytest

from core.providers import ProviderUnavailable
from core.providers.geoapify import GeoapifyRoutingProvider, parse_route

TWO_LEG_PAYLOAD = {
    "features": [
        {
            "type": "Feature",
            "geometry": {
                "type": "MultiLineString",
                "coordinates": [
                    [
                        [28.183, -25.663],
                        [28.10, -26.004],
                        [27.239957, -27.669457],
                    ],
                    [
                        [27.239957, -27.669457],
                        [22.0, -30.0],
                        [17.939966, -33.011593],
                    ],
                ],
            },
            "properties": {
                "distance": 1552638.0,
                "time": 50799.533,
                "legs": [
                    {
                        "steps": [
                            {
                                "from_index": 0,
                                "to_index": 1,
                                "instruction": {
                                    "text": "Drive south on Paul Kruger Street/M1."
                                },
                            },
                            {
                                "from_index": 1,
                                "to_index": 2,
                                "instruction": {"text": "Keep left to take R101."},
                            },
                        ]
                    },
                    {
                        "steps": [
                            {
                                "from_index": 0,
                                "to_index": 1,
                                "instruction": {"text": "Continue on N1."},
                            },
                            {
                                "from_index": 1,
                                "to_index": 2,
                                "instruction": {
                                    "text": "Your destination is on the left."
                                },
                            },
                        ]
                    },
                ],
            },
        }
    ]
}


def test_points_are_flipped_to_lat_lon():
    route = parse_route(TWO_LEG_PAYLOAD)

    assert route["points"][0] == (-25.663, 28.183)
    assert len(route["points"]) == 6


def test_totals_are_converted_to_km_and_hours():
    route = parse_route(TWO_LEG_PAYLOAD)

    assert route["distance_km"] == pytest.approx(1552.638)
    assert route["duration_h"] == pytest.approx(14.11, abs=0.01)


def test_step_indices_are_rebased_onto_the_flattened_route():
    """Leg 2 starts after leg 1's three points, not at zero again."""
    route = parse_route(TWO_LEG_PAYLOAD)

    first_leg_step, second_leg_step = route["steps"][0], route["steps"][2]
    assert (first_leg_step["start"], first_leg_step["end"]) == (0, 1)
    assert (second_leg_step["start"], second_leg_step["end"]) == (3, 4)


def test_instructions_become_step_names():
    route = parse_route(TWO_LEG_PAYLOAD)

    assert route["steps"][1]["name"] == "Keep left to take R101."


def test_a_single_leg_line_string_is_handled():
    payload = {
        "features": [
            {
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[28.0, -25.0], [28.1, -25.1]],
                },
                "properties": {
                    "distance": 1000,
                    "time": 60,
                    "legs": [
                        {
                            "steps": [
                                {
                                    "from_index": 0,
                                    "to_index": 1,
                                    "instruction": {"text": "Go."},
                                }
                            ]
                        }
                    ],
                },
            }
        ]
    }

    route = parse_route(payload)

    assert route["steps"] == [{"name": "Go.", "start": 0, "end": 1}]
    assert route["distance_km"] == 1.0


def test_missing_features_is_an_error():
    with pytest.raises(ValueError):
        parse_route({"features": []})


def test_geoapify_refuses_polygon_avoidance_instead_of_ignoring_it():
    provider = GeoapifyRoutingProvider()

    with pytest.raises(ProviderUnavailable) as error:
        provider.route((0.0, 0.0), (0.0, 1.0), avoid_polygons={"type": "Polygon"})

    assert "polygon" in str(error.value).lower()
