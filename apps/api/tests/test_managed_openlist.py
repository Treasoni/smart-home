"""Isolated managed OpenList bootstrap, export and mount reconciliation."""
import asyncio
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx2
import pytest
from fastapi import HTTPException

from app import managed_openlist as service
from app.database import connect
from app.setup_store import SetupStore

ADMIN = "test-only-session"
EXTERNAL = ("previous-admin", "previous-password")
PATH = "/cinema-baidu-0123abcdef"
GRANT = {
    "root_folder_path": "/", "download_api": "official", "use_online_api": True,
    "api_url_address": "http://api:8000/internal/baidu/refresh",
    "refresh_token": "cinema_" + "x" * 43, "AccessToken": "test-only-token",
}
MARKER = "cinema_" + "a" * 43
OPEN_115 = {
    "root_folder_id": "0", "limit_rate": 1, "page_size": 200,
    "access_token": "115-access", "refresh_token": "115-refresh",
}
QUARK = {
    "root_folder_id": "0", "order_by": "none", "order_direction": "asc", "use_online_api": True,
    "api_url_address": "http://api:8000/internal/quark/refresh", "access_token": "quark-access",
    "refresh_token": "cinema_" + "b" * 43, "app_id": "test-application", "sign_key": "test-signing-key",
}
DRIVES = {"115": ("115 Open", OPEN_115), "quark": ("QuarkOpen", QUARK)}
LOCAL_PATH = "/cinema-quark-local-0123abcdef"
LOCAL_UID = "local-user%40x="
LOCAL_COOKIE = f"__uid={LOCAL_UID}; __pus=test-login; __puus=original"
NEW_COOKIE = LOCAL_COOKIE.replace("test-login", "next-login")


def storage(**changes):
    return {
        "mount_path": PATH, "driver": "BaiduNetdisk", "status": "work", "disabled": False,
        "web_proxy": True, "webdav_policy": "native_proxy", "disable_index": True,
        "addition": json.dumps(GRANT), **changes,
    }


@pytest.fixture(autouse=True)
def server(monkeypatch):
    state = SimpleNamespace(admin=None, calls=[], setup=[], mounts=[], creates=[], updates=[], before_setup=None,
                            fail=None, starting=0, users=[{"disabled": False, "role": 2, "base_path": "/"}])
    monkeypatch.setattr(service, "_DELAYS", (0, 0, 0))
    monkeypatch.setattr(service, "_MOUNT", asyncio.Lock())
    original = httpx2.AsyncClient

    def reply(data=None, code=200):
        return httpx2.Response(200, json={"code": code, "message": "private-server-message", "data": data})

    async def handle(request):
        await asyncio.sleep(0)  # Allow simultaneous callers to interleave on every upstream operation.
        assert request.url.host == "openlist" and request.url.port == 5244
        action = request.url.path.removeprefix("/api/")
        state.calls.append(action)
        body = json.loads(request.content) if request.method == "POST" else None
        if action.startswith("admin/"):
            assert request.headers["Authorization"] == ADMIN
        else:
            assert "Authorization" not in request.headers
        if action == "public/init_status":
            if state.fail == "status":
                raise httpx2.ReadTimeout("private-server-message")
            return reply({"initialized": state.admin is not None})
        if action == "public/init/setup":
            assert state.admin is None
            credentials = body["username"], body["password"]
            if state.before_setup:
                state.before_setup(credentials)
            state.setup.append(credentials)
            if state.fail != "before":
                state.admin = credentials
            if state.fail in ("before", "after"):
                raise httpx2.ReadTimeout("private-server-message")
            return reply()
        if action == "auth/login":
            if (body["username"], body["password"]) != state.admin:
                return reply(code=401)
            return reply({"token": ADMIN})
        if action == "admin/user/list":
            return reply({"total": len(state.users), "content": state.users})
        if action == "admin/storage/list":
            rows = state.mounts
            if rows and state.fail == "create-and-read-lost":
                state.fail = None
                raise httpx2.ReadTimeout("private-server-message")
            if rows and state.starting:
                state.starting -= 1
                rows = [{**item, "status": "loading"} for item in rows]
            return reply({"total": len(rows), "content": rows})
        if action == "admin/storage/create":
            state.creates.append(body)
            if state.fail != "create-unconfirmed":
                state.mounts.append({**body, "id": 17, "status": "work", "disabled": False})
            if state.fail in ("create-lost", "create-unconfirmed", "create-and-read-lost"):
                raise httpx2.ReadTimeout("private-server-message")
            if state.fail == "create-error":
                return reply(code=500)
            return reply({"id": 17})
        if action == "admin/storage/update":
            state.updates.append(body)
            assert body["id"] == state.mounts[0]["id"] == 17
            if state.fail != "update-unconfirmed":
                addition = json.loads(body["addition"])
                addition["cookie"] = addition["cookie"].replace("; ", ";").replace("original", "rotated")
                state.mounts[0] = {**body, "disabled": False, "status": "work", "addition": json.dumps(addition)}
            if state.fail in ("update-lost", "update-unconfirmed"):
                raise httpx2.ReadTimeout("private-server-message")
            return reply()
        pytest.fail("Unexpected OpenList operation")

    def client(**options):
        assert options["trust_env"] is False and options["follow_redirects"] is False
        return original(transport=httpx2.MockTransport(handle), **options)

    monkeypatch.setattr(service.oplist.httpx2, "AsyncClient", client)
    return state


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("CINEMA_SETUP", "1")
    monkeypatch.setenv("CINEMA_BUNDLED", "1")
    monkeypatch.setenv("CINEMA_SETUP_DIR", str(tmp_path / "private"))
    monkeypatch.setenv("SMART_HOME_DB", str(tmp_path / "app.db"))
    store = SetupStore(tmp_path / "app.db")
    asyncio.run(store.identify("separate-cinema-password", store.code))
    return store


