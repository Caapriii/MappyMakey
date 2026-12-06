"""Tests for the live-incident tiers and the avoidance safety rules."""

from datetime import datetime, timezone
from unittest.mock import Mock, patch

import pytest
import requests

import incidents
import incident_text


def _raw(**overrides):
    base = {
        "id": "evt-1",
        "category": "crash",
        "roadwayName": "N1",
        "location": "N1",
        "region": "Gauteng",
        "content": "",
        "timestamp": "2026-12-01T17:00:00Z",
        "verified": True,
        "latitude": None,
        "longitude": None,
    }
    base.update(overrides)
    return base


def _incident(category, tier, lat=-26.0, lon=28.0):
    return {
        "category": category,
        "tier": tier,
        "lat": lat,
        "lon": lon,
        "approx": tier != incident_text.TIER_EXACT,
    }


def test_normalize_keeps_supplied_coordinates():
    item = incident_text.normalize_item(_raw(latitude=-26.2, longitude=28.07))

    assert item["tier"] == incident_text.TIER_EXACT
    assert (item["lat"], item["lon"]) == (-26.2, 28.07)
    assert item["approx"] is False
    assert "mediaUrl" not in item


def test_out_of_bounds_coordinates_fall_back_to_text_tiers():
    item = incident_text.normalize_item(_raw(latitude=48.85, longitude=2.35))

    assert item["lat"] is None
    assert item["tier"] != incident_text.TIER_EXACT


def test_highway_only_ramp_is_corridor():
    item = incident_text.normalize_item(
        _raw(
            roadwayName="N3 (Eastern Bypass)",
            location="N3 (Eastern Bypass) \u2022 Northbound \u2022 Ramp to N1/M1",
            content="Stationary Vehicle on N3 Northbound.",
        )
    )

    assert item["landmark"] is None
    assert item["tier"] == incident_text.TIER_CORRIDOR


def test_named_ramp_is_landmark():
    item = incident_text.normalize_item(
        _raw(
            roadwayName="N2",
            location="N2 \u2022 Eastbound \u2022 Ramp to John Tallant Rd (M3)",
            content="Stationary Vehicle on N2 Eastbound.",
        )
    )

    assert item["tier"] == incident_text.TIER_LANDMARK
    assert "John Tallant Rd" in item["landmark"]


def test_named_cross_street_in_content_is_landmark():
    item = incident_text.normalize_item(
        _raw(
            roadwayName="Active Road Corridor",
            location="Reported Location",
            content="Crash on N1 Northbound at Garsfontein Rd is now clear.",
        )
    )

    assert item["tier"] == incident_text.TIER_LANDMARK
    assert item["landmark"] == "Garsfontein Rd"


def test_before_place_in_content_is_landmark():
    item = incident_text.normalize_item(
        _raw(
            category="fatal_crash",
            roadwayName="Active Road Corridor",
            location="Reported Location",
            content="Pedestrian Crash on N17 Eastbound before Osborn, 2 lanes closed.",
        )
    )

    assert item["tier"] == incident_text.TIER_LANDMARK
    assert item["landmark"] == "Osborn"


def test_resolve_landmarks_fills_coordinates():
    item = incident_text.normalize_item(
        _raw(location="N2 \u2022 Eastbound \u2022 Ramp to John Tallant Rd (M3)")
    )
    calls = []

    def fake_geocoder(query):
        calls.append(query)
        return (-33.9, 25.6)

    incidents.resolve_landmarks([item], geocoder=fake_geocoder)

    assert item["lat"] == pytest.approx(-33.9)
    assert item["lon"] == pytest.approx(25.6)
    assert item["approx"] is True
    assert calls == ["John Tallant Rd (M3), Gauteng, South Africa"]


def test_resolve_landmarks_downgrades_when_not_found():
    item = incident_text.normalize_item(
        _raw(location="N2 \u2022 Eastbound \u2022 Ramp to John Tallant Rd (M3)")
    )

    incidents.resolve_landmarks([item], geocoder=lambda query: None)

    assert item["tier"] == incident_text.TIER_CORRIDOR
    assert item["lat"] is None


def test_avoid_polygons_only_for_blockages():
    items = [
        _incident("closure", incident_text.TIER_EXACT),
        _incident("hazard", incident_text.TIER_EXACT),
        _incident("crash", incident_text.TIER_EXACT),
    ]

    polygons = incidents.avoid_polygons(items)

    assert polygons["type"] == "MultiPolygon"
    assert len(polygons["coordinates"]) == 2


