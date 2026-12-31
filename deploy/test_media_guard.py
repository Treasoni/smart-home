"""Offline upgrade checks. All Docker operations use fixtures, never a daemon."""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tarfile

from cryptography import x509
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
import pytest

import media_guard as guard
from init import issue

PROJECT = "smart-home-lan"
IMAGE = "smart-home-cinema:media-local"
DIGEST = "sha256:" + "c" * 64
IDS = {"hub": "a" * 64, "cinema": "b" * 64}
VOLUMES = {k: PROJECT + "_" + k for k in ("hub_data", "hub_tls", "hub_bridge", "cinema_data", "cinema_setup")}


@pytest.fixture
def roots(tmp_path):
    paths = {name: tmp_path / name for name in guard._DATA}
    for folder in paths.values():
        folder.mkdir()
    hub, tls, wall, setup = (paths[k] for k in guard._DATA)

    def key(path):
        secret = Fernet.generate_key()
        path.write_bytes(secret)
        path.chmod(0o600)
        return Fernet(secret)

    ha = key(hub / "smart-home.sqlite3.ha.key")
    with closing(sqlite3.connect(hub / "smart-home.sqlite3")) as db:
        db.execute("CREATE TABLE users(role,enabled,password_hash)")
        db.execute("INSERT INTO users VALUES ('admin',1,'hash')")
        db.execute("CREATE TABLE ha_connection(id,url,encrypted_token)")
        db.execute("INSERT INTO ha_connection VALUES(1,'home',?)", (ha.encrypt(b"home\ndemo"),))
        db.commit()
    settings = key(setup / "settings.key")
    with closing(sqlite3.connect(wall / "fnos.sqlite3")) as db:
        db.execute("CREATE TABLE cinema_admin(id,salt,verifier,preferences)")
        db.execute("INSERT INTO cinema_admin VALUES(1,'salt','verifier',?)", (settings.encrypt(b"{}"),))
        db.execute("CREATE TABLE fn_official(id,profile)")
        db.execute("INSERT INTO fn_official VALUES(1,?)", (settings.encrypt(b'{"origin":"demo"}'),))
        db.commit()
    cert, pem = issue("localhost", datetime.now(timezone.utc))
    fingerprint = x509.load_pem_x509_certificate(cert).fingerprint(hashes.SHA256()).hex(":").upper()
    slot = tls / ".cert-a"
    slot.mkdir()
    (slot / "server.crt").write_bytes(cert)
    (slot / "server.key").write_bytes(pem)
    (slot / "source").write_text("local:localhost")
    (slot / "tls.sha256").write_text(fingerprint)
    (setup / "tls.sha256").write_text(fingerprint)
    (tls / ".active").symlink_to(".cert-a")
    for file in slot.iterdir():
        (tls / file.name).symlink_to(".active/" + file.name)
    return paths


class FakeDocker:
    def __init__(self, roots):
        self.roots = roots
        self.actions = []
        self.busy = False
        self.fail = None
        self.rows = {}
        self.volumes = [{"Name": name, "Driver": "local", "Options": None,
                         "Labels": {guard._COMPOSE + "project": PROJECT, guard._COMPOSE + "volume": key}}
                        for key, name in VOLUMES.items()]

        def volume(key, target, rw=True):
            return {"Name": VOLUMES[key], "Type": "volume", "Destination": target, "RW": rw}

        self.add("hub", IDS["hub"], ["EXPECTED_PRODUCT=home", "SMART_HOME_DB=/data/smart-home.sqlite3"],
                 [volume("hub_data", "/data"), volume("hub_tls", "/tls"), volume("hub_bridge", "/run/bridge")])
        self.add("cinema", IDS["cinema"], ["EXPECTED_PRODUCT=wall", "SMART_HOME_DB=/data/fnos.sqlite3",
                                           "CINEMA_SETUP=1", "CINEMA_SETUP_DIR=/setup-data"],
                 [volume("cinema_data", "/data"), volume("cinema_setup", "/setup-data"),
                  volume("hub_tls", "/certs", False), volume("hub_bridge", "/run/bridge", False)])

    def add(self, name, ident, env, mounts):
        self.rows[ident] = {
            "Id": ident, "State": {"Status": "running", "Health": {"Status": "healthy"}},
            "Config": {"Labels": {guard._COMPOSE + "project": PROJECT, guard._COMPOSE + "service": name},
                       "Env": env + ["SMART_HOME_BOX=1", "SMART_HOME_COMBINED=1", "SMART_HOME_AUTO_LAN=1"]},
            "Mounts": mounts,
        }

    def __call__(self, *args, output=None, timeout=None):
        if args[:2] == ("ps", "--all"):
            assert "label=com.docker.compose.project=" + PROJECT in args
            return "\n".join(self.rows).encode()
        if args[:2] == ("container", "inspect"):
            return json.dumps([self.rows[ident] for ident in args[2:]]).encode()
        if args[:2] == ("volume", "inspect"):
            assert set(args[2:]) == set(VOLUMES.values())
            return json.dumps(self.volumes).encode()
        if args[:2] == ("image", "inspect"):
            assert args[-1] == IMAGE
            return DIGEST.encode()
        if args[0] in ("stop", "start"):
            ident = args[-1]
            self.actions.append((args[0], ident))
            self.rows[ident]["State"]["Status"] = "exited" if args[0] == "stop" else "running"
            if self.fail == (args[0], ident):
                raise RuntimeError("failed")
            return b""
        if args[:2] == ("ps", "--quiet"):
            return b"writer" if self.busy else b""
        if args[0] == "run":
            assert all(self.rows[cid]["State"]["Status"] == "exited" for cid in IDS.values())
            assert {"--pull=never", "--network=none", "--read-only", "--cap-drop=ALL", "--log-driver=none"} <= set(args)
            assert args[args.index("-IB") - 1] == DIGEST
            assert args.count("--mount") == 4
            for name in guard._DATA:
                assert f"type=volume,source={VOLUMES[name]},target=/snapshot/{name},volume-nocopy,readonly" in args
            if self.fail == "capture":
                raise RuntimeError("failed")
            if self.fail == "truncated":
                output.write(b"incomplete")
            else:
                guard._archive(self.roots, output)
            return None
        raise AssertionError(args[0])


