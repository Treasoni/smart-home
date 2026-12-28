"""Exercise the offline backup worker without access to a Docker daemon."""

import importlib.util
import io
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import tarfile
from unittest.mock import Mock

from cryptography.fernet import Fernet
import pytest

SPEC = importlib.util.spec_from_file_location(
    "release_snapshot", Path(__file__).resolve().parents[3] / "deploy/release/snapshot.py"
)
snapshot = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(snapshot)


@pytest.fixture
def local_worker(monkeypatch):
    def run(image, locations, action, *, stdin=None, stdout=None):
        roots = {name: Path(path) for name, path in locations.items()}
        if action == "capture":
            snapshot._capture(roots, stdout)
        elif action == "restore":
            snapshot._restore(roots, stdin)
        else:
            raise AssertionError(action)

    monkeypatch.setattr(snapshot, "_run", run)


def test_snapshot_roundtrip_keeps_metadata_and_protects_other_files(tmp_path, local_worker):
    original = tmp_path / "src"
    target = tmp_path / "dst"
    original.mkdir()
    target.mkdir()
    (original / "empty").mkdir()
    key = original / "settings.key"
    key.write_bytes(os.urandom(100_000))
    key.chmod(0o600)
    original.chmod(0o700)
    sources = {"setup": str(original)}
    targets = {"setup": str(target)}
    archive = tmp_path / "backup.tar"
    snapshot.capture("image", sources, archive)
    assert stat.S_IMODE(archive.stat().st_mode) == 0o600
    with tarfile.open(archive) as tar:
        assert tar.extractfile("setup/settings.key").read() == key.read_bytes()
    with pytest.raises(FileExistsError):
        snapshot.capture("image", sources, archive)
    snapshot.restore("image", archive, targets)
    restored = target / key.name
    assert restored.read_bytes() == key.read_bytes()
    assert restored.stat().st_uid == key.stat().st_uid
    assert stat.S_IMODE(restored.stat().st_mode) == 0o600
    assert stat.S_IMODE(target.stat().st_mode) == 0o700
    assert (target / "empty").is_dir()
    with pytest.raises(ValueError, match="空卷"):
        snapshot.restore("image", archive, targets)

    # Payload corruption must fail before touching even a brand new target.
    clean = tmp_path / "new"
    clean.mkdir()
    data = bytearray(archive.read_bytes())
    data[len(data) // 2] ^= 1
    archive.write_bytes(data)
    with pytest.raises(ValueError, match="校验"):
        snapshot.restore("image", archive, {"setup": str(clean)})
    assert not list(clean.iterdir())


def test_failed_capture_never_publishes_archive_or_follows_links(tmp_path, local_worker):
    src, archive = tmp_path / "src", tmp_path / "backup.tar"
    src.mkdir()
    (src / "bad").symlink_to(tmp_path)
    with pytest.raises(ValueError):
        snapshot.capture("image", {"setup": str(src)}, archive)
    assert not archive.exists()
    with pytest.raises(ValueError):
        snapshot.capture("image", {"setup": str(src)}, src / "loop.tar")


@pytest.mark.parametrize("name,kind", [
    ("setup/../escape", tarfile.REGTYPE), ("/setup/file", tarfile.REGTYPE),
    ("setup/bad", tarfile.SYMTYPE), ("setup/bad", tarfile.LNKTYPE),
    ("setup/bad", tarfile.FIFOTYPE), ("lan/conf", tarfile.REGTYPE),
])
def test_worker_rejects_unsafe_entries(tmp_path, name, kind):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w") as archive:
        for path, entry_type in [("setup", tarfile.DIRTYPE), (name, kind)]:
            info = tarfile.TarInfo(path)
            info.type = entry_type
            archive.addfile(info)
    data.seek(0)
    dst = tmp_path / "setup"
    dst.mkdir()
    with pytest.raises(ValueError):
        snapshot._restore({"setup": dst}, data)
    assert not list(dst.iterdir())
    assert not (tmp_path / "escape").exists()


def test_probe_requires_matching_ha_key_only_for_configured_home(tmp_path):
    db = tmp_path / "smart-home.sqlite3"
    roots = {"room_data": tmp_path}
    required = ["room_data/smart-home.sqlite3"]
    with pytest.raises(ValueError, match="缺少"):
        snapshot._probe(roots, required)
    key = Fernet.generate_key()
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE ha_connection (encrypted_token BLOB)")
        conn.execute("INSERT INTO ha_connection VALUES (NULL)")
    assert snapshot._probe(roots, required) == db.stat().st_size
    with conn:
        conn.execute("UPDATE ha_connection SET encrypted_token=?", (Fernet(key).encrypt(b"test"),))
    conn.close()
    before = db.read_bytes()
    key_path = tmp_path / "smart-home.sqlite3.ha.key"
    with pytest.raises(ValueError, match="密钥"):
        snapshot._probe(roots, required)
    key_path.write_bytes(Fernet.generate_key())
    key_path.chmod(0o600)
    with pytest.raises(ValueError, match="密钥"):
        snapshot._probe(roots, required)
    key_path.write_bytes(key)
    assert snapshot._probe(roots, required) == len(before) + len(key)
    assert db.read_bytes() == before


def test_inspect_missing_volume_before_run(monkeypatch):
    run = Mock(side_effect=subprocess.CalledProcessError(1, ["docker", "volume", "inspect"]))
    monkeypatch.setattr(snapshot.subprocess, "run", run)
    with pytest.raises(subprocess.CalledProcessError):
        snapshot.probe("image", {"room_data": "missing-volume"}, [])
    run.assert_called_once()
    assert run.call_args.args[0] == ["docker", "volume", "inspect", "missing-volume"]


def test_probe_uses_readonly_offline_mounts(tmp_path, monkeypatch):
    run = Mock(return_value=subprocess.CompletedProcess([], 0, stdout=b"24"))
    monkeypatch.setattr(snapshot.subprocess, "run", run)
    assert snapshot.probe("image", {"setup": str(tmp_path), "fnos_tls": "tls-volume"}, []) == 24
    args = run.call_args.args[0]
    assert "--pull=never" in args and "--network=none" in args and "--read-only" in args
    mounts = [args[i + 1] for i, arg in enumerate(args) if arg == "--mount"]
    assert len(mounts) == 2 and all(m.endswith(",readonly") for m in mounts)
    assert any("volume-nocopy" in m for m in mounts)


def test_probe_rejects_mismatched_wall_key_before_upgrade(tmp_path):
    roots = {"fnos_data": tmp_path / "data", "setup": tmp_path / "setup"}
    for path in roots.values():
        path.mkdir()
    db = roots["fnos_data"] / "fnos.sqlite3"
    key = roots["setup"] / "settings.key"
    required = ["fnos_data/fnos.sqlite3", "setup/settings.key"]
    key.write_bytes(Fernet.generate_key())
    key.chmod(0o600)
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE cinema_admin (id INTEGER PRIMARY KEY, preferences BLOB)")
    assert snapshot._probe(roots, required) > 0
    expected = Fernet.generate_key()
    with conn:
        conn.execute("INSERT INTO cinema_admin VALUES (1, ?)", (Fernet(expected).encrypt(b"{}"),))
    conn.close()
    with pytest.raises(ValueError, match="settings.key"):
        snapshot._probe(roots, required)
    key.write_bytes(expected)
    assert snapshot._probe(roots, required) > 0