def reject(task, status):
    with pytest.raises(HTTPException) as error:
        asyncio.run(task)
    assert error.value.status_code == status
    for field in (*EXTERNAL, ADMIN, GRANT["refresh_token"], GRANT["AccessToken"], "private-server-message",
                  MARKER, OPEN_115["refresh_token"], OPEN_115["access_token"], QUARK["sign_key"],
                  QUARK["refresh_token"], QUARK["access_token"], LOCAL_UID, "test-login", "next-login"):
        assert field not in error.value.detail


def test_serialized_claim_commits_before_setup_and_survives_restart(server, home):
    public = home.public()

    def committed(pair):
        row = service._record(home.database)
        assert row and not row["confirmed"]
        assert service._decode(home.box, row) == pair
        assert not service.managed(home)

    async def run():
        return await asyncio.gather(service.login(home), service.login(home))

    server.before_setup = committed
    first, second = asyncio.run(run())
    assert first == second == (ADMIN, *server.admin)
    assert first[2] != "separate-cinema-password" and len(first[2]) >= 32
    restored = SetupStore(home.database)
    assert service.managed(restored) and asyncio.run(service.login(restored)) == first
    assert len(server.setup) == 1 and restored.public() == public and restored.revision == 0
    assert all(value.encode() not in home.database.read_bytes() for value in first)


@pytest.mark.parametrize("failure", ["before", "after"])
def test_ambiguous_setup_reuses_the_reserved_identity(server, home, failure):
    server.fail = failure
    reject(service.login(home), 502)
    assert not service.managed(home)
    with pytest.raises(SystemExit):
        service.export()
    first = server.setup[0]
    server.fail = None
    restored = SetupStore(home.database)
    assert asyncio.run(service.login(restored)) == (ADMIN, *first)
    assert len(server.setup) == (2 if failure == "before" else 1)
    assert set(server.setup) == {first} and service.managed(restored)


