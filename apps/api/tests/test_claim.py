"""Possession of a single installation's card gates managed first setup."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
import subprocess
import sys

import pytest

from app import claim
from app.database import connect

LAN = "https://192.168.50.2:8443"
MOVED = "https://10.2.3.4:8443"
SESSION = "/api/auth/session"
SETUP = "/api/auth/setup"


@pytest.fixture
def managed(monkeypatch, tmp_path):
    ready = tmp_path / "ready"
    ready.touch()
    monkeypatch.setattr("app.maintenance.READY", ready)
    for name in ("SMART_HOME_BOX", "SMART_HOME_COMBINED", "SMART_HOME_AUTO_LAN", "SMART_HOME_UPDATES"):
        monkeypatch.setenv(name, "1")
    monkeypatch.setenv("SMART_HOME_LAN_HOST", "smart-home-a1b2c3d4.local")
    return ready


def at(browser, url=LAN):
    client = browser(url)
    client.headers.update({"origin": url, "x-forwarded-proto": "https"})
    return client


def card(action="issue", *, fail=False):
    process = subprocess.run([sys.executable, "-m", "app.claim", action, "--html"],
                             cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True)
    if fail:
        assert process.returncode and not process.stdout
        return process.stderr
    assert process.returncode == 0, process.stderr
    assert "data:image/png;base64," in process.stdout and "://" not in process.stdout
    device, code = re.findall(r"<code>([A-Z2-9-]+)</code>", process.stdout)
    return device.replace("-", ""), code


def test_local_card_and_first_session(managed, browser, database, owner):
    with at(browser) as client:
        before = client.get(SESSION)
        assert before.json()["setup_required"]
        assert client.post(SETUP, json=owner).status_code == 403
        device, code = card()
        assert before.json()["claim"] == {"device_id": device, "issued": False}
        state = client.get(SESSION)
        assert state.json()["claim"] == {"device_id": device, "issued": True}
        assert "no-store" in state.headers["cache-control"]
        assert code not in state.text and code.replace("-", "").encode() not in database.read_bytes()
        assert "补发" in card(fail=True)
        data = {**owner, "claim_code": code.lower()}
        result = client.post(SETUP, json=data)
        assert result.status_code == 201 and result.json()["role"] == "admin"
        assert code.lower() not in result.text
        assert "claim" not in client.get(SESSION).json()
        assert client.post(SETUP, json=data).status_code == 409
        assert client.post("/api/auth/login", json=data).status_code == 422
        assert "已认领" in card("replace", fail=True)
        assert (database.parent / ".hub-claimed").is_file()
    with at(browser, MOVED) as client:
        assert not client.get(SESSION).json()["setup_required"]
        assert client.post("/api/auth/login", json=owner).status_code == 200


def test_claim_attempts_throttled_across_restarts(managed, browser, database, owner, monkeypatch):
    with at(browser) as client:
        _, code = claim.issue(database)
        for _ in range(5):
            error = client.post(SETUP, json={**owner, "claim_code": "not-the-code"})
            assert error.status_code == 403 and "not-the-code" not in error.text
    with at(browser, MOVED) as client:
        result = client.post(SETUP, json={**owner, "claim_code": code})
        assert result.status_code == 429 and 0 < int(result.headers["retry-after"]) <= 60
        now = claim.time.time()
        monkeypatch.setattr(claim.time, "time", lambda: now + 61)
        assert client.post(SETUP, json={**owner, "claim_code": code}).status_code == 201


def test_replacement_and_concurrent_owners(managed, browser, database, owner):
    with at(browser) as first, at(browser, MOVED) as second:
        device, expired = claim.issue(database)
        same, code = claim.issue(database, replace=True)
        assert same == device and code != expired
        assert first.post(SETUP, json={**owner, "claim_code": expired}).status_code == 403
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda client: client.post(SETUP, json={**owner, "claim_code": code}),
                                    [first, second]))
        assert sorted(r.status_code for r in results) == [201, 409]
        with connect(database) as db:
            assert db.execute("SELECT count(*) FROM users").fetchone()[0] == 1
            assert tuple(db.execute("SELECT device_id, claimed, digest FROM home_identity").fetchone()) == (
                device, 1, None)
            assert db.execute("SELECT count(*) FROM sessions").fetchone()[0] == 1


def test_cards_are_local_only_and_unique(managed, browser, database, owner, tmp_path, monkeypatch):
    domain = "family.example.com"
    bound = tmp_path / "bound"
    bound.write_text(domain + "\n")
    monkeypatch.setenv("SMART_HOME_PUBLIC_HOST_FILE", str(bound))
    with at(browser, "https://" + domain) as remote:
        remote.headers["X-Smart-Home-Public"] = "1"
        device, code = claim.issue(database)
        assert remote.get(SESSION).json() == {"setup_required": False, "box": True, "user": None, "remote": True}
        assert remote.post(SETUP, json={**owner, "claim_code": code}).status_code == 403
    monkeypatch.setenv("SMART_HOME_DB", str(tmp_path / "other" / "home.sqlite3"))
    with at(browser) as other:
        other_id, other_code = claim.issue(other.app.state.db_path)
        assert other_id != device and other_code != code
        for value in (code, "F" + "A"*26, "S" + "A"*26):
            assert other.post(SETUP, json={**owner, "claim_code": value}).status_code == 403
        assert other.post(SETUP, json={**owner, "claim_code": other_code}).status_code == 201


def test_failed_account_creation_does_not_burn_card(managed, browser, database, owner):
    with at(browser) as client:
        _, code = claim.issue(database)
        data = {**owner, "claim_code": code}
        assert client.post(SETUP, json={**data, "password": "short"}).status_code == 422
        with connect(database) as db:
            db.execute("""CREATE TRIGGER interrupted BEFORE INSERT ON sessions
                          BEGIN SELECT RAISE(ABORT, 'test interruption'); END""")
        assert client.post(SETUP, json=data).status_code == 503
        assert not (database.parent / ".hub-claimed").exists()
        with connect(database) as db:
            db.execute("DROP TRIGGER interrupted")
        assert client.post(SETUP, json=data).status_code == 201


def test_existing_admin_keeps_access_and_lost_admin_fails_closed(managed, browser, database, owner, monkeypatch):
    monkeypatch.delenv("SMART_HOME_UPDATES")
    with at(browser) as old:
        assert old.post(SETUP, json=owner).status_code == 201
    monkeypatch.setenv("SMART_HOME_UPDATES", "1")
    with at(browser) as updated:
        assert not updated.get(SESSION).json()["setup_required"]
        assert updated.post("/api/auth/login", json=owner).status_code == 200
        with pytest.raises(ValueError, match="已认领"):
            claim.issue(database)
    marker = database.parent / ".hub-claimed"
    marker.unlink()
    with at(browser) as again:
        assert marker.exists() and not again.get(SESSION).json()["setup_required"]
    with connect(database) as db:
        db.execute("DELETE FROM users")
    marker.unlink()
    monkeypatch.delenv("SMART_HOME_UPDATES")
    with pytest.raises(RuntimeError, match="中枢管理员记录缺失"), at(browser):
        pytest.fail("A missing marker or changed environment cannot reopen first setup")


def test_failed_commit_leaves_card_usable_after_restart(managed, browser, database, owner):
    with at(browser) as client:
        _, code = claim.issue(database)
        with connect(database) as db:
            db.executescript("""
                CREATE TABLE deferred_check (user_id TEXT REFERENCES users(id) DEFERRABLE INITIALLY DEFERRED);
                CREATE TRIGGER fail_commit AFTER INSERT ON sessions
                BEGIN INSERT INTO deferred_check VALUES ('nonexistent'); END;
            """)
        assert client.post(SETUP, json={**owner, "claim_code": code}).status_code == 503
        assert not (database.parent / ".hub-claimed").exists()
        with connect(database) as db:
            db.execute("DROP TRIGGER fail_commit")
    with at(browser) as again:
        assert again.post(SETUP, json={**owner, "claim_code": code}).status_code == 201
