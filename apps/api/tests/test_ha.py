import asyncio
import os
import secrets
import stat
import time
from datetime import datetime, timedelta
from unittest.mock import AsyncMock

import pytest

from app import ha, ha_client
from app.database import connect
from app.ha_client import Device, Entity, HAError, Snapshot

URL = "http://homeassistant.local:8123"
FIRST = Snapshot(
    version="2026.1",
    devices=[Device(id="d1", name="灯具", manufacturer="示例厂商", model="A")],
    entities=[
        Entity(entity_id="light.desk", device_id="d1", name="台灯", state="off"),
        Entity(entity_id="sensor.temp", device_id=None, name="室温", state="22", unit="°C"),
    ],
)
NEXT = Snapshot(version="2026.2", devices=[], entities=[])
EMPTY = {
    "config_version": 0, "url": None, "version": None, "status": "unconfigured", "error": None,
    "last_attempt": None, "last_sync": None, "devices": [], "entities": [],
}


@pytest.fixture
def credentials():
    return {"url": URL + "/", "token": secrets.token_urlsafe(32)}


@pytest.fixture(autouse=True)
def upstream(monkeypatch):
    fetch = AsyncMock(return_value=FIRST)
    monkeypatch.setattr(ha_client, "fetch_snapshot", fetch)
    return fetch


def test_all_routes_require_local_admin(client, browser, owner, credentials, upstream):
    client.put("/api/ha", json=credentials).raise_for_status()
    upstream.reset_mock()
    member = {**owner, "username": "访客"}
    client.post("/api/users", json=member).raise_for_status()
    guest = browser()
    for expected in (401, 403):
        if expected == 403:
            guest.post("/api/auth/login", json=member).raise_for_status()
        for method, endpoint, body in (
            ("GET", "", None), ("POST", "/test", credentials), ("PUT", "", credentials),
            ("PUT", "?config_version=1", {**credentials, "replace_binding_ids": []}),
            ("POST", "/sync", None), ("DELETE", "", None),
            ("POST", "/disconnect?config_version=1", {"binding_ids": []}),
        ):
            assert guest.request(method, "/api/ha" + endpoint, json=body).status_code == expected
    assert client.put("/api/ha", json=credentials, headers={"Origin": "https://example.org"}).status_code == 403
    upstream.assert_not_awaited()


def test_probe_does_not_persist_and_disconnect_clears_state(
    client, database, credentials, upstream, caplog,
):
    key = database.with_name(database.name + ".ha.key")
    assert client.get("/api/ha").json() == EMPTY
    assert client.post("/api/ha/sync").status_code == 409
    probe = client.post("/api/ha/test", json=credentials)
    assert probe.json() == {"version": FIRST.version, "device_count": 1, "entity_count": 2}
    assert client.get("/api/ha").json() == EMPTY
    assert not key.exists()

    response = client.put("/api/ha", json=credentials)
    connected = response.json()
    assert connected == {
        **FIRST.model_dump(), "config_version": 1, "status": "connected", "error": None, "url": URL,
        "last_sync": connected["last_sync"], "last_attempt": connected["last_sync"],
    }
    assert datetime.fromisoformat(connected["last_sync"]).utcoffset() == timedelta(0)
    assert client.get("/api/ha").json() == connected
    assert upstream.await_count == 2
    upstream.assert_awaited_with(URL, credentials["token"])
    if os.name == "posix":
        assert stat.S_IMODE(key.stat().st_mode) == 0o600
    assert credentials["token"].encode() not in database.read_bytes() + key.read_bytes()
    assert credentials["token"] not in response.text + probe.text + caplog.text

    assert client.delete("/api/ha?config_version=1").status_code == 204
    assert client.get("/api/ha").json() == EMPTY
    with connect(database) as db:
        row = db.execute("SELECT url, encrypted_token, snapshot FROM ha_connection").fetchone()
        assert tuple(row) == (None, None, None)
    assert client.delete("/api/ha").status_code == 204