def test_cleared_crash_keeps_its_category_but_stops_blocking():
    """The live feed marks a reopened crash with a tick, not a new category."""
    item = incident_text.normalize_item(
        _raw(
            category="crash",
            latitude=-26.1,
            longitude=28.1,
            content=(
                "[VEHICLE CRASH / COLLISION] \u2705\ufe0fCrash on N1 Northbound at "
                "Garsfontein Rd is now clear.\n\n(Traffic Impact: Slow Moving)"
            ),
        )
    )

    assert item["category"] == "crash"
    assert item["tier"] == incident_text.TIER_EXACT
    assert item["cleared"] is True
    assert item["blocking"] is False
    assert incidents.avoid_polygons([item]) is None


def test_unverified_user_post_never_forces_a_detour():
    """A community "protest" post carries coordinates but no confirmation."""
    item = incident_text.normalize_item(
        _raw(
            category="protest",
            roadwayName="Heidelberg Road",
            latitude=-26.24,
            longitude=28.09,
            verified=False,
            isUserPost=True,
            content=(
                "[HEIDELBERG ROAD \u2022 PROTEST] Heidelberg Road \u2022 protest "
                "(Traffic Impact: Lanes Blocked | Emergency Services: None Yet)"
            ),
        )
    )

    assert item["trusted"] is False
    assert item["blocking"] is False
    assert incidents.avoid_polygons([item]) is None


def test_verified_feed_crash_still_forces_a_detour():
    item = incident_text.normalize_item(
        _raw(
            category="accident",
            latitude=-26.1,
            longitude=28.1,
            content="Crash on N1 Northbound at Rigel Ave2 lane(s) of 4 closed.",
        )
    )

    assert item["trusted"] is True
    assert item["cleared"] is False
    assert item["blocking"] is True
    assert len(incidents.avoid_polygons([item])["coordinates"]) == 1


def test_shoulder_closures_stay_informational():
    """Roadworks block a shoulder, not the road: no detour, whatever the text."""
    for category, content in (
        (
            "roadworks",
            "Roadworks on N1 Both directions at Allandale RdShoulder closed.",
        ),
        (
            "roadworks",
            "Roadworks (any)Southbound direction: both shoulders blocked, "
            "Northbound direction: both shoulders blocked",
        ),
        ("hazard", "Stationary Vehicle on N1 Northbound at Allandale Rd.Shoulder closed."),
    ):
        item = incident_text.normalize_item(
            _raw(category=category, latitude=-26.1, longitude=28.1, content=content)
        )
        assert item["blocking"] is False, content


def test_landmark_positions_only_avoid_closures():
    items = [
        _incident("crash", incident_text.TIER_LANDMARK),
        _incident("closure", incident_text.TIER_LANDMARK),
    ]

    polygons = incidents.avoid_polygons(items)

    assert len(polygons["coordinates"]) == 1


def test_corridor_and_region_never_avoid():
    items = [
        _incident("closure", incident_text.TIER_CORRIDOR),
        _incident("closure", incident_text.TIER_REGION),
    ]

    assert incidents.avoid_polygons(items) is None


def test_snap_corridor_places_highway_item_on_matching_step():
    item = {
        "tier": incident_text.TIER_CORRIDOR,
        "road": "N1",
        "content": "",
        "lat": None,
        "lon": None,
        "approx": False,
    }
    points = [(-26.0, 27.0), (-25.9, 27.5), (-25.8, 28.0), (-25.7, 28.5)]
    steps = [{"name": "N1", "start": 1, "end": 3}]

    incidents.snap_corridor([item], points, steps)

    assert (item["lat"], item["lon"]) == (-25.8, 28.0)
    assert item["approx"] is True


def test_snap_corridor_leaves_unmatched_item_unplaced():
    item = {
        "tier": incident_text.TIER_CORRIDOR,
        "road": "R21",
        "content": "",
        "lat": None,
        "lon": None,
        "approx": False,
    }
    points = [(-26.0, 27.0), (-25.9, 27.5)]
    steps = [{"name": "N1", "start": 0, "end": 1}]

    incidents.snap_corridor([item], points, steps)

    assert item["lat"] is None


def test_incidents_near_route_drops_far_points():
    route = [(-26.0, 28.0)]
    near = {"lat": -26.05, "lon": 28.0, "tier": incident_text.TIER_EXACT}
    far = {"lat": -30.0, "lon": 28.0, "tier": incident_text.TIER_EXACT}
    corridor = {"lat": None, "lon": None, "tier": incident_text.TIER_CORRIDOR}

    kept = incidents.incidents_near_route([near, far, corridor], route, 10)

    assert near in kept
    assert far not in kept
    assert corridor in kept


def test_recent_incidents_filters_old_entries():
    now = datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc)
    fresh = {"timestamp": "2026-12-01T17:30:00Z"}
    stale = {"timestamp": "2026-12-01T10:00:00Z"}

    kept = incident_text.recent_incidents([fresh, stale], minutes=120, now=now)

    assert fresh in kept
    assert stale not in kept


