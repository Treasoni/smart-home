"""Local, opt-in organization of a selected cloud folder. Never calls the AI."""
import asyncio
import json
import time
from dataclasses import asdict
from pathlib import PurePosixPath

from . import fnos_library_scan as scan, fnos_quality, fnos_skill_plan as plan, fnos_skill_worker as native
from .database import connect
from .fnos_skill_types import SkillError
from .fnos_sources import _PRIVATE

MAX_FOLDERS = 400
MAX_DEPTH = 12
MAX_ENTRIES = 12000
MAX_VIDEOS = 3000
TOO_LARGE = "网盘目录太大或层级太深。请选较小的影视子目录，原索引已保留。"
CHANGED = "目录、授权或整理设置已变化，请重新核对。"
SCHEMA = """
CREATE TABLE IF NOT EXISTS fn_drive_index(slot TEXT PRIMARY KEY, scope TEXT, items BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS fn_drive_copies(
    slot TEXT, fingerprint TEXT, state TEXT NOT NULL, PRIMARY KEY(slot, fingerprint));
"""


def initialize(center):
    # A slot belongs to one authorization. A scope belongs to one selected folder.
    # Keep encrypted filenames out of the frequently accessed credential journal.
    with connect(center.store.database) as db:
        db.executescript(SCHEMA)
        for table in ("fn_drive_index", "fn_drive_copies"):
            db.execute(f"DELETE FROM {table} WHERE slot NOT IN (SELECT slot FROM fn_native)")


def clear(center, slot, *, disconnect=False):
    with connect(center.store.database) as db:
        db.execute("DELETE FROM fn_drive_index WHERE slot=?", (slot,))
        if disconnect:
            db.execute("DELETE FROM fn_drive_copies WHERE slot=?", (slot,))


def _load(center, slot, scope):
    with connect(center.store.database) as db:
        row = db.execute("SELECT items FROM fn_drive_index WHERE slot=? AND scope=?", (slot, scope)).fetchone()
    return json.loads(center.store.box.decrypt(row[0])) if row else {}


def _save(center, slot, scope, items):
    payload = center.store.box.encrypt(json.dumps(items, ensure_ascii=False).encode())
    with connect(center.store.database) as db:
        db.execute("INSERT OR REPLACE INTO fn_drive_index VALUES(?,?,?)", (slot, scope, payload))


def _visible(item):
    return item["film"] and not item.get("ignored")


def titles(center):
    """Shared metadata only. Recheck the grant after reading each encrypted snapshot."""
    result = []
    for drive in native.DRIVES:
        p = native.profile(center.store, drive)
        config = p.get("collection", {})
        if not config.get("shared") or not native.installed(center.store, drive):
            continue
        try:
            center.journal.read(p["slot"])
        except SkillError:
            continue
        items = _load(center, p["slot"], config["scope"])
        if native.profile(center.store, drive).get("collection") != config:
            continue
        for fid, item in items.items():
            if _visible(item):
                result.append(dict(id=fid, drive=drive, **item["film"], quality=item["quality"], size=item["size"]))
    return result


def _status(data, config):
    status = data.get("catalog", {})
    return status if status.get("scope") == config["scope"] else {}


def _counts(items):
    count = sum(1 for item in items.values() if _visible(item))
    ignored = sum(1 for item in items.values() if item.get("ignored"))
    return dict(count=count, review=len(items) - count - ignored, ignored=ignored)


def summary(center, drive, config, data, active):
    status = _status(data, config)
    running = drive in center.indexing
    return dict(source="/" + "/".join(f[1] for f in config["source"]),
                target="/" + "/".join(f[1] for f in config["target"]) if config.get("target") else "",
                shared=active and config["shared"], running=running,
                automatic=active and config["automatic"] and (running or not status.get("paused")),
                copy=config.get("copy", False),
                **{k: v for k, v in status.items() if k in (
                    "count", "review", "ignored", "at", "message", "scanned", "copied", "conflicts", "pending")})


def _mark(config, item):
    return plan.digest([config["target"][-1], item["file"]])


def _receipts(center, slot, config, entries):
    keys = [_mark(config, item) for item in entries]
    marks = {}
    with connect(center.store.database) as db:
        for index in range(0, len(keys), 500):
            block = keys[index:index + 500]
            query = ",".join("?" for _ in block)
            marks.update(db.execute(
                f"SELECT fingerprint,state FROM fn_drive_copies WHERE slot=? AND fingerprint IN ({query})",
                [slot, *block]))
    return marks


