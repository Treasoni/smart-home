"""Read one shared household across delivery, activation, reconnection and recovery."""

import hashlib
import json
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest

from deploy.ha_cn.fields import read_json
from deploy.ha_cn.identity import Activation, DeviceCredential, HARegistry
from deploy.ha_cn.recovery import BackupRecord, UpgradeRecord, reconcile
from deploy.ha_cn.release import Manifest, sign, verify


@pytest.fixture
def sample():
    return read_json((Path(__file__).resolve().parents[3] / "tests/ha_cn/contracts.json").read_bytes())


def encode(value):
    return json.dumps(value).encode("utf-8")


def test_household_reconnect_and_device_credentials_are_distinct(sample):
    registry = HARegistry.decode(encode(sample["registry"]))
    original = registry.require("family1", "ha1", "control")
    moved = registry.reconnect(**sample["same_family_new_url"])
    updated = moved.require("family1", "ha1", "control")
    assert updated.url != original.url and updated.token_ref != original.token_ref
    assert updated.binding_ids == original.binding_ids == ("light-1",)
    with pytest.raises(ValueError, match="unregistered"):
        registry.reconnect(**sample["same_url_other_family"])
    assert registry.require("family1", "ha1", "control") == original
    with pytest.raises(ValueError):
        registry.require("family2", "ha2", "upgrade")

    license_ = Activation.decode(encode(sample["activation"]))
    old_device = DeviceCredential.decode(encode(sample["local_credential"]))
    assert license_.matches(old_device)
    transferred = license_.rebind(request_id="switch1", device_id="nas-b",
                                  at="2026-12-29T01:00:00Z", succeeded=True)
    assert not transferred.matches(old_device)
    backup = sample["upgrade"]["backup"]
    assert BackupRecord.read(encode(backup), moved, action="restore").family_id == "family1"
    for key in ("activation", "local_credential"):
        with pytest.raises(ValueError):
            BackupRecord.read(encode({**backup, key: sample[key]}), moved, action="restore")


@pytest.mark.parametrize("healthy", [True, False])
def test_signed_packages_and_restart_from_saved_intent(tmp_path, sample, healthy):
    signing_key = Ed25519PrivateKey.generate()
    releases = {}
    for label in ("current", "candidate", "wall"):
        model = Manifest.decode(encode(sample[label]))
        folder = tmp_path / label
        (folder / "components").mkdir(parents=True)
        for c in model.components:
            (folder / "components" / f"{c.name}.tar").write_bytes(f"sample:{c.name}:{c.version}\n".encode())
        raw, signature = sign(folder, model, signing_key)
        (folder / "release.json").write_bytes(raw)
        (folder / "release.sig").write_bytes(signature)
        release = verify(folder, signing_key.public_key(), product="wall" if label == "wall" else "home",
                         platform="linux/arm64", installer_version="v1.2.0", history=tmp_path / "history")
        releases[label] = release.reference()
    assert len(list((tmp_path / "history").iterdir())) == 3
    registry = HARegistry.decode(encode(sample["registry"]))
    request = UpgradeRecord.read(encode(sample["upgrade"]), registry)
    digest = "sha256:" + hashlib.sha256(b"sample:family1:backup\n").hexdigest()
    request.verify_inputs(releases["current"], releases["candidate"], digest)
    with pytest.raises(ValueError):
        request.verify_inputs(releases["current"], releases["wall"], digest)

    # Simulate a fresh reader after every checkpoint. Never replay an uncertain switch.
    journal = tmp_path / "upgrade.json"

    def resume(saved, actual, health=None):
        journal.write_bytes(saved.model_dump_json().encode())
        recovered = UpgradeRecord.read(journal.read_bytes(), registry)
        recovered.verify_inputs(releases["current"], releases["candidate"], digest)
        return reconcile(request, recovered, actual, registry, healthy=health)

    decision, intent = resume(request, request.old)
    assert decision == "switch"
    assert resume(intent, request.old).action == "stop"
    decision, checking = resume(intent, request.new)
    assert decision == "check"
    decision, result = resume(checking, request.new, healthy)
    if healthy:
        assert decision == "done" and result.result == "succeeded"
        assert resume(result, request.new).action == "done"
    else:
        assert decision == "restore"
        assert resume(result, request.new).action == "stop"
        decision, restored = resume(result, request.old, True)
        assert decision == "done" and restored.result == "rolled_back"
        assert resume(restored, request.old).action == "done"
