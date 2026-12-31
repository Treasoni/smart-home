"""Bounded native-drive runs with a persistent, encrypted copy journal."""
import asyncio
import json
import sqlite3
import time
from pathlib import PurePosixPath

from . import fnos_discovery, fnos_skill_open, fnos_skill_quark, settings
from . import fnos_skill_plan as plan
from .database import connect
from . import fnos_steward
from .fnos_skill_types import Entry, SkillError
from .transfer_types import name_key

DRIVES = ("quark", "baidu", "115")
_ADAPTERS = {"quark": "quark-web", "baidu": "baidu-xpan", "115": "115-open"}
INTERVAL = 1800
CHANGED = "目录或模型设置已变更，请重新核对后再整理。"
INTERRUPTED = "上次任务中断，请核对网盘。已提交的文件不会自动重试。"
UNCERTAIN = "无法确认复制结果，已停止。请在网盘核对原件和副本，不要重复提交。"


def adapter(drive):
    return fnos_skill_quark if drive == "quark" else fnos_skill_open


def web_adapter(drive):
    if drive == "baidu":
        from . import fnos_baidu_qr
        return fnos_baidu_qr
    if drive == "115":
        from . import fnos_115_qr
        return fnos_115_qr
    return adapter(drive)


def for_session(drive, auth):
    return web_adapter(drive) if auth.get("cookie") else adapter(drive)


def supports_copy(drive, web):
    return not web or getattr(web_adapter(drive), "SUPPORTS_COPY", True)


def root(drive):
    return "/" if drive == "baidu" else "0"


def key(drive):
    return "FNOS_NATIVE_" + drive


def profile(store, drive):
    return json.loads(store.values.get(key(drive)) or "{}")


def skill_key(drive):
    return "FNOS_DRIVE_SKILL_" + drive


def bundle(drive):
    """Only the fixed adapters bundled with this service can be installed."""
    backend = adapter(drive)
    if not all(callable(getattr(backend, name, None)) for name in ("listing", "mkdir", "copy")):
        raise SkillError("缺少网盘组件，请更新影视墙后再安装。")
    return {"adapter": _ADAPTERS[drive], "version": 1, "instructions": plan.instructions()}


def installed(store, drive):
    # Before per-drive installation, a native grant already included this exact
    # Skill. Recognize it without modifying tokens, preferences, or the revision.
    saved = store.values.get(skill_key(drive))
    if saved is None and not profile(store, drive):
        return None
    try:
        current = bundle(drive)
        package = current if saved is None else json.loads(saved)
        if package == current:
            return package
    except (ValueError, RecursionError, SkillError):
        pass
    return None


def consent(store):
    model = fnos_discovery.personal(store)
    return plan.digest(model) if model else ""


