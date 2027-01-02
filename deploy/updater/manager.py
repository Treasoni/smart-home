"""One durable transaction per installation. Only committed services may accept traffic."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from threading import RLock, Thread
import time
import traceback
from uuid import uuid4

from . import channel, snapshot
from .engine import LIBRETV_DATA, PRODUCTS, require

BUSY = {"downloading", "backup", "installing", "verifying", "rollback"}
ATTENTION = "自动恢复未完成。请保留数据卷和备份，联系维护人员。"


class Conflict(Exception):
    pass


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save(path, obj):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(encode(obj))
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)
    sync_dir(path.parent)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def diagnose(stage):
    # Only module and line numbers. Exception strings may include headers,
    # Docker arguments, credentials, paths or data from the family database.
    import sys
    frames = traceback.extract_tb(sys.exc_info()[2])
    locations = [f"{Path(f.filename).name}#{f.lineno}" for f in frames if "/deploy/" in f.filename]
    print(stage, " ".join(locations), flush=True)


class Manager:
    def __init__(self, engine, public_key, initial, root=Path("/state"), gate=Path("/gate")):
        self.engine, self.public_key = engine, public_key
        self.initial = channel.verify(initial, public_key, engine.repository)
        self.root, self.ready = root, gate / "ready"
        self.path = root / "installation.json"
        self.lock = RLock()
        self.thread = None
        self.checking = False
        self.state = {}

    def _save(self, **changes):
        with self.lock:
            record = {**self.state, **changes}
            save(self.path, record)
            self.state = record

    def _gate(self, opened):
        if opened:
            self.ready.touch(mode=0o644, exist_ok=True)
        else:
            self.ready.unlink(missing_ok=True)
        sync_dir(self.ready.parent)

    def _verify(self, release):
        return channel.verify(encode(release), self.public_key, self.engine.repository)

    def startup(self):
        self.root.chmod(0o700)
        self.engine.controls()
        if self.path.exists():
            self.state = channel.parse(self.path.read_bytes())
            require(self.state["schema"] == 1 and self.state["project"] == self.engine.project)
            self._verify(self.state["highest"])
            if self.state["taskId"] is not None:
                require(re.fullmatch("[0-9a-f]{32}", self.state["taskId"]))
            if self.state["offer"]:
                require(self.state["offer"] == self.state["highest"])
        else:
            self.engine.fresh()
            mode = getattr(self.engine, "ha_mode", None)
            require(not self.ready.exists())
            self._save(schema=1, project=self.engine.project, owner=uuid4().hex, highest=self.initial, ha_mode=mode,
                       active=None, phase="initial", job=None, taskId=None, checkedAt=None, message="",
                       offer=None, claimed=False)
        # An existing household cannot turn into a bundled HA install on a
        # Compose re-import. The choice belongs to first installation.
        require(self.state.get("ha_mode") == getattr(self.engine, "ha_mode", None))
        self.engine.bind(self.state["owner"])
        active = self.state["active"]
        if not active:
            # Initial release is saved before creating any resources. A restarted
            # importer may have a different bootstrap version.
            require(self.state["phase"] == "initial" and not self.ready.exists())
            initializing = self.ready.parent / "initializing"
            initializing.touch()
            volumes = self.engine.volume_names(self.state["owner"])
            active = self.engine.prepare(self.state["highest"], volumes)
            self.engine.provision(active["volumes"], first=True)
            self.engine.boot(active)
            initializing.unlink()
            sync_dir(self.ready.parent)
            self._save(phase="idle", active=active)
        else:
            require(not (self.ready.parent / "initializing").exists())
            self._verify(active["release"])
            require(channel.version_tuple(self.state["highest"]["version"]) >=
                    channel.version_tuple(active["release"]["version"]))
            if self.state["phase"] == "attention":
                return
            if self.state["phase"] in BUSY:
                require(self.state["job"] and self.state["taskId"])
                self._recover()
                return
            require(self.state["job"] is None)
            self.engine.boot(active)
        self._gate(True)

    def status(self):
        with self.lock:
            state = self.state
            current = state["active"]["release"]
            offer = state["offer"]
            changes = [s for s in PRODUCTS if offer and offer["images"][s] != current["images"][s]]
            return dict(enabled=True, current=current["version"], latest=offer["version"] if offer else None,
                        notes=offer["notes"] if offer else "", changes=changes, checkedAt=state["checkedAt"],
                        phase="checking" if self.checking else state["phase"], message=state["message"],
                        taskId=state["taskId"], available=bool(offer and state["phase"] != "attention"))

    def request(self, version=None, *, automatic=False):
        with self.lock:
            if self.state["phase"] == "attention":
                raise Conflict("请联系维护人员检查升级服务")
            if self.thread and self.thread.is_alive():
                if version and (not self.state["job"] or self.state["job"]["version"] != version):
                    raise Conflict("已有任务正在进行，请稍后重试")
                return self.status()
            if self.state["phase"] in BUSY or self.state["job"]:
                raise Conflict("正在恢复先前的任务，请稍后重试")
            if version is None:
                self.checking = True
                work = lambda: self._check(automatic)
            else:
                offer = self.state["offer"]
                if not offer or version != offer["version"]:
                    raise Conflict("可用版本已变化，请重新检查")
                self._verify(offer)
                require(channel.allows(offer, self.status()["current"]))
                self._save(phase="downloading", taskId=uuid4().hex, job={"version": version}, message="")
                work = self._upgrade
            self.thread = Thread(target=work, daemon=True)
            self.thread.start()
            return self.status()

    def _latest(self):
        release = self._verify(channel.fetch(self.engine.repository, self.public_key))
        highest = self.state["highest"]
        require(channel.version_tuple(release["version"]) > channel.version_tuple(highest["version"])
                or release == highest)
        return release

    def _check(self, automatic):
        keep_result = automatic and self.state["taskId"] and self.state["phase"] in {"success", "restored", "failed"}
        try:
            release = self._latest()
            current = self.status()["current"]
            possible = channel.allows(release, current)
            message = ""
            phase = "idle"
            if not possible and release["version"] != current:
                phase, message = "failed", "当前版本不支持直接升级，请联系维护人员。"
            elif keep_result and release == self.state["highest"]:
                phase, message = self.state["phase"], self.state["message"]
                possible = False
            self._save(highest=release, offer=release if possible else None, phase=phase,
                       message=message, checkedAt=now())
        except Exception:
            self._save(offer=None, phase=self.state["phase"] if keep_result else "failed",
                       message="检查更新失败，原服务继续运行。请检查网络后重试。")
        finally:
            with self.lock:
                self.checking = False

    def _upgrade(self):
        old, job = self.state["active"], self.state["job"]
        directory = self.root / self.state["taskId"]
        try:
            # Don't apply a withdrawn, stale or silently replaced release.
            require(self._latest() == self.state["offer"])
            self.engine.audit(old)
            self.engine.space(old, self.root)
            target = self.engine.prepare(self.state["offer"], old["volumes"], old)
            self.engine.audit(old)
            self.engine.space(old, self.root)
            job = {**job, "target": target, "started": time.time()}
            self._save(phase="backup", job=job)
            self._gate(False)
            self.engine.stop(old)
            self.engine.validate(old["volumes"])
            manifest = snapshot.capture(old["volumes"], old["ids"]["cinema"], directory,
                                        claimed=self.state["claimed"])
            save(directory / "backup.json", {"project": self.engine.project, "owner": self.state["owner"],
                                              "active": old, "manifest": manifest})
            self._save(phase="installing", job={**job, "manifest": manifest}, claimed=manifest["claimed"])
            if LIBRETV_DATA in target["volumes"] and LIBRETV_DATA not in old["volumes"]:
                self.engine.provision_companion(target, old)
            self.engine.boot(target, old)
            self._save(phase="verifying")
            snapshot.verify(target["volumes"], target["ids"]["cinema"], manifest)
            self.engine.audit(target)
            if LIBRETV_DATA in target["volumes"]:
                message = "中枢、影视墙、LibreTV 与家庭数据均已通过检查。"
            else:
                message = "两个服务与家庭数据均已通过检查。"
            self._commit(target, "success", message)
        except Exception:
            diagnose("升级中断")
            self._recover()

    def _commit(self, deployment, phase, message):
        # Journal first. A crash between this write and opening the gate must
        # only reopen the committed deployment, never restore an older backup.
        job = self.state["job"]
        backup = self.state.get("backup")
        self._save(active=deployment, phase=phase, message=message, job=None, offer=None,
                   backup=self.state["taskId"], downtime=round(time.time() - job["started"], 2),
                   backupBytes=job["manifest"]["size"])
        self._gate(True)
        if backup and backup != self.state["taskId"] and re.fullmatch("[0-9a-f]{32}", backup):
            shutil.rmtree(self.root / backup, ignore_errors=True)

    def _recover(self):
        phase = self.state["phase"]
        old, job = self.state["active"], self.state["job"]
        try:
            if phase == "downloading":
                # No writes or replacements yet. A host reboot may have stopped the services.
                self.engine.boot(old)
                self._save(phase="failed", job=None, offer=None,
                           message="未切换版本，请检查网络、镜像与剩余空间后重新检查。")
                self._gate(True)
            elif phase == "backup":
                self.engine.boot(old)
                self._save(phase="failed", job=None, offer=None,
                           message="备份未完成，已保留原版本。请检查磁盘空间、原账号及密钥。")
                self._gate(True)
            elif phase in {"installing", "verifying", "rollback"}:
                self._gate(False)
                self._verify(job["target"]["release"])
                # At most one restart of an interrupted rollback. Never write
                # into a possibly half-extracted set of recovery volumes.
                attempts = job.get("attempts", 0)
                require(attempts < 2)
                previous = [old, job["target"]]
                if "recovery" in job:
                    previous.append(job["recovery"])
                volumes = self.engine.volume_names(
                    uuid4().hex, old["volumes"]["hub_bridge"],
                    wall_bridge=old["volumes"].get("wall_bridge"), libretv=LIBRETV_DATA in old["volumes"],
                )
                recovery = {**old, "volumes": volumes}
                self._save(phase="rollback", job={**job, "recovery": recovery, "attempts": attempts + 1})
                self.engine.stop(*previous)
                self.engine.provision(volumes, first=False)
                image = old["ids"]["cinema"]
                snapshot.restore(volumes, image, self.root / self.state["taskId"], job["manifest"])
                self.engine.boot(recovery, *previous)
                snapshot.verify(volumes, image, job["manifest"])
                self.engine.audit(recovery)
                self._commit(recovery, "restored", "升级未完成，已恢复原版本及配套数据。")
            else:
                self._gate(True)
        except Exception:
            diagnose("恢复中断")
            self._save(phase="attention", message=ATTENTION, offer=None)
            print(ATTENTION, flush=True)
