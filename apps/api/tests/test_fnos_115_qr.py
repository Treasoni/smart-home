"""All 115 requests terminate at a local HTTP double. No real login or files."""
import asyncio
import logging
from dataclasses import replace
from urllib.parse import parse_qs

import httpx2
import pytest
from fastapi import HTTPException

from app import fnos_115_qr as driver
from app.database import connect
from app.fnos_main import app
from app.fnos_skill_types import Entry, SkillError
from test_fnos_jobs import ADMIN, home
from test_fnos_quality import wall


TOKEN = {"uid": "test-device", "time": 1234567890, "sign": "test-sign",
         "qrcode": "https://115.com/scan/dg-test-device"}
SESSION = {"UID": "test-user", "CID": "test-client", "SEID": "test-private", "KID": "test-key"}
AUTH = {"cookie": "; ".join(f"{k}={v}" for k, v in SESSION.items())}
SOURCE = Entry("202", "家庭测试 (2026).mkv", False, 42)
FOLDER = Entry("203", "家庭测试 (2026)", True)


def ok(data):
    return {"state": 1, "code": 0, "data": data}


def page(parent="0", items=(), count=None, offset=0):
    rows = [{"n": row.name, "cid": row.id, "pid": parent} if row.folder
            else {"n": row.name, "cid": parent, "fid": row.id, "s": row.size} for row in items]
    return dict(state=True, cid=parent, count=len(items) if count is None else count, offset=offset, data=rows)


@pytest.fixture
def server(monkeypatch):
    calls, replies = [], []
    client = httpx2.AsyncClient

    def handle(request):
        host = request.url.host
        assert request.url.scheme == "https"
        if host == "webapi.115.com":
            assert request.headers.get("Cookie") == AUTH["cookie"]
            assert request.headers["Origin"] == "https://115.com"
            assert request.url.path in ("/files", "/files/add", "/files/copy")
        else:
            assert host in ("qrcodeapi.115.com", "passportapi.115.com")
            assert "Cookie" not in request.headers
        assert "test-private" not in str(request.url)
        calls.append(request)
        assert replies, "Unexpected outbound call"
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, httpx2.Response):
            return reply
        return httpx2.Response(200, json=reply)

    def make(**kwargs):
        assert kwargs["follow_redirects"] is kwargs["trust_env"] is False
        return client(transport=httpx2.MockTransport(handle), **kwargs)

    monkeypatch.setattr(httpx2, "AsyncClient", make)
    return calls, replies


def run(function, *args):
    return asyncio.run(function(*args))


def form(request):
    assert request.method == "POST" and not request.url.query
    return {k: v[0] for k, v in parse_qs(request.content.decode()).items()}


def test_confirmation_is_required_before_login_and_read_only_probe(server, caplog):
    calls, replies = server
    caplog.set_level(logging.DEBUG)
    replies.extend([ok(TOKEN), ok({"status": 0}), httpx2.ReadTimeout("test"), ok({"status": 1}),
                    ok({"status": 2}), ok({"cookie": {**SESSION, "extra": "ignored"}}), page()])
    challenge = run(driver.start)
    assert challenge.drive == "115" and challenge.verifier == driver.BINDING
    assert challenge.image.startswith("data:image/png;base64,") and challenge.client_id == ""
    assert 0 < challenge.interval < challenge.expires_in <= 180
    assert str(calls[0].url) == "https://qrcodeapi.115.com/api/1.0/web/1.0/token/"
    for expected in ("waiting", "waiting", "scanned"):
        assert run(driver.poll, challenge) == expected
        assert calls[-1].url.path == "/get/status/"
        assert dict(calls[-1].url.params) == {"uid": TOKEN["uid"], "time": str(TOKEN["time"]), "sign": TOKEN["sign"]}
    assert all(call.method == "GET" for call in calls)
    assert run(driver.poll, challenge) == AUTH
    assert str(calls[-2].url) == "https://passportapi.115.com/app/1.0/web/1.0/login/qrcode/"
    assert form(calls[-2]) == {"app": "web", "account": TOKEN["uid"]}
    assert calls[-1].method == "GET" and calls[-1].url.path == "/files"
    assert calls[-1].url.params["limit"] == "1" and calls[-1].url.params["cid"] == "0"
    assert [r for r in calls if r.method != "GET"] == [calls[-2]]
    assert not any(secret in caplog.text for secret in [TOKEN["sign"], TOKEN["uid"], *SESSION.values()])
    with pytest.raises(HTTPException, match="失效"):
        run(driver.poll, challenge)


