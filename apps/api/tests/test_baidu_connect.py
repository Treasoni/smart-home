"""Exercise NAS -> actual broker -> simulated Baidu and OpenList, without network access."""
import json
import secrets
from unittest.mock import AsyncMock

import httpx2
import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import baidu_broker, baidu_connect, cloud_oauth, managed_openlist, setup_openlist
from app.main import app
from app.setup import COOKIE
from test_setup import BASE, HEADERS, PWD, admin, claim, home
from test_setup_cloud import PUBLIC, reads, send

BROKER = "https://connect.example.test"
PRIVATE = ("mock-app-secret", "device-private", "test-access", "test-refresh", "cinema-baidu-", "gAAAA")
SETTINGS = "/api/admin/settings"


def action(client, route="connect", **kw):
    result = send(client, route, drive="baidu", **kw)
    assert not any(x in result.text for x in PRIVATE)
    return result


@pytest.fixture
def service(home, monkeypatch):
    env = {"CINEMA_BAIDU_BROKER": BROKER, "BAIDU_CLIENT_ID": "test-app", "BAIDU_CLIENT_SECRET": PRIVATE[0],
           "BAIDU_GRANT_KEY": Fernet.generate_key().decode()}
    for key, value in env.items():
        monkeypatch.delenv(key + "_FILE", raising=False)
        monkeypatch.setenv(key, value)
    mounts = []
    monkeypatch.setattr(setup_openlist, "initialized", AsyncMock(side_effect=lambda: bool(
        setup_openlist.initialize_admin.await_count)))
    monkeypatch.setattr(setup_openlist, "initialize_admin", AsyncMock())
    monkeypatch.setattr(setup_openlist, "authenticate", AsyncMock(return_value="internal-token"))
    monkeypatch.setattr(setup_openlist, "reader", AsyncMock(return_value=("cinema-read", "fixture-key")))
    monkeypatch.setattr(setup_openlist, "check_access", AsyncMock(return_value=mounts))
    monkeypatch.setattr(setup_openlist, "_list", AsyncMock(return_value=mounts))

    async def create(path, token, body, **kwargs):
        assert path == "admin/storage/create" and token == "internal-token"
        addition = json.loads(body["addition"])
        assert addition["AccessToken"] == "test-access-1"
        assert "test-refresh" not in body["addition"] and "client_secret" not in body["addition"]
        assert addition["api_url_address"] == "http://api:8000/internal/baidu/refresh"
        # A driver can request a fresh token while OpenList is still creating the storage.
        assert await app.state.baidu.refresh(addition["refresh_token"]) == "test-access-2"
        mounts.append({**body, "disabled": False, "status": "work"})

    monkeypatch.setattr(setup_openlist, "_call", AsyncMock(side_effect=create))
    device = {"device_code": "device-private", "user_code": "TEST-CODE", "interval": 3, "expires_in": 300}
    tokens = [{"access_token": f"test-access-{n}", "refresh_token": f"test-refresh-{n}"} for n in range(1, 5)]
    monkeypatch.setattr(cloud_oauth, "_request", AsyncMock(side_effect=[device, *tokens]))
    real = httpx2.AsyncClient

    def client(**kwargs):
        if "transport" not in kwargs and kwargs.get("timeout") == 16:
            assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
            kwargs["transport"] = httpx2.ASGITransport(app=baidu_broker.app)
        return real(**kwargs)

    monkeypatch.setattr(httpx2, "AsyncClient", client)
    with TestClient(baidu_broker.app):
        yield mounts


def scan(client):
    result = action(client, method="unified").json()
    assert result["user_code"] == "TEST-CODE" and result["image"].startswith("data:image/png;base64,")
    item = app.state.cloud_drafts.items[client.cookies[COOKIE]]
    assert item.challenge.id not in str(result) and item.challenge.proof not in str(result)
    step = {"id": result["id"]}
    assert action(client, "folders", path="/", **step).status_code == 409
    assert action(client, "poll", **step).json()["status"] == "waiting"
    item.next_poll = 0
    baidu_broker.app.state.broker.sessions[item.challenge.id].next_poll = 0
    return step


def callback(client, handle, **headers):
    return client.get("http://api:8000/internal/baidu/refresh", headers=headers, params={
        "server_use": "true", "driver_txt": "baiduyun_go", "refresh_ui": handle,
    })


def _publish(service, admin, reads):
    assert admin.get(SETTINGS).json()["baidu_connect"] == {
        "available": True, "host": "connect.example.test", "resumable": False, "managed": False}
    step = scan(admin)
    assert action(admin, "poll", **step).json() == {"status": "ready"}
    assert action(admin, "poll", **step).json() == {"status": "ready"}
    mount, = service
    root = mount["mount_path"]
    assert admin.get(PUBLIC).json() == {"drives": []}
    assert action(admin, "folders", path="/", **step).json()["selectable"]
    assert reads[-1][2] == root
    assert action(admin, "folders", path="/../another", **step).status_code == 422
    assert action(admin, "folders", path="/家庭电影", **step).status_code == 200
    assert reads[-1][2] == root + "/家庭电影"
    assert action(admin, "publish", path="/", **step).status_code == 409
    assert action(admin, "publish", path="/家庭电影", **step).status_code == 200
    setup_openlist.reader.assert_awaited_once_with("internal-token", root + "/家庭电影")
    assert admin.get(SETTINGS).json()["cloud"] == {"baidu": "/家庭电影"}
    assert reads[-1][1:3] == ("cinema-read", "/")
    assert app.state.setup.values["CLOUD_BAIDU_USER"] == "cinema-read"
    assert admin.post(PUBLIC + "/list", json={"drive": "baidu"}).json()["items"][-1]["kind"] == "video"
    handle = json.loads(mount["addition"])["refresh_token"]
    assert not any(x.encode() in app.state.db_path.read_bytes() or x in admin.get(SETTINGS).text
                   for x in (*PRIVATE[:-1], handle, setup_openlist.initialize_admin.await_args.args[1]))
    assert callback(admin, handle).status_code == 404  # browser origin
    return handle


