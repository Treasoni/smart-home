"""A confirmed collection is staged once, verified, and reduced to one chosen target."""
import json
import logging
import time
from dataclasses import asdict, dataclass, field, replace
from pathlib import PurePosixPath
from types import SimpleNamespace
from uuid import uuid4

from fastapi import HTTPException

from . import fnos_acquire as acquire, fnos_bundle_demo as demo, fnos_bundle_drive as remote
from . import fnos_catalog as catalog, fnos_drive as drive, fnos_extract, providers
from .database import connect
from .fnos_bundle_drive import Entry
from .transfer_types import Account, Share, name_key, root_names

SCHEMA = demo.SCHEMA + """
CREATE TABLE IF NOT EXISTS fn_bundles (
    id TEXT PRIMARY KEY, job TEXT NOT NULL REFERENCES fn_jobs(id), library TEXT NOT NULL,
    plan BLOB NOT NULL, phase TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 0,
    next_run INTEGER, checks INTEGER NOT NULL DEFAULT 0, message TEXT NOT NULL, removed INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS fn_bundle_due ON fn_bundles(library, next_run);
CREATE UNIQUE INDEX IF NOT EXISTS fn_bundle_active ON fn_bundles(job) WHERE phase!='stopped';
"""
MESSAGES = {
    "queued": "等待核对片库与临时目录",
    "creating": "正在核对新建的任务目录",
    "created": "任务目录已建立，等待整包转存",
    "saving": "等待网盘完成转存，正在核对整包清单",
    "renaming": "核对片名、年份和季集编号",
    "moving": "正在确认目标已移入接收目录",
    "cleaning": "已确认目标，正在清理其余临时文件",
    "removing": "正在核对临时内容是否已清理",
    "finishing": "正在确认空任务目录已经移除",
    "done": "临时目录已清理，收录进度以片库为准",
}
DISPLAY = {"created": "creating", "removing": "cleaning", "finishing": "cleaning"}
CLEANUP = {"cleaning", "removing", "finishing"}
MISMATCH = "临时目录或文件与已核对的清单不符，请检查原目录。已暂停清理"


class Conflict(Exception):
    """Safe, operator-facing reason to stop without retrying a write."""


class Waiting(Exception):
    """Only a read may be repeated while an earlier change is unconfirmed."""


class Stale(Exception):
    """A concurrent cancellation or settings change invalidated this step."""


@dataclass(frozen=True, repr=False)
class Plan:
    provider: str
    profile_id: str
    staging: str
    destination: str
    revision: int
    expires: int
    share: Share
    entries: list[Entry]
    target: Entry
    name: str
    count: int
    size: int
    root_id: str = ""
    pending_removal: list[Entry] = field(default_factory=list)

    @property
    def demo(self):
        return self.profile_id == "demo"

    def seal(self, store):
        return store.box.encrypt(json.dumps(asdict(self), ensure_ascii=False).encode())

    @classmethod
    def read(cls, store, row):
        data = json.loads(store.box.decrypt(row["plan"]))
        data["entries"] = [Entry(**item) for item in data["entries"]]
        data["pending_removal"] = [Entry(**item) for item in data.get("pending_removal", [])]
        data["target"] = Entry(**data["target"])
        data["share"] = Share(**data["share"])
        return cls(**data)

    def account(self, store):
        if self.demo and not acquire.live(store):
            return Account("", demo.DESTINATION)
        data = acquire.profile(store, self.provider)
        if (not self.demo and acquire.live(store) and data.get("id") == self.profile_id
                and data.get("staging") == self.staging and data.get("destination") == self.destination):
            return Account(data["credential"], data["destination"])
        raise Conflict("网盘授权或目录已变化，请在原账号手动核对，已停止自动操作")


def _file(entry):
    return drive.File(entry.id, PurePosixPath(entry.path).name, entry.size, entry.path, entry.digest)