def test_no_bootstrap_without_claim_or_bundle_or_confirmed_uninitialized_state(server, home):
    home.claimed = False
    reject(service.login(home), 403)
    home.claimed, home.bundled = True, False
    reject(service.login(home), 403)
    assert not server.calls and not service.managed(home)
    home.bundled = True
    server.fail = "status"
    reject(service.login(home), 502)
    assert not server.setup and service._record(home.database) is None


def test_previous_administrator_requires_ephemeral_credentials(server, home):
    server.admin = EXTERNAL
    reject(service.login(home), 428)
    reject(service.login(home, EXTERNAL[0]), 428)
    reject(service.login(home, EXTERNAL[0], "wrong"), 422)
    assert asyncio.run(service.login(home, *EXTERNAL)) == (ADMIN, *EXTERNAL)
    reject(service.login(SetupStore(home.database)), 428)
    assert not service.managed(home) and not server.setup
    assert service._record(home.database) is None
    assert all(value.encode() not in home.database.read_bytes() for value in EXTERNAL)
    with pytest.raises(SystemExit):
        service.export()


def test_no_takeover_after_external_password_change_or_data_loss(server, home):
    original = asyncio.run(service.login(home, *EXTERNAL))
    assert original[1:] != EXTERNAL
    server.admin = EXTERNAL
    reject(service.login(home), 428)
    assert asyncio.run(service.login(home, *EXTERNAL)) == (ADMIN, *EXTERNAL)
    assert service._decode(home.box, service._record(home.database)) == original[1:]
    server.admin = None
    reject(service.login(home), 409)
    assert len(server.setup) == 1


def test_damaged_ciphertext_never_causes_a_reset(server, home):
    asyncio.run(service.login(home))
    with connect(home.database) as db:
        db.execute("UPDATE cinema_openlist SET credentials=?", (b"damaged",))
    reject(service.login(home), 503)
    with pytest.raises(SystemExit):
        service.export()
    assert len(server.setup) == 1


def test_console_export_is_private_and_exclusive(home, tmp_path):
    _, user, password = asyncio.run(service.login(home))
    dest = tmp_path / "private" / "openlist-admin.txt"
    assert not dest.exists()

    def run():
        result = subprocess.run(
            [sys.executable, "-B", "-m", "app.managed_openlist", "export"],
            cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=10,
        )
        assert all(value not in result.stdout + result.stderr for value in (user, password, ADMIN))
        return result.returncode

    assert run() == 0
    assert dest.stat().st_mode & 0o777 == 0o600
    assert dest.read_text() == f"username={user}\npassword={password}\n"
    dest.write_text("keep this file")
    assert run() != 0 and dest.read_text() == "keep this file"


def test_no_export_without_a_claimed_cinema(home, tmp_path):
    asyncio.run(service.login(home))
    with connect(home.database) as db:
        db.execute("DELETE FROM cinema_admin WHERE id=1")
    with pytest.raises(SystemExit):
        service.export()
    assert not (tmp_path / "private" / "openlist-admin.txt").exists()


def test_concurrent_mount_creates_once_and_accepts_rotated_access_token(server):
    async def run():
        await asyncio.gather(*(service.ensure_mount(ADMIN, PATH, GRANT) for _ in range(2)))

    asyncio.run(run())
    assert len(server.creates) == 1 and server.calls[0] == "admin/user/list"
    row, = server.creates
    assert row["driver"] == "BaiduNetdisk" and row["mount_path"] == PATH
    assert row["web_proxy"] and row["webdav_policy"] == "native_proxy" and row["disable_index"]
    assert json.loads(row["addition"]) == GRANT
    server.mounts[0]["addition"] = json.dumps({**GRANT, "AccessToken": "rotated", "order_by": "name"})
    asyncio.run(service.ensure_mount(ADMIN, PATH, GRANT))
    assert len(server.creates) == 1


@pytest.mark.parametrize("failure", [None, "create-lost", "create-error"])
def test_read_back_after_ambiguous_mount_and_slow_startup(server, failure):
    server.fail = failure
    server.starting = 2
    asyncio.run(service.ensure_mount(ADMIN, PATH, GRANT))
    assert len(server.creates) == 1 and not server.starting


