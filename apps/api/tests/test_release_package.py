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
DIGESTS = {"smart-home": "sha256:" + "a" * 64, "smart-cinema": "sha256:" + "b" * 64}
ALLOWED = {
    "README.md", "THIRD_PARTY_NOTICES.md", "compose.lan.yaml", "compose.home.yaml",
    "compose.wall.yaml", "compose.cli.yaml", "compose.dlna.yaml", "manage.py", "snapshot.py",
    "deploy/lan.py", "deploy/lan_cert.py",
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
        assert manifest["schema"] == 2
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
    {"smart-home": DIGESTS["smart-home"]}, {**DIGESTS, "smart-cinema": "v1.2.3"},
    {**DIGESTS, "smart-cinema": "sha256:" + "x" * 64},
    {**DIGESTS, "api-fnos": DIGESTS["smart-cinema"]},
    {**DIGESTS, "smart-home": "sha256:" + "a" * 63},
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


SHA = "a1b2c3d4e5f6" + "0" * 28
SOURCE = "Owner/Smart-Home"
GHCR = "ghcr.io/owner/smart-home"


def test_ghcr_test_tag_uses_only_this_commit_and_registry():
    assert release.workflow_target("ghcr-test-" + SHA[:12], SHA, SOURCE, REPO) == ("ghcr.io", GHCR)
    assert release.workflow_target(VERSION, SHA, SOURCE, GHCR) == ("ghcr.io", GHCR)
    assert release.workflow_target(VERSION, SHA, SOURCE, REPO) == ("127.0.0.1:5011", REPO)


@pytest.mark.parametrize("tag, target", [
    ("ghcr-test-wrong", GHCR), ("ghcr-test-" + "b" * 12, GHCR),
    ("ghcr-test-" + SHA[:12] + "-extra", GHCR), ("GHCR-TEST-" + SHA[:12], GHCR),
    ("latest", GHCR), (VERSION, "ghcr.io/another/project"), (VERSION, ""),
    (VERSION, "ghcr.io:443/another/project"),
])
def test_no_implicit_ghcr_release_or_cross_project_push(tag, target):
    with pytest.raises(ValueError):
        release.workflow_target(tag, SHA, SOURCE, target)


@pytest.fixture
def ghcr(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT))
    from deploy import ghcr
    return ghcr


def test_ghcr_visibility_checks_all_encoded_package_names(ghcr, monkeypatch):
    calls = []
    monkeypatch.setattr(ghcr, "visibility", lambda path: calls.append(path))
    ghcr.check(SOURCE, "User", before=True)
    assert calls == [f"/users/owner/packages/container/smart-home%2F{name}" for name in release.IMAGE_NAMES]
    monkeypatch.setattr(ghcr, "visibility", lambda path: "private" if path.startswith("/orgs/owner/") else "public")
    ghcr.check(SOURCE, "Organization", before=False)


@pytest.mark.parametrize("status, before", [
    ("public", True), ("internal", True), ("public", False), (None, False),
])
def test_ghcr_guard_fails_closed(ghcr, monkeypatch, status, before):
    monkeypatch.setattr(ghcr, "visibility", lambda path: status)
    monkeypatch.setattr(ghcr.time, "sleep", lambda delay: None)
    with pytest.raises(RuntimeError, match="Expected private"):
        ghcr.check(SOURCE, "User", before=before)


def test_ghcr_permission_errors_are_not_missing_packages(ghcr, monkeypatch):
    from unittest.mock import Mock

    connection = Mock()
    connection.getresponse.return_value.status = 403
    monkeypatch.setenv("GH_TOKEN", "test-only")
    monkeypatch.setattr(ghcr, "HTTPSConnection", lambda *args, **kwargs: connection)
    with pytest.raises(RuntimeError, match="HTTP 403"):
        ghcr.check(SOURCE, "User", before=True)
    connection.close.assert_called_once()


def test_ghcr_release_order_is_numeric_and_strict(ghcr):
    digest = DIGESTS["smart-home"]
    tags = {"latest": digest, "ghcr-test-" + SHA[:12]: digest, "v1.9.9": digest}
    ghcr.ensure_new("v1.10.0", tags)
    for candidate in ("v1.9.9", "v1.9.8", "v1.2.10", "v0.99.99"):
        with pytest.raises(RuntimeError):
            ghcr.ensure_new(candidate, tags)


@pytest.fixture
def promotion(ghcr, monkeypatch):
    old = "sha256:" + "c" * 64
    images = {name: f"{GHCR}/{name}@{digest}" for name, digest in DIGESTS.items()}
    packages = {name: {VERSION: digest, "latest": old} for name, digest in DIGESTS.items()}
    registry = {f"{GHCR}/{name}:{tag}": digest for name, tags in packages.items() for tag, digest in tags.items()}
    inspected, writes = set(), []

    def inspect(ref):
        inspected.add(ref)
        return registry[ref]

    def retag(image, target):
        assert all(f"{GHCR}/{name}:{VERSION}" in inspected for name in DIGESTS)
        writes.append((image, target))
        registry[target] = image.split("@")[1]

    monkeypatch.setattr(ghcr, "tags", lambda path: packages[path.rsplit("%2F", 1)[1]].copy())
    monkeypatch.setattr(ghcr, "inspect_digest", inspect)
    monkeypatch.setattr(ghcr, "retag", retag)
    monkeypatch.setattr(ghcr, "check_platforms", lambda image: None)
    return images, packages, registry, writes


@pytest.mark.parametrize("case", ["wrong-image", "invalid-version", "changed", "newer", "registry-mismatch"])
def test_ghcr_rejects_unsafe_promotion_before_writing(ghcr, promotion, case):
    images, packages, registry, writes = promotion
    version = VERSION
    if case == "wrong-image":
        images["smart-cinema"] = images["smart-home"]
    elif case == "invalid-version":
        version = "latest"
    elif case == "changed":
        packages["smart-cinema"][VERSION] = DIGESTS["smart-home"]
    elif case == "newer":
        packages["smart-cinema"]["v1.10.0"] = DIGESTS["smart-cinema"]
    else:
        registry[f"{GHCR}/smart-cinema:{VERSION}"] = DIGESTS["smart-home"]
    with pytest.raises(ValueError if case in ("wrong-image", "invalid-version") else RuntimeError):
        ghcr.promote(SOURCE, "User", version, images)
    assert writes == []


def test_ghcr_updates_both_latest_by_digest(ghcr, promotion):
    images, _, registry, writes = promotion
    ghcr.promote(SOURCE, "User", VERSION, images)
    assert writes == [(images[name], f"{GHCR}/{name}:latest") for name in DIGESTS]
    for name, digest in DIGESTS.items():
        assert registry[f"{GHCR}/{name}:latest"] == registry[f"{GHCR}/{name}:{VERSION}"] == digest


def test_ghcr_restores_first_latest_when_second_write_fails(ghcr, promotion, monkeypatch):
    images, _, registry, writes = promotion
    original, retag = registry.copy(), ghcr.retag

    def fail_second(image, target):
        if target == f"{GHCR}/smart-cinema:latest":
            raise RuntimeError("write failed")
        retag(image, target)

    monkeypatch.setattr(ghcr, "retag", fail_second)
    with pytest.raises(RuntimeError):
        ghcr.promote(SOURCE, "User", VERSION, images)
    assert len(writes) == 2 and registry == original