def test_failed_candidates_cannot_replace_or_reuse_credentials(client, credentials, upstream, caplog):
    saved = client.put("/api/ha", json=credentials).json()
    other = {"url": "http://192.168.0.8:8123", "token": secrets.token_urlsafe(32)}
    upstream.reset_mock()
    for body in (
        {"url": other["url"]}, {**other, "token": ""}, {**other, "token": " "},
        {**other, "url": f"http://{other['token']}@localhost"}, {**other, "extra": True},
    ):
        response = client.put("/api/ha?config_version=1", json=body)
        assert response.status_code == 422
        assert other["token"] not in response.text
    upstream.assert_not_awaited()
    upstream.side_effect = HAError("auth_failed", "令牌无效")
    for method, endpoint, body in [
        ("POST", "/api/ha/test", other), ("PUT", "/api/ha?config_version=1", {**other, "replace_binding_ids": []}),
    ]:
        response = client.request(method, endpoint, json=body)
        assert response.status_code == 502 and response.json() == {"detail": "令牌无效"}
        upstream.assert_awaited_with(other["url"], other["token"])
        assert client.get("/api/ha").json() == saved
    assert other["token"] not in caplog.text
    upstream.side_effect = None
    assert client.post("/api/ha/sync").status_code == 200
    upstream.assert_awaited_with(URL, credentials["token"])


def test_changed_origin_requires_confirmation_even_without_bindings(client, credentials, upstream, caplog):
    saved = client.put("/api/ha", json=credentials).json()
    other = {"url": "http://192.168.0.8:8123", "token": secrets.token_urlsafe(32)}
    endpoint = "/api/ha?config_version=1"
    upstream.reset_mock()
    rejected = client.put(endpoint, json=other)
    assert rejected.status_code == 409
    upstream.assert_not_awaited()
    probe = client.post("/api/ha/test", json=other)
    assert probe.status_code == 200 and client.get("/api/ha").json() == saved
    replacement = client.put(endpoint, json={**other, "replace_binding_ids": []})
    assert replacement.json()["url"] == other["url"] and replacement.json()["config_version"] == 2
    for key in (other["token"], credentials["token"]):
        assert key not in rejected.text + probe.text + replacement.text + caplog.text


def test_manual_sync_preserves_last_snapshot_until_recovery(client, credentials, upstream):
    saved = client.put("/api/ha", json=credentials).json()
    for code in ("offline", "error", "auth_failed"):
        upstream.side_effect = HAError(code, "同步失败")
        response = client.post("/api/ha/sync")
        assert response.status_code == 200
        state = response.json()
        assert state["last_attempt"] >= saved["last_sync"]
        assert state == {
            **saved, "status": code, "last_attempt": state["last_attempt"], "error": "同步失败",
        }
        assert client.get("/api/ha").json() == state
    upstream.side_effect = None
    upstream.return_value = NEXT
    recovered = client.post("/api/ha/sync").json()
    assert recovered["config_version"] == saved["config_version"]
    assert recovered["status"] == "connected" and recovered["error"] is None
    assert recovered["last_sync"] >= state["last_attempt"]
    assert recovered["devices"] == recovered["entities"] == []
    assert recovered["version"] == NEXT.version


def test_outdated_or_missing_version_never_replaces_or_deletes_new_connection(
    client, browser, owner, credentials, upstream,
):
    account = {**owner, "username": "第二位管理员"}
    client.post("/api/users", json={**account, "role": "admin"}).raise_for_status()
    second = browser()
    second.post("/api/auth/login", json=account).raise_for_status()
    client.put("/api/ha", json=credentials).raise_for_status()
    opened = second.get("/api/ha").json()["config_version"]
    assert opened == 1
    rotated = {**credentials, "token": secrets.token_urlsafe(32)}
    updated = client.put("/api/ha?config_version=1", json=rotated).json()
    assert updated["config_version"] == 2
    upstream.reset_mock()
    for suffix in ("", "?config_version=0", f"?config_version={opened}"):
        assert second.put("/api/ha" + suffix, json=credentials).status_code == 409
        assert second.delete("/api/ha" + suffix).status_code == 409
    upstream.assert_not_awaited()
    assert second.get("/api/ha").json() == updated
    assert client.delete("/api/ha?config_version=2").status_code == 204
    assert second.get("/api/ha").json() == EMPTY
    assert client.put("/api/ha", json=credentials).json()["config_version"] == 4
    assert second.delete("/api/ha?config_version=2").status_code == 409


def test_concurrent_replacement_is_rechecked_after_probing(client, browser, credentials, upstream):
    client.put("/api/ha", json=credentials).raise_for_status()
    second = browser()
    second.cookies.update(client.cookies)
    rotated = {**credentials, "token": secrets.token_urlsafe(32)}

    async def replace_mid_probe(url, token):
        if token == rotated["token"]:
            return NEXT
        response = await asyncio.to_thread(second.put, "/api/ha?config_version=1", json=rotated)
        assert response.json()["config_version"] == 2
        return FIRST

    upstream.side_effect = replace_mid_probe
    assert client.put("/api/ha?config_version=1", json=credentials).status_code == 409
    assert client.get("/api/ha").json()["version"] == NEXT.version
    client.post("/api/ha/sync").raise_for_status()
    upstream.assert_awaited_with(URL, rotated["token"])


