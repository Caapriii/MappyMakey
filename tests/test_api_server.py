"""The API's contract, without a provider: what every answer must carry.

The interesting failures are the ones a browser would show as a blank map or a stuck
button, so these assert the payload's shape rather than HTTP theatre. The end-to-end
path (plan, drive, fix) is `tools/apk_check.py`, which does need a provider.
"""

import api.server as server
import plan_inputs

# The shape `build_map_payload` needs, and nothing more: one stop with a place id,
# because that is the id the island sends back on a tap.
ROUTE = {
    "points": [(-25.0, 28.0), (-25.5, 28.0), (-26.0, 28.0)],
    "start": (-25.0, 28.0),
    "end": (-26.0, 28.0),
    "stops": [
        {
            "name": "Engen",
            "brand": "Engen",
            "lat": -25.5,
            "lon": 28.0,
            "km": 55.6,
            "place_id": "engen-1",
            "distance_km": 0.2,
        }
    ],
    "incidents": [],
    "distance_km": 111.3,
    "duration_h": 1.5,
    "tank_size": 60.0,
    "economy": 12.0,
    "steps": [],
}

ALTERNATIVE = {
    "name": "Shell",
    "brand": "Shell",
    "lat": -25.52,
    "lon": 28.01,
    "km": 57.0,
    "place_id": "shell-1",
    "distance_km": 1.1,
}


def test_bootstrap_draws_the_form_before_any_route():
    """The first screen: no line, the sheet's plan pane, and a tileset."""
    payload = server.bootstrap_payload()
    assert payload["empty"] is True
    assert payload["plan"]["destination"] == ""
    assert payload["tiles"]["url"].startswith("pmtiles://")


def test_a_plan_without_a_destination_is_refused_before_any_network_call():
    reply = server.plan_payload({"start": "Johannesburg", "destination": ""})
    assert reply["error"]
    assert "token" not in reply
    assert reply["plan"]["error"]


def test_a_token_expires(monkeypatch):
    """A route is kept for a drive, not for ever."""
    monkeypatch.setattr(server, "TOKEN_TTL_S", 0)
    server.TOKENS.put("dead", {"points": [(0, 0), (1, 1)]}, None)
    assert server.TOKENS.get("dead") is None


def test_the_store_is_bounded(monkeypatch):
    """A phone that reconnects for a week must not pin a route per reconnect."""
    monkeypatch.setattr(server, "MAX_ROUTES", 2)
    server.STORE.clear()
    for index in range(4):
        server.TOKENS.put(f"t{index}", {"points": []}, None)
    assert len(server.STORE) <= 2


def test_the_extract_is_served_with_range(monkeypatch, tmp_path):
    """Tiles ride the same tunnel as the plans, so they must answer Range requests.

    A PMTiles client asks for byte ranges; without `206` and `Content-Range` MapLibre
    refetches the whole archive per tile, which is the failure ADR 0025 fixed.
    """
    archive = tmp_path / "za.pmtiles"
    archive.write_bytes(b"0123456789")
    monkeypatch.setattr(server, "TILES_FILE", archive)
    httpd, _ = server.in_thread(0)
    try:
        import urllib.request

        port = httpd.server_address[1]
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/tiles/za.pmtiles",
            headers={"Range": "bytes=2-5"},
        )
        with urllib.request.urlopen(request) as response:
            assert response.status == 206
            assert response.headers["Content-Range"] == "bytes 2-5/10"
            assert response.read() == b"2345"
    finally:
        httpd.shutdown()


def test_the_tileset_url_is_root_relative_so_one_tunnel_serves_both(monkeypatch):
    """What the client resolves against the tunnel address it was given."""
    monkeypatch.delenv("MAPPYMAKEY_TILES_URL", raising=False)
    tiles = server.tiles_for_phone()
    assert tiles["url"] == "pmtiles:///tiles/za.pmtiles"
    assert tiles["self_hosted"] is True


