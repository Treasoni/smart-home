"""Exercise the actual wall, with synthetic feeds and a simulated renderer only."""
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx2
import pytest

from app import discovery, dlna, fnos_sites, native
from test_fnos_jobs import ADMIN, AUTH, CONFIG, home
from test_fnos_online import SOURCE, configure, search
from test_fnos_quality import wall

BASE = "/api/cinema/cast/"
HEADERS = {"x-cinema-action": "cast"}
TV = dlna.Renderer("客厅电视", "http://192.168.50.20:9090/control", "urn:schemas-upnp-org:service:AVTransport:1")
ONLINE = "https://vod.example.org/film.m3u8?key=temporary&second=2"
LOAD = {"action": "load", "title": "蓝海", "label": "第一集", "position": 11.2, "url": ONLINE}
ADDRESS = "192.168.50.10"


@pytest.fixture
def env(wall, monkeypatch, tmp_path):
    monkeypatch.delenv("CINEMA_DLNA_LOCATIONS", raising=False)
    monkeypatch.setenv("CINEMA_LAN_IP", ADDRESS)
    monkeypatch.setenv("CINEMA_DLNA_INTERFACE", ADDRESS)
    clock = Mock(return_value=500.0)
    monkeypatch.setattr(native, "SOCKET", tmp_path / "missing")
    monkeypatch.setattr(native, "monotonic", clock)
    monkeypatch.setattr(dlna, "discover", AsyncMock(return_value=[TV]))
    monkeypatch.setattr(dlna, "send", AsyncMock(return_value={}))

    async def fetch(url):
        assert url.startswith("https://media.example.org/feed")
        row = dict(vod_name="蓝海", vod_year="2025", vod_play_url=f"第一集${ONLINE}")
        return json.dumps({"list": [row] if "wd=" in url else []}).encode()

    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    configure(wall, SOURCE).raise_for_status()

    def call(path, data, expected=200):
        result = wall.post(BASE + path, json=data, headers=HEADERS)
        assert result.status_code == expected, result.text
        if expected == 200:
            assert "no-store" in result.headers["cache-control"]
        assert TV.control not in result.text and ONLINE not in result.text
        assert "fixture-query-credential" not in result.text
        return result.json()

    return SimpleNamespace(client=wall, call=call, clock=clock)


def connect(env):
    device = env.call("devices", {})["devices"][0]
    return env.call("connect", {"id": device["id"]})


def test_discovery_is_opt_in_cached_and_exposes_only_an_opaque_handle(env, monkeypatch):
    monkeypatch.delenv("CINEMA_DLNA_INTERFACE")
    assert env.call("devices", {}) == {"enabled": False, "devices": []}
    dlna.discover.assert_not_called()
    url = "http://192.168.50.20/device.xml"
    monkeypatch.setenv("CINEMA_DLNA_LOCATIONS", url)
    page = env.call("devices", {})
    assert page["enabled"] and len(page["devices"]) == 1
    row = page["devices"][0]
    assert row == {"name": TV.name, "id": row["id"]}
    assert env.call("devices", {}) == page
    dlna.discover.assert_awaited_once_with("", [url])
    env.call("devices", {"locations": [url]}, 422)
    env.call("connect", {"id": TV.control}, 410)
    env.clock.return_value += 121
    env.call("connect", {"id": row["id"]}, 410)
    dlna.discover.side_effect = dlna.DLNAError()
    env.call("devices", {}, 503)


def test_discovery_worker_uses_only_its_configured_interface(env, monkeypatch):
    monkeypatch.delenv("CINEMA_DLNA_INTERFACE")
    monkeypatch.setattr(native, "SOCKET", Mock(is_socket=lambda: True))
    transport = httpx2.ASGITransport(app=discovery.app)
    monkeypatch.setattr(httpx2, "AsyncHTTPTransport", lambda **kwargs: transport)
    assert env.call("devices", {})["devices"][0]["name"] == TV.name
    dlna.discover.assert_awaited_once_with(ADDRESS, [])
    env.clock.return_value += 5
    dlna.discover.side_effect = dlna.DLNAError()
    env.call("devices", {}, 503)


def test_unavailable_discovery_worker_preserves_fixed_device_fallback(env, monkeypatch):
    monkeypatch.delenv("CINEMA_DLNA_INTERFACE")
    monkeypatch.setenv("CINEMA_DLNA_LOCATIONS", "http://192.168.50.20/root.xml")
    monkeypatch.setattr(native, "SOCKET", Mock(is_socket=lambda: True))
    transport = httpx2.MockTransport(lambda _: httpx2.Response(503))
    monkeypatch.setattr(httpx2, "AsyncHTTPTransport", lambda **kwargs: transport)
    assert env.call("devices", {})["devices"][0]["name"] == TV.name
    dlna.discover.assert_awaited_once_with("", ["http://192.168.50.20/root.xml"])


