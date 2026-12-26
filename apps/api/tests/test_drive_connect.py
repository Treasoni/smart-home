"""Test the setup contract with device, grant and OpenList boundaries replaced in memory."""
import asyncio
import json
import secrets
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import cloud_oauth, managed_openlist, quark_oauth, setup_openlist
from app.drive_connect import DriveConnect
from app.main import app
from app.setup import COOKIE
from test_cloud_oauth import DEVICE
from test_setup import BASE, HEADERS, PWD, admin, claim, home
from test_setup_cloud import PUBLIC, reads, send

SETTINGS = "/api/admin/settings"
PARTNER = {
    "device_endpoint": "https://partner.example.test/oauth/device",
    "token_endpoint": "https://partner.example.test/oauth/token",
    "verification_origin": "https://verify.example.test",
    "client_id": "private-client", "sign_key": "private-sign-key", "client_secret": "private-secret",
    "scope": "drive.read",
}
DEVICE_PAYLOAD = {
    "device_code": "private-pair", "user_code": "TEST-CODE", "interval": 2, "expires_in": 300,
    "verification_uri": "https://verify.example.test/device",
    "verification_uri_complete": "https://verify.example.test/device?user_code=TEST-CODE",
}
APP = "00123456"
TOKENS = {"access_token": "private-access", "refresh_token": "private-renew"}
GRANT = {**TOKENS, "token_type": "Bearer", "scope": PARTNER["scope"]}
REFRESHED = {**GRANT, "access_token": "private-rotated", "refresh_token": "private-rotated-renew"}


@pytest.fixture
def installation(home, monkeypatch):
    settings = home / "partner.json"
    settings.write_text(json.dumps(PARTNER))
    monkeypatch.setenv("CINEMA_QUARK_CONFIG_FILE", str(settings))
    monkeypatch.setenv("CINEMA_115_APP_ID", APP)
    monkeypatch.setattr(setup_openlist, "initialized", AsyncMock(side_effect=lambda: bool(
        setup_openlist.initialize_admin.await_count)))
    monkeypatch.setattr(setup_openlist, "initialize_admin", AsyncMock())
    monkeypatch.setattr(setup_openlist, "authenticate", AsyncMock(return_value="internal-token"))
    monkeypatch.setattr(setup_openlist, "reader", AsyncMock(return_value=("restricted-reader", "fixture-key")))
    rows = []
    monkeypatch.setattr(setup_openlist, "check_access", AsyncMock(return_value=rows))
    monkeypatch.setattr(setup_openlist, "_list", AsyncMock(return_value=rows))

    async def create(resource, token, body, **kwargs):
        assert resource == "admin/storage/create" and token == "internal-token"
        data = json.loads(body["addition"])
        assert data["access_token"] == TOKENS["access_token"]
        if body["driver"] == "QuarkOpen":
            assert data["sign_key"] == PARTNER["sign_key"]
            assert data["refresh_token"] != body["remark"]
            assert TOKENS["refresh_token"] not in str(body)
            assert data["api_url_address"] == "http://api:8000/internal/quark/refresh"
            # OpenList can request renewal while mounting before the wizard gets a receipt.
            assert await app.state.drive_connect["quark"].refresh(data["refresh_token"]) == "private-rotated"
        else:
            assert body["driver"] == "115 Open" and data["refresh_token"] == TOKENS["refresh_token"]
            assert "sign_key" not in data
        rows.append({**body, "disabled": False, "status": "work"})

    monkeypatch.setattr(setup_openlist, "_call", AsyncMock(side_effect=create))
    monkeypatch.setattr(cloud_oauth, "_request", AsyncMock(side_effect=[
        {"state": 1, "data": data} for data in (DEVICE, {"status": 1}, {"status": 2}, TOKENS)
    ]))
    monkeypatch.setattr(quark_oauth, "_request", AsyncMock(side_effect=[
        DEVICE_PAYLOAD, {"error": "authorization_pending"}, GRANT, REFRESHED, GRANT,
    ]))
    return rows