def test_a_stop_tap_opens_it_with_alternatives_and_a_second_tap_closes_it(monkeypatch):
    """The round trip the first APK build dropped on the floor.

    Opening a stop costs a provider call, so the answer is the whole payload with the
    alternatives in it — not a second request for the client to remember to make.
    """
    monkeypatch.setattr(
        server.stop_view,
        "alternatives_for_stop",
        lambda route, index, stop, radius: ([dict(ALTERNATIVE)], {}, None),
    )
    server.STORE.clear()
    server.TOKENS.put("t", {**ROUTE}, plan_inputs.stored_inputs({}))

    opened = server.stop_payload({"token": "t", "station_id": "place:engen-1"})
    assert opened["stop_selected"] is True
    assert [stop["selected"] for stop in opened["stops"]] == [True]
    assert [alternative["name"] for alternative in opened["alternatives"]] == ["Shell"]

    closed = server.stop_payload({"token": "t", "station_id": "place:engen-1"})
    assert closed["stop_selected"] is False
    assert [stop["selected"] for stop in closed["stops"]] == [False]
    assert closed["alternatives"] == []


def test_a_stop_id_that_is_not_on_the_route_opens_nothing():
    """A replan can remove the stop that was open; the click must not open a ghost."""
    server.STORE.clear()
    server.TOKENS.put("t", {**ROUTE}, plan_inputs.stored_inputs({}))
    reply = server.stop_payload({"token": "t", "station_id": "place:gone"})
    assert reply["stop_selected"] is False
    assert server.TOKENS.selection("t") is None


def test_a_stop_tap_without_a_route_is_refused():
    server.STORE.clear()
    reply = server.stop_payload({"token": "nope", "station_id": "place:engen-1"})
    assert reply["expired"] is True


def test_the_live_poll_keeps_the_open_stop_open(monkeypatch):
    """Traffic refreshes replace the route but not the stops, so a tap must survive."""
    server.STORE.clear()
    server.TOKENS.put("t", {**ROUTE}, plan_inputs.stored_inputs({}), "place:engen-1")
    monkeypatch.setattr(
        server.trip_planning, "with_live_incidents", lambda route, *a, **k: route
    )
    server.traffic_payload("t")
    assert server.TOKENS.selection("t") == "place:engen-1"


def test_a_raising_route_answers_json_instead_of_dropping_the_socket(monkeypatch):
    """The failure that hid the missing fuel stops.

    `finish_plan` wrote `st.session_state` and raised inside the handler, so the
    connection closed with no body: the client reported `Failed to fetch` and the map
    stayed on the first-phase route. An error the client can read is worth more than
    a traceback nobody sees.
    """
    monkeypatch.setattr(
        server, "bootstrap_payload", lambda *a, **k: (_ for _ in ()).throw(KeyError("boom"))
    )
    httpd, _ = server.in_thread(0)
    try:
        import json
        import urllib.error
        import urllib.request

        port = httpd.server_address[1]
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/bootstrap")
            raise AssertionError("the route was supposed to fail")
        except urllib.error.HTTPError as error:
            assert error.code == 500
            body = json.loads(error.read())
        assert body["error"]
        assert "boom" in body["detail"]
    finally:
        httpd.shutdown()


def test_autocomplete_answers_with_a_list_the_island_can_draw(monkeypatch):
    """The URL carries the query, so the same text arrives here decoded."""
    monkeypatch.setattr(
        server.place_suggest,
        "suggest",
        lambda text: [{"name": f"{text} Central", "lat": -29.85, "lon": 31.02}],
    )
    monkeypatch.setattr(server.place_suggest, "available", lambda: True)
    httpd, _ = server.in_thread(0)
    try:
        import json
        import urllib.request

        port = httpd.server_address[1]
        with urllib.request.urlopen(
            f"http://127.0.0.1:{port}/places?q=Port%20Elizabeth"
        ) as response:
            body = json.loads(response.read())
    finally:
        httpd.shutdown()
    assert body["items"][0]["name"] == "Port Elizabeth Central"
    assert body["query"] == "Port Elizabeth"
    assert body["available"] is True


def test_the_rate_limit_lands(monkeypatch):
    monkeypatch.setattr(server, "RATE_LIMIT", 2)
    server.CALLS.clear()
    assert [server.rate_limited("k") for _ in range(3)] == [False, False, True]
