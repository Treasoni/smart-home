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


def storage(**changes):
    return {
        "mount_path": PATH, "driver": "BaiduNetdisk", "status": "work", "disabled": False,
        "web_proxy": True, "webdav_policy": "native_proxy", "disable_index": True,
        "addition": json.dumps(GRANT), **changes,
    }


@pytest.fixture(autouse=True)
def server(monkeypatch):
    state = SimpleNamespace(admin=None, calls=[], setup=[], mounts=[], creates=[], before_setup=None,
                            fail=None, starting=0, users=[{"disabled": False, "role": 2, "base_path": "/"}])
    monkeypatch.setattr(service, "_DELAYS", (0, 0, 0))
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
                state.mounts.append({**body, "status": "work", "disabled": False})
            if state.fail in ("create-lost", "create-unconfirmed", "create-and-read-lost"):
                raise httpx2.ReadTimeout("private-server-message")
            if state.fail == "create-error":
                return reply(code=500)
            return reply({"id": 17})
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
    for field in (*EXTERNAL, ADMIN, GRANT["refresh_token"], GRANT["AccessToken"], "private-server-message"):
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