def _validate(entries):
    paths = {row.path: row for row in entries}
    if (len(entries) > drive.MAX_ITEMS or sum(r.folder for r in entries) > drive.MAX_FOLDERS
            or len({r.id for r in entries}) != len(entries)
            or len({name_key(r.path) for r in entries}) != len(entries)):
        raise Conflict("清单过大、重复或无法完整核对")
    for entry in entries:
        parent, _, name = entry.path.rpartition("/")
        if (not entry.id or not root_names([name]) or entry.path.startswith("/") or len(entry.path) > 512
                or entry.path.count("/") + int(entry.folder) > drive.MAX_DEPTH
                or (parent and (parent not in paths or not paths[parent].folder))
                or (not entry.folder and entry.size <= 0)):
            raise Conflict("清单目录或大小不完整，请重新读取")


async def inspect(store, card, candidate, expires):
    provider, share_id = candidate.key.split(":", 1)
    if provider not in acquire.DRIVES:
        raise HTTPException(422, "合集仅支持 115、夸克和百度网盘")
    share = Share(share_id, candidate.code)
    revision = store.revision
    try:
        if acquire.live(store):
            profile = acquire.profile(store, provider)
            if not profile.get("staging"):
                raise HTTPException(409, "请先设置独立的网盘临时目录，再核对整包转存")
            identity, staging, dest = profile["id"], profile["staging"], profile["destination"]
            account = Account(profile["credential"], dest)
            try:
                entries = await remote.manifest(provider, account, share)
            except drive.DriveError as error:
                if error.reason == "expired":
                    raise acquire.ExpiredShare() from None
                raise
            if revision != store.revision:
                raise HTTPException(409, "设置已变化，请重新读取")
            existing = await remote.listing(provider, account, dest)
        else:
            identity, staging, dest = "demo", demo.STAGING, demo.DESTINATION
            entries, existing = demo.manifest(candidate.files), []
        _validate(entries)
    except drive.DriveError as error:
        raise HTTPException(422, acquire.message(error.reason)) from None
    except Conflict as error:
        raise HTTPException(422, str(error)) from None
    files = [r for r in entries if not r.folder]
    size = sum(r.size for r in files)
    if len(files) < 2 or size >= 2**53:
        raise HTTPException(422, "请提供可核对的多文件合集。单文件请使用直接转存")
    plans = []
    for row in files:
        name = fnos_extract.suggested_name(card, _file(row))
        if not name or any(name_key(r.path) == name_key(name) for r in existing):
            continue
        renamed = str(PurePosixPath(row.path).with_name(name))
        if any(r != row and name_key(r.path) == name_key(renamed) for r in entries):
            continue
        plans.append(Plan(provider, identity, staging, dest, revision, expires, share, entries, row, name,
                          len(files), size))
    if not plans:
        raise HTTPException(422, "没有可安全提取的目标，或接收目录已有同名文件。将继续查找")
    return plans


def _copied(source, actual):
    """Share IDs can change on import. Only the exact tree becomes the authorized inventory."""
    _validate(actual)
    expected = {row.path: row for row in source}
    for row in actual:
        prior = expected.get(row.path)
        if (not prior or prior.size != row.size or prior.folder != row.folder
                or prior.digest and row.digest != prior.digest):
            raise Conflict(MISMATCH)
    if len(actual) != len(expected):
        raise Waiting


def _same(expected, actual):
    if set(actual) != set(expected) or len(actual) != len(expected):
        raise Conflict(MISMATCH)


