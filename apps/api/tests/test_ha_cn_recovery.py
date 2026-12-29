"""Recovery metadata never restarts unregistered deployments or replays a switch."""

import json

import pytest

from deploy.ha_cn.fields import ReleaseRef
from deploy.ha_cn.identity import HAInstance, HARegistry
from deploy.ha_cn.recovery import BackupRecord, Decision, Deployment, UpgradeRecord, reconcile


def registry(*, kind="managed", permissions=("read", "backup", "restore", "upgrade")):
    return HARegistry(schema_version=1, instances=(HAInstance(
        family_id="family1", instance_id="ha1", kind=kind, url="http://ha:8123",
        token_ref="vault:ha1", permissions=permissions,
    ),))


def deployment(version, digit):
    release = ReleaseRef(
        manifest_format="smart-home.release/3", product="home", version=version,
        platform="linux/arm64", manifest_sha256="sha256:" + digit * 64,
    )
    return Deployment(release=release, hub_volume="hub" + digit, ha_volume="ha" + digit,
                      components_volume="components" + digit)


OLD = deployment("v1.9.0", "1")
NEW = deployment("v1.10.0", "2")
BACKUP = BackupRecord(schema_version=1, family_id="family1", instance_id="ha1", release=OLD.release,
                      data_format=1, created_at="2026-12-29T00:00:00Z", backup_sha256="sha256:" + "a" * 64)
REQUEST = UpgradeRecord(schema_version=1, task_id="update1", backup=BACKUP, old=OLD, new=NEW,
                        last_step="backed_up", result="pending")


def reload(record):
    return UpgradeRecord.read(record.model_dump_json().encode(), registry())


def step(saved, active, healthy=None):
    return reconcile(REQUEST, reload(saved), active, registry(), healthy=healthy)


def test_round_trip_and_permission_checks():
    raw = BACKUP.model_dump_json().encode()
    assert BackupRecord.read(raw, registry()) == BACKUP
    assert BackupRecord.read(raw, registry(), action="restore") == BACKUP
    assert reload(REQUEST) == REQUEST
    for restricted in (registry(kind="external", permissions=("read",)), HARegistry(schema_version=1, instances=())):
        with pytest.raises(ValueError):
            BackupRecord.read(raw, restricted)
        with pytest.raises(ValueError):
            UpgradeRecord.read(REQUEST.model_dump_json().encode(), restricted)
    with pytest.raises(ValueError):
        BackupRecord.read(raw, registry(permissions=("read", "backup")), action="restore")
    for permissions in (("read", "upgrade"), ("read", "restore")):
        with pytest.raises(ValueError):
            reconcile(REQUEST, REQUEST, OLD, registry(permissions=permissions))


@pytest.mark.parametrize(("path", "value"), [
    ("backup.family_id", "different"), ("backup.instance_id", "unknown"),
    ("backup.schema_version", 2), ("backup.data_format", True), ("schema_version", 1.0),
    ("backup.created_at", "2026-02-30T00:00:00Z"), ("backup.backup_sha256", "a" * 64),
    ("backup.release.manifest_sha256", NEW.release.manifest_sha256),
    ("backup.credential_ref", "vault:key"), ("activation", "never-log-me"),
    ("backup.license_id", "never-log-me"), ("old.release.ha_token", "never-log-me"),
    ("new.release.manifest_format", "split/1"), ("backup.release.manifest_format", "product/2"),
    ("new.release.platform", "linux/amd64"), ("new.release.product", "wall"),
    ("new.release.version", OLD.release.version), ("new.release.version", "v1.8.0"),
    ("new.release.manifest_sha256", OLD.release.manifest_sha256),
    ("new.hub_volume", OLD.ha_volume), ("old.hub_volume", OLD.ha_volume),
    ("new.components_volume", "../foreign"), ("task_id", ""), ("last_step", "unknown"),
    ("last_step", "verified"), ("last_step", "restored"), ("result", "succeeded"),
])
def test_rejects_invalid_or_mixed_metadata(path, value):
    data = REQUEST.model_dump()
    target = data
    *fields, key = path.split(".")
    for name in fields:
        target = target[name]
    target[key] = value
    with pytest.raises(ValueError) as exc:
        UpgradeRecord.read(json.dumps(data).encode(), registry())
    assert "never-log-me" not in str(exc.value)


def test_duplicate_nested_field_rejected():
    data = REQUEST.model_dump_json().replace('"instance_id":', '"instance_id":"shadow","instance_id":')
    with pytest.raises(ValueError, match="duplicate"):
        UpgradeRecord.read(data.encode(), registry())


def test_resume_switch_and_replay_success():
    action, pending = step(REQUEST, OLD)
    assert (action, pending.last_step) == ("switch", "switch_requested")
    assert step(pending, OLD) == Decision("stop", pending)
    action, started = step(pending, NEW)
    assert (action, started.last_step) == ("check", "switched")
    assert step(started, NEW) == Decision("check", started)
    action, confirmed = step(started, NEW, True)
    assert (action, confirmed.result) == ("done", "succeeded")
    # A post-commit health failure must not roll back newer household data.
    assert step(confirmed, NEW, False) == Decision("done", confirmed)
    assert step(confirmed, OLD) == Decision("stop", confirmed)


def test_failed_upgrade_restores_only_once():
    pending = step(REQUEST, OLD).record
    action, restore = step(pending, NEW, False)
    assert (action, restore.last_step) == ("restore", "restore_requested")
    assert step(restore, NEW, False) == Decision("stop", restore)
    assert step(restore, OLD) == Decision("check", restore)
    action, restored = step(restore, OLD, True)
    assert (action, restored.result) == ("done", "rolled_back")
    assert step(restored, OLD) == Decision("done", restored)
    action, failed = step(restore, OLD, False)
    assert (action, failed.result) == ("stop", "failed")
    assert step(failed, OLD, True) == Decision("stop", failed)


def test_conflicting_retry_and_unknown_deployment_never_switch():
    pending = step(REQUEST, OLD).record
    for request in (
        REQUEST.model_copy(update={"task_id": "different"}),
        REQUEST.model_copy(update={"new": deployment("v1.11.0", "3")}),
        REQUEST.model_copy(update={"backup": BACKUP.model_copy(update={"backup_sha256": "sha256:" + "b" * 64})}),
    ):
        with pytest.raises(ValueError, match="different upgrade request"):
            reconcile(request, pending, NEW, registry())
    mixed = NEW.model_copy(update={"components_volume": OLD.components_volume})
    for active in (None, mixed, NEW.model_copy(update={"release": OLD.release})):
        assert step(REQUEST, active).action == "stop"
        assert step(pending, active).action == "stop"
    assert step(REQUEST, NEW).action == "stop"
    assert step(REQUEST, OLD, False).action == "stop"
    with pytest.raises(ValueError, match="health"):
        step(pending, NEW, 0)


def test_verified_release_refs_and_backup_digest_must_match_journal():
    saved = reload(REQUEST)
    saved.verify_inputs(OLD.release, NEW.release, BACKUP.backup_sha256)
    changed = NEW.release.model_copy(update={"manifest_sha256": "sha256:" + "e" * 64})
    for observed in (
        (NEW.release, NEW.release, BACKUP.backup_sha256),
        (OLD.release, changed, BACKUP.backup_sha256),
        (OLD.release, NEW.release, "sha256:" + "b" * 64),
    ):
        with pytest.raises(ValueError, match="does not match"):
            saved.verify_inputs(*observed)