@pytest.mark.parametrize("reply", [
    ok({**TOKEN, "qrcode": "https://115.com.invalid/scan/dg-test-device"}),
    ok({**TOKEN, "qrcode": "https://115.com/scan/dg-different"}),
    ok({**TOKEN, "qrcode": TOKEN["qrcode"] + "?redirect=other"}),
    ok({**TOKEN, "time": True}), ok({**TOKEN, "sign": "x\ninvalid"}),
    {"state": 0, "data": TOKEN, "error": "upstream-private"},
    httpx2.Response(301, headers={"location": "https://other.invalid/"}),
    httpx2.Response(429, text="upstream-private"),
    httpx2.Response(200, content=b'{"state":0,"state":1,"data":{}}'),
    httpx2.Response(200, content=b"0" * 65537),
])
def test_rejects_malformed_start_and_never_follows_redirects(server, reply):
    calls, replies = server
    replies.append(reply)
    with pytest.raises(HTTPException) as error:
        run(driver.start)
    assert "upstream-private" not in str(error.value)
    assert len(calls) == 1


@pytest.mark.parametrize("status", [-2, -1, 3, "2", None, True])
def test_non_confirmation_cannot_exchange(server, status):
    calls, replies = server
    replies.extend([ok(TOKEN), ok({"status": status})])
    with pytest.raises(HTTPException) as error:
        run(driver.poll, run(driver.start))
    if status in (-1, -2):
        assert error.value.status_code == 410
    assert len(calls) == 2 and all(r.method == "GET" for r in calls)


def test_different_grant_or_uid_cannot_be_used(server):
    calls, replies = server
    replies.extend([ok(TOKEN), ok({"status": 2, "uid": "different"})])
    challenge = run(driver.start)
    for c in [replace(challenge, drive="quark"), replace(challenge, verifier="oauth"), challenge]:
        with pytest.raises(HTTPException):
            run(driver.poll, c)
    assert len(calls) == 2


@pytest.mark.parametrize("exchange", [
    [ok({"cookie": {"UID": "incomplete"}})],
    [ok({"cookie": {**SESSION, "KID": "x; Domain=evil"}})],
    [ok({"cookie": {**SESSION, "CID": "x\r\nupstream-private"}})],
    [httpx2.ReadTimeout("upstream-private")], [httpx2.Response(403)],
    [ok({"cookie": SESSION}), page("3")],
    [ok({"cookie": SESSION}), {"state": False, "error": "安全验证 upstream-private"}],
])
def test_never_replay_failed_exchange_or_leak_session(server, exchange):
    calls, replies = server
    replies.extend([ok(TOKEN), ok({"status": 2}), *exchange])
    challenge = run(driver.start)
    for _ in range(2):
        with pytest.raises(HTTPException) as exc:
            run(driver.poll, challenge)
        assert "upstream-private" not in str(exc.value) and "test-private" not in str(exc.value)
    assert sum(r.method == "POST" for r in calls) == 1


def test_browse_all_pages_create_and_copy_one_video(server):
    calls, replies = server
    replies.extend([page(items=[SOURCE], count=2), page(items=[FOLDER], count=2, offset=1),
                    page("101"), dict(state=True, cid=203, cname=FOLDER.name), page("101", [FOLDER]),
                    page(FOLDER.id), dict(state=True)])
    assert run(driver.listing, "115", AUTH, "0") == [SOURCE, FOLDER]
    assert run(driver.mkdir, "115", AUTH, "101", FOLDER.name) == FOLDER.id
    run(driver.copy, "115", AUTH, SOURCE, FOLDER.id, SOURCE.name)
    writes = [(r.url.path, form(r)) for r in calls if r.method == "POST"]
    assert writes == [("/files/add", {"pid": "101", "cname": FOLDER.name}),
                      ("/files/copy", {"pid": FOLDER.id, "fid[0]": SOURCE.id, "no_dupli": "1"})]
    assert not replies


