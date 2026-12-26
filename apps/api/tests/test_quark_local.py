"""Offline local login, owner isolation and recovery against simulated providers."""
import asyncio
import json
import logging
from unittest.mock import AsyncMock

import httpx2
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import managed_openlist, quark_local as local, setup_openlist
from app.drive_connect import DriveConnect
from app.main import app
from app.setup import COOKIE
from test_setup import BASE, HEADERS, PWD, admin, claim, home
from test_setup_cloud import PUBLIC, reads, send

SETTINGS = "/api/admin/settings"
SCAN = {"drive": "quark", "method": "unified", "local_consent": True}
START = {"status": 2000000, "data": {"members": {"token": "private-challenge"}}}
CONFIRMED = {"status": 2000000, "data": {"members": {"service_ticket": "private-ticket"}}}
DIRECTORY = {"code": 0, "data": {"list": []}}
UID = "user-test-only"
SECRET = "private-session"
HIDDEN = (UID, SECRET, "private-ticket", "private-challenge", "private-updated", "__pus", "/cinema-quark-local-")


def session(uid=UID, value=SECRET):
    return httpx2.Response(200, json={"data": {}}, headers=[
        ("Set-Cookie", f"__uid={uid}; Domain=.quark.cn; Secure; Path=/"),
        ("Set-Cookie", f"__pus={value}; Domain=.quark.cn; Secure; HttpOnly; Path=/"),
        ("Set-Cookie", "foreign=ignored; Domain=foreign.example; Path=/"),
    ])


@pytest.fixture
def provider(monkeypatch):
    pending, calls = [], []
    monkeypatch.setenv("CINEMA_QUARK_LOCAL", "1")
    monkeypatch.delenv("CINEMA_QUARK_CONFIG_FILE", raising=False)

    async def respond(self, request):
        assert request.url.scheme == "https"
        assert request.url.host in {"pan.quark.cn", "uop.quark.cn", "drive.quark.cn"}
        assert ("cookie" in request.headers) == (request.url.host == "drive.quark.cn")
        calls.append(request)
        value = pending.pop(0)
        if isinstance(value, Exception):
            raise value
        return value if isinstance(value, httpx2.Response) else httpx2.Response(200, json=value)

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", respond)

    def queue(*items):
        pending.extend(items)
        return calls
    return queue


def test_login_does_not_disclose_session(provider, caplog):
    caplog.set_level(logging.DEBUG)
    calls = provider(START, {"status": 50004001}, CONFIRMED, session(),
                     httpx2.Response(200, json=DIRECTORY, headers={
                         "Set-Cookie": "__puus=private-updated; Domain=quark.cn; Path=/; Secure"}))
    scan = asyncio.run(local.start())
    assert scan.image.startswith("data:image/png;base64,") and not scan.verification_uri
    assert asyncio.run(local.poll(scan)) == "waiting"
    result = asyncio.run(local.poll(scan))
    assert result == {"cookie": f"__uid={UID}; __pus={SECRET}; __puus=private-updated"}
    assert len(calls) == 5 and calls[-1].url.params["_size"] == "1"
    assert all(secret not in caplog.text + repr(scan) for secret in HIDDEN)
    with pytest.raises(HTTPException) as expired:
        asyncio.run(local.poll(scan))
    assert expired.value.status_code == 410


@pytest.mark.parametrize("replies,status", [
    ([{"status": 50004002}], 410), ([{"status": 50004004}], 410), ([{"status": 50004003}], 422),
    ([{"status": 2000000, "data": {}}], 502), ([{}], 422),
    ([httpx2.Response(302, headers={"Location": "https://attacker.invalid"})], 502),
    ([httpx2.Response(403)], 422), ([httpx2.Response(429)], 429),
    ([httpx2.Response(200, content=b"x" * 262145)], 502),
    ([httpx2.Response(200, content=b'{"status":1,"status":2000000}')], 502),
    ([httpx2.ReadTimeout(SECRET)], 502),
    ([CONFIRMED, {}], 502), ([CONFIRMED, session(value="")], 502),
    ([CONFIRMED, session(), {"code": 401, "message": SECRET}], 422),
    ([CONFIRMED, session(), {"code": False, "data": {"list": []}}], 422),
    ([CONFIRMED, session(), {"code": 0, "data": {}}], 422),
    ([CONFIRMED, session(), httpx2.Response(200, json=DIRECTORY, headers={
        "Set-Cookie": "__uid=another; Domain=.quark.cn; Path=/"})], 502),
])
def test_stop_on_invalid_or_denied_login(provider, replies, status):
    calls = provider(START, *replies)
    with pytest.raises(HTTPException) as failure:
        asyncio.run(local.poll(asyncio.run(local.start())))
    assert failure.value.status_code == status and len(calls) == len(replies) + 1
    assert all(value not in failure.value.detail for value in HIDDEN)


