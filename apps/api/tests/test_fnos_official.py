"""Exercise the admin-only OAuth workflow using temporary CLI files, never a NAS."""
import json
from pathlib import Path

import pytest

from app import fnos_cli
from app.fnos_main import app
from test_fnos_main import CODE, CONFIG, EDIT, FAMILY, LOGIN, admin, client, home

API = "/api/admin/fnos/official"
NAS = "https://nas.test"
URL = (NAS + "/signin?client_id=fnos-cli&scope=trim.baidu_netdisk.all&code_challenge="
       + "a" * 43 + "&code_challenge_method=S256")
OTP = "723841"
EMPTY = {"available": True, "connected": False, "origin": "", "revision": 0}
CONNECTED = dict(EMPTY, connected=True, origin=NAS, revision=1)


class Cli:
    def __init__(self, root):
        self.root = root
        self.actions = []
        self.url = URL
        self.failing = ""
        self.authorized = True
        self.renew = False
        self.token = "private-access"
        self.entries = [
            {"isdir": 1, "server_filename": "电影", "path": "/电影", "fs_id": 123},
            {"isdir": 0, "server_filename": "private.mp4", "path": "/private.mp4", "fs_id": 124},
        ]

    async def run(self, directory: Path, origin, action, **kwargs):
        assert origin == NAS and directory.is_relative_to(self.root)
        assert action in {"start", "finish", "status", "quota", "folders"}
        self.actions.append(action)
        device = directory / "oauth-device-id"
        profiles = directory / "profiles"
        pending = profiles / "wall.oauth-pending.json"
        session = profiles / "wall.session.json"
        if action == "start":
            profiles.mkdir(parents=True, exist_ok=True)
            device.write_text("private-device")
            pending.write_text(json.dumps({"verifier": "private-pending"}))
            return {"authorization_url": self.url, "authorization_pending": True}
        assert device.read_text() == "private-device"
        if action == "finish":
            assert kwargs["code"] == OTP and "private-pending" in pending.read_text()
            if self.failing == "finish":
                raise fnos_cli.CliError()
            session.write_text(json.dumps({"access_token": self.token, "refresh_token": "private-refresh"}))
            return {"token_persisted": True}
        assert json.loads(session.read_text())["access_token"] == self.token
        if self.renew:
            self.renew = False
            self.token = "private-renewed"
            session.write_text(json.dumps({"access_token": self.token, "refresh_token": "private-next"}))
        if self.failing == action:
            raise fnos_cli.CliError()
        if action == "status":
            return {"authorized": self.authorized, "baiduUser": {"baidu_name": "private-account"}}
        if action == "quota":
            return {"total": 100, "used": 25, "free": 75, "expire": "private-expiry"}
        assert kwargs["path"] == "/" and kwargs["page"] == 1
        return {"list": self.entries}


@pytest.fixture
def cli(home, monkeypatch):
    root = home / "cli"
    root.mkdir(mode=0o700)
    fake = Cli(root)
    monkeypatch.setattr(fnos_cli, "ROOT", root)
    monkeypatch.setattr(fnos_cli, "available", lambda: True)
    monkeypatch.setattr(fnos_cli, "run", fake.run)
    return fake


def post(browser, endpoint, revision=0, **fields):
    response = browser.post(f"{API}/{endpoint}", json=dict(fields, revision=revision))
    assert "private" not in response.text and OTP not in response.text
    return response


def start(browser, revision=0):
    result = post(browser, "start", revision, origin=NAS)
    result.raise_for_status()
    data = result.json()
    assert set(data) == {"ticket", "expires_in", "authorization_url"}
    assert data["authorization_url"] == URL and 0 < data["expires_in"] <= 300
    return data["ticket"]


def connect(browser):
    ticket = start(browser)
    response = post(browser, "finish", ticket=ticket, code=OTP)
    response.raise_for_status()
    result = response.json()
    baidu = result.pop("baidu")
    assert result == CONNECTED and baidu.pop("message")
    assert baidu == {"state": "authorized", "total": 100, "used": 25, "free": 75}
    assert post(browser, "finish", ticket=ticket, code=OTP).status_code == 409
    return ticket


def test_reopen_renew_and_disconnect_without_changing_wall_revision(cli, home, caplog):
    with client() as owner:
        owner.post("/api/admin/claim", json={"code": CODE, **LOGIN}).raise_for_status()
        assert owner.get(API).json() == EMPTY
        ticket = connect(owner)
        assert owner.get(API).json() == CONNECTED
        assert owner.get(CONFIG).json()["revision"] == 0
        assert post(owner, "disconnect").status_code == 409
        assert post(owner, "check").status_code == 409
        cli.renew = True
        assert post(owner, "check", 1).json()["baidu"]["state"] == "authorized"
        assert cli.token == "private-renewed"
        assert owner.post(CONFIG, json=EDIT).json()["revision"] == 1
        assert owner.get(API).json() == CONNECTED
    assert not any(path.is_file() for path in cli.root.rglob("*"))
    for secret in (OTP, ticket, "private-", URL):
        assert secret not in caplog.text
        assert all(secret.encode() not in path.read_bytes() for path in home.rglob("*") if path.is_file())

    with client() as owner:
        owner.post("/api/admin/login", json=LOGIN).raise_for_status()
        assert owner.get(API).json() == CONNECTED
        assert post(owner, "check", 1).json()["baidu"]["state"] == "authorized"
        calls = len(cli.actions)
        assert post(owner, "disconnect", 1).json() == dict(EMPTY, revision=2)
        assert owner.get(CONFIG).json()["revision"] == 1
        assert post(owner, "check", 2).status_code == 409
        assert post(owner, "folders", 2, path="/", page=1).status_code == 409
        assert len(cli.actions) == calls