def test_lost_create_receipt_and_first_confirmation_retry_only_reads(server):
    server.fail = "create-and-read-lost"
    asyncio.run(service.ensure_mount(ADMIN, PATH, GRANT))
    assert server.calls[-3:] == ["admin/storage/create", "admin/storage/list", "admin/storage/list"]
    assert len(server.creates) == 1


def test_never_write_again_after_missing_receipt_or_slow_existing_mount(server):
    server.fail = "create-unconfirmed"
    reject(service.ensure_mount(ADMIN, PATH, GRANT), 503)
    server.mounts = [storage(status="starting")]
    reject(service.ensure_mount(ADMIN, PATH, GRANT), 503)
    assert len(server.creates) == 1


@pytest.mark.parametrize("row", [
    storage(driver="Quark"), storage(webdav_policy="302_redirect"), storage(web_proxy=False),
    storage(disabled=True), storage(down_proxy_url="https://invalid.test"), storage(addition="invalid"),
    storage(addition=json.dumps({**GRANT, "refresh_token": "cinema_" + "y" * 43})),
    storage(addition=json.dumps({**GRANT, "api_url_address": "https://invalid.test"})),
    storage(addition=json.dumps({**GRANT, "use_online_api": False})),
    storage(addition=json.dumps({**GRANT, "root_folder_path": "/other"})),
    storage(mount_path=PATH + "/nested"),
])
def test_unrelated_existing_storage_never_modified(server, row):
    server.mounts = [row]
    reject(service.ensure_mount(ADMIN, PATH, GRANT), 409)
    assert not server.creates


@pytest.mark.parametrize(("path", "changes"), [
    (None, {}),
    ("/", {}), (PATH + "/", {}), ("/cinema-baidu-fffffffffg", {}), ("/cinema-115-0123abcdef", {}),
    (PATH, {"refresh_token": "baidu-raw-refresh"}), (PATH, {"client_secret": "not-for-openlist"}),
    (PATH, {"use_online_api": False}), (PATH, {"api_url_address": "https://invalid.test"}),
    (PATH, {"download_api": "other"}), (PATH, {"AccessToken": ""}),
])
def test_unsafe_mount_never_reaches_openlist(server, path, changes):
    reject(service.ensure_mount(ADMIN, path, {**GRANT, **changes}), 422)
    assert not server.calls


def test_guest_access_aborts_before_any_write(server):
    server.users.append({"role": 1, "disabled": False, "base_path": "/"})
    reject(service.ensure_mount(ADMIN, PATH, GRANT), 422)
    assert not server.creates and server.calls == ["admin/user/list"]


def drive_path(drive):
    return f"/cinema-{drive}-0123abcdef"


def mount(drive, addition=None, **options):
    return service.ensure_drive_mount(ADMIN, drive, drive_path(drive), MARKER, addition, **options)


@pytest.mark.parametrize("drive", DRIVES)
def test_new_mount_survives_lost_receipt_and_token_rotation_on_restart(server, home, drive):
    driver, grant = DRIVES[drive]
    server.fail = "create-and-read-lost"
    server.starting = 1
    asyncio.run(service.login(home))
    asyncio.run(mount(drive, grant))
    created, = server.creates
    assert created["mount_path"] == drive_path(drive) and created["driver"] == driver
    assert created["remark"] == MARKER and json.loads(created["addition"]) == grant
    assert created["webdav_policy"] == "native_proxy" and created["web_proxy"] and created["disable_index"]
    assert server.calls[-4:] == ["admin/storage/create", "admin/storage/list", "admin/storage/list", "admin/storage/list"]

    current = {**grant, "access_token": "new-access"}
    if drive == "115":
        current.update(refresh_token="new-refresh", order_by="", order_direction="")
    server.mounts[0]["addition"] = json.dumps(current)
    token, *_ = asyncio.run(service.login(SetupStore(home.database)))
    asyncio.run(service.ensure_drive_mount(token, drive, drive_path(drive), MARKER,
                                           None if drive == "115" else grant, allow_create=False))
    asyncio.run(mount(drive, grant))
    assert len(server.creates) == 1 and len(server.setup) == 1
    assert json.loads(server.mounts[0]["addition"]) == current