def test_scan_select_play_and_renew_after_restart(service, reads):
    with TestClient(app, base_url=BASE, headers=HEADERS) as client:
        claim(client)
        handle = _publish(service, client, reads)
    # Reconstruct the service from disk. The callback uses the rotated grant, not the original.
    with TestClient(app, base_url=BASE) as restarted:
        assert callback(restarted, handle, **{"X-Forwarded-Proto": "https"}).status_code == 404
        assert callback(restarted, "cinema_" + secrets.token_urlsafe(32)).status_code == 403
        result = callback(restarted, handle)
        assert result.headers["cache-control"] == "no-store"
        assert result.json() == {"access_token": "test-access-3", "refresh_token": handle, "text": ""}
        assert cloud_oauth._request.await_args.args[1]["refresh_token"] == "test-refresh-2"
        restarted.headers.update(HEADERS)
        assert restarted.post("/api/admin/login", json={"password": PWD}).status_code == 200
        assert action(restarted, method="resume", revision=1).json()["status"] == "ready"
    setup_openlist.initialize_admin.assert_awaited_once()
    setup_openlist._call.assert_awaited_once()


def test_connection_interruption_keeps_same_mount_and_binds_origin(service, admin, monkeypatch):
    step = scan(admin)
    ensure = managed_openlist.ensure_mount
    failed = AsyncMock(side_effect=HTTPException(503, "挂载中"))
    monkeypatch.setattr(managed_openlist, "ensure_mount", failed)
    assert action(admin, "poll", **step).status_code == 503
    assert action(admin, "poll", **step).status_code == 410
    before = failed.await_args.args
    assert admin.get(SETTINGS).json()["baidu_connect"]["resumable"]
    monkeypatch.setattr(managed_openlist, "ensure_mount", ensure)
    assert action(admin, method="resume").status_code == 200
    assert service[0]["mount_path"] == before[1]
    assert json.loads(service[0]["addition"]) == before[2]
    monkeypatch.setenv("CINEMA_BAIDU_BROKER", "https://another.example.test")
    app.state.baidu = baidu_connect.BaiduConnect(app.state.setup)
    assert not admin.get(SETTINGS).json()["baidu_connect"]["resumable"]
    assert action(admin, method="resume").status_code == 410
    with pytest.raises(HTTPException):
        app.state.baidu._load(before[2]["refresh_token"])


def test_cancel_and_reject_other_drives_or_user_supplied_service(service, admin):
    assert send(admin, "connect", method="unified").status_code == 422
    assert action(admin, method="unified", url="https://elsewhere.invalid").status_code == 422
    assert action(admin, method="unified", client_id="custom").status_code == 422
    assert action(admin, method="resume").status_code == 410
    setup_openlist.initialized.assert_not_awaited()
    step = scan(admin)
    assert action(admin, "cancel", **step).status_code == 200
    assert not baidu_broker.app.state.broker.sessions
    assert action(admin, "poll", **step).status_code == 410
    assert not service


def test_no_operator_or_manual_install_cannot_init(admin, monkeypatch):
    monkeypatch.delenv("CINEMA_BAIDU_BROKER", raising=False)
    setup = app.state.setup
    for bundled in (True, False):
        setup.bundled = bundled
        app.state.baidu = baidu_connect.BaiduConnect(setup)
        assert not admin.get(SETTINGS).json()["baidu_connect"]["available"]
        assert action(admin, method="unified").status_code == 422
        monkeypatch.setenv("CINEMA_BAIDU_BROKER", BROKER)


@pytest.mark.parametrize("value", ["", "http://host.test", "http://baidu-broker:8000/a", "https://x.test?q=1",
                                   "https://user@x.test", "https://x.test/../", "https://x.test:0", "https://x.test:65536",
                                   "https://x.test#me", "https://x.test\\a", "https://x.test\n"])
def test_invalid_origins(value):
    assert not baidu_connect._origin(value)


@pytest.mark.parametrize(("status", "raw", "expected"), [
    (302, b"", 502), (429, b"private", 429), (200, b"x" * 33000, 502),
    (200, b'{"id":"private","user_code":"https://other.invalid/"}', 502), (200, b"[]", 502),
])
def test_never_follows_broker_redirect_or_exposes_remote_error(service, admin, monkeypatch, status, raw, expected):
    real = httpx2.AsyncClient

    def answer(req):
        assert str(req.url) == BROKER + "/v1/baidu/start"
        return httpx2.Response(status, content=raw, headers={"location": "https://another.invalid/"})

    monkeypatch.setattr(httpx2, "AsyncClient", lambda **kw: real(**kw, transport=httpx2.MockTransport(answer)))
    result = action(admin, method="unified")
    assert result.status_code == expected and "private" not in result.text