@pytest.mark.parametrize("result", [
    [page("0")], [page("101", [FOLDER])], [page("101", [replace(FOLDER, name="../x")])],
    [page("101", [FOLDER, FOLDER])], [page("101", [replace(FOLDER, id="101")])],
    [page("101", [SOURCE, replace(SOURCE, id="222", name=SOURCE.name.upper())])],
    [page("101", count=2)], [page("101", [replace(SOURCE, size=-5)])],
    [dict(state=False, error="登录失效 upstream-private")],
])
def test_no_creation_on_partial_or_conflicting_destination(server, result):
    calls, replies = server
    replies.extend(result)
    with pytest.raises(SkillError) as exc:
        run(driver.mkdir, "115", AUTH, "101", FOLDER.name)
    assert "upstream-private" not in str(exc.value)
    assert all(r.method == "GET" for r in calls)


def test_creation_must_be_visible_and_not_replayed(server):
    calls, replies = server
    replies.extend([page("101"), dict(state=True, cid=203), page("101")])
    with pytest.raises(SkillError):
        run(driver.mkdir, "115", AUTH, "101", FOLDER.name)
    assert sum(r.method == "POST" for r in calls) == 1


@pytest.mark.parametrize("source,destination,name", [
    (FOLDER, "211", FOLDER.name), (SOURCE, SOURCE.id, SOURCE.name), (SOURCE, "0", SOURCE.name),
    (SOURCE, FOLDER.id, "other.mkv"), (SOURCE, "../../", SOURCE.name),
    (replace(SOURCE, size=0), "211", SOURCE.name), (replace(SOURCE, name="test.exe"), "211", "test.exe"),
])
def test_forbid_unscoped_copy(server, source, destination, name):
    with pytest.raises(SkillError):
        run(driver.copy, "115", AUTH, source, destination, name)
    assert not server[0]


def test_nonempty_folder_blocks_copy(server):
    calls, replies = server
    replies.append(page(FOLDER.id, [SOURCE]))
    with pytest.raises(SkillError):
        run(driver.copy, "115", AUTH, SOURCE, FOLDER.id, SOURCE.name)
    assert len(calls) == 1 and calls[0].method == "GET"


def test_direct_connection_to_one_verified_folder_uses_only_local_session(wall, server, monkeypatch):
    monkeypatch.delenv("FNOS_SKILL_115_APP_ID", raising=False)
    calls, replies = server
    replies.extend([ok(TOKEN), ok({"status": 2}), ok({"cookie": SESSION}), page(),
                    page(items=[FOLDER]), page(items=[FOLDER])])
    center = app.state.skills

    def submit(action, **extra):
        body = dict(drive="115", revision=center.store.revision, **extra)
        result = wall.post(ADMIN + "/skills/" + action, json=body)
        result.raise_for_status()
        assert all(value not in result.text for value in (TOKEN["uid"], TOKEN["sign"], *SESSION.values()))
        return result.json()

    ticket = submit("connect")["ticket"]
    center.pending["115"].poll_at = 0
    state = submit("poll", ticket=ticket)["state"]
    row = next(item for item in state["drives"] if item["drive"] == "115")
    assert row["connected"] and row["web_session"] and not row["receiving"]
    with connect(center.store.database) as db:
        encrypted = db.execute("SELECT payload FROM fn_native").fetchone()[0]
    assert SESSION["SEID"].encode() not in encrypted
    folder, = submit("folders")["folders"]
    enabled = submit("receive", library=folder["ticket"], enabled=True)
    row = next(item for item in enabled["drives"] if item["drive"] == "115")
    assert row["receiving"] and row["destination"] == "/" + FOLDER.name
    assert all(r.method == "GET" for r in calls if r.url.host == "webapi.115.com")
    assert not replies