def test_admin_session_required_for_every_action(cli, admin):
    assert post(admin, "start", origin=NAS, token="private-token").status_code == 422
    body = {"origin": NAS, "revision": 0}
    for headers in ({"origin": "https://elsewhere.test"}, {"x-smart-home": ""}):
        assert admin.post(API + "/start", json=body, headers=headers).status_code == 403
    assert not cli.actions
    admin.post(CONFIG, json=dict(EDIT, family_enabled=True, family_password=FAMILY[1])).raise_for_status()
    ticket = start(admin)
    admin.post("/api/admin/logout", json={}).raise_for_status()
    assert admin.get(API, auth=FAMILY).status_code == 401
    for action in ("start", "finish", "check", "cancel", "disconnect", "folders"):
        assert admin.post(f"{API}/{action}", json={}, auth=FAMILY).status_code == 401
    admin.post("/api/admin/login", json=LOGIN).raise_for_status()
    assert post(admin, "finish", ticket=ticket, code=OTP).is_client_error
    assert post(admin, "cancel", ticket=ticket).is_client_error
    assert cli.actions == ["start"] and admin.get(API).json() == EMPTY


def test_cancel_and_failed_exchange_are_single_use(cli, admin):
    cancelled = start(admin)
    assert post(admin, "cancel", ticket=cancelled).json() == {"ok": True}
    assert post(admin, "finish", ticket=cancelled, code=OTP).is_client_error
    ticket = start(admin)
    cli.failing = "finish"
    assert post(admin, "finish", ticket=ticket, code=OTP).status_code == 422
    assert post(admin, "finish", ticket=ticket, code=OTP).is_client_error
    assert cli.actions == ["start", "start", "finish"]
    assert admin.get(API).json() == EMPTY
    assert not any(path.is_file() for path in cli.root.rglob("*"))


def test_session_lost_while_exchanging_does_not_commit_credentials(cli, admin, monkeypatch):
    ticket = start(admin)

    async def expire(*args, **kwargs):
        result = await cli.run(*args, **kwargs)
        app.state.setup.sessions.clear()
        return result

    monkeypatch.setattr(fnos_cli, "run", expire)
    assert post(admin, "finish", ticket=ticket, code=OTP).status_code == 401
    admin.post("/api/admin/login", json=LOGIN).raise_for_status()
    assert admin.get(API).json() == EMPTY and cli.actions == ["start", "finish"]
    assert not any(path.is_file() for path in cli.root.rglob("*"))


def test_failed_replacement_preserves_old_session_and_disconnect_revokes_pending(cli, admin):
    connect(admin)
    cli.failing = "finish"
    ticket = start(admin, 1)
    assert post(admin, "finish", 1, ticket=ticket, code=OTP).status_code == 422
    assert admin.get(API).json() == CONNECTED
    assert post(admin, "check", 1).json()["baidu"]["state"] == "authorized"
    pending = start(admin, 1)
    assert post(admin, "disconnect", 1).json() == dict(EMPTY, revision=2)
    assert post(admin, "finish", 2, ticket=pending, code=OTP).status_code == 409
    assert cli.actions[-1] == "start"


def test_expired_and_altered_tickets_are_rejected_before_exchanging_code(cli, admin):
    ticket = start(admin)
    wrong = ("0" if ticket[0] != "0" else "1") + ticket[1:]
    assert post(admin, "finish", ticket=wrong, code=OTP).status_code == 409
    assert post(admin, "finish", ticket=ticket, code=OTP, origin=NAS).status_code == 422
    assert post(admin, "finish", ticket=ticket, code=OTP, revision=1).status_code == 409
    pending = app.state.official.pending
    owner, _, origin, files = pending[ticket]
    pending[ticket] = owner, 0, origin, files
    assert post(admin, "finish", ticket=ticket, code=OTP).status_code == 409
    assert cli.actions == ["start"] and admin.get(API).json() == EMPTY


def test_no_cli_fallback_or_untrusted_endpoint(cli, admin, monkeypatch):
    for origin in ("http://nas.test", "https://user:private@nas.test", NAS + "/folder",
                   NAS + "?code=private", NAS + "#private"):
        assert post(admin, "start", origin=origin).is_client_error
    monkeypatch.setattr(fnos_cli, "available", lambda: False)
    assert admin.get(API).json() == dict(EMPTY, available=False)
    assert post(admin, "start", origin=NAS).status_code == 503
    assert not cli.actions