def test_refresh_before_and_during_reconfiguration_does_not_invalidate_form(
    client, credentials, database, upstream,
):
    client.put("/api/ha", json=credentials).raise_for_status()
    upstream.side_effect = HAError("offline", "离线")
    assert client.post("/api/ha/sync").json()["config_version"] == 1
    rotated = {**credentials, "token": secrets.token_urlsafe(32)}

    async def refresh_mid_probe(url, token):
        if token == credentials["token"]:
            return FIRST
        await ha._refresh(database)
        return NEXT

    upstream.side_effect = refresh_mid_probe
    updated = client.put("/api/ha?config_version=1", json=rotated).json()
    assert updated["config_version"] == 4 and updated["version"] == NEXT.version
    assert client.get("/api/ha").json() == updated


def test_credential_corruption_fails_closed(client, database, credentials, upstream):
    saved = client.put("/api/ha", json=credentials).json()
    upstream.reset_mock()
    with connect(database) as db:
        db.execute("UPDATE ha_connection SET url = 'http://other.local'")
    assert client.post("/api/ha/sync").json()["status"] == "error"
    with connect(database) as db:
        db.execute("UPDATE ha_connection SET url = ?", (URL,))
    key = database.with_name(database.name + ".ha.key")
    if os.name == "posix":
        key.chmod(0o644)
        assert client.post("/api/ha/sync").json()["status"] == "error"
    key.unlink()
    state = client.post("/api/ha/sync").json()
    assert state["status"] == "error" and state["last_sync"] == saved["last_sync"]
    assert not key.exists()
    upstream.assert_not_awaited()
    assert client.put("/api/ha?config_version=1", json=credentials).json()["status"] == "connected"


@pytest.mark.parametrize("method,path", [("POST", "/test"), ("PUT", "?config_version=1"), ("POST", "/sync")])
def test_revoked_admin_cannot_finish_request(method, path, client, database, credentials, upstream):
    client.put("/api/ha", json=credentials).raise_for_status()

    async def revoke_session(url, token):
        with connect(database) as db:
            db.execute("DELETE FROM sessions")
        return NEXT

    upstream.side_effect = revoke_session
    response = client.request(method, "/api/ha" + path, json=None if path == "/sync" else credentials)
    assert response.status_code == 401
    with connect(database) as db:
        assert db.execute("SELECT revision FROM ha_connection").fetchone()[0] == 1


@pytest.mark.parametrize("method,version", [("POST", 1), ("PUT", 1), ("PUT", 0)])
def test_disconnecting_discards_in_flight_requests(method, version, client, browser, credentials, upstream):
    if version:
        client.put("/api/ha", json=credentials).raise_for_status()
    second = browser()
    second.cookies.update(client.cookies)

    async def disconnect_mid_sync(url, token):
        response = await asyncio.to_thread(second.delete, f"/api/ha?config_version={version}")
        assert response.status_code == 204
        return NEXT

    upstream.side_effect = disconnect_mid_sync
    if method == "POST":
        assert client.post("/api/ha/sync").status_code == 409
    else:
        assert client.put(f"/api/ha?config_version={version}", json=credentials).status_code == 409
    assert client.get("/api/ha").json() == EMPTY


def test_lifespan_refresh_on_restart_retries_offline_but_pauses_on_bad_token(
    browser, owner, database, credentials, upstream, monkeypatch,
):
    with browser() as first:
        first.post("/api/auth/setup", json=owner).raise_for_status()
        first.put("/api/ha", json=credentials).raise_for_status()

    upstream.reset_mock()
    upstream.side_effect = [
        HAError("offline", "断开连接"), NEXT, HAError("auth_failed", "令牌失效"),
    ]
    monkeypatch.setattr(ha, "SYNC_SECONDS", 0.025)
    with browser() as restarted:
        restarted.cookies.update(first.cookies)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            state = restarted.get("/api/ha").json()
            if state["status"] == "auth_failed":
                break
            time.sleep(0.01)
        assert state["status"] == "auth_failed" and state["version"] == NEXT.version
        assert state["config_version"] == 1
        assert restarted.get("/api/health").json() == {"status": "ok"}
        asyncio.run(ha._refresh(database))
        assert upstream.await_count == 3
        upstream.assert_awaited_with(URL, credentials["token"])
        upstream.side_effect = None
        assert restarted.post("/api/ha/sync").json()["status"] == "connected"
