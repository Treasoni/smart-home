"""Exercise the actual worker code against disposable data, never a Docker daemon."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from app import database, fnos_jobs, fnos_library_scan, fnos_official, fnos_skill_worker, ha_store
from app.setup_store import SetupStore
from deploy import init, media_guard as guard
from deploy.updater import snapshot


IMAGE = "sha256:" + "c" * 64
VOLUMES = {name: "active_2_" + name for name in (*guard._DATA, "hub_bridge")}
RECOVERY = {name: "recovery_5_" + name for name in guard._DATA}


@pytest.fixture
def installation(tmp_path, monkeypatch):
    for name in (*VOLUMES.values(), *RECOVERY.values()):
        (tmp_path / name).mkdir(mode=0o700)
    hub, tls, wall, setup = (tmp_path / VOLUMES[key] for key in guard._DATA)
    host = init.prepare_lan_host(hub, tls)
    fingerprint = init.prepare_auto_tls("home", tls, tmp_path / "unused", setup, host)
    (setup / "tls.sha256").write_text(fingerprint)
    home = hub / "smart-home.sqlite3"
    database.initialize(home)
    with database.connect(home) as db:
        db.execute("INSERT INTO users VALUES('a','owner','owner','password-hash','admin',1)")
        db.execute("INSERT INTO users VALUES('b','child','child','child-hash','member',1)")
        db.execute("INSERT INTO rooms VALUES(1,'room','living room','test',17)")
        db.execute("INSERT INTO room_permissions VALUES('b','room','control')")
        db.execute("INSERT INTO user_cinema_access VALUES('b')")
        db.execute("INSERT INTO room_bindings VALUES('item','device','lamp','light','room')")
        db.execute("INSERT INTO floor_rooms VALUES('room',0,'{}','ground')")
        db.execute("UPDATE ha_connection SET url='home',encrypted_token=?",
                   (ha_store.encrypt(home, 'home', 'demo-token'),))
    for variable in ("CINEMA_SETUP", "SMART_HOME_BOX", "SMART_HOME_COMBINED", "SMART_HOME_UPDATES"):
        monkeypatch.setenv(variable, "1")
    monkeypatch.setenv("CINEMA_SETUP_DIR", str(setup))
    store = SetupStore(wall / "fnos.sqlite3")
    fnos_official.Official(store)
    fnos_jobs.Jobs(store)
    fnos_library_scan.initialize(store)
    fnos_skill_worker.Journal(store)
    return home, store


@pytest.fixture(autouse=True)
def isolated_worker(tmp_path, monkeypatch):
    product = tmp_path / "product"
    product.write_text("wall")
    processes = []
    original = subprocess.run

    def fake_run(cmd, *, stdin, stdout, stderr, timeout):
        assert cmd[:2] == ["docker", "run"]
        assert {"--pull=never", "--read-only", "--log-driver=none", "--cap-drop=ALL",
                "--network=none", "--security-opt=no-new-privileges"} <= set(cmd)
        assert cmd.count("--mount") == len(guard._DATA) and "docker.sock" not in " ".join(cmd[:cmd.index("-IB")])
        assert cmd[cmd.index("-IB") - 1] == IMAGE
        index = cmd.index("-c")
        action = cmd[index + 2]
        processes.append(action)
        writable = action == "restore"
        assert ("--cap-add=CHOWN" in cmd) == ("--cap-add=FOWNER" in cmd) == ("-i" in cmd) == writable
        roots = {}
        for i, option in enumerate(cmd):
            if option != "--mount":
                continue
            mount = cmd[i + 1].split(",")
            assert mount[0] == "type=volume" and "volume-nocopy" in mount
            assert ("readonly" in mount) != writable
            key = mount[2].removeprefix("target=/snapshot/")
            name = mount[1].removeprefix("source=")
            assert key in guard._DATA and name in (VOLUMES[key], RECOVERY[key])
            if writable:
                assert name == RECOVERY[key]
            roots[key] = str(tmp_path / name)
        program = (cmd[index + 1].replace('Path("/opt/product/product")', f'Path({str(product)!r})')
                   .replace('Path("/snapshot") / k', f"Path({roots!r}[k])"))
        return original([sys.executable, "-IB", "-c", program, *cmd[index + 2:]],
                        stdin=stdin, stdout=stdout, stderr=stderr, timeout=10)

    monkeypatch.setattr(guard.subprocess, "run", fake_run)
    return processes


def configure(store):
    with database.connect(store.database) as db:
        db.execute("INSERT INTO cinema_admin VALUES(1,'salt','verifier',0,?)",
                   (store.box.encrypt(b'{"preference":"private"}'),))
        db.execute("UPDATE fn_official SET profile=?", (store.box.encrypt(b'{"origin":"private"}'),))
    (store.database.parent / ".cinema-claimed").write_text("1")


@pytest.mark.parametrize("claimed", [True, False])
def test_round_trip(tmp_path, installation, isolated_worker, claimed):
    _, store = installation
    if claimed:
        configure(store)
    folder = tmp_path / "backup"
    manifest = snapshot.capture(VOLUMES, IMAGE, folder, claimed=False)
    assert manifest["claimed"] is claimed
    assert not any(value in json.dumps(manifest) for value in ("password-hash", "living room", "demo-token", "private"))
    assert manifest["size"] == (folder / "volumes.tar").stat().st_size
    if os.name == "posix":
        assert not (folder / "volumes.tar").stat().st_mode & 0o077
    snapshot.verify(VOLUMES, IMAGE, manifest)
    snapshot.restore(RECOVERY, IMAGE, folder, json.loads(json.dumps(manifest)))
    assert isolated_worker == ["snapshot", "verify", "restore", "verify"]
    tls = tmp_path / RECOVERY["hub_tls"]
    assert os.readlink(tls / ".active") == ".cert-a"
    assert os.readlink(tls / "server.key") == ".active/server.key"
    assert (tls / "server.key").read_bytes() == (tmp_path / VOLUMES["hub_tls"] / "server.key").read_bytes()
    assert (tmp_path / RECOVERY["cinema_data"] / ".cinema-claimed").exists() is claimed
    assert (tmp_path / RECOVERY["cinema_setup"] / "settings.key").stat().st_mode & 0o777 == 0o600
    with pytest.raises(RuntimeError):
        snapshot.restore(RECOVERY, IMAGE, folder, manifest)
    with pytest.raises(RuntimeError, match="空目录"):
        snapshot.capture(VOLUMES, IMAGE, folder, claimed=claimed)


@pytest.mark.parametrize("marker", [True, False])
def test_missing_cinema_admin_rejected_by_marker_or_recorded_state(tmp_path, installation, marker):
    _, store = installation
    if marker:
        (store.database.parent / ".cinema-claimed").write_text("1")
    with pytest.raises(RuntimeError):
        snapshot.capture(VOLUMES, IMAGE, tmp_path / "backup", claimed=not marker)
    assert not (tmp_path / "backup" / "volumes.tar").exists()


@pytest.mark.parametrize("sql", [
    "UPDATE users SET password_hash='changed' WHERE role='member'",
    "DELETE FROM user_cinema_access",
    "UPDATE room_permissions SET access='view'",
    "DELETE FROM room_bindings",
    "UPDATE floor_rooms SET layout='changed'",
    "UPDATE rooms SET name='other'",
])
def test_verify_detects_edits_in_live_wal_ignores_new_columns(tmp_path, installation, sql):
    home, _ = installation
    manifest = snapshot.capture(VOLUMES, IMAGE, tmp_path / "backup", claimed=False)
    with closing(sqlite3.connect(home, isolation_level=None)) as db:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        db.execute("ALTER TABLE rooms ADD COLUMN extra TEXT")
        db.execute("UPDATE ha_connection SET status='offline'")
        snapshot.verify(VOLUMES, IMAGE, manifest)
        db.execute(sql)
        with pytest.raises(RuntimeError, match="不一致"):
            snapshot.verify(VOLUMES, IMAGE, manifest)


def test_cinema_auth_changed_after_upgrade(tmp_path, installation):
    _, store = installation
    configure(store)
    manifest = snapshot.capture(VOLUMES, IMAGE, tmp_path / "backup", claimed=True)
    with database.connect(store.database) as db:
        db.execute("UPDATE cinema_admin SET preferences=?", (store.box.encrypt(b"{}"),))
    with pytest.raises(RuntimeError, match="不一致"):
        snapshot.verify(VOLUMES, IMAGE, manifest)


def test_detects_archive_damage_before_mounting_recovery_volumes(tmp_path, installation, isolated_worker):
    folder = tmp_path / "backup"
    manifest = snapshot.capture(VOLUMES, IMAGE, folder, claimed=False)
    with (folder / "volumes.tar").open("r+b") as f:
        f.seek(1234)
        f.write(b"bad")
    with pytest.raises(RuntimeError, match="未写入"):
        snapshot.restore(RECOVERY, IMAGE, folder, manifest)
    assert isolated_worker == ["snapshot"]
    assert all(not any((tmp_path / volume).iterdir()) for volume in RECOVERY.values())


@pytest.mark.parametrize("source,image", [
    (VOLUMES, "latest"), ({}, IMAGE),
    ({**VOLUMES, "hub_data": "abc,target=/etc"}, IMAGE),
    ({**VOLUMES, "hub_data": VOLUMES["cinema_data"]}, IMAGE),
])
def test_rejects_invalid_worker_arguments(tmp_path, isolated_worker, source, image):
    with pytest.raises(RuntimeError):
        snapshot.capture(source, image, tmp_path / "backup", claimed=False)
    assert not isolated_worker