def refresh_at(seconds):
    ttl = seconds if type(seconds) is int and seconds > 0 else 3600
    return time.time() + ttl - min(300, ttl // 5)


def report(message, copied=0, skipped=0):
    return dict(message=message, copied=copied, skipped=skipped, at=int(time.time()))


class Journal:
    """Token rotations and copy receipts do not change the administrator's settings revision."""
    def __init__(self, store):
        self.store = store
        with connect(store.database) as db:
            db.execute("CREATE TABLE IF NOT EXISTS fn_native (slot TEXT PRIMARY KEY, payload BLOB NOT NULL)")
            slots = {profile(store, d).get("slot") for d in DRIVES}
            for row in db.execute("SELECT slot FROM fn_native").fetchall():
                if row[0] not in slots:
                    db.execute("DELETE FROM fn_native WHERE slot=?", (row[0],))

    def put(self, slot, data):
        with connect(self.store.database) as db:
            db.execute("INSERT OR REPLACE INTO fn_native VALUES(?,?)",
                       (slot, self.store.box.encrypt(json.dumps(data).encode())))

    def read(self, slot):
        with connect(self.store.database) as db:
            row = db.execute("SELECT payload FROM fn_native WHERE slot=?", (slot,)).fetchone()
        if row is None:
            raise SkillError("本机授权记录不可用，请断开后重新扫码。")
        return json.loads(self.store.box.decrypt(row[0]))

    def remove(self, slot):
        with connect(self.store.database) as db:
            db.execute("DELETE FROM fn_native WHERE slot=?", (slot,))

    async def authorized(self, drive, slot):
        data = self.read(slot)
        if drive != "quark" and not data["auth"].get("cookie") and time.time() >= data["refresh"]:
            auth = await fnos_skill_open.refresh(drive, data["auth"])
            data.update(auth=auth, refresh=refresh_at(auth.get("_expires_in")))
            self.put(slot, data)
        return data


def fingerprint(entry):
    return plan.digest([entry.id, entry.name, entry.size, entry.identity])


async def verify_path(drive, auth, path):
    if not path:
        raise SkillError(CHANGED)
    parent = root(drive)
    for fid, name, identity in path:
        children = await for_session(drive, auth).listing(drive, auth, parent)
        if Entry(fid, name, True, identity=identity) not in children:
            raise SkillError(CHANGED)
        parent = fid
    return parent


async def prepare_folder(drive, auth, base, folders, check, avoid=None):
    # Existing parents may be reused, but never a pre-existing leaf, even when empty.
    api = for_session(drive, auth)
    parent = base[-1][0]
    path = list(base)
    ancestors = {avoid, root(drive), parent}
    for index, name in enumerate(folders):
        rows = await api.listing(drive, auth, parent)
        matches = [row for row in rows if name_key(row.name) == name_key(name)]
        if matches:
            if (len(matches) != 1 or not matches[0].folder or matches[0].name != name
                    or index == len(folders) - 1):
                return None
            child = matches[0].id
            entry = matches[0]
        else:
            check()
            child = await api.mkdir(drive, auth, parent, name)
            new = [r for r in await api.listing(drive, auth, parent) if r.id == child and r.name == name and r.folder]
            if not child or any(row.id == child for row in rows) or len(new) != 1:
                raise SkillError(UNCERTAIN)
            entry = new[0]
        if child in ancestors:
            raise SkillError(CHANGED)
        ancestors.add(child)
        path.append([child, name, entry.identity])
        parent = child
    return path


class Publisher:
    """Verified same-drive copy shared by opt-in AI and local rules."""
    async def ls(self, folder):
        return await self.api.listing(self.drive, self.auth, folder)

    async def publish(self, item, origin, library):
        source = item.source
        inbox = await verify_path(self.drive, self.auth, origin)
        await verify_path(self.drive, self.auth, library)
        if source not in await self.ls(inbox):
            return False
        path = await prepare_folder(self.drive, self.auth, library, item.folders, self.check, inbox)
        if not path:
            return False
        await verify_path(self.drive, self.auth, origin)
        folder = await verify_path(self.drive, self.auth, path)
        if source not in await self.ls(inbox) or await self.ls(folder):
            raise SkillError(CHANGED)
        name = item.base + PurePosixPath(source.name).suffix if self.drive == "baidu" else source.name
        self.check()
        await self.api.copy(self.drive, self.auth, source, folder, name)
        result = await self.ls(folder)
        if (len(result) != 1 or result[0].folder or result[0].name != name or result[0].size != source.size
                or result[0].id == source.id or (source.identity and source.identity == result[0].identity)
                or source not in await self.ls(inbox)):
            raise SkillError(UNCERTAIN)
        return True


class Batch(Publisher):
    def __init__(self, center, drive, manual):
        self.manual = manual
        self.center, self.drive = center, drive
        self.store = center.store
        self.profile = profile(self.store, drive)
        self.slot = self.profile["slot"]
        self.model = fnos_discovery.personal(self.store)
        self.inbox = self.profile["inbox"][-1][0]
        self.library = self.profile["library"][-1][0]
        self.copied = self.skipped = 0

    def check(self):
        if not self.manual and fnos_steward.mode(self.store) == "cautious":
            raise SkillError("谨慎模式已暂停后台 AI 整理。")
        if (not self.model or self.model != fnos_discovery.personal(self.store)
                or profile(self.store, self.drive) != self.profile):
            raise SkillError(CHANGED)

    def persist(self):
        self.center.journal.put(self.slot, self.data)

    async def process(self):
        package = installed(self.store, self.drive)
        if not package:
            raise SkillError("请先为这个网盘安装最新的整理 Skill。")
        self.data = await self.center.journal.authorized(self.drive, self.slot)
        self.auth = self.data["auth"]
        self.api = for_session(self.drive, self.auth)
        if not supports_copy(self.drive, bool(self.auth.get("cookie"))):
            raise SkillError("当前连接仅支持分享转存，请改用开放平台授权整理已有文件。")
        for path in ("inbox", "library"):
            await verify_path(self.drive, self.auth, self.profile[path])
        files = [f for f in await self.ls(self.inbox) if plan.eligible(f)]
        # Only retain marks while a given file is still present in this pair of folders.
        scope = plan.digest([self.profile["inbox"], self.profile["library"]])
        marks = self.data.get("marks", {}) if self.data.get("scope") == scope else {}
        model = plan.digest(self.model)
        changed = model != self.data.get("model")
        self.data.update(scope=scope, marks=marks, model=model)
        present = {fingerprint(f) for f in files}
        for old in set(marks) - present:
            del marks[old]
        queue = [f for f in files if fingerprint(f) not in marks]
        if self.manual or changed:
            queue.extend(f for f in files if marks.get(fingerprint(f)) == "skipped")
        if changed:
            for f in queue:
                marks.pop(fingerprint(f), None)
        if not queue:
            self.persist()
            return "待整理目录中没有新的可识别视频。"
        chosen = queue[:plan.LIMIT]
        self.check()
        with settings.using(self.store.values):
            items = await plan.classify(self.model, chosen, prompt=package["instructions"])
        self.check()
        selected = {i.source for i in items}
        for f in chosen:
            if f not in selected:
                marks[fingerprint(f)] = "skipped"
                self.skipped += 1
        self.persist()
        for item in items:
            # Commit before the first mutation. Never resubmit on a lost reply or restart.
            self.check()
            fid = fingerprint(item.source)
            marks[fid] = "pending"
            self.persist()
            if await self.publish(item, self.profile["inbox"], self.profile["library"]):
                self.copied += 1
                marks[fid] = "copied"
            else:
                self.skipped += 1
                marks[fid] = "skipped"
            self.persist()
        return ("本批完成，仍有新视频等待下一批。" if len(queue) > len(chosen)
                else "本批整理完成。未确认的影片和已有目标已跳过，原文件保留。")

    async def run(self):
        data = self.center.journal.read(self.slot)
        # An interrupted write must not resume unattended after a restart.
        data.update(due=time.time() + INTERVAL, paused=True, report=report(INTERRUPTED))
        self.center.journal.put(self.slot, data)
        failed = True
        try:
            async with asyncio.timeout(600):
                message = await self.process()
            failed = False
        except SkillError as exc:
            message = str(exc)
        except Exception:
            # Neither exception strings nor raw HTTP responses belong in logs/status.
            message = UNCERTAIN
        data = self.center.journal.read(self.slot)
        pending = list(data.get("marks", {}).values()).count("pending")
        if pending:
            message += f" 另有 {pending} 项结果未确认，请核对网盘，系统不会自动重试。"
        if failed and self.profile.get("auto"):
            message += " 自动整理已暂停。"
        data.update(due=time.time() + INTERVAL, paused=failed, report=report(message, self.copied, self.skipped))
        self.center.journal.put(self.slot, data)


class Worker:
    def __init__(self, store):
        self.store = store
        self.journal = Journal(store)
        self.busy = {d: asyncio.Lock() for d in DRIVES}
        self.running = {}
        self.indexing = set()

    def launch(self, drive, *, manual=False, batch=None):
        if drive in self.running or self.busy[drive].locked():
            raise SkillError("网盘正在处理其他请求，请稍后再试。")
        if batch is None:
            batch = Batch(self, drive, manual)
        else:
            self.indexing.add(drive)

        async def run():
            try:
                async with self.busy[drive]:
                    await batch.run()
            except (sqlite3.Error, SkillError):
                # Fail closed on unavailable local state; never start a copy without a receipt.
                return
            finally:
                self.running.pop(drive, None)
                self.indexing.discard(drive)
        self.running[drive] = asyncio.create_task(run(), name="organize-" + drive)

    def tick(self):
        if fnos_steward.mode(self.store) == "cautious" or fnos_discovery.needs_confirmation(self.store):
            return
        for drive in DRIVES:
            p = profile(self.store, drive)
            if (drive in self.running or self.busy[drive].locked() or not p.get("auto")
                    or p["auto"] != consent(self.store) or not installed(self.store, drive)):
                continue
            data = self.journal.read(p["slot"])
            if not data.get("paused") and data.get("due", 0) <= time.time():
                self.launch(drive)

    async def schedule(self):
        while True:
            try:
                self.tick()
            except (sqlite3.Error, SkillError):
                pass
            await asyncio.sleep(30)

    async def close(self):
        tasks = list(self.running.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
