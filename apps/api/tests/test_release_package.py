"""Exercise the distribution archive without registry credentials or a Docker daemon."""

import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tarfile

import pytest


ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location("build_release", ROOT / "deploy/build_release.py")
release = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(release)
VERSION = "v1.2.3"
REPO = "127.0.0.1:5011/team"
DIGESTS = {"api": "sha256:" + "a" * 64, "web": "sha256:" + "b" * 64, "api-fnos": "sha256:" + "c" * 64}
ALLOWED = {
    "README.md", "THIRD_PARTY_NOTICES.md", "compose.lan.yaml", "compose.home.yaml",
    "compose.wall.yaml", "compose.cli.yaml", "compose.dlna.yaml", "manage.py", "snapshot.py",
    "deploy/lan.py", "deploy/lan_cert.py", "deploy/init.py", "deploy/init_fnos.py", "deploy/nginx.fnos.conf",
}


@pytest.fixture
def checkout(tmp_path):
    root = tmp_path / "checkout"
    for source in release.FILES.values():
        file = root / source
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(source.encode())
    for extra in (".env", "deploy/release/settings.key", "deploy/lan.key", "deploy/release/.env"):
        (root / extra).write_bytes(b"never include this private file")
    return root


def test_bundle_layout_digests_and_reproducibility(checkout, tmp_path):
    bundle = release.build(checkout, tmp_path / "out", VERSION, REPO, DIGESTS)
    assert bundle.name == "smart-home-v1.2.3.tar.gz"
    checksum = hashlib.sha256(bundle.read_bytes()).hexdigest()
    assert bundle.with_name(bundle.name + ".sha256").read_text() == f"{checksum}  {bundle.name}\n"
    with tarfile.open(bundle) as tar:
        prefix = "smart-home-v1.2.3/"
        assert sorted(tar.getnames()) == sorted(prefix + name for name in ALLOWED | {"manifest.json"})
        assert all(entry.isfile() for entry in tar)
        manifest = json.load(tar.extractfile(prefix + "manifest.json"))
        assert manifest["schema"] == 1
        assert manifest["version"] == manifest["package_version"] == VERSION
        assert manifest["database_compatibility"] == "snapshot-required"
        assert manifest["platforms"] == ["linux/amd64", "linux/arm64"]
        assert manifest["images"] == {k: f"{REPO}/{k}@{v}" for k, v in DIGESTS.items()}
        assert set(manifest["files"]) == ALLOWED
        for name, digest in manifest["files"].items():
            payload = tar.extractfile(prefix + name).read()
            assert payload == release.FILES[name].encode()
            assert hashlib.sha256(payload).hexdigest() == digest
    (checkout / "deploy/release/manage.py").chmod(0o700)
    second = release.build(checkout, tmp_path / "other", VERSION, REPO, DIGESTS)
    assert bundle.read_bytes() == second.read_bytes()
    with pytest.raises(FileExistsError):
        release.build(checkout, tmp_path / "out", VERSION, REPO, DIGESTS)


@pytest.mark.parametrize("version", ["v1", "latest", "v1.00.0", "v2.2.2-beta", "v1.0.0\n", "../v1.0.0"])
def test_bad_tag(version):
    with pytest.raises(ValueError):
        release.validate_target(version, REPO)


@pytest.mark.parametrize("repo", [
    "", "team", "org/sub", "my.registry", "127.0.0.1:70000/a", "example.com:0/team",
    "https://example.com/team", "registry.example.com/../app", "user:pass@example.com/org",
    "example.com/team:1", "example.com/team\nregistry=other", "example.com/team/",
])
def test_bad_repository(repo):
    with pytest.raises(ValueError):
        release.validate_target(VERSION, repo)


def test_registry_host_and_namespace():
    assert release.validate_target("v0.0.0", "registry.example.com/org/home-app") == "registry.example.com"
    assert release.validate_target("v10.2.19", REPO) == "127.0.0.1:5011"


@pytest.mark.parametrize("digests", [
    {"api": DIGESTS["api"]}, {**DIGESTS, "web": "v1.2.3"}, {**DIGESTS, "api-fnos": "sha256:" + "x" * 64},
    {**DIGESTS, "api": "sha256:" + "a" * 63},
])
def test_bad_digest_is_rejected_before_writing(checkout, tmp_path, digests):
    with pytest.raises(ValueError):
        release.build(checkout, tmp_path / "out", VERSION, REPO, digests)
    assert not (tmp_path / "out").exists()


def test_missing_file_and_symlink_are_not_packaged(checkout):
    entry = checkout / "deploy/release/README.md"
    entry.unlink()
    with pytest.raises(ValueError):
        release.read_inputs(checkout)
    entry.symlink_to(checkout / ".env")
    with pytest.raises(ValueError):
        release.read_inputs(checkout)


def test_cli_uses_files_from_script_checkout(checkout, tmp_path):
    script = checkout / "deploy/build_release.py"
    script.write_bytes(Path(release.__file__).read_bytes())
    args = [item for name in DIGESTS for item in (f"--{name}", DIGESTS[name])]
    subprocess.run([sys.executable, str(script), "--version", VERSION, "--repository", REPO,
                    "--output", "artifacts", *args], cwd=tmp_path, check=True)
    assert (tmp_path / "artifacts/smart-home-v1.2.3.tar.gz").is_file()


def test_published_checks_all_indexes_before_creating_bundle(checkout, tmp_path, monkeypatch):
    inspected = []
    manifests = [
        {"platform": {"os": "linux", "architecture": "amd64"}},
        {"platform": {"os": "unknown", "architecture": "unknown"}},
        {"platform": {"os": "linux", "architecture": "arm64"}},
    ]

    def inspect(args, timeout):
        assert args[:-1] == ["docker", "buildx", "imagetools", "inspect", "--raw"]
        inspected.append(args[-1])
        return json.dumps({"manifests": manifests})

    monkeypatch.setattr(subprocess, "check_output", inspect)
    out = tmp_path / "dist"
    release.build(checkout, out, VERSION, REPO, DIGESTS, verify_published=True)
    assert inspected == [f"{REPO}/{name}@{digest}" for name, digest in DIGESTS.items()]

    manifests.pop()
    with pytest.raises(ValueError, match="linux/arm64"):
        release.build(checkout, out, "v1.2.4", REPO, DIGESTS, verify_published=True)
    assert not (out / "smart-home-v1.2.4.tar.gz").exists()
