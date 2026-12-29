"""Exercise the signed format using the same artificial components as the cross-module sample."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest

from deploy.ha_cn.release import Manifest, sign, verify


SAMPLES = Path(__file__).resolve().parents[3] / "tests/ha_cn/contracts.json"


@pytest.fixture
def cases():
    return json.loads(SAMPLES.read_bytes())


@pytest.fixture
def key():
    return Ed25519PrivateKey.generate()


def publish(folder, data, key):
    model = Manifest.decode(json.dumps(data).encode())
    blobs = folder / "components"
    blobs.mkdir(parents=True)
    for c in model.components:
        (blobs / f"{c.name}.tar").write_bytes(f"sample:{c.name}:{c.version}\n".encode())
    raw, signature = sign(folder, model, key)
    (folder / "release.json").write_bytes(raw)
    (folder / "release.sig").write_bytes(signature)
    return model


def accept(folder, key, **kw):
    opts = dict(product="home", platform="linux/arm64", installer_version="v1.10.0",
                history=folder.parent / "pins")
    return verify(folder, key.public_key(), **{**opts, **kw})


@pytest.mark.parametrize("field", ["product", "platform", "installer_version", "history"])
def test_wrong_target_never_pins_a_version(tmp_path, cases, key, field):
    folder = tmp_path / "bundle"
    publish(folder, cases["current"], key)
    bad = dict(product="wall", platform="linux/amd64", installer_version="v1.1.99", history=folder / "pins")
    with pytest.raises(ValueError):
        accept(folder, key, **{field: bad[field]})
    assert not (tmp_path / "pins").exists() and not (folder / "pins").exists()


@pytest.mark.parametrize("bad", ["key", "signature", "manifest", "component", "size", "extra",
                                "no_file", "directory_link", "file_link", "legacy", "unknown", "duplicate"])
def test_reject_modified_folder_without_recording_anything(tmp_path, cases, key, bad):
    folder = tmp_path / "published"
    publish(folder, cases["current"], key)
    blobs = folder / "components"
    entry = blobs / "smart-home.tar"
    raw, signature = folder / "release.json", folder / "release.sig"
    if bad == "key":
        key = Ed25519PrivateKey.generate()
    elif bad == "signature":
        signature.write_bytes(b"0" * 64)
    elif bad == "manifest":
        raw.write_bytes(raw.read_bytes().replace(b"v1.9.0", b"v1.9.1"))
    elif bad == "component":
        entry.write_bytes(b"x" * entry.stat().st_size)
    elif bad == "size":
        entry.write_bytes(b"x")
    elif bad == "extra":
        (blobs / "extra.tar").touch()
    elif bad == "no_file":
        entry.unlink()
    elif bad in ("file_link", "directory_link"):
        target = entry if bad == "file_link" else blobs
        target.rename(tmp_path / "copy")
        target.symlink_to(tmp_path / "copy", target_is_directory=bad == "directory_link")
    elif bad == "legacy":
        (folder / "manifest.json").write_text("{}")
    else:
        extra = b'"product":"wall",' if bad == "duplicate" else b'"unknown":1,'
        raw.write_bytes(b"{" + extra + raw.read_bytes()[1:])
        signature.write_bytes(key.sign(raw.read_bytes()))
    before = raw.read_bytes()
    with pytest.raises(ValueError):
        accept(folder, key)
    assert raw.read_bytes() == before
    assert not (tmp_path / "pins").exists()


@pytest.mark.parametrize("bad", ["missing_ha", "duplicate", "cycle", "missing_dep", "role",
                                 "url", "unknown_format", "path", "license", "bad_image", "tag"])
def test_unusable_manifest_cannot_be_signed(cases, bad):
    data = cases["candidate"]
    items = data["components"]
    if bad == "missing_ha":
        items.pop(1)
    elif bad == "duplicate":
        items.append(items[0])
    elif bad == "cycle":
        items[1]["requires"] = ["cn_probe"]
    elif bad == "missing_dep":
        items[2]["requires"] = ["missing"]
    elif bad == "role":
        data["product"] = "wall"
    elif bad == "url":
        items[0]["download"] = "https://example.invalid/signed?temporary=1"
    elif bad == "unknown_format":
        data["format"] = "future/4"
    elif bad == "path":
        items[2]["name"] = "../cn_probe"
    elif bad == "license":
        del items[0]["license_id"]
    elif bad == "bad_image":
        del items[1]["image_id"]
    else:
        data["version"] = "latest"
    with pytest.raises(ValueError):
        Manifest.decode(json.dumps(data).encode())


def test_concurrent_publishers_cannot_alias_a_version(tmp_path, key, cases):
    history = tmp_path / "pins"
    left, right = tmp_path / "left", tmp_path / "right"
    publish(left, cases["current"], key)
    changed = {**cases["candidate"], "version": cases["current"]["version"]}
    publish(right, changed, key)

    def attempt(folder):
        try:
            return accept(folder, key).reference()
        except ValueError as exc:
            assert "same version" in str(exc)
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        refs = list(pool.map(attempt, (left, right)))
    assert refs.count(None) == 1
    assert [attempt(left), attempt(right)] == refs
    assert len(list(history.iterdir())) == 1


def test_architectures_pin_independently_and_source_blobs_are_rechecked(tmp_path, key, cases):
    data = cases["candidate"]
    for arch in ("linux/amd64", "linux/arm64"):
        folder = tmp_path / arch
        expected = publish(folder, {**data, "platform": arch}, key)
        assert accept(folder, key, platform=arch, history=tmp_path / "pins") == expected
        (folder / "components/cn_probe.tar").write_bytes(b"broken")
        with pytest.raises(ValueError):
            sign(folder, expected, key)
        with pytest.raises(ValueError):
            accept(folder, key, platform=arch, history=tmp_path / "pins")
    assert len(list((tmp_path / "pins").iterdir())) == 2