def page(center, p, *, query, offset, review):
    slot, config = p["slot"], p["collection"]
    result, total = [], 0
    for fid, item in _load(center, slot, config["scope"]).items():
        film = item["film"] or {}
        if review and (film or item.get("ignored")):
            continue
        if query and query.casefold() not in (item["path"] + " " + film.get("title", "")).casefold():
            continue
        if offset <= total < offset + 20:
            result.append(dict(id=fid, **item))
        total += 1
    marks = _receipts(center, slot, config, result) if config.get("target") else {}
    for item in result:
        item["receipt"] = marks.get(_mark(config, item)) if marks else None
        del item["file"]
    return dict(total=total, items=result)


def _fid(scope, path, entry):
    return plan.digest([scope, path, native.fingerprint(entry)])[:32]


async def review(center, p, drive, edits):
    """Re-read a single parent and re-check all versions before applying any change."""
    slot, config = p["slot"], p["collection"]
    items = _load(center, slot, config["scope"])
    ids = {edit.item for edit in edits}
    if len(ids) != len(edits) or not ids <= items.keys():
        raise SkillError("影片已变化或重复选择，请刷新后重试。")
    parents = {PurePosixPath(items[fid]["path"]).parent for fid in ids}
    if len(parents) != 1:
        raise SkillError("一次只能纠正同一目录的影片。")
    if any(not edit.ignore for edit in edits):
        auth = (await center.journal.authorized(drive, slot))["auth"]
        api = native.for_session(drive, auth)
        path = config["source"]
        parent = await native.verify_path(drive, auth, path)
        for name in parents.pop().parts:
            folders = [e for e in await api.listing(drive, auth, parent) if e.name == name and e.folder]
            if len(folders) != 1:
                raise SkillError(CHANGED)
            folder = folders[0]
            parent = folder.id
            path = [*path, [parent, name, folder.identity]]
        rows = await api.listing(drive, auth, parent)
        siblings = {e.name.casefold() for e in rows if not e.folder}
        present = {_fid(config["scope"], path, entry) for entry in rows
                   if plan.eligible(entry) and not scan.incomplete(entry.name, siblings)}
        if not ids <= present:
            raise SkillError("影片已变化，请重新扫描后纠正。")
    for edit in edits:
        item = items[edit.item]
        if edit.match:
            film = scan.correction(item["path"], **edit.match.model_dump())
            if not film:
                raise SkillError("请核对片名、年份和季集，避免使用私人资料或多集合并文件。")
            item.update(film=asdict(film), edited=True)
        item["ignored"] = edit.ignore
    return items


def correct(center, p, items):
    slot, config = p["slot"], p["collection"]
    _save(center, slot, config["scope"], items)
    data = center.journal.read(slot)
    data["catalog"].update(**_counts(items))
    center.journal.put(slot, data)


def _plan(entry, film, item):
    # Quark and 115 retain the filename. Give each version its own empty leaf
    # so that correcting a title cannot overwrite another episode or edition.
    destination = PurePosixPath(film.destination(entry.name))
    tag = f"S{film.season:02}E{film.episode:02} " if film.episode else ""
    leaf = tag + (item["quality"] or "原版") + "-" + item["file"][:10]
    folders = (*destination.parent.parts, leaf)
    if not all(map(plan.safe, (*folders, destination.name))):
        raise SkillError("影片名称过长或含特殊字符，请修正后重试。")
    return plan.Plan(entry, folders, destination.stem)