@patch("core.http.get")
def test_fetch_incidents_reads_feed_key(mock_get):
    response = Mock()
    response.json.return_value = {
        "success": True,
        "feed": [_raw(id="a", latitude=-26.0, longitude=28.0)],
    }
    mock_get.return_value = response

    items = incidents.fetch_incidents()

    assert [item["id"] for item in items] == ["a"]
    assert items[0]["tier"] == incident_text.TIER_EXACT


@patch("core.http.get")
def test_fetch_incidents_drops_duplicate_events(mock_get):
    """The live feed lists the same roadworks twice under different ids."""
    duplicate = {
        "roadwayName": "N1 (Pretoria Main Rd)",
        "category": "roadworks",
        "content": "Roadworks on N1 Both directions at Allandale RdShoulder closed.",
        "region": "Gauteng",
    }
    response = Mock()
    response.json.return_value = {
        "feed": [
            _raw(id="first", latitude=-26.1, longitude=28.1, **duplicate),
            _raw(id="second", latitude=-26.1, longitude=28.1, **duplicate),
            _raw(id="other", latitude=-26.4, longitude=28.4, **duplicate),
        ]
    }
    mock_get.return_value = response

    items = incidents.fetch_incidents()

    assert [item["id"] for item in items] == ["first", "other"]


def test_live_category_vocabulary_is_covered():
    """Every category the feed published on 2026-12-01 is classified."""
    observed = {
        "roadworks": 41,
        "hazard": 8,
        "crash": 5,
        "traffic": 4,
        "accident": 3,
        "fatal_crash": 2,
        "protest": 1,
        "closure": 1,
    }

    assert set(observed) <= incident_text.KNOWN_CATEGORIES
    assert not (incident_text.BLOCKING_CATEGORIES & incident_text.INFORMATIONAL_CATEGORIES)
    for category in observed:
        item = incident_text.normalize_item(
            _raw(category=category, latitude=-26.1, longitude=28.1)
        )
        assert item["blocking"] is (
            category in incident_text.BLOCKING_CATEGORIES
        ), category


def test_unknown_category_stays_informational():
    item = incident_text.normalize_item(
        _raw(category="meteor strike", latitude=-26.1, longitude=28.1)
    )

    assert item["category"] == "meteor strike"
    assert item["blocking"] is False


def test_itraffic_timestamps_are_read_as_south_african_time():
    parsed = incident_text._parse_timestamp("1/12/26, 18:53")

    assert parsed == datetime(2026, 12, 1, 16, 53, tzinfo=timezone.utc)


def test_iso_timestamps_still_parse_with_milliseconds():
    parsed = incident_text._parse_timestamp("2026-12-01T06:27:33.829Z")

    assert parsed == datetime(2026, 12, 1, 6, 27, 33, 829000, tzinfo=timezone.utc)


def _detour(points, distance_km, duration_h=3.0):
    return {
        "points": points,
        "distance_km": distance_km,
        "duration_h": duration_h,
        "steps": [],
    }


def _corridor(lat, lon=28.0, count=40, step=0.005):
    return [(lat, lon + index * step) for index in range(count)]


def test_detour_budget_scales_with_the_trip_and_stays_capped():
    assert incidents.detour_budget_km(10.0) == pytest.approx(5.0)  # floor
    assert incidents.detour_budget_km(100.0) == pytest.approx(15.0)  # 15%
    assert incidents.detour_budget_km(1500.0) == pytest.approx(25.0)  # cap
    assert incidents.detour_budget_km(None) == pytest.approx(5.0)


def test_place_incidents_keeps_only_drawable_items():
    placed = _incident("crash", incident_text.TIER_EXACT, lat=-26.0, lon=28.0)
    unplaced = {
        "category": "crash",
        "tier": incident_text.TIER_CORRIDOR,
        "lat": None,
        "lon": None,
        "approx": False,
    }

    result = incidents.place_incidents(
        [placed, unplaced],
        [(-26.0, 28.0)],
        [],
        corridor_km=10.0,
    )

    assert result == [placed]


def test_avoid_blockages_takes_a_detour_inside_the_budget():
    blocker = _incident("closure", incident_text.TIER_EXACT, lat=-26.0, lon=28.05)
    plain = _detour(_corridor(-26.0), 20.0)
    detour = _detour(_corridor(-26.2), 24.0, 3.3)

    route, placed, result = incidents.avoid_blockages(
        plain,
        [blocker],
        lambda polygons: detour,
    )

    assert route is detour
    assert placed == []  # the closure is no longer on this road
    assert result["blockages_before"] == 1
    assert result["blockages_after"] == 0
    assert result["extra_km"] == pytest.approx(4.0)
    assert result["extra_minutes"] == 18
    assert result["skipped_extra_km"] is None
    assert result["polygons"] is not None