@pytest.mark.parametrize("route", ["devices", "connect", "command", "state", "close"])
def test_cast_needs_login_and_same_origin(env, route):
    # Authentication comes from the same wall router as search and subscriptions.
    body = {"devices": {}, "connect": {"id": "unknown"}, "command": {"token": "x", "action": "play"},
            "state": {"token": "x"}, "close": {"token": "x"}}[route]
    for bad in ({"origin": "https://other.test"}, {"x-cinema-action": "request"},
                {"sec-fetch-site": "cross-site"}):
        result = env.client.post(BASE + route, json=body, headers={**HEADERS, **bad})
        assert result.status_code == 403
    env.client.cookies.clear()
    assert env.client.post(BASE + route, json=body, headers=HEADERS).status_code in (401, 403)


def test_direct_play_requires_current_wall_search_and_exact_credential_filtered_url(env):
    linked = connect(env)
    env.call("command", {**linked, **LOAD}, 422)
    assert search(env.client).json()["items"][0]["url"] == ONLINE
    for url in (ONLINE + "0", ONLINE.replace("https:", "http:"), "https://localhost/video.mp4",
                "https://vod.example.org/movie.mp4", SOURCE):
        env.call("command", {**linked, **LOAD, "url": url}, 422)
    dlna.send.assert_not_awaited()
    result = env.call("command", {**linked, **LOAD})
    assert result == {"ok": True, "resumed": True}
    dlna.send.assert_awaited_once_with(TV, "load", url=ONLINE, title="蓝海",
                                       mime="application/vnd.apple.mpegurl", position=11.2)
    env.clock.return_value += 901
    env.call("command", {**linked, **LOAD}, 422)
    search(env.client).raise_for_status()
    configure(env.client).raise_for_status()
    env.call("command", {**linked, **LOAD}, 422)
    assert dlna.send.await_count == 1


def test_control_progress_stop_and_disconnect(env):
    search(env.client).raise_for_status()
    linked = connect(env)
    env.call("command", {**linked, "action": "stop"}, 409)
    dlna.send.return_value = {"resumed": False}
    assert not env.call("command", {**linked, **LOAD})["resumed"]
    dlna.send.return_value = dict(phase="playing", position=12.5, duration=95, url=ONLINE)
    state = env.call("state", linked)
    assert state == dict(title="蓝海", label="第一集", device=TV.name, online=True,
                         phase="playing", position=12.5, duration=95, resumed=False)
    for action in ("pause", "play", "seek", "stop"):
        arg = {"position": 29.5} if action == "seek" else {}
        assert env.call("command", {**linked, "action": action, **arg})["ok"]
        dlna.send.assert_awaited_with(TV, action, position=arg.get("position", 0))
    assert env.call("state", linked)["phase"] == "idle"
    env.call("close", linked)
    env.call("state", linked, 410)


def test_offline_or_replaced_media_does_not_reveal_a_different_title(env):
    search(env.client).raise_for_status()
    linked = connect(env)
    env.call("command", {**linked, **LOAD})
    dlna.send.side_effect = dlna.DLNAError()
    assert env.call("state", linked)["online"] is False
    env.call("command", {**linked, "action": "play"}, 502)
    dlna.send.side_effect = None
    dlna.send.return_value = {"url": "https://external.test/different.mp4"}
    assert "external" not in str(env.call("state", linked, 410))
    env.call("command", {**linked, "action": "pause"}, 410)
    env.clock.return_value += 1
    another = connect(env)
    env.clock.return_value += native.SESSION_SECONDS
    env.call("state", another, 410)


def test_family_can_cast_without_using_an_admin_grant(env):
    client = env.client
    revision = client.get(CONFIG).json()["revision"]
    client.post(ADMIN + "/wall", json={"revision": revision, "family_enabled": True,
                                      "family_password": AUTH[1]}).raise_for_status()
    search(client).raise_for_status()
    admin_token = connect(env)
    client.cookies.clear()
    client.auth = AUTH
    env.call("state", admin_token, 410)
    linked = connect(env)
    env.call("command", {**linked, **LOAD}, 422)
    search(client).raise_for_status()
    assert env.call("command", {**linked, **LOAD})["ok"]
    client.auth = None
    env.call("state", linked, 401)


def test_controls_and_polls_have_separate_limits(env):
    search(env.client).raise_for_status()
    linked = connect(env)
    env.call("command", {**linked, **LOAD})
    dlna.send.return_value = dict(phase="playing", position=20, duration=50, url=ONLINE)
    for _ in range(8):
        env.call("state", linked)
    env.call("state", linked, 429)
    env.call("command", {**linked, "action": "pause"})
    env.clock.return_value += 1
    env.call("state", linked)
    assert search(env.client).status_code == 200


def test_retired_pairing_and_media_relay_are_absent(env):
    for path in ("join", "open", "sync", "airplay"):
        env.call(path, {}, 404)
    for path in ("receiver/fake.mp4", "play/fake", "library"):
        assert env.client.get("/api/cinema/" + path).status_code == 404
