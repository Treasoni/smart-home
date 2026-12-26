"""Exercise real API contracts without probing the caller's LAN."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from urllib.parse import urlsplit

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import cast, discovery, dlna, jellyfin, native
from app.media_types import Choice

BASE = "/api/cinema/cast/"
HEADERS = {"X-Cinema-Action": "cast", "Origin": "http://testserver"}
TV = dlna.Renderer("客厅电视", "http://192.168.50.20:9090/control", "urn:schemas-upnp-org:service:AVTransport:1")
ONLINE = "https://vod.example.org/film.m3u8?key=temporary"
LOAD = {"action": "load", "title": "测试影片", "label": "正片", "position": 11.2}
ADDRESS = "192.168.50.10"


@pytest.fixture
def env(monkeypatch, tmp_path):
    for key in ("CINEMA_DLNA_INTERFACE", "CINEMA_DLNA_LOCATIONS", "CINEMA_DLNA_ORIGIN", "CINEMA_LAN_PASSWORD",
                "JELLYFIN_USER_ID"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("CINEMA_LAN_IP", ADDRESS)
    monkeypatch.setenv("CINEMA_LAN_PORT", "8090")
    monkeypatch.setenv("CINEMA_DLNA_INTERFACE", ADDRESS)
    monkeypatch.setenv("JELLYFIN_URL", "http://movies.local")
    monkeypatch.setenv("JELLYFIN_API_KEY", "private-server-key")
    clock = Mock(return_value=500.0)
    monkeypatch.setattr(native, "SOCKET", tmp_path / "missing")
    monkeypatch.setattr(native, "monotonic", clock)
    monkeypatch.setattr(dlna, "discover", AsyncMock(return_value=[TV]))
    monkeypatch.setattr(dlna, "send", AsyncMock(return_value={}))
    requests = []

    def handle(req):
        requests.append(req)
        headers = {"Content-Type": "video/mp4", "Accept-Ranges": "bytes"}
        if "range" in req.headers:
            assert req.headers["range"] == "bytes=1-2"
            return httpx2.Response(206, content=b"BC", headers={**headers, "Content-Range": "bytes 1-2/4"})
        return httpx2.Response(200, content=b"ABCD" if req.method == "GET" else b"", headers=headers)

    app = FastAPI()
    library = jellyfin.Jellyfin(transport=httpx2.MockTransport(handle))
    app.state.jellyfin = library
    local = library._choice("a" * 32, "片名").url
    app.state.casting = cast.Casting()
    app.state.native = native.Native(app.state.casting, library)
    app.include_router(cast.router)
    app.include_router(native.router)
    app.include_router(native.media)
    with TestClient(app) as client:
        def call(path, data, expected=200):
            result = client.post(BASE + path, json=data, headers=HEADERS)
            assert result.status_code == expected, result.text
            assert "no-store" in result.headers["cache-control"]
            assert TV.control not in result.text and "private-server-key" not in result.text
            assert ONLINE not in result.text and local not in result.text
            return result.json()

        yield SimpleNamespace(client=client, call=call, clock=clock, local=local, requests=requests)
        client.portal.call(library.close)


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


@pytest.mark.parametrize("route", ["devices", "connect", "airplay"])
def test_same_origin_required(env, route):
    for headers in ({}, {**HEADERS, "Origin": "http://elsewhere.test"}, {**HEADERS, "Sec-Fetch-Site": "cross-site"}):
        assert env.client.post(BASE + route, json={}, headers=headers).status_code == 403
    dlna.discover.assert_not_called()


def test_load_uses_lan_link_and_disconnecting_preserves_range_playback(env):
    owner = connect(env)
    assert env.call("state", owner)["phase"] == "idle"
    env.call("command", {**owner, "action": "stop"}, 409)
    dlna.send.assert_not_called()
    env.call("command", {**owner, **LOAD, "url": env.local})
    args = dlna.send.await_args
    assert args.args == (TV, "load")
    assert args.kwargs["position"] == LOAD["position"] and args.kwargs["mime"] == "video/mp4"
    remote = args.kwargs["url"]
    assert remote.startswith("http://" + ADDRESS + ":8090" + native.PREFIX)
    assert env.local.split("/")[-1] not in remote and remote.endswith(".mp4")
    dlna.send.return_value = {"phase": "playing", "position": 17, "duration": 65, "url": remote}
    assert env.call("state", owner) == {
        "phase": "playing", "title": LOAD["title"], "label": "正片", "device": TV.name,
        "position": 17, "duration": 65, "online": True, "resumed": True,
    }
    env.call("close", owner)
    env.call("state", owner, 410)
    assert dlna.send.await_count == 2
    path = urlsplit(remote).path
    result = env.client.get(path, headers={"Range": "bytes=1-2"})
    assert result.status_code == 206 and result.content == b"BC"
    assert result.headers["content-range"] == "bytes 1-2/4"
    assert result.headers["transfermode.dlna.org"] == "Streaming"
    assert "private-server-key" not in str(result.headers)
    assert env.requests[-1].url.host == "movies.local"


def test_airplay_can_only_delegate_a_valid_local_stream(env, monkeypatch):
    for url in [ONLINE, TV.control, env.local + "?x=1", env.local + "/other", native.PREFIX + "unknown.mp4"]:
        env.call("airplay", {"url": url}, 422)
    assert not env.requests
    path = env.call("airplay", {"url": env.local})["url"]
    assert env.client.head(path).status_code == 200
    assert env.client.get(path).content == b"ABCD"
    assert env.client.get(path + ".mp4").status_code == 404
    assert env.client.post(path).status_code == 405
    assert env.client.get(path, headers={"Range": "bytes=0-3,7-8"}).status_code == 416
    lan = {"X-Cinema-Receiver": "lan"}
    assert env.client.get(path, headers=lan).status_code == 403
    monkeypatch.setenv("CINEMA_LAN_PASSWORD", "fixture-only-password")
    assert env.client.get(path, headers=lan).status_code == 200
    path2 = env.call("airplay", {"url": env.local})["url"]
    assert path2 != path
    env.clock.return_value += cast.SESSION_SECONDS
    assert env.client.get(path).status_code == 404
    assert env.client.get(path2).status_code == 404


def test_controls_and_replacing_or_stopping_revokes_media(env):
    owner = connect(env)
    load = {**owner, **LOAD, "url": env.local}
    env.call("command", load)
    first = urlsplit(dlna.send.await_args.kwargs["url"]).path
    for action in ["pause", "play", "seek"]:
        env.call("command", {**owner, "action": action, **({"position": 21} if action == "seek" else {})})
        assert dlna.send.await_args.args == (TV, action)
    assert dlna.send.await_args.kwargs["position"] == 21
    dlna.send.return_value = {"resumed": False}
    assert env.call("command", load)["resumed"] is False
    second = urlsplit(dlna.send.await_args.kwargs["url"]).path
    assert env.client.get(first).status_code == 404
    assert env.client.get(second).status_code == 200
    env.call("command", {**owner, "action": "stop"})
    assert env.client.get(second).status_code == 404
    assert env.call("state", owner)["phase"] == "idle"


def test_rapid_remote_commands_are_not_blocked_by_status_polls(env):
    owner = connect(env)
    for _ in range(8):
        env.call("state", owner)
    env.call("state", owner, 429)
    env.call("command", {**owner, **LOAD, "url": env.local})
    for action in ["pause", "play", "pause", "play", "pause", "play", "stop"]:
        env.call("command", {**owner, "action": action})
    env.call("command", {**owner, **LOAD, "url": env.local}, 429)
    assert env.call("close", owner) == {"ok": True}


def test_online_url_must_come_from_configured_provider_and_is_not_proxied(env):
    owner = connect(env)
    load = {**owner, **LOAD, "url": ONLINE}
    env.call("command", load, 422)
    env.client.app.state.casting.allow_online([Choice(label="候选", url=ONLINE)])
    env.call("command", load)
    assert dlna.send.await_args.kwargs["url"] == ONLINE
    assert dlna.send.await_args.kwargs["mime"] == "application/vnd.apple.mpegurl"
    assert not env.requests
    dlna.send.return_value = {"phase": "playing", "url": "http://example.com/a-different-video"}
    env.call("state", owner, 410)
    env.call("command", {**owner, "action": "stop"}, 410)


def test_stale_controller_and_failures_do_not_send_or_disclose_grants(env):
    prev = connect(env)
    owner = connect(env)
    env.call("command", {**prev, **LOAD, "url": env.local}, 410)
    dlna.send.assert_not_called()
    dlna.send.side_effect = dlna.DLNAError()
    env.call("command", {**owner, **LOAD, "url": env.local}, 502)
    path = urlsplit(dlna.send.await_args.kwargs["url"]).path
    assert env.client.get(path).status_code == 404
    env.clock.return_value += cast.SESSION_SECONDS
    env.call("state", owner, 410)


@pytest.mark.parametrize("address", [
    "http://127.0.0.1:9090", "http://0.0.0.0", "https://account:secret@example.org",
    "http://192.168.1.42:0", "ftp://host", "http://192.168.1.20/other",
])
def test_invalid_receiver_origin_never_reaches_renderer(env, monkeypatch, address):
    monkeypatch.setenv("CINEMA_DLNA_ORIGIN", address)
    env.call("command", {**connect(env), **LOAD, "url": env.local}, 503)
    dlna.send.assert_not_called()
    assert not env.requests