def test_avoid_blockages_keeps_the_direct_route_when_the_detour_is_expensive():
    blocker = _incident("closure", incident_text.TIER_EXACT, lat=-26.0, lon=28.05)
    plain = _detour(_corridor(-26.0), 20.0)
    far = _detour(_corridor(-27.5), 60.0, 5.0)

    route, placed, result = incidents.avoid_blockages(
        plain,
        [blocker],
        lambda polygons: far,
    )

    assert route is plain
    assert [item["tier"] for item in placed] == [incident_text.TIER_EXACT]
    assert result["skipped_extra_km"] == pytest.approx(40.0)
    assert result["extra_km"] == 0.0
    assert result["blockages_after"] == 1
    assert result["polygons"] is None


def test_avoid_blockages_rechecks_the_detour_for_new_blockages():
    """A detour opens new road, so blockages there have to be avoided too."""
    first = _incident("closure", incident_text.TIER_EXACT, lat=-26.0, lon=28.0)
    second = _incident("crash", incident_text.TIER_EXACT, lat=-26.0, lon=28.1)
    plain = _detour(_corridor(-26.0), 20.0)
    # Clears `first` but still runs through `second`: one more pass to try.
    hop_one = _detour(_corridor(-26.0, lon=28.09), 23.0, 3.1)
    hop_two = _detour(_corridor(-26.3), 25.0, 3.2)
    calls = []

    def reroute(polygons):
        calls.append(polygons)
        return hop_one if len(calls) == 1 else hop_two

    route, placed, result = incidents.avoid_blockages(
        plain,
        [first, second],
        reroute,
        corridor_km=2.0,
    )

    assert route is hop_two
    assert len(calls) == 2
    assert calls[0] != calls[1]
    assert result["blockages_before"] == 2
    assert result["blockages_after"] == 0
    assert placed == []


def test_avoid_blockages_refuses_a_detour_that_clears_nothing():
    """The live feed showed a detour trading 3 closures for 4: refuse it."""
    first = _incident("closure", incident_text.TIER_EXACT, lat=-26.0, lon=28.05)
    second = _incident("crash", incident_text.TIER_EXACT, lat=-26.2, lon=28.05)
    plain = _detour(_corridor(-26.0), 20.0)
    swap = _detour(_corridor(-26.2), 24.0, 3.3)  # one cleared, one picked up

    route, _, result = incidents.avoid_blockages(
        plain,
        [first, second],
        lambda polygons: swap,
    )

    assert route is plain
    assert result["refused"] == "no-gain"
    assert result["blockages_after"] == 1
    assert result["polygons"] is None


def test_avoid_blockages_never_retries_the_same_detour():
    blocker = _incident("closure", incident_text.TIER_EXACT, lat=-26.0, lon=28.05)
    plain = _detour(_corridor(-26.0), 20.0)
    stubborn = _detour(_corridor(-26.0), 20.0, 2.9)  # same road, same closure
    calls = []

    def reroute(polygons):
        calls.append(polygons)
        return stubborn

    route, _, result = incidents.avoid_blockages(plain, [blocker], reroute)

    assert len(calls) == 1
    assert route is plain
    assert result["blockages_after"] == 1


def test_avoid_blockages_keeps_the_route_when_the_provider_refuses():
    blocker = _incident("closure", incident_text.TIER_EXACT, lat=-26.0, lon=28.05)
    plain = _detour(_corridor(-26.0), 20.0)

    def reroute(polygons):
        raise requests.RequestException("directions unavailable")

    route, _, result = incidents.avoid_blockages(plain, [blocker], reroute)

    assert route is plain
    assert "directions unavailable" in str(result["error"])
    assert result["polygons"] is None


def test_avoid_blockages_skips_trips_longer_than_the_router_allows():
    """Hosted ORS caps avoid-area requests at 150 km (error 2004)."""
    blocker = _incident("closure", incident_text.TIER_EXACT, lat=-26.0, lon=28.05)
    plain = _detour(_corridor(-26.0), 1557.0)

    def reroute(polygons):
        raise AssertionError("must not call the router for an impossible trip")

    route, _, result = incidents.avoid_blockages(
        plain,
        [blocker],
        reroute,
        max_route_km=150.0,
    )

    assert route is plain
    assert result["refused"] == "too-long"
    assert result["error"] is None
    assert result["blockages_after"] == 1


def test_avoid_blockages_maps_the_ors_limit_error_to_a_refusal():
    blocker = _incident("closure", incident_text.TIER_EXACT, lat=-26.0, lon=28.05)
    plain = _detour(_corridor(-26.0), 20.0)

    def reroute(polygons):
        raise requests.HTTPError(
            "OpenRouteService directions returned HTTP 400: With avoid areas, "
            "the approximated route distance must not be greater than 150000.0"
        )

    route, _, result = incidents.avoid_blockages(plain, [blocker], reroute)

    assert route is plain
    assert result["refused"] == "too-long"
    assert result["error"] is None




