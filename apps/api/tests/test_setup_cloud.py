"""The setup flow must never grant access to the whole account implicitly."""
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import cloud_oauth, setup_openlist, webdav
from app.main import app
from app.settings import setting
from app.setup import COOKIE
from test_setup import BASE, HEADERS, PWD, admin, home  # shared disposable installer fixtures

ROOT = "/api/admin/cloud/"
PUBLIC = "/api/cinema/cloud"
MANUAL = {"method": "manual", "url": "https://dav.invalid/dav", "username": "reader", "password": "fixture-key"}
SCAN = {"method": "qr", "username": "admin", "password": "local-secret", "client_id": "123"}
FOLDER = "/电影/假日"


def send(client, action, *, revision=0, drive="115", **fields):
    result = client.post(ROOT + action, json={"drive": drive, "revision": revision, **fields})
    assert result.headers["cache-control"] == "private, no-store"
    for secret in ("fixture-key", "local-secret", "fixture-grant", "fixture-private", "internal-token"):
        assert secret not in result.text
    return result


@pytest.fixture
def reads(monkeypatch):
    called = []

    async def entries(self, drive, folder=""):
        called.append((setting("CINEMA_DAV_URL"), setting("CINEMA_DAV_USER"), self.paths[drive], folder))
        return {"电视剧": True, "电影": True, "名称保密.mp4": False, "说明.txt": False}

    monkeypatch.setattr(webdav.WebDAV, "entries", entries)
    return called


@pytest.fixture
def bundled(monkeypatch):
    for name, answer in [
        ("login", "internal-token"), ("check_access", None), ("mounts", ("/电影", "/其他/家庭")),
        ("mount", "/电影"), ("reader", ("cinema-only", "fixture-key")),
    ]:
        monkeypatch.setattr(setup_openlist, name, AsyncMock(return_value=answer))
    monkeypatch.setattr(cloud_oauth, "start", AsyncMock(return_value=cloud_oauth.Challenge(
        "115", "data:image/png;base64,FAKE", 3, 100, "fixture-private",
    )))
    monkeypatch.setattr(cloud_oauth, "poll", AsyncMock(return_value={"refresh_token": "fixture-grant"}))


def test_admin_only_and_same_origin(home):
    with TestClient(app, base_url=BASE, headers=HEADERS) as client:
        assert send(client, "connect", **MANUAL).status_code == 401
        assert client.post(ROOT + "connect", json={}, headers={"Origin": "https://other.test"}).status_code == 403


@pytest.mark.parametrize("drive", ["115", "quark", "baidu"])
def test_share_only_selected_directory_revoke_and_redact(admin, reads, drive):
    assert admin.get(PUBLIC).json() == {"drives": []}
    result = send(admin, "connect", drive=drive, **MANUAL).json()
    step = {"id": result["id"], "drive": drive, "path": FOLDER}
    assert send(admin, "publish", **step).status_code == 409
    assert send(admin, "folders", **step).json() == {
        "path": FOLDER, "folders": ["电影", "电视剧"], "videos": 1, "selectable": True,
    }
    assert admin.get(PUBLIC).json() == {"drives": []}
    assert send(admin, "publish", **{**step, "path": "/"}).status_code == 409
    assert send(admin, "publish", **step).status_code == 200
    public = admin.get("/api/admin/settings")
    assert public.json()["cloud"] == {drive: FOLDER}
    assert not any(part in public.text for part in ("dav.invalid", "fixture-key", "reader"))
    assert b"fixture-key" not in app.state.db_path.read_bytes()
    assert admin.get(PUBLIC).json()["drives"] == [drive]
    items = admin.post(PUBLIC + "/list", json={"drive": drive}).json()["items"]
    # The public handler scopes overrides to client construction only.
    assert reads[-1][2:] == (FOLDER, "")
    assert app.state.setup.values["CLOUD_" + drive.upper() + "_URL"] == MANUAL["url"]
    assert items[-1]["kind"] == "video"
    ticket = items[-1]["id"]
    assert send(admin, "disable", drive=drive, revision=1).status_code == 200
    assert admin.get(PUBLIC + "/play/" + ticket).status_code == 410
    assert admin.get(PUBLIC).json() == {"drives": []}


@pytest.mark.parametrize("path", ["/../x", "/%2e%2e/x", "/a%252fb", "//share", "relative", "/a/", "/a\\b"])
def test_invalid_directory_never_sent_to_webdav(admin, reads, path):
    key = send(admin, "connect", **MANUAL).json()["id"]
    assert send(admin, "folders", id=key, path=path).status_code == 422
    assert not reads


def test_account_reuse_cannot_redirect_password_or_publish_old_transfer_automatically(admin, reads):
    values = {"CINEMA_DAV_URL": MANUAL["url"], "CINEMA_DAV_USER": "reader",
              "CINEMA_DAV_PASSWORD": "fixture-key", "PAN115_DAV_PATH": "/incoming"}
    app.state.setup.save(values)
    assert admin.get(PUBLIC).json()["drives"] == []
    key = send(admin, "connect", method="reuse", revision=1, url="https://other.invalid/dav").json()["id"]
    assert send(admin, "folders", id=key, revision=1, path="/").status_code == 200
    assert reads[-1] == (MANUAL["url"], "reader", "/", "")
    assert send(admin, "publish", id=key, revision=1, path="/").status_code == 200
    assert app.state.setup.values["PAN115_DAV_PATH"] == "/incoming"