@pytest.mark.parametrize("drive", DRIVES)
def test_check_only_cannot_recreate_a_deleted_mount(server, drive):
    _, grant = DRIVES[drive]
    reject(mount(drive), 410)
    reject(mount(drive, grant, allow_create=False), 410)
    assert not server.creates


@pytest.mark.parametrize("drive", DRIVES)
def test_legacy_mount_is_never_adopted_or_modified(server, drive):
    driver, grant = DRIVES[drive]
    old = storage(mount_path=drive_path(drive), driver=driver, addition=json.dumps(grant))
    server.mounts = [old]
    reject(mount(drive, grant), 409)
    old["mount_path"] = "/other"
    asyncio.run(mount(drive, grant))
    assert server.mounts[0] == old and len(server.creates) == 1


@pytest.mark.parametrize("drive", DRIVES)
@pytest.mark.parametrize("changes", [
    {"remark": "cinema_" + "q" * 43}, {"mount_path": "/another"}, {"driver": "Quark"},
    {"web_proxy": False}, {"webdav_policy": "302_redirect"}, {"down_proxy_url": "https://invalid.test"},
    {"disabled": True}, {"disable_index": False}, {"addition": "[]"},
])
def test_never_adopt_mismatched_marker_path_or_proxy(server, drive, changes):
    driver, grant = DRIVES[drive]
    row = storage(mount_path=drive_path(drive), driver=driver, addition=json.dumps(grant), remark=MARKER)
    server.mounts = [{**row, **changes}]
    reject(mount(drive, grant), 409)
    reject(mount(drive), 409)
    assert not server.creates


@pytest.mark.parametrize("field,value", [
    ("refresh_token", "cinema_" + "c" * 43), ("app_id", "new-client"), ("sign_key", "changed-secret"),
])
def test_check_only_validates_the_original_quark_grant(server, field, value):
    current = {**QUARK, field: value}
    server.mounts = [storage(mount_path=drive_path("quark"), driver="QuarkOpen",
                             addition=json.dumps(current), remark=MARKER)]
    reject(mount("quark", QUARK, allow_create=False), 409)
    assert not server.creates


@pytest.mark.parametrize("drive,changes", [
    ("115", {"root_folder_id": "12"}), ("115", {"page_size": 500}), ("115", {"limit_rate": True}),
    ("115", {"access_token": "wrong\nheader"}), ("115", {"refresh_token": None}),
    ("115", {"api_url_address": "https://invalid.test"}), ("quark", {"root_folder_id": 0}),
    ("quark", {"refresh_token": "raw-upstream-grant"}), ("quark", {"refresh_token": MARKER}),
    ("quark", {"access_token": ""}), ("quark", {"app_id": "x" * 129}), ("quark", {"sign_key": " %"}),
    ("quark", {"use_online_api": 1}), ("quark", {"order_by": ""}),
    ("quark", {"api_url_address": "https://invalid.test"}), ("quark", {"client_secret": "unexpected"}),
])
def test_bad_settings_fail_before_write_or_adoption(server, drive, changes):
    driver, grant = DRIVES[drive]
    invalid = {**grant, **changes}
    reject(mount(drive, invalid), 422)
    assert not server.calls
    server.mounts = [storage(mount_path=drive_path(drive), driver=driver,
                             addition=json.dumps(invalid), remark=MARKER)]
    reject(mount(drive), 409)
    assert not server.creates


@pytest.mark.parametrize("drive,path,marker", [
    ("quark", drive_path("quark"), "cinema_" + "z" * 42), ("quark", drive_path("quark"), None),
    ("115", drive_path("quark"), MARKER), ("115", "/cinema-115-0123ABCDEF", MARKER),
    ("115", drive_path("115") + "/", MARKER), ("115", None, MARKER), ("baidu", PATH, MARKER),
])
def test_invalid_mount_identifiers_never_sent(server, drive, path, marker):
    reject(service.ensure_drive_mount(ADMIN, drive, path, marker), 422)
    assert not server.calls


