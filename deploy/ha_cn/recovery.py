"""Managed HA metadata and restart decisions. No storage or Docker operations here."""

from typing import Annotated, Literal, NamedTuple, Self

from pydantic import Field, model_validator

from .fields import Digest, ID, Record, ReleaseRef, Timestamp, read_json
from .identity import HARegistry


# Integer fields rather than Literal[1] so neither True nor 1.0 can select a parser.
FormatV1 = Annotated[int, Field(ge=1, le=1)]


def _managed(ref: ReleaseRef) -> bool:
    return ref.product == "home" and ref.manifest_format == "smart-home.release/3"


class BackupRecord(Record):
    schema_version: FormatV1
    family_id: ID
    instance_id: ID
    release: ReleaseRef
    data_format: FormatV1
    created_at: Timestamp
    backup_sha256: Digest

    @model_validator(mode="after")
    def _home(self) -> Self:
        if not _managed(self.release):
            raise ValueError("expected a home backup")
        return self

    def require(self, registry: HARegistry, action: Literal["backup", "restore", "upgrade"]) -> None:
        if registry.require(self.family_id, self.instance_id, action).kind != "managed":
            raise ValueError("expected a managed instance")

    @classmethod
    def read(cls, data: bytes, registry: HARegistry, *, action: Literal["backup", "restore"] = "backup") -> Self:
        record = cls.model_validate(read_json(data))
        if action not in ("backup", "restore"):
            raise ValueError("unsupported backup action")
        record.require(registry, action)
        return record


class Deployment(Record):
    release: ReleaseRef
    hub_volume: ID
    ha_volume: ID
    components_volume: ID

    @property
    def volumes(self) -> set[str]:
        return {self.hub_volume, self.ha_volume, self.components_volume}

    @model_validator(mode="after")
    def _separate_volumes(self) -> Self:
        if not _managed(self.release) or len(self.volumes) != 3:
            raise ValueError("expected three independent home volumes")
        return self


Step = Literal["backed_up", "switch_requested", "switched", "restore_requested", "restored", "verified"]
Result = Literal["pending", "succeeded", "rolled_back", "failed"]


def _version(ref: ReleaseRef) -> tuple[int, ...]:
    return tuple(map(int, ref.version[1:].split(".")))


class UpgradeRecord(Record):
    schema_version: FormatV1
    task_id: ID
    backup: BackupRecord
    old: Deployment
    new: Deployment
    last_step: Step
    result: Result

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        old, new = self.old.release, self.new.release
        if self.backup.release != old or old.platform != new.platform:
            raise ValueError("backup, release or platform mismatch")
        if _version(new) <= _version(old) or old.manifest_sha256 == new.manifest_sha256:
            raise ValueError("expected a distinct newer home release")
        if self.old.volumes & self.new.volumes:
            raise ValueError("upgrade must use fresh volumes")
        if self.last_step == "verified":
            valid = self.result == "succeeded"
        elif self.last_step == "restored":
            valid = self.result in ("rolled_back", "failed")
        else:
            valid = self.result == "pending"
        if not valid:
            raise ValueError("inconsistent upgrade progress")
        return self

    def verify_inputs(self, old: ReleaseRef, new: ReleaseRef, backup_sha256: str) -> None:
        """Match both verified manifests and the observed backup digest before use."""
        if old != self.old.release or new != self.new.release or backup_sha256 != self.backup.backup_sha256:
            raise ValueError("release or backup does not match the upgrade record")

    def require(self, registry: HARegistry) -> None:
        # A safe switch requires permission to restore its matching backup as well.
        self.backup.require(registry, "upgrade")
        self.backup.require(registry, "restore")

    @classmethod
    def read(cls, data: bytes, registry: HARegistry) -> Self:
        record = cls.model_validate(read_json(data))
        record.require(registry)
        return record


class Decision(NamedTuple):
    action: Literal["switch", "check", "restore", "done", "stop"]
    record: UpgradeRecord


def reconcile(
    request: UpgradeRecord, saved: UpgradeRecord, active: Deployment | None,
    registry: HARegistry, *, healthy: bool | None = None,
) -> Decision:
    """Compare a retry against durable progress and the observed managed deployment.

    The caller must lock this task, read its latest journal and atomically persist the
    returned record *before* acting. Supply only a fresh observation for this instance.
    None means unknown. False means confirmed failure, not a transient offline device.
    """
    saved = UpgradeRecord.model_validate(saved)
    saved.require(registry)
    if request.last_step != "backed_up" or request != saved.model_copy(
        update={"last_step": "backed_up", "result": "pending"}
    ):
        raise ValueError("different upgrade request")
    if healthy is not None and type(healthy) is not bool:
        raise ValueError("invalid health check")

    def advance(step: Step, result: Result = "pending") -> UpgradeRecord:
        return UpgradeRecord.model_validate({**saved.model_dump(), "last_step": step, "result": result})

    stop = Decision("stop", saved)
    if saved.result != "pending":
        expected = saved.new if saved.result == "succeeded" else saved.old
        if active != expected or saved.result == "failed":
            return stop
        return Decision("done", saved)
    if saved.last_step == "backed_up":
        if active != saved.old or healthy is False:
            return stop
        return Decision("switch", advance("switch_requested"))
    if saved.last_step == "restore_requested":
        if active != saved.old:
            return stop
        if healthy is None:
            return Decision("check", saved)
        if healthy:
            return Decision("done", advance("restored", "rolled_back"))
        return Decision("stop", advance("restored", "failed"))

    # A recorded switch intent cannot be replayed, even if the old volumes still run.
    if active != saved.new:
        return stop
    if healthy is None:
        return Decision("check", advance("switched"))
    if healthy:
        return Decision("done", advance("verified", "succeeded"))
    return Decision("restore", advance("restore_requested"))