class Scan(native.Publisher):
    def __init__(self, center, drive, copy):
        self.center, self.store, self.drive = center, center.store, drive
        p = native.profile(self.store, drive)
        self.slot, self.config = p["slot"], p["collection"]
        self.copy = copy
        self.action = self.config["action"]
        self.scope = self.config["scope"]
        self.copied = self.conflicts = self.pending = 0

    def check(self):
        p = native.profile(self.store, self.drive)
        if p.get("slot") != self.slot or p.get("collection", {}).get("action") != self.action:
            raise SkillError(CHANGED)

    async def walk(self, source, previous):
        seen = {native.root(self.drive), *(part[0] for part in source)}
        files_seen = {}
        stack, items, queue = [source], {}, []
        visited = folders = 0
        while stack:
            self.check()
            path = stack.pop()
            folders += 1
            if folders > MAX_FOLDERS or len(path) - len(source) > MAX_DEPTH:
                raise SkillError(TOO_LARGE)
            rows = await self.ls(path[-1][0])
            visited += len(rows)
            if visited > MAX_ENTRIES:
                raise SkillError(TOO_LARGE)
            siblings = {e.name.casefold() for e in rows if not e.folder}
            files = []
            for entry in rows:
                if not plan.safe(entry.name) or entry.name.startswith(("@", "#")) or _PRIVATE.search(entry.name):
                    continue
                if entry.id in seen:
                    raise SkillError(CHANGED)
                if entry.folder:
                    seen.add(entry.id)
                    stack.append([*path, [entry.id, entry.name, entry.identity]])
                elif plan.eligible(entry) and not scan.incomplete(entry.name, siblings):
                    identity = entry.identity or entry.id
                    if identity in files_seen:
                        if files_seen[identity] != entry.size:
                            raise SkillError(CHANGED)
                        continue
                    files_seen[identity] = entry.size
                    files.append(entry)
            for entry in files:
                if len(items) >= MAX_VIDEOS:
                    raise SkillError(TOO_LARGE)
                rel = "/".join([*(f[1] for f in path[len(source):]), entry.name])
                fid = _fid(self.scope, path, entry)
                old = previous.get(fid)
                # Include the selected folder itself as context for "movie.mkv"
                # and "Season 01/E02.mkv", never infer from an unselected ancestor.
                context = source[-1][1] + "/" + rel
                film = scan.identify(context, {}, single=len(files) == 1)
                if not film and not scan.correction(context, title="待确认"):
                    continue
                # Physical file identity and size distinguish versions even with identical titles.
                item = dict(path=rel, file=plan.digest([entry.identity or entry.id, entry.size]),
                            size=entry.size, quality=fnos_quality.resolution(entry.name) or "",
                            film=asdict(film) if film else None)
                if old and old.get("edited"):
                    item.update(film=old["film"], edited=True)
                if old and old.get("ignored"):
                    item.update(ignored=True)
                items[fid] = item
                if self.copy and _visible(item):
                    if old:
                        queue.append((path, entry, item))
                    else:
                        self.pending += 1
        return items, queue

    async def process(self):
        config = self.config
        if not native.installed(self.store, self.drive):
            raise SkillError("请先修复网盘连接。")
        self.auth = (await self.center.journal.authorized(self.drive, self.slot))["auth"]
        self.api = native.for_session(self.drive, self.auth)
        source = config["source"]
        await native.verify_path(self.drive, self.auth, source)
        if self.copy:
            if not native.supports_copy(self.drive, bool(self.auth.get("cookie"))):
                raise SkillError("当前连接仅支持只读整理。")
            await native.verify_path(self.drive, self.auth, config["target"])
        previous = _load(self.center, self.slot, self.scope)
        items, queue = await self.walk(source, previous)
        await native.verify_path(self.drive, self.auth, source)
        self.check()
        _save(self.center, self.slot, self.scope, items)
        self.status.update(**_counts(items), scanned=True)
        if not self.copy:
            return "扫描完成，未修改网盘文件。"
        marks = _receipts(self.center, self.slot, config, (row[2] for row in queue))
        waiting = [row for row in queue if _mark(config, row[2]) not in marks]
        self.pending += max(0, len(waiting) - plan.LIMIT)
        for path, entry, item in waiting[:plan.LIMIT]:
            self.check()
            proposal = _plan(entry, scan.Film(**item["film"]), item)
            mark = _mark(config, item)
            # Commit before any mutation. An interrupted or uncertain copy must
            # never be resubmitted by a later scan, even after a restart.
            with connect(self.store.database) as db:
                db.execute("INSERT INTO fn_drive_copies VALUES(?,?,'pending')", (self.slot, mark))
            copied = await self.publish(proposal, path, config["target"])
            with connect(self.store.database) as db:
                db.execute("UPDATE fn_drive_copies SET state=? WHERE slot=? AND fingerprint=?",
                           ("copied" if copied else "skipped", self.slot, mark))
            self.copied += int(copied)
            self.conflicts += int(not copied)
        return "本批完成，原件保留。未确认的副本不会自动重试。"

    async def run(self):
        data = self.center.journal.read(self.slot)
        self.status = dict(_status(data, self.config), scope=self.scope, paused=True, message=native.INTERRUPTED)
        data["catalog"] = self.status
        self.center.journal.put(self.slot, data)
        failed = True
        try:
            async with asyncio.timeout(600):
                message = await self.process()
                self.check()
            failed = False
        except SkillError as exc:
            message = str(exc)
        except Exception:
            message = native.UNCERTAIN if self.copy else "扫描未完成，请检查网盘连接后重试。"
        self.status.update(at=int(time.time()), message=message, paused=failed, copied=self.copied,
                           conflicts=self.conflicts, pending=self.pending, due=time.time() + native.INTERVAL)
        if failed and self.config["automatic"]:
            self.status["message"] += " 自动整理已暂停。"
        data = self.center.journal.read(self.slot)
        data["catalog"] = self.status
        self.center.journal.put(self.slot, data)


def launch(center, drive, *, copy):
    center.launch(drive, batch=Scan(center, drive, copy))


def tick(center):
    for drive in native.DRIVES:
        p = native.profile(center.store, drive)
        config = p.get("collection", {})
        if (not config.get("automatic") or drive in center.running or center.busy[drive].locked()
                or not native.installed(center.store, drive)):
            continue
        status = _status(center.journal.read(p["slot"]), config)
        if status.get("scanned") and not status.get("paused") and status.get("due", 0) <= time.time():
            launch(center, drive, copy=config["copy"])
