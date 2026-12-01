from unittest.mock import Mock, patch

from routing import DIRECTIONS_URL, get_route


@patch("routing.requests.post")
def test_get_route_passes_ordered_waypoints(mock_post):
    response = Mock()
    response.json.return_value = {
        "features": [
            {
                "geometry": {
                    "coordinates": [
                        [28.0, -25.0],
                        [29.0, -26.0],
                        [30.0, -27.0],
                        [31.0, -28.0],
                    ]
                },
                "properties": {
                    "summary": {"distance": 3000, "duration": 600},
                },
            }
        ]
    }
    mock_post.return_value = response

    route = get_route(
        (-25.0, 28.0),
        (-28.0, 31.0),
        waypoints=[(-26.0, 29.0), (-27.0, 30.0)],
    )

    assert mock_post.call_args.kwargs["json"] == {
        "coordinates": [
            [28.0, -25.0],
            [29.0, -26.0],
            [30.0, -27.0],
            [31.0, -28.0],
        ]
    }
    assert mock_post.call_args.args[0] == DIRECTIONS_URL
    assert route["points"] == [
        (-25.0, 28.0),
        (-26.0, 29.0),
        (-27.0, 30.0),
        (-28.0, 31.0),
    ]
