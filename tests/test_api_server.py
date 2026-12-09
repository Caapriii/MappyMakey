"""The API's contract, without a provider: what every answer must carry.

The interesting failures are the ones a browser would show as a blank map or a stuck
button, so these assert the payload's shape rather than HTTP theatre. The end-to-end
path (plan, drive, fix) is `tools/apk_check.py`, which does need a provider.
"""

import api.server as server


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


def test_the_rate_limit_lands(monkeypatch):
    monkeypatch.setattr(server, "RATE_LIMIT", 2)
    server.CALLS.clear()
    assert [server.rate_limited("k") for _ in range(3)] == [False, False, True]