@pytest.mark.parametrize("token", ["", None, "untrusted\r\nheader"])
def test_invalid_admin_session_never_sent(server, token):
    reject(service.ensure_drive_mount(token, "115", drive_path("115"), MARKER, OPEN_115), 422)
    assert not server.calls


def test_recheck_after_create_verifies_the_surviving_marker(server, monkeypatch):
    original = service.oplist._call

    async def replace(path, *args, **kwargs):
        response = await original(path, *args, **kwargs)
        if path == "admin/storage/create":
            server.mounts[0]["remark"] = "cinema_" + "z" * 43
        return response

    monkeypatch.setattr(service.oplist, "_call", replace)
    reject(mount("quark", QUARK), 409)
    assert len(server.creates) == 1


@pytest.mark.parametrize("drive", DRIVES)
def test_creation_and_restart_require_a_safe_openlist(server, drive):
    server.users.append({"role": 0, "disabled": False, "base_path": "/"})
    reject(mount(drive, DRIVES[drive][1]), 422)
    reject(mount(drive), 422)
    assert server.calls == ["admin/user/list", "admin/user/list"]


def local(cookie=LOCAL_COOKIE, *, allow_create=True, uid=LOCAL_UID):
    return service.ensure_local_quark(ADMIN, LOCAL_PATH, MARKER, cookie,
                                      allow_create=allow_create, expected_uid=uid)


@pytest.mark.parametrize("value", [
    "", "no-uid=1", "__uid=", "__uid=a", "__uid=a;__uid=a", "__uid=a; __UID=b", "__uid=a;__uid =b",
    "__uid=a\r\nFoo:x", "__uid=a; key=value\n", "__uid=含空格", "__uid=" + "a" * 257,
    "__uid=x; unsafe=one,two", "__uid=x; k=v; k=v2", "__uid=x; bad", "__uid=a; k=" + "b" * 16384,
])
def test_local_quark_rejects_ambiguous_headers_before_openlist(server, value):
    reject(local(value), 422)
    assert not server.calls


@pytest.mark.parametrize(("path", "marker", "create"), [
    ("/", MARKER, True), (drive_path("quark"), MARKER, True), (LOCAL_PATH + "/other", MARKER, True),
    (LOCAL_PATH, "", True), (LOCAL_PATH, MARKER, 1),
])
def test_local_quark_mount_names_are_distinct(server, path, marker, create):
    reject(service.ensure_local_quark(ADMIN, path, marker, LOCAL_COOKIE, allow_create=create), 422)
    assert not server.calls


def test_local_quark_reconciles_new_and_renewed_sessions_without_leaking_or_replaying(server):
    assert service.quark_uid(LOCAL_COOKIE) == LOCAL_UID
    server.fail = "create-and-read-lost"

    async def run():
        await asyncio.gather(local(), local())
        server.mounts[0].update(enable_sign=True, order=9, status="previous login expired")
        server.fail = "update-lost"
        await asyncio.gather(local(NEW_COOKIE, allow_create=False), local(NEW_COOKIE))
        await local(None, allow_create=False)

    asyncio.run(run())
    create, = server.creates
    update, = server.updates
    for row, cookie in ((create, LOCAL_COOKIE), (update, NEW_COOKIE)):
        assert row["driver"] == "Quark" and row["mount_path"] == LOCAL_PATH and row["remark"] == MARKER
        assert row["webdav_policy"] == "native_proxy" and row["web_proxy"] and row["disable_index"]
        assert not row.get("down_proxy_url") and not row.get("disable_proxy_sign")
        assert json.loads(row["addition"]) == {
            "root_folder_id": "0", "order_by": "none", "order_direction": "asc", "cookie": cookie,
            "use_transcoding_address": False, "only_list_video_file": False, "AdditionVersion": 2,
        }
    assert update["enable_sign"] is True and update["order"] == 9
    assert len(server.mounts) == 1 and "rotated" in server.mounts[0]["addition"]
    assert server.calls[-2:] == ["admin/user/list", "admin/storage/list"]