def test_qr_bound_to_admin_drive_revision_and_expiry(admin, bundled):
    first = send(admin, "connect", **SCAN).json()["id"]
    assert send(admin, "poll", id=first, drive="quark").status_code == 410
    assert send(admin, "poll", id=first, revision=1).status_code == 409
    assert admin.post("/api/admin/login", json={"password": PWD}).status_code == 200
    assert send(admin, "poll", id=first).status_code == 410
    key = send(admin, "connect", **SCAN).json()["id"]
    owner = admin.cookies[COOKIE]
    app.state.cloud_drafts.items[owner].expires = 0
    assert send(admin, "poll", id=key).status_code == 410
    assert admin.post("/api/admin/logout", json={}).status_code == 200
    assert owner not in app.state.cloud_drafts.items
    cloud_oauth.poll.assert_not_called()


def test_cancel_and_provider_error_invalidate_challenge(admin, bundled):
    key = send(admin, "connect", **SCAN).json()["id"]
    assert send(admin, "cancel", id=key).status_code == 200
    assert send(admin, "poll", id=key).status_code == 410
    key = send(admin, "connect", **SCAN).json()["id"]
    app.state.cloud_drafts.items[admin.cookies[COOKIE]].next_poll = 0
    cloud_oauth.poll.side_effect = HTTPException(422, "已取消")
    assert send(admin, "poll", id=key).status_code == 422
    assert send(admin, "poll", id=key).status_code == 410
    setup_openlist.mount.assert_not_called()


@pytest.mark.parametrize("drive", ["115", "baidu"])
def test_scan_then_explicit_publish_saves_scoped_reader_only(admin, bundled, reads, drive):
    res = send(admin, "connect", drive=drive, **SCAN)
    assert set(res.json()) == {"id", "status", "image", "expires_in", "interval"}
    step = {"drive": drive, "id": res.json()["id"]}
    item = app.state.cloud_drafts.items[admin.cookies[COOKIE]]
    assert send(admin, "folders", **step, path="/").status_code == 409
    assert send(admin, "poll", **step).json()["status"] == "waiting"
    cloud_oauth.poll.assert_not_called()
    cloud_oauth.poll.side_effect = ["scanned", {"refresh_token": "fixture-grant"}]
    item.next_poll = 0
    assert send(admin, "poll", **step).json()["status"] == "scanned"
    item.next_poll = 0
    assert send(admin, "poll", **step).json()["status"] == "ready"
    assert send(admin, "poll", **step).json()["status"] == "ready"
    setup_openlist.mount.assert_awaited_once()
    assert not send(admin, "folders", path="/", **step).json()["selectable"]
    assert send(admin, "folders", path="/电影备份", **step).status_code == 422
    assert not reads
    assert not app.state.setup.values and not admin.get(PUBLIC).json()["drives"]
    assert send(admin, "folders", path=FOLDER, **step).status_code == 200
    assert send(admin, "publish", path=FOLDER, **step).status_code == 200
    setup_openlist.reader.assert_awaited_once_with("internal-token", FOLDER)
    assert reads[-1] == (setup_openlist.DAV, "cinema-only", "/", "")
    assert set(app.state.setup.values.values()).isdisjoint({"local-secret", "internal-token", "fixture-grant"})
    assert admin.get("/api/admin/settings").json()["cloud"] == {drive: FOLDER}
    new = send(admin, "connect", method="saved", revision=1, drive=drive).json()
    args = {"id": new["id"], "drive": drive, "revision": 1, "path": "/"}
    assert send(admin, "folders", **args).status_code == 200
    assert send(admin, "publish", **args).status_code == 200
    assert admin.get("/api/admin/settings").json()["cloud"] == {drive: FOLDER}


def test_quark_existing_mount_and_failed_publish_retry(admin, bundled, reads, monkeypatch):
    assert send(admin, "connect", drive="quark", **SCAN).status_code == 422
    setup_openlist.login.assert_not_called()
    args = {**SCAN, "method": "builtin", "drive": "quark"}
    step = {"id": send(admin, "connect", **args).json()["id"], "drive": "quark"}
    assert send(admin, "folders", path="/", **step).json()["folders"] == ["其他", "电影"]
    assert send(admin, "folders", path="/其他", **step).json()["folders"] == ["家庭"]
    assert send(admin, "folders", path="/其他/家庭", **step).status_code == 200
    orig = webdav.WebDAV.entries

    async def bad(self, drive, folder=""):
        if setting("CINEMA_DAV_USER") == "cinema-only":
            raise ValueError("fixture-key")
        return await orig(self, drive, folder)

    monkeypatch.setattr(webdav.WebDAV, "entries", bad)
    assert send(admin, "publish", path="/其他/家庭", **step).status_code == 422
    assert not app.state.setup.values
    monkeypatch.setattr(webdav.WebDAV, "entries", orig)
    assert send(admin, "publish", path="/其他/家庭", **step).status_code == 200
    setup_openlist.reader.assert_awaited_once()
    cloud_oauth.start.assert_not_called()