@pytest.fixture
def docker(roots, monkeypatch):
    fake = FakeDocker(roots)
    monkeypatch.setattr(guard, "_docker", fake)
    return fake


stops = [("stop", IDS["cinema"]), ("stop", IDS["hub"])]
starts = [("start", IDS["hub"]), ("start", IDS["cinema"])]


@pytest.mark.parametrize("upgraded", [False, True])
def test_backup_preserves_db_key_cert_and_stops_only_the_pair(tmp_path, docker, roots, upgraded):
    if upgraded:
        docker.add("pansou", "d" * 64, [], [])
        docker.rows[IDS["cinema"]]["Mounts"].extend([
            {"Type": "bind", "Destination": "/media/library"}, {"Type": "bind", "Destination": "/media/downloads"},
            {"Type": "tmpfs", "Destination": "/run/fnos-cli"}])
        (roots["cinema_setup"] / "tls.sha256").unlink()
        shutil.copytree(roots["hub_tls"], roots["cinema_setup"], symlinks=True, dirs_exist_ok=True)
    dest = tmp_path / "backup"
    info = guard.backup(PROJECT, dest, IMAGE)
    assert info == {"containers": IDS, "volumes": VOLUMES}
    assert docker.actions == stops
    manifest = json.loads((dest / "manifest.json").read_bytes())
    archive = dest / "volumes.tar"
    assert manifest == {**info, "sha256": hashlib.sha256(archive.read_bytes()).hexdigest()}
    if os.name == "posix":
        assert not archive.stat().st_mode & 0o077
    with tarfile.open(archive) as tar:
        assert guard._REQUIRED.issubset(tar.getnames())
        assert tar.getmember("hub_tls/.active").linkname == ".cert-a"
        assert tar.getmember("hub_tls/server.key").linkname == ".active/server.key"
        assert tar.getmember("hub_tls/.cert-a/server.key").isfile()
        assert tar.getmember("hub_data/smart-home.sqlite3.ha.key").isfile()
        assert all(file.split("/")[0] in guard._DATA for file in tar.getnames())
        if upgraded:
            assert tar.getmember("cinema_setup/.active").linkname == ".cert-a"


@pytest.mark.parametrize("fault", ["db", "bridge", "cert", "label", "unhealthy", "unexpected", "reuse"])
def test_refuses_wrong_install_before_stop(tmp_path, docker, fault):
    cinema = docker.rows[IDS["cinema"]]
    dest = tmp_path / "backup"
    if fault == "db":
        cinema["Config"]["Env"].append("SMART_HOME_DB=/data/other.sqlite3")
    elif fault == "bridge":
        cinema["Mounts"][-1]["Name"] = "other_hub_bridge"
    elif fault == "cert":
        cinema["Mounts"][-2]["RW"] = True
    elif fault == "label":
        docker.volumes[0]["Labels"][guard._COMPOSE + "project"] = "another"
    elif fault == "unhealthy":
        cinema["State"]["Health"]["Status"] = "unhealthy"
    elif fault == "unexpected":
        cinema["Mounts"].append({"Type": "bind", "Destination": "/run/fnos-cli"})
    else:
        dest.mkdir()
        (dest / "keep").touch()
    with pytest.raises(RuntimeError):
        guard.backup(PROJECT, dest, IMAGE)
    assert docker.actions == []


@pytest.mark.parametrize("fault", ["busy", "stop", "capture", "truncated", "key", "ha", "cert", "admin", "profile"])
def test_any_failure_after_stop_restarts_originals(tmp_path, roots, docker, fault):
    if fault == "busy":
        docker.busy = True
    elif fault == "stop":
        docker.fail = ("stop", IDS["hub"])
    elif fault == "key":
        (roots["cinema_setup"] / "settings.key").write_bytes(Fernet.generate_key())
    elif fault == "ha":
        (roots["hub_data"] / "smart-home.sqlite3.ha.key").write_bytes(Fernet.generate_key())
    elif fault == "cert":
        (roots["cinema_setup"] / "tls.sha256").write_text("different")
    elif fault in ("admin", "profile"):
        with closing(sqlite3.connect(roots["cinema_data"] / "fnos.sqlite3")) as db:
            db.execute("DELETE FROM cinema_admin" if fault == "admin" else "UPDATE fn_official SET profile='bad'")
            db.commit()
    else:
        docker.fail = fault
    dest = tmp_path / "backup"
    with pytest.raises(RuntimeError, match="已重新启动原服务"):
        guard.backup(PROJECT, dest, IMAGE)
    assert docker.actions == stops + starts
    assert not list(dest.iterdir())