@pytest.fixture
def bundled_local(provider, monkeypatch):
    for name, value in (("initialized", False), ("initialize_admin", None), ("authenticate", "internal-token"),
                        ("check_access", []), ("reader", ("restricted-reader", "fixture-key"))):
        monkeypatch.setattr(setup_openlist, name, AsyncMock(return_value=value))
    setup_openlist.initialized.side_effect = lambda: bool(setup_openlist.initialize_admin.await_count)
    mount = AsyncMock()
    monkeypatch.setattr(managed_openlist, "ensure_local_quark", mount)
    return mount


def scan_login(client, queue, revision=0, uid=UID, expected=200):
    queue(START, CONFIRMED, session(uid), DIRECTORY)
    reply = send(client, "connect", revision=revision, **SCAN)
    assert reply.status_code == 200
    assert set(reply.json()) == {"id", "status", "image", "interval", "expires_in"}
    fields = {"drive": "quark", "id": reply.json()["id"], "revision": revision}
    assert send(client, "poll", **fields).json() == {"status": "waiting"}
    app.state.cloud_drafts.items[client.cookies[COOKIE]].next_poll = 0
    receipt = send(client, "poll", **fields)
    assert receipt.status_code == expected
    assert all(v not in reply.text + receipt.text for v in HIDDEN)
    return fields


def test_self_host_only_with_consent_and_cancellation(bundled_local, provider, admin, monkeypatch, home):
    config = admin.get(SETTINGS).json()["drive_connect"]["quark"]
    assert config["available"] and config["local"] and not config["resumable"]
    for change in ({"local_consent": False}, {"client_id": "123"}, {"url": "https://other.test"},
                   {"drive": "115"}, {"method": "manual"}, {"cookie": "private-session"}):
        result = send(admin, "connect", **{**SCAN, **change})
        assert result.status_code == 422 and SECRET not in result.text
    setup_openlist.initialized.assert_not_awaited()
    calls = provider(START)
    key = send(admin, "connect", **SCAN).json()["id"]
    assert send(admin, "cancel", drive="quark", id=key).status_code == 200
    assert send(admin, "poll", drive="quark", id=key).status_code == 410
    assert len(calls) == 1 and not bundled_local.called
    monkeypatch.setenv("CINEMA_QUARK_CONFIG_FILE", str(home / "missing"))
    assert not DriveConnect(app.state.setup, "quark").status()["available"]
    monkeypatch.delenv("CINEMA_QUARK_CONFIG_FILE")
    monkeypatch.setenv("CINEMA_QUARK_LOCAL", "0")
    assert not DriveConnect(app.state.setup, "quark").status()["available"]


def test_shared_reader_isolated_across_accounts_and_restart(bundled_local, provider, home, reads):
    with TestClient(app, base_url=BASE, headers=HEADERS) as client:
        claim(client)
        fields = scan_login(client, provider)
        mount = bundled_local.await_args
        root = mount.args[1]
        assert mount.kwargs == {"allow_create": True, "expected_uid": UID}
        assert not client.get(PUBLIC).json()["drives"]
        assert send(client, "folders", **fields, path="/电影").status_code == 200
        assert send(client, "publish", **fields, path="/电影").status_code == 200
        setup_openlist.reader.assert_awaited_once_with("internal-token", root + "/电影")
        shared = app.state.setup.values.copy()
        scan_login(client, provider, revision=1, uid="second-user")
        assert bundled_local.await_args.args[1] != root
        assert app.state.setup.values == shared
        scan_login(client, provider, revision=1)
        assert bundled_local.await_args.args[:3] == mount.args[:3]
        assert not bundled_local.await_args.kwargs["allow_create"]
        assert all(value not in client.get(SETTINGS).text for value in HIDDEN)
        assert all(value.encode() not in app.state.db_path.read_bytes() for value in HIDDEN)
        assert SECRET not in json.dumps(app.state.drive_connect["quark"]._load())
        assert app.state.setup.values == shared

    with TestClient(app, base_url=BASE, headers=HEADERS) as client:
        assert client.post("/api/admin/login", json={"password": PWD}).status_code == 200
        assert client.get(SETTINGS).json()["drive_connect"]["quark"]["resumable"]
        assert send(client, "connect", method="resume", drive="quark", revision=1).json()["status"] == "ready"
        assert bundled_local.await_args.args == (*mount.args[:3], None)
        assert bundled_local.await_args.kwargs == {"allow_create": False, "expected_uid": UID}


def test_unknown_write_result_and_deleted_mount(bundled_local, provider, admin):
    bundled_local.side_effect = [HTTPException(503), None, HTTPException(410), HTTPException(410), None]
    scan_login(admin, provider, expected=503)
    original = bundled_local.await_args.args[1]
    assert send(admin, "connect", method="resume", drive="quark").status_code == 200
    assert bundled_local.await_args.args[1] == original
    assert bundled_local.await_args.args[3] is None
    assert send(admin, "connect", method="resume", drive="quark").status_code == 410
    scan_login(admin, provider)
    assert bundled_local.await_args.args[1] != original
    assert bundled_local.await_args.kwargs["allow_create"]