@pytest.mark.parametrize("url", [URL.replace(NAS, "https://elsewhere.test"),
                                 URL.replace("trim.baidu_netdisk.all", "trim.docker.all"),
                                 URL + "&scope=trim.docker.all", URL + "&redirect_uri=https://other.test",
                                 URL.replace("S256", "plain")])
def test_refuse_changed_oauth_destination_or_scope(cli, admin, url):
    cli.url = url
    result = post(admin, "start", origin=NAS)
    assert result.status_code == 422 and url not in result.text
    assert cli.actions == ["start"] and admin.get(API).json() == EMPTY


def test_folders_returns_only_directories_and_never_runs_an_arbitrary_command(cli, admin):
    connect(admin)
    before = len(cli.actions)
    for invalid in ({"path": "../"}, {"path": "/a/../b"}, {"path": "//other"}, {"path": "/a\nb"},
                    {"path": "/a\\b"}, {"page": 0}, {"page": True}, {"action": "rm"}, {"yes": True}):
        assert post(admin, "folders", 1, **({"path": "/", "page": 1} | invalid)).is_client_error
    assert len(cli.actions) == before
    result = post(admin, "folders", 1, path="/", page=1)
    assert result.json() == {"folders": [{"name": "电影", "path": "/电影"}], "more": False}
    assert cli.actions[-1] == "folders"
    cli.entries.extend([cli.entries[1]] * (fnos_cli.PAGE - 2))
    assert post(admin, "folders", 1, path="/", page=1).json()["more"]
    cli.entries = [{"isdir": 1, "path": "/other/private", "server_filename": "private"}]
    assert post(admin, "folders", 1, path="/", page=1).status_code == 422
    cli.failing = "folders"
    cli.renew = True
    assert post(admin, "folders", 1, path="/", page=1).status_code == 422
    # A failed directory lookup may already have rotated the CLI session.
    assert post(admin, "check", 1).json()["baidu"]["state"] == "authorized"


def test_no_quota_probe_or_false_authorization_after_denial(cli, admin):
    connect(admin)
    cli.authorized = False
    response = post(admin, "check", 1).json()
    assert response["connected"] and response["baidu"]["state"] == "unavailable"
    assert cli.actions[-1] == "status" and "total" not in response["baidu"]
    cli.failing = "status"
    assert post(admin, "check", 1).json()["baidu"]["state"] == "unknown"
    cli.failing = "quota"
    cli.authorized = True
    partial = post(admin, "check", 1).json()["baidu"]
    assert partial["state"] == "authorized" and "free" not in partial
    assert admin.get(API).json() == CONNECTED


def test_only_https_oauth_and_read_subcommands_are_permitted(monkeypatch):
    binary = "/opt/fnos-cli"
    monkeypatch.setenv("FNOS_CLI_BIN", binary)
    prefix = [binary, "--profile", "wall", "--host", "nas.test", "--port", "443", "--scheme", "https"]
    for action in ("status", "quota"):
        assert fnos_cli._args(NAS, action) == [*prefix, "baidu-netdisk", action]
    assert fnos_cli._args(NAS, "folders", path="/家庭 电影", page=2) == [
        *prefix, "baidu-netdisk", "ls", "/家庭 电影", "--order", "name", "--ascending",
        "--page", "2", "--limit", "80",
    ]
    for action in ("share-save", "rm", "upload", "logout", "raw", "--yes"):
        with pytest.raises(fnos_cli.CliError):
            fnos_cli._args(NAS, action)
    for invalid in ("--yes", "bad\ncode", "", "https://nas.test/signin"):
        with pytest.raises(fnos_cli.CliError):
            fnos_cli._args(NAS, "finish", code=invalid)


def test_json_envelopes_never_hide_errors():
    assert fnos_cli.payload(b'{"authorized":true}') == {"authorized": True}
    assert fnos_cli.payload(b'{"result":"succ","data":{"code":0,"list":[]}}') == {"code": 0, "list": []}
    for raw in (b'[]', b'{"status":403,"authorized":true}', b'{"authorized":true,"total":NaN}',
                b'{"authorized":false,"authorized":true}', b'{"code":401,"data":{"authorized":true}}',
                b'{"data":{"errno":-6}}', b'{"code":false}', b'{"result":"fail"}', b'{"ok":false}'):
        with pytest.raises(fnos_cli.CliError):
            fnos_cli.payload(raw)


def test_cli_snapshot_rejects_links_and_parent_paths(tmp_path):
    outside = tmp_path / "outside"
    outside.write_text("private-token")
    folder = tmp_path / "workspace"
    folder.mkdir()
    link = folder / "session"
    link.symlink_to(outside)
    with pytest.raises(fnos_cli.CliError):
        fnos_cli.capture(folder)
    with pytest.raises(fnos_cli.CliError):
        fnos_cli.restore(folder, {"../outside": ""})
    assert outside.read_text() == "private-token"
