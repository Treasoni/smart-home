"""The CN pilot installer may only replace its own signed, consented test light."""

import errno
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest


SPEC = importlib.util.spec_from_file_location(
    "cn_probe_catalog", Path(__file__).resolve().parents[3] / "tests/ha_cn/catalog.py"
)
catalog = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(catalog)


@pytest.fixture
def key():
    return Ed25519PrivateKey.generate()


@pytest.fixture
def install(tmp_path, key):
    for version in catalog.VERSIONS:
        catalog.build(tmp_path / version, version, key)

    def apply(version="1.0.0", *, consent=True):
        return catalog.install(tmp_path / version, tmp_path / "components", key.public_key(), consent=consent)

    return apply


def test_light_install_update_and_restore(tmp_path, install):
    target = tmp_path / "components/cn_probe"
    for version in ("1.0.0", "1.1.0", "1.0.0"):
        assert install(version) == version
        manifest = json.loads((target / "manifest.json").read_bytes())
        assert manifest["domain"] == "cn_probe" and manifest["version"] == version
        assert manifest["config_flow"] and not manifest["requirements"]
        assert version in (target / "light.py").read_text()
        for source in target.glob("*.py"):
            compile(source.read_bytes(), str(source), "exec")
        cache = target / "__pycache__"
        cache.mkdir()
        (cache / "light.cpython-314.pyc").write_bytes(b"cached")
        inode = target.stat().st_ino
        assert install(version) == version
        assert target.stat().st_ino == inode and cache.is_dir()


@pytest.mark.parametrize("consent", [False, 1, "true", None])
def test_requires_explicit_risk_consent(tmp_path, install, consent):
    with pytest.raises(PermissionError):
        install(consent=consent)
    assert not (tmp_path / "components").exists()


@pytest.mark.parametrize("case", ["source", "signature", "foreign_key", "missing", "extra", "link", "traversal"])
def test_rejects_untrusted_payload_before_switch(tmp_path, key, install, case):
    install()
    target = tmp_path / "components/cn_probe"
    original = (target / "light.py").read_bytes()
    package = tmp_path / "1.1.0"
    light = package / "light.py"
    if case == "source":
        light.write_bytes(original)
    elif case == "signature":
        (package / "catalog.sig").write_bytes(b"unsigned")
    elif case == "foreign_key":
        package = tmp_path / "foreign"
        catalog.build(package, "1.1.0", Ed25519PrivateKey.generate())
    elif case == "missing":
        light.unlink()
    elif case == "extra":
        (package / "extra.py").touch()
    elif case == "link":
        light.rename(tmp_path / "outside.py")
        light.symlink_to(tmp_path / "outside.py")
    elif case == "traversal":
        (package / "manifest.json").write_text('{"domain":"../outside"}')
        files = {name: (package / name).read_bytes() for name in catalog.FILES}
        (package / "catalog.sig").write_bytes(key.sign(catalog._message(files)))
    with pytest.raises(ValueError):
        catalog.install(package, target.parent, key.public_key(), consent=True)
    assert (target / "light.py").read_bytes() == original
    assert not (tmp_path / "outside").exists()


@pytest.mark.parametrize("case", ["manual", "modified", "other_key", "link", "unknown_file"])
def test_never_replaces_unmanaged_or_changed_directory(tmp_path, install, case):
    target = tmp_path / "components/cn_probe"
    if case == "manual":
        target.mkdir(parents=True)
        (target / "light.py").write_text("hand installed")
    elif case == "other_key":
        catalog.build(target, "1.0.0", Ed25519PrivateKey.generate())
    elif case == "link":
        target.parent.mkdir()
        target.symlink_to(tmp_path / "1.0.0", target_is_directory=True)
    else:
        install()
        (target / ("light.py" if case == "modified" else "notes.txt")).write_text("local changes")
    before = {p.name: p.read_bytes() for p in target.iterdir()}
    with pytest.raises(ValueError):
        install("1.1.0")
    assert {p.name: p.read_bytes() for p in target.iterdir()} == before