class Bundles:
    def __init__(self, jobs):
        self.jobs, self.store = jobs, jobs.store

    def sample(self, job, provider):
        if self.jobs.mode != "manual" or acquire.live(self.store):
            raise HTTPException(409, "请使用模拟片库和仅手动提供模式")
        card = catalog.Card.model_validate(self.jobs.get(job)["target"])
        if not card.year or card.kind == "tv" and not (card.season and card.episode):
            raise HTTPException(422, "请指定有年份的电影或单集")
        stem = f"{card.title}.{card.year}"
        if card.episode:
            base = f"{stem}/Season {card.season:02d}/"
            files = [base + f"E{card.episode:02d}.mkv", base + f"E{card.episode+1:02d}.mkv",
                     base + f"E{card.episode:02d}.预告.mp4", stem + "/说明.txt"]
        else:
            files = [stem + ".mkv", stem + ".预告.mp4", "其他影片.2000.mkv", "说明.txt"]
        host = {"115": "115.com", "quark": "pan.quark.cn", "baidu": "pan.baidu.com"}[provider]
        self.jobs.manual(job, SimpleNamespace(url=f"https://{host}/s/1simulation", label=stem + " 合集",
                                              files=files, code=""))

    def enqueue(self, db, job, offer, ticket, plan):
        uid = uuid4().hex
        if plan.demo:
            demo.Demo(self.store, uid).initialize(db)
        # Hold the existing unique save slot for this episode. Legacy readers see
        # only receipt metadata, never a repeatable request to save the share.
        receipt = acquire.Plan(plan.provider, plan.profile_id, replace(_file(plan.target), name=plan.name),
                               Share(""), plan.expires, plan.revision).receipt(self.store)
        db.execute("INSERT INTO fn_saves(job,offer,ticket,phase,plan) VALUES(?,?,?,'bundle',?)",
                   (job, offer, ticket, receipt))
        db.execute("""INSERT INTO fn_bundles(id,job,library,plan,phase,next_run,message)
                      VALUES(?,?,?,?,'queued',?,?)""",
                   (uid, job, self.jobs.scope, plan.seal(self.store), int(time.time()), MESSAGES["queued"]))

    def listing(self):
        with connect(self.store.database) as db:
            rows = db.execute("""SELECT b.*, j.target, j.status FROM fn_bundles b JOIN fn_jobs j ON j.id=b.job
                                 WHERE b.library=? ORDER BY b.rowid DESC""", (self.jobs.scope,))
            result = []
            for row in rows:
                plan = Plan.read(self.store, row)
                card = catalog.Card.model_validate_json(row["target"])
                title = card.title + (f" · 第{card.season}季第{card.episode}集" if card.episode else "")
                stage = row["phase"]
                paused = stage != "done" and row["next_run"] is None
                result.append({"id": row["id"], "title": title, "provider": providers.DRIVES[plan.provider][0],
                               "retryable": row["status"] != "cancelled" and stage not in ("done", "stopped"),
                               "demo": plan.demo, "phase": "paused" if paused else DISPLAY.get(stage, stage),
                               "message": row["message"], "folder": f"{plan.staging} / fnos-{row['id']}",
                               "name": plan.name, "count": plan.count, "bytes": plan.size, "removed": row["removed"]})
            return result

    def retry(self, uid):
        with self.jobs.transaction() as db:
            row = db.execute("SELECT * FROM fn_bundles WHERE id=? AND library=?", (uid, self.jobs.scope)).fetchone()
            if not row or row["phase"] == "done":
                raise HTTPException(409, "该临时任务已完成或不可用")
            if row["phase"] == "stopped" or self.jobs._get(db, row["job"])["status"] == "cancelled":
                raise HTTPException(409, "订阅已取消，请在网盘中核对临时目录")
            db.execute("UPDATE fn_bundles SET next_run=?, checks=0 WHERE id=?", (int(time.time()), uid))

    @staticmethod
    def stop(db, job):
        row = db.execute("SELECT * FROM fn_bundles WHERE job=? AND phase!='stopped'", (job,)).fetchone()
        if not row or row["phase"] == "done":
            return
        if row["phase"] == "queued":
            db.execute("DELETE FROM fn_saves WHERE job=? AND phase='bundle'", (job,))
            db.execute("DELETE FROM fn_bundle_demo WHERE id=?", (row["id"],))
            db.execute("DELETE FROM fn_bundles WHERE id=?", (row["id"],))
        else:
            # A later subscription may reuse this job ID. Never revive this
            # authorization. Keep the final-write barrier if a move may have run.
            if row["phase"] in ("creating", "created", "saving", "renaming"):
                db.execute("DELETE FROM fn_saves WHERE job=? AND phase='bundle'", (job,))
            db.execute("""UPDATE fn_bundles SET next_run=NULL,phase='stopped',version=version+1,
                          message='订阅已取消，已停止操作，请手动核对原临时目录' WHERE id=?""", (row["id"],))

    async def tick(self):
        with connect(self.store.database) as db:
            row = db.execute("""SELECT * FROM fn_bundles WHERE library=? AND next_run<=?
                                ORDER BY next_run,rowid LIMIT 1""", (self.jobs.scope, int(time.time()))).fetchone()
        if row:
            await Step(self, row).run()