def step(client, drive, route="connect", **body):
    result = send(client, route, drive=drive, **body)
    for value in ("private-", "/cinema-", APP, "internal-token", "signed-status", "fixture-id"):
        assert value not in result.text
    return result


def authorize(client, drive, revision=0, *, expected=200):
    info = step(client, drive, method="unified", revision=revision).json()
    assert info["status"] == "waiting" and info["image"].startswith("data:image/png;base64,")
    if drive == "115":
        assert "verification_uri" not in info and "user_code" not in info
        assert cloud_oauth._request.await_args.args[1]["client_id"] == APP
    else:
        assert info["user_code"] == DEVICE_PAYLOAD["user_code"]
        assert info["verification_uri"] == DEVICE_PAYLOAD["verification_uri"]
    fields = {"id": info["id"], "revision": revision}
    draft = app.state.cloud_drafts.items[client.cookies[COOKIE]]
    assert step(client, drive, "poll", **fields).json()["status"] == "waiting"
    assert step(client, drive, "folders", path="/", **fields).status_code == 409
    draft.next_poll = 0
    result = step(client, drive, "poll", **fields)
    assert result.json()["status"] == ("scanned" if drive == "115" else "waiting")
    draft.next_poll = 0
    assert step(client, drive, "poll", **fields).status_code == expected
    return fields


def test_two_drives_separate_readers_and_recovery(installation, reads):
    with TestClient(app, base_url=BASE, headers=HEADERS) as client:
        claim(client)
        config = client.get(SETTINGS).json()["drive_connect"]
        assert config["115"]["host"] == "115.com"
        assert config["quark"]["service_host"] == "partner.example.test"
        assert config["quark"]["host"] == "verify.example.test"
        for revision, drive in enumerate(("115", "quark")):
            fields = authorize(client, drive, revision)
            assert step(client, drive, "poll", **fields).json()["status"] == "ready"
            assert drive not in client.get(PUBLIC).json()["drives"]
            assert step(client, drive, "folders", path="/", **fields).json()["selectable"]
            root = installation[revision]["mount_path"]
            assert reads[-1][2] == root
            assert step(client, drive, "folders", path="/../private", **fields).status_code == 422
            assert step(client, drive, "folders", path="/电影", **fields).status_code == 200
            assert step(client, drive, "publish", path="/", **fields).status_code == 409
            assert step(client, drive, "publish", path="/电影", **fields).status_code == 200
            setup_openlist.reader.assert_awaited_with("internal-token", root + "/电影")
            assert reads[-1][1:3] == ("restricted-reader", "/")
            assert client.post(PUBLIC + "/list", json={"drive": drive}).json()["items"][-1]["kind"] == "video"
        assert "tokens" not in app.state.drive_connect["115"]._load()
        assert client.get(SETTINGS).json()["cloud"] == {"115": "/电影", "quark": "/电影"}
        record = app.state.drive_connect["quark"]._load()
        assert record["tokens"]["access_token"] == "private-rotated"
        for text in ("private-", record["handle"], record["remark"], "internal-token", "restricted-reader"):
            assert text not in client.get(SETTINGS).text
            assert text.encode() not in app.state.db_path.read_bytes()
    with TestClient(app, base_url=BASE, headers=HEADERS) as restarted:
        assert restarted.post("/api/admin/login", json={"password": PWD}).status_code == 200
        for drive in ("115", "quark"):
            assert restarted.get(SETTINGS).json()["drive_connect"][drive]["resumable"]
            assert step(restarted, drive, method="resume", revision=2).json()["status"] == "ready"
        assert setup_openlist._call.await_count == 2
        setup_openlist.initialize_admin.assert_awaited_once()
        installation.clear()
        assert step(restarted, "115", method="resume", revision=2).status_code == 410
        assert step(restarted, "quark", method="resume", revision=2).status_code == 410
        assert setup_openlist._call.await_count == 2