def test_local_quark_cannot_recreate_a_removed_mount_or_accept_a_stale_login(server):
    reject(local(None), 410)
    reject(local(allow_create=False), 410)
    assert not server.creates
    asyncio.run(local())
    server.fail = "update-unconfirmed"
    reject(local(NEW_COOKIE), 503)
    assert len(server.updates) == 1
    assert json.loads(server.mounts[0]["addition"])["cookie"] == LOCAL_COOKIE


def test_local_quark_can_renew_the_only_session_cookie(server):
    cookie = f"__uid={LOCAL_UID}; __puus=old"
    fresh = cookie.replace("old", "original")
    asyncio.run(local(cookie))
    server.fail = "update-unconfirmed"
    reject(local(fresh), 503)
    server.fail = "update-lost"
    asyncio.run(local(fresh))
    asyncio.run(local(None, allow_create=False))
    assert len(server.updates) == 2 and "rotated" in server.mounts[0]["addition"]


def test_local_quark_rejects_another_account_even_if_path_and_remark_match(server):
    reject(local(uid="another"), 409)
    assert not server.calls
    asyncio.run(local())
    reject(local(NEW_COOKIE.replace(LOCAL_UID, "another"), uid=None), 409)
    reject(local(None, allow_create=False, uid="another"), 409)
    assert len(server.creates) == 1 and not server.updates


@pytest.mark.parametrize("change", [
    {"driver": "QuarkOpen"}, {"remark": ""}, {"mount_path": "/other"}, {"web_proxy": False},
    {"disabled": True}, {"disable_index": False}, {"down_proxy_url": "https://invalid.test"},
    {"webdav_policy": "302_redirect"}, {"disable_proxy_sign": True}, {"addition": "[]"},
])
def test_local_quark_never_reuses_an_untrusted_mount(server, change):
    asyncio.run(local())
    server.mounts[0].update(change)
    reject(local(NEW_COOKIE), 409)
    reject(local(None), 409)
    assert len(server.creates) == 1 and not server.updates


@pytest.mark.parametrize("change", [
    {"root_folder_id": "123"}, {"use_transcoding_address": True}, {"only_list_video_file": 0},
    {"order_direction": "desc"}, {"cookie": "private"}, {"cookie": "__uid=1;__uid=2"},
    {"AdditionVersion": 1}, {"api_url_address": "https://invalid.test"},
])
def test_local_quark_rejects_altered_settings_and_ambiguous_accounts(server, change):
    asyncio.run(local())
    row, = server.mounts
    row["addition"] = json.dumps({**json.loads(row["addition"]), **change})
    reject(local(NEW_COOKIE), 409)
    reject(local(None), 409)
    assert not server.updates


@pytest.mark.parametrize("extra", ["/nested", ".balance2", ""])
def test_local_quark_rejects_ambiguous_mount_and_update_targets(server, extra):
    asyncio.run(local())
    server.mounts.append(storage(mount_path=LOCAL_PATH + extra, id=18))
    reject(local(NEW_COOKIE), 409)
    server.mounts[1] = storage(id=17)
    reject(local(NEW_COOKIE), 409)
    server.mounts[0]["id"] = True
    reject(local(NEW_COOKIE), 409)
    assert not server.updates


def test_local_quark_rechecks_permissions_before_create_resume_and_update(server):
    guest = {"role": 1, "disabled": False, "base_path": "/"}
    server.users.append(guest)
    reject(local(), 422)
    assert not server.creates
    server.users.remove(guest)
    asyncio.run(local())
    server.users.append(guest)
    reject(local(None), 422)
    reject(local(NEW_COOKIE), 422)
    assert not server.updates