def test_failed_switch_restores_old_files_and_retry_resumes(tmp_path, install, monkeypatch):
    install()
    target = tmp_path / "components/cn_probe"
    old = (target / "light.py").read_bytes()
    rename = Path.rename

    def fail_on_switch(path, destination):
        if destination == target and path.name == ".cn_probe-next":
            raise OSError("simulated switch failure")
        return rename(path, destination)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", fail_on_switch)
        with pytest.raises(OSError, match="switch failure"):
            install("1.1.0")
    assert (target / "light.py").read_bytes() == old
    # Power loss between the two renames: the previous signed version remains recoverable.
    target.rename(target.parent / ".cn_probe-previous")
    assert install("1.1.0") == "1.1.0"
    assert (target / "light.py").read_bytes() != old
    assert list(target.parent.iterdir()) == [target]


@pytest.mark.parametrize("cut_after", [".cn_probe-next", ".cn_probe-previous", "cn_probe"])
def test_resume_after_installer_process_exits_mid_switch(tmp_path, key, install, cut_after):
    """Interrupt the real rename without running exception handlers or finally blocks."""
    install()
    child = """
import os
from pathlib import Path
import sys
import catalog

root = Path(sys.argv[1])
components = root / "components"
public = catalog.Ed25519PublicKey.from_public_bytes(bytes.fromhex(sys.argv[2]))
rename = Path.rename

def interrupt(src, dst):
    result = rename(src, dst)
    if dst == components / sys.argv[3]:
        os._exit(73)
    return result

Path.rename = interrupt
catalog.install(root / "1.1.0", components, public, consent=True)
"""
    public = key.public_key()
    result = subprocess.run(
        [sys.executable, "-B", "-c", child, str(tmp_path), public.public_bytes_raw().hex(), cut_after],
        cwd=Path(catalog.__file__).parent, timeout=15,
    )
    assert result.returncode == 73
    previous = tmp_path / "components/.cn_probe-previous"
    active = tmp_path / "components/cn_probe"
    pending = tmp_path / "components/.cn_probe-next"
    assert catalog.verify(active if cut_after == pending.name else previous, public) == "1.0.0"
    assert catalog.verify(active if cut_after == active.name else pending, public) == "1.1.0"
    assert active.exists() == (cut_after != previous.name)
    assert install("1.1.0") == "1.1.0"
    assert catalog.verify(active, public) == "1.1.0"
    assert not previous.exists()
    assert list(active.parent.iterdir()) == [active]


def test_no_space_during_staging_keeps_original_and_retry_works(tmp_path, key, install, monkeypatch):
    install()
    active = tmp_path / "components/cn_probe"
    original = active.stat().st_ino
    write = Path.write_bytes

    def disk_full(path, data):
        if path.name == "light.py":
            write(path, data[:20])
            raise OSError(errno.ENOSPC, "no space left")
        return write(path, data)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_bytes", disk_full)
        with pytest.raises(OSError) as failure:
            install("1.1.0")
    assert failure.value.errno == errno.ENOSPC
    assert active.stat().st_ino == original
    assert catalog.verify(active, key.public_key()) == "1.0.0"
    assert list(active.parent.iterdir()) == [active]
    assert install("1.1.0") == "1.1.0"


@pytest.mark.parametrize("case", ["foreign", "extra", "symlink"])
def test_unowned_staging_slot_blocks_switch_without_deleting_files(tmp_path, key, install, case):
    install()
    root = tmp_path / "components"
    staged = root / ".cn_probe-next"
    if case == "foreign":
        catalog.build(staged, "1.1.0", Ed25519PrivateKey.generate())
    elif case == "extra":
        catalog.build(staged, "1.1.0", key)
        (staged / "notes.txt").write_text("preserve")
    else:
        staged.symlink_to(tmp_path / "1.1.0", target_is_directory=True)
    before = {p.name: p.read_bytes() for p in staged.iterdir()}
    with pytest.raises(ValueError):
        install("1.1.0")
    assert catalog.verify(root / "cn_probe", key.public_key()) == "1.0.0"
    assert {p.name: p.read_bytes() for p in staged.iterdir()} == before


def test_aborted_update_preserves_unrelated_scratch_directories(tmp_path, key, install):
    install()
    root = tmp_path / "components"
    other = root / ".cn-probe-unrelated"
    other.mkdir()
    (other / "manual.txt").write_text("preserve")
    catalog.build(root / ".cn_probe-next", "1.1.0", key)
    (root / "cn_probe").rename(root / ".cn_probe-previous")
    assert install("1.0.0") == "1.0.0"
    assert catalog.verify(root / "cn_probe", key.public_key()) == "1.0.0"
    assert (other / "manual.txt").read_text() == "preserve"
    assert set(root.iterdir()) == {other, root / "cn_probe"}