def test_uncertain_first_stop_restarts_only_attempted_container(tmp_path, docker):
    docker.fail = stops[0]
    with pytest.raises(RuntimeError, match="已重新启动原服务"):
        guard.backup(PROJECT, tmp_path / "backup", IMAGE)
    assert docker.actions == [stops[0], starts[1]]


def test_reports_recovery_failure_and_attempts_other_service(tmp_path, docker):
    docker.busy = True
    docker.fail = starts[0]
    with pytest.raises(RuntimeError, match="无法确认原服务已恢复.*hub"):
        guard.backup(PROJECT, tmp_path / "backup", IMAGE)
    assert docker.actions == stops + starts


@pytest.mark.parametrize("folder", ["hub_tls", "cinema_setup", "cinema_data"])
def test_refuses_unmanaged_symlinks(roots, folder):
    (roots[folder] / "unexpected").symlink_to("../another")
    with pytest.raises(RuntimeError, match="意外链接"):
        guard._archive(roots, io.BytesIO())


def test_isolated_worker_allows_unconfigured_links_and_fails_closed(tmp_path, roots):
    with closing(sqlite3.connect(roots["hub_data"] / "smart-home.sqlite3")) as db:
        db.execute("UPDATE ha_connection SET url=NULL, encrypted_token=NULL")
        db.commit()
    (roots["hub_data"] / "smart-home.sqlite3.ha.key").unlink()
    with closing(sqlite3.connect(roots["cinema_data"] / "fnos.sqlite3")) as db:
        db.execute("UPDATE fn_official SET profile=NULL")
        db.commit()
    product = tmp_path / "product"
    product.write_text("wall")
    source = (Path(guard.__file__).read_text(encoding="utf-8")
              .replace('Path("/opt/product/product")', f"Path({str(product)!r})")
              .replace('Path("/snapshot")', f"Path({str(tmp_path)!r})"))

    def worker():
        return subprocess.run([sys.executable, "-IB", "-c", source, "snapshot"], capture_output=True, timeout=10)

    result = worker()
    assert result.returncode == 0 and not result.stderr
    with tarfile.open(fileobj=io.BytesIO(result.stdout)) as archive:
        assert guard._REQUIRED.issubset(archive.getnames())
    (roots["cinema_setup"] / "settings.key").write_bytes(Fernet.generate_key())
    result = worker()
    assert result.returncode == 42 and not (result.stdout or result.stderr)


@pytest.mark.parametrize(("name", "kind", "link"), [
    ("hub_tls/../other", tarfile.REGTYPE, ""),
    ("/hub_tls", tarfile.REGTYPE, ""),
    ("hub_tls/server.key", tarfile.SYMTYPE, "../hub_data/private"),
    ("hub_tls/.active", tarfile.SYMTYPE, ".cert-a/.."),
    ("hub_tls/server.key", tarfile.LNKTYPE, "hub_data/smart-home.sqlite3"),
    ("hub_tls/socket", tarfile.FIFOTYPE, ""),
    ("hub_tls/unknown/file", tarfile.REGTYPE, ""),
    ("hub_tls", tarfile.DIRTYPE, ""),
])
def test_restore_refuses_unsafe_entries(tmp_path, name, kind, link):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as archive:
        root = tarfile.TarInfo("hub_tls")
        root.type = tarfile.DIRTYPE
        archive.addfile(root)
        entry = tarfile.TarInfo(name)
        entry.type = kind
        entry.linkname = link
        archive.addfile(entry)
    stream.seek(0)
    (tmp_path / "tls").mkdir()
    with pytest.raises((ValueError, RuntimeError)):
        guard._restore({"hub_tls": tmp_path / "tls"}, stream)
    assert not list((tmp_path / "tls").iterdir())
    assert not (tmp_path / "other").exists()


def test_database_reads_detached_wal_without_writing_to_source(tmp_path):
    live, copy = tmp_path / "live", tmp_path / "offline"
    with closing(sqlite3.connect(live, isolation_level=None)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE sample(id INTEGER)")
        db.execute("INSERT INTO sample VALUES (8)")
        shutil.copyfile(live, copy)
        shutil.copyfile(tmp_path / "live-wal", tmp_path / "offline-wal")
    with guard._database(copy) as db:
        assert db.execute("SELECT id FROM sample").fetchall() == [(8,)]
        with pytest.raises(sqlite3.OperationalError):
            db.execute("INSERT INTO sample VALUES (9)")
    assert not (tmp_path / "offline-shm").exists()