def test_renewal_never_mixes_drives_credentials_or_issuers(installation, home, admin):
    authorize(admin, "quark")
    entry = app.state.drive_connect["quark"]._load()
    url = "http://api:8000/internal/quark/refresh"
    params = {"driver_txt": "quarkyun_oa", "server_use": "true", "refresh_ui": entry["handle"]}
    assert admin.get(url, params=params).status_code == 404
    del admin.headers["origin"]
    assert admin.get(url, params=params, headers={"X-Forwarded-For": "127.0.0.1"}).status_code == 404
    assert admin.get(url, params={**params, "extra": "1"}).status_code == 404
    assert admin.get(url, params={**params, "driver_txt": "baiduyun_go"}).status_code == 404
    assert admin.get(url, params={**params, "refresh_ui": entry["remark"]}).status_code == 403
    assert admin.get(url, params={**params, "refresh_ui": "cinema_" + secrets.token_urlsafe(32)}).status_code == 403
    result = admin.get(url, params=params)
    assert result.headers["cache-control"] == "no-store"
    assert result.json() == {"text": "", "refresh_token": entry["handle"], "access_token": TOKENS["access_token"]}
    assert quark_oauth._request.await_args.args[2]["refresh_token"] == REFRESHED["refresh_token"]
    (home / "partner.json").write_text(json.dumps({**PARTNER, "client_id": "another-client"}))
    app.state.drive_connect["quark"] = DriveConnect(app.state.setup, "quark")
    assert admin.get(url, params=params).status_code == 403
    assert not app.state.drive_connect["quark"].status()["resumable"]


def test_pending_resume_once_after_interruption(installation, admin, monkeypatch):
    original = managed_openlist.ensure_drive_mount
    failed = AsyncMock(side_effect=HTTPException(503, "挂载中"))
    monkeypatch.setattr(managed_openlist, "ensure_drive_mount", failed)
    fields = authorize(admin, "115", expected=503)
    assert step(admin, "115", "poll", **fields).status_code == 410
    monkeypatch.setattr(managed_openlist, "ensure_drive_mount", original)
    connector = app.state.drive_connect["115"]

    async def resume_twice():
        return await asyncio.gather(connector.provision("internal-token"), connector.provision("internal-token"))

    assert asyncio.run(resume_twice()) == [failed.await_args.args[2]] * 2
    assert len(installation) == 1
    assert "tokens" not in connector._load()


@pytest.mark.parametrize("drive", ["115", "quark"])
def test_cancellation_scope_and_config_injection(installation, admin, drive):
    for key in ("url", "client_id", "client_secret"):
        assert step(admin, drive, method="unified", **{key: "unexpected"}).status_code == 422
    assert step(admin, drive, method="resume").status_code == 410
    setup_openlist.initialized.assert_not_awaited()
    draft = step(admin, drive, method="unified").json()
    other = "quark" if drive == "115" else "115"
    assert step(admin, other, "poll", id=draft["id"]).status_code == 410
    assert step(admin, drive, "cancel", id=draft["id"]).status_code == 200
    assert step(admin, drive, "poll", id=draft["id"]).status_code == 410
    assert not installation


@pytest.mark.parametrize("value", ["", "0", "invalid", "123 ", "1" * 33])
def test_disabled_without_valid_operator_configuration(home, monkeypatch, value):
    monkeypatch.setenv("CINEMA_115_APP_ID", value)
    monkeypatch.setenv("CINEMA_QUARK_CONFIG_FILE", str(home / "absent"))
    with TestClient(app, base_url=BASE, headers=HEADERS) as client:
        claim(client)
        for drive in ("115", "quark"):
            assert not client.get(SETTINGS).json()["drive_connect"][drive]["available"]
            assert step(client, drive, method="unified").status_code == 422