class Step:
    """A single read/verify cycle, with at most one guarded remote mutation."""
    def __init__(self, owner, row):
        self.jobs = owner.jobs
        self.store = owner.store
        self.row = row
        self.plan = Plan.read(self.store, row)
        self.io = demo.Demo(self.store, row["id"]) if self.plan.demo else remote
        self.folder = "fnos-" + row["id"]
        self.phase = row["phase"]
        self.version = row["version"]
        self.before = self.store.revision

    def persist(self, phase, plan=None, *, delay=1, message=None, checks=0, removed=None, arrived=False):
        plan = plan or self.plan
        due = int(time.time()) + delay if delay is not None else None
        with self.jobs.transaction() as db:
            if self.before != self.store.revision or self.row["library"] != self.jobs.scope:
                raise Stale
            job = self.jobs._get(db, self.row["job"])
            if job["status"] == "cancelled":
                raise Stale
            if not db.execute("""UPDATE fn_bundles SET phase=?, plan=?, message=?, version=version+1,
                                 checks=?, next_run=?, removed=COALESCE(?,removed) WHERE id=? AND version=?""",
                              (phase, plan.seal(self.store), message or MESSAGES[phase], checks, due, removed,
                               self.row["id"], self.version)).rowcount:
                raise Stale
            if arrived:
                self.jobs.bundle_arrived(db, job, plan.demo)
        self.phase, self.plan = phase, plan
        self.version += 1

    def barrier(self, phase, plan=None):
        # Called synchronously, after provider preflight, immediately before dispatch.
        # Only persist the *post*-write expectation. Recovery never repeats a request.
        def authorize():
            if phase in ("creating", "saving", "renaming", "moving") and self.jobs.get(self.row["job"])["status"] == "ready":
                raise Conflict("片库已有目标，已停止转存，请核对临时目录")
            if phase in ("creating", "saving") and self.plan.expires <= time.time():
                raise Conflict("分享已过期，请手动核对临时目录")
            self.persist(phase, plan)
            return True
        return authorize

    async def run(self):
        try:
            try:
                await self.advance()
                return
            except Waiting:
                reason = "等待网盘确认上一步，复查不会重复提交"
            except drive.DriveError as error:
                reason = acquire.message(error.reason)
            except Conflict as error:
                if self.phase == "queued":
                    # No write intent yet. Release the reservation so the family can
                    # use another source without ever having to delete a directory.
                    with self.jobs.transaction() as db:
                        row = db.execute("SELECT phase FROM fn_bundles WHERE id=? AND version=?",
                                         (self.row["id"], self.version)).fetchone()
                        if row and row["phase"] == "queued" and self.before == self.store.revision:
                            job = self.jobs._get(db, self.row["job"])
                            Bundles.stop(db, job["id"])
                            if job["status"] not in ("ready", "cancelled"):
                                self.jobs.recheck(db, job)
                    return
                self.persist(self.phase, delay=None, message=str(error))
                return
            except Stale:
                return
            except Exception as error:
                logging.getLogger(__name__).warning("合集等待复查 (%s)", type(error).__name__)
                reason = "网盘返回异常，请核对临时目录"
            n = self.row["checks"] + 1
            self.persist(self.phase, checks=n, delay=min(300, 3 * 2**n) if n < 8 else None, message=reason)
        except Stale:
            pass

    async def advance(self):
        plan = self.plan
        account = plan.account(self.store)
        args = plan.provider, account
        phase = self.phase
        if phase == "creating":
            raise Conflict("未能记录新建目录的标识，请手动核对临时目录，不会按名称接管")
        if phase in ("queued", "created"):
            if plan.revision != self.store.revision or plan.expires <= time.time():
                raise Conflict("设置或分享已变化，已停止转存，请核对临时目录")
            card = catalog.Card.model_validate(self.jobs.get(self.row["job"])["target"])
            state = await self.jobs.library_status(card)
            if state == "present":
                raise Conflict("片库已有目标，已停止转存，请核对临时目录")
            if state != "missing":
                raise Waiting
        if phase == "queued":
            root_id = await self.io.mkdir(*args, plan.staging, self.folder, before_write=self.barrier("creating"))
            self.persist("created", replace(plan, root_id=root_id))
            return

        roots = await self.io.listing(*args, plan.staging)
        found = [r for r in roots if r.id == plan.root_id or name_key(r.path) == name_key(self.folder)]
        expected = Entry(plan.root_id, self.folder, 0, folder=True)
        if phase == "finishing" and not found:
            if not await self.landed(*args):
                raise Conflict("目标文件已变化，请在接收目录核对")
            self.persist("done", delay=None, removed=plan.count - 1)
            return
        if found != [expected] or not plan.root_id or plan.root_id in (account.destination, plan.staging):
            if not found and phase == "created":
                raise Waiting
            raise Conflict("任务目录标识或位置已变化，请检查原目录，已停止操作")
        temp = demo.child(plan.provider, plan.staging, expected)
        if phase == "created":
            await self.io.submit(*args, plan.share, temp, plan.entries,
                                 before_write=self.barrier("saving", replace(plan, share=Share(""))))
            return
        if phase == "finishing":
            raise Waiting

        actual = await self.io.tree(*args, temp)
        if any(r.id in (plan.root_id, plan.staging, account.destination) for r in actual):
            raise Conflict(MISMATCH)
        if phase == "saving":
            _copied(plan.entries, actual)
            target = next(r for r in actual if r.path == plan.target.path)
            plan = replace(plan, entries=actual, target=target)
            if PurePosixPath(target.path).name != plan.name:
                renamed = replace(target, path=str(PurePosixPath(target.path).with_name(plan.name)))
                after = replace(plan, entries=[renamed if r == target else r for r in actual], target=renamed)
                await self.io.rename(*args, temp, target, plan.name, before_write=self.barrier("renaming", after))
                return
        if phase == "renaming":
            if plan.target not in actual and any(r.id == plan.target.id for r in actual):
                raise Waiting
            _same(plan.entries, actual)
        if phase in ("saving", "renaming"):
            card = catalog.Card.model_validate(self.jobs.get(self.row["job"])["target"])
            state = await self.jobs.library_status(card)
            if state == "present":
                raise Conflict("片库已从其他来源收录，已停止提取，请核对临时目录")
            if state != "missing":
                raise Waiting
            remaining = [r for r in plan.entries if r != plan.target]
            await self.io.move(*args, temp, plan.target, before_write=self.barrier("moving", replace(plan, entries=remaining)))
            return

        if not await self.landed(*args):
            if phase == "moving":
                raise Waiting
            raise Conflict("接收目录内的目标文件已变化，已暂停清理")
        if phase == "moving":
            if any(r.id == plan.target.id for r in actual):
                raise Waiting
            self.persist("cleaning", arrived=True)
            return
        if phase not in CLEANUP:
            raise Conflict(MISMATCH)
        if phase == "removing":
            # An asynchronous delete may leave a subset of the old, known IDs
            # visible for a while. A new object at any path is never acceptable.
            if set(plan.entries) < set(actual) <= set(plan.entries + plan.pending_removal):
                raise Waiting
            _same(plan.entries, actual)
            self.persist("cleaning", replace(plan, pending_removal=[]),
                         removed=plan.count - 1 - sum(not r.folder for r in actual))
            return
        _same(plan.entries, actual)
        if actual:
            # Work from the deepest parent. Every folder in the batch must be
            # empty. The adapter re-reads the whole parent immediately before removal.
            prefix = max(actual, key=lambda r: r.path.count("/")).path.rpartition("/")[0]
            key = temp
            if prefix:
                directory = next(r for r in actual if r.path == prefix and r.folder)
                key = temp + "/" + prefix if plan.provider == "baidu" else directory.id
            batch = [r for r in actual if r.path.rpartition("/")[0] == prefix]
            remaining = [r for r in actual if r not in batch]
            entries = [replace(r, path=r.path.rsplit("/", 1)[-1]) for r in batch]
            after = replace(plan, entries=remaining, pending_removal=batch)
            await self.io.remove(*args, key, entries, before_write=self.barrier("removing", after))
        else:
            others = [entry for entry in roots if entry != expected]
            await self.io.remove(*args, plan.staging, [expected], siblings=others, before_write=self.barrier("finishing"))

    async def landed(self, provider, account):
        rows = await self.io.listing(provider, account, account.destination)
        target = replace(self.plan.target, path=self.plan.name)
        return [r for r in rows if r.id == target.id or name_key(r.path) == name_key(target.path)] == [target]
