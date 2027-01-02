"""Exercise the actual worker code against disposable data, never a Docker daemon."""
from contextlib import closing
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tarfile

import pytest

from app import database, fnos_jobs, fnos_library_scan, fnos_official, fnos_skill_worker, ha_store
from app.setup_store import SetupStore
from deploy import init, media_guard as guard
from deploy.updater import snapshot


IMAGE = "sha256:" + "c" * 64
VOLUMES = {name: "active_2_" + name for name in (*guard._DATA, "hub_bridge")}
RECOVERY = {name: "recovery_5_" + name for name in guard._DATA}
WITH_LIBRETV = {**VOLUMES, "libretv_auth": "active_2_libretv_auth"}
RECOVERY_WITH_LIBRETV = {**RECOVERY, "libretv_auth": "recovery_5_libretv_auth"}
TEST_OWNER = (os.getuid(), os.getgid())


@pytest.fixture
def installation(tmp_path, monkeypatch):
    for name in (*WITH_LIBRETV.values(), *RECOVERY_WITH_LIBRETV.values()):
        (tmp_path / name).mkdir(mode=0o700)
    (tmp_path / WITH_LIBRETV["libretv_auth"]).chmod(0o750)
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
        bundled = cmd[-1] == "--libretv-auth"
        assert cmd.count("--mount") == len(guard._DATA) + bundled
        assert "docker.sock" not in " ".join(cmd[:cmd.index("-IB")])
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
            assert key in (*guard._DATA, "libretv_auth") and name in (WITH_LIBRETV[key], RECOVERY_WITH_LIBRETV[key])
            if writable:
                assert name == RECOVERY_WITH_LIBRETV[key]
            roots[key] = str(tmp_path / name)
        program = (cmd[index + 1].replace('Path("/opt/product/product")', f'Path({str(product)!r})')
                   .replace('Path("/snapshot") / k', f"Path({roots!r}[k])")
                   .replace('_LIBRETV_OWNER = (10001, 10001)', f'_LIBRETV_OWNER = {TEST_OWNER!r}'))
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


def save_playback_password(root, password="独立观看密码 fixture 123"):
    file = root / "password.json"
    file.write_text(json.dumps({"password": password}, ensure_ascii=False), encoding="utf-8")
    file.chmod(0o640)
    return file


@pytest.mark.parametrize("configured", [True, False])
def test_libretv_snapshot_round_trip_and_verify(tmp_path, installation, configured):
    auth = tmp_path / WITH_LIBRETV["libretv_auth"]
    file = save_playback_password(auth) if configured else auth / "password.json"
    content = file.read_bytes() if configured else None
    folder = tmp_path / "backup"
    state = snapshot.capture(WITH_LIBRETV, IMAGE, folder, claimed=False)
    assert state["schema"] == 2 and "fixture" not in json.dumps(state)
    with tarfile.open(folder / "volumes.tar") as archive:
        assert archive.getmember("libretv_auth").mode == 0o750
        assert ("libretv_auth/password.json" in archive.getnames()) is configured
        assert "fixture" not in str(archive.pax_headers)
    snapshot.verify(WITH_LIBRETV, IMAGE, state)
    snapshot.restore(RECOVERY_WITH_LIBRETV, IMAGE, folder, state)
    recovered = tmp_path / RECOVERY_WITH_LIBRETV["libretv_auth"]
    assert recovered.stat().st_mode & 0o777 == 0o750
    assert (recovered / "password.json").exists() is configured
    if configured:
        copied = recovered / "password.json"
        assert copied.read_bytes() == content
        assert copied.stat().st_mode & 0o777 == 0o640
        assert (copied.stat().st_uid, copied.stat().st_gid) == TEST_OWNER
        save_playback_password(auth, "replacement password fixture")
        with pytest.raises(RuntimeError, match="不一致"):
            snapshot.verify(WITH_LIBRETV, IMAGE, state)
        file.unlink()
    else:
        save_playback_password(auth)
    with pytest.raises(RuntimeError, match="不一致"):
        snapshot.verify(WITH_LIBRETV, IMAGE, state)
    with pytest.raises(RuntimeError, match="LibreTV"):
        snapshot.verify(VOLUMES, IMAGE, state)
    with pytest.raises(RuntimeError, match="卷清单"):
        snapshot.restore(RECOVERY, IMAGE, folder, state)


def test_legacy_backup_verifies_only_with_empty_libretv_volume(tmp_path, installation, isolated_worker):
    folder = tmp_path / "backup"
    old = snapshot.capture(VOLUMES, IMAGE, folder, claimed=False)
    assert old["schema"] == 1
    snapshot.verify(WITH_LIBRETV, IMAGE, old)
    assert isolated_worker == ["snapshot", "verify-legacy"]
    auth = tmp_path / WITH_LIBRETV["libretv_auth"]
    auth.chmod(0o700)
    with pytest.raises(RuntimeError):
        snapshot.verify(WITH_LIBRETV, IMAGE, old)
    auth.chmod(0o750)
    save_playback_password(auth)
    with pytest.raises(RuntimeError):
        snapshot.verify(WITH_LIBRETV, IMAGE, old)
    with pytest.raises(RuntimeError, match="卷清单"):
        snapshot.restore(RECOVERY_WITH_LIBRETV, IMAGE, folder, old)


@pytest.mark.parametrize("fault", ["json", "mode", "symlink", "hardlink", "unrelated"])
def test_archive_rejects_invalid_libretv_file(tmp_path, installation, fault):
    auth = tmp_path / WITH_LIBRETV["libretv_auth"]
    file = save_playback_password(auth)
    if fault == "json":
        file.write_text('{"password":"fixture"}')
    elif fault == "mode":
        file.chmod(0o644)
    elif fault == "symlink":
        file.unlink()
        file.symlink_to(tmp_path / VOLUMES["hub_data"] / "smart-home.sqlite3")
    elif fault == "hardlink":
        os.link(file, tmp_path / "duplicate")
    else:
        (auth / "another").touch()
    folder = tmp_path / "backup"
    with pytest.raises(RuntimeError) as exc:
        snapshot.capture(WITH_LIBRETV, IMAGE, folder, claimed=False)
    assert "fixture" not in str(exc.value)
    assert not (folder / "volumes.tar").exists()


@pytest.mark.parametrize(("path", "mode", "data"), [
    ("password.json", 0o644, b'{"password":"valid password fixture"}'),
    ("password.json", 0o640, b'{"password":"short"}'),
    ("unexpected", 0o640, b'{"password":"valid password fixture"}'),
    ("password.json/nested", 0o640, b"a" * 5000),
])
def test_libretv_restore_rejects_invalid_archived_entry(tmp_path, monkeypatch, path, mode, data):
    monkeypatch.setattr(guard, "_LIBRETV_OWNER", TEST_OWNER)
    target = tmp_path / "auth"
    target.mkdir()
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as archive:
        root = tarfile.TarInfo("libretv_auth")
        root.type, root.uid, root.gid, root.mode = tarfile.DIRTYPE, *TEST_OWNER, 0o750
        archive.addfile(root)
        file = tarfile.TarInfo("libretv_auth/" + path)
        file.uid, file.gid, file.mode, file.size = *TEST_OWNER, mode, len(data)
        archive.addfile(file, io.BytesIO(data))
    stream.seek(0)
    with pytest.raises(RuntimeError):
        guard._restore({"libretv_auth": target}, stream)
    assert not list(target.iterdir())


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
