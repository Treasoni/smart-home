"""Legacy deployments supply rollback identities only, never managed HA credentials."""

from hashlib import sha256
import json
from pathlib import Path
import tarfile

import pytest

from deploy import build_release
from deploy.ha_cn.fields import ReleaseRef
from deploy.ha_cn.legacy import read_legacy


VERSION = "v1.2.3"
REPO = "registry.example.invalid/lab"


@pytest.fixture
def bundle(tmp_path):
    digests = {"smart-home": "sha256:" + "a" * 64, "smart-cinema": "sha256:" + "b" * 64}
    archive = build_release.build(Path(__file__).resolve().parents[3], tmp_path, VERSION, REPO, digests)
    with tarfile.open(archive) as tar:
        tar.extractall(tmp_path, filter="data")
    return tmp_path / f"smart-home-{VERSION}"


def _split(folder):
    path = folder / "manifest.json"
    data = json.loads(path.read_bytes())
    data["schema"] = 1
    data["images"] = {name: f"{REPO}/{name}@sha256:" + digit * 64
                      for name, digit in zip(("api", "web", "api-fnos"), "123")}
    for name in ("deploy/init.py", "deploy/init_fnos.py", "deploy/nginx.fnos.conf", "manage.py"):
        content = b"raise AssertionError('do not execute archived code')"
        (folder / name).write_bytes(content)
        data["files"][name] = sha256(content).hexdigest()
    path.write_bytes(json.dumps(data).encode() + b"\r\n")


def _contents(folder):
    return {p.relative_to(folder): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


@pytest.mark.parametrize("schema", [1, 2])
@pytest.mark.parametrize("product", ["home", "wall"])
@pytest.mark.parametrize("platform", ["linux/amd64", "linux/arm64"])
def test_legacy_identity_preserves_exact_archive(schema, product, platform, bundle):
    if schema == 1:
        _split(bundle)
    before = _contents(bundle)
    assert read_legacy(bundle, product, platform) == ReleaseRef(
        manifest_format="split/1" if schema == 1 else "product/2",
        product=product, version=VERSION, platform=platform,
        manifest_sha256="sha256:" + sha256(before[Path("manifest.json")]).hexdigest(),
    )
    assert _contents(bundle) == before


def test_legacy_version_keeps_original_publishers_length_limit(bundle):
    path = bundle / "manifest.json"
    data = json.loads(path.read_bytes())
    version = "v1.2." + "3" * 123
    data.update(version=version, package_version=version)
    path.write_text(json.dumps(data))
    assert read_legacy(bundle, "home", "linux/arm64").version == version


@pytest.mark.parametrize("name", ["release.json", "release.sig"])
@pytest.mark.parametrize("link", [True, False])
def test_managed_markers_block_legacy_fallback_even_if_dangling(bundle, name, link):
    marker = bundle / name
    if link:
        marker.symlink_to("missing")
    else:
        marker.write_bytes(b"incomplete release")
    before = _contents(bundle)
    with pytest.raises(ValueError, match="mixed"):
        read_legacy(bundle, "home", "linux/amd64")
    assert _contents(bundle) == before and marker.is_symlink() == link


@pytest.mark.parametrize("change", [
    {"schema": 3}, {"schema": True}, {"package_version": "v9.0.0"}, {"database_compatibility": "none"},
    {"platforms": ["linux/arm64"]}, {"platforms": "linux/amd64"}, {"platforms": ["linux/amd64"] * 2},
    {"platforms": ["linux/amd64", "unknown"]}, {"images": None}, {"files": []},
    {"managed_ha": True}, {"signature": "pretend-signed"},
])
def test_wrong_format_or_platform_preserves_original(bundle, change):
    path = bundle / "manifest.json"
    path.write_text(json.dumps({**json.loads(path.read_bytes()), **change}))
    before = _contents(bundle)
    with pytest.raises(ValueError):
        read_legacy(bundle, "home", "linux/amd64")
    assert _contents(bundle) == before


@pytest.mark.parametrize("fault", ["duplicate", "corrupt", "image", "link", "product"])
def test_unusable_legacy_packages_are_never_repaired(bundle, fault):
    path = bundle / "manifest.json"
    if fault == "duplicate":
        path.write_bytes(b'{"schema":3,' + path.read_bytes()[1:])
    elif fault == "corrupt":
        (bundle / "snapshot.py").write_bytes(b"damaged")
    elif fault == "image":
        data = json.loads(path.read_bytes())
        data["images"]["smart-cinema"] = f"{REPO}/smart-cinema:latest"
        path.write_text(json.dumps(data))
    elif fault == "link":
        path.symlink_to(path.rename(bundle / "original.json"))
    before = _contents(bundle)
    with pytest.raises(ValueError):
        read_legacy(bundle, "ha" if fault == "product" else "home", "linux/amd64")
    assert _contents(bundle) == before
