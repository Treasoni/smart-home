"""Local, opt-in organization of a selected cloud folder. Never calls the AI."""
import asyncio
import time
from dataclasses import asdict
from pathlib import PurePosixPath

from . import fnos_library_scan as scan, fnos_quality, fnos_skill_plan as plan, fnos_skill_worker as native
from . import fnos_drive_index as index, fnos_steward
from .fnos_drive_index import inventory, pending, received  # also used by the subscription worker
from .database import connect
from .fnos_skill_types import Entry, SkillError
from .fnos_sources import _PRIVATE

MAX_FOLDERS = 50_000
MAX_DEPTH = 64
MAX_ENTRIES = 250_000
MAX_VIDEOS = 50_000
MAX_SOURCES = 12
BATCH = 16
CHANGED = "目录、授权或整理设置已变化，请重新核对。"
SCHEMA = """
CREATE TABLE IF NOT EXISTS fn_drive_index(slot TEXT PRIMARY KEY, scope TEXT, items BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS fn_drive_copies(
    slot TEXT, fingerprint TEXT, state TEXT NOT NULL, PRIMARY KEY(slot, fingerprint));
"""


def initialize(center):
    # A slot belongs to one authorization. A scope belongs to one selected folder.
    # Keep encrypted filenames out of the frequently accessed credential journal.
    center.progress = {}
    with connect(center.store.database) as db:
        db.executescript(SCHEMA + index.SCHEMA)
        for table in ("fn_drive_index", "fn_drive_copies", *index.TABLES):
            db.execute(f"DELETE FROM {table} WHERE slot NOT IN (SELECT slot FROM fn_native)")


def clear(center, slot, *, disconnect=False):
    with connect(center.store.database) as db:
        db.execute("DELETE FROM fn_drive_index WHERE slot=?", (slot,))
        index.clear(center.store, db, slot)
        if disconnect:
            db.execute("DELETE FROM fn_drive_copies WHERE slot=?", (slot,))


def _load(center, slot, config):
    with connect(center.store.database) as db:
        return index.snapshot(center.store, db, slot, config)


def _visible(item):
    return item["film"] and not item.get("ignored")


def label(root):
    return "/" + "/".join(f[1] for f in root)


def titles(center):
    """Family clients see metadata only, never unapproved roots or subtitles."""
    result = []
    with connect(center.store.database) as db:
        for drive, config, rows in index.collections(center.store, db):
            if not config["shared"]:
                continue
            profile = native.profile(center.store, drive)
            try:
                center.journal.read(profile["slot"])
            except SkillError:
                continue
            private = config.get("private", [])
            for fid, item in rows:
                if _visible(item) and item["root"] not in private:
                    result.append(dict(id=fid, drive=drive, **item["film"],
                                       quality=item["quality"], size=item["size"]))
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
    sources = [dict(key=index.root_key(root), label=label(root),
                    shared=active and config["shared"] and index.root_key(root) not in config.get("private", []))
               for root in index.roots(config)]
    completed = status.get("completed", [sources[0]["key"]] if status.get("scanned") else [])
    for source in sources:
        source["scanned"] = source["key"] in completed
    return dict(source=label(config["source"]), sources=sources,
                progress=center.progress.get(drive) or status.get("progress"),
                resume=bool(status.get("resume")) and not running,
                cautious=fnos_steward.mode(center.store) == "cautious",
                target="/" + "/".join(f[1] for f in config["target"]) if config.get("target") else "",
                shared=active and config["shared"], running=running,
                automatic=active and config["automatic"] and (running or not status.get("paused")),
                copy=config.get("copy", False),
                **{k: v for k, v in status.items() if k in (
                    "count", "review", "ignored", "at", "message", "scanned", "copied", "conflicts", "pending")})


def forget(center, slot, config, removed, original):
    """Drop just this root's local entries, not the other roots' corrections or copy receipts."""
    with connect(center.store.database) as db:
        # A legacy blob belongs to the original source even if that is the one being removed.
        previous = index.snapshot(center.store, db, slot, dict(config, source=original))
        kept = {k: v for k, v in previous.items() if v["root"] != removed}
        index.save(center.store, db, slot, config, kept)
        index.reset(db, slot, config["scope"], removed)
    data = center.journal.read(slot)
    status = _status(data, config)
    legacy = [index.root_key(original)] if status.get("scanned") else []
    completed = [key for key in status.get("completed", legacy) if key != removed]
    status.update(**_counts(kept), completed=completed, scanned=bool(completed), progress=None,
                  at=int(time.time()), message="已移除此目录的本机索引，网盘文件未改动。")
    center.journal.put(slot, data)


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
    locations = {index.root_key(root): label(root) for root in index.roots(config)}
    result, total = [], 0
    for fid, item in _load(center, slot, config).items():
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
        location = locations.get(item.pop("root"), "")
        if len(locations) > 1:
            item["path"] = location + "/" + item["path"]
    return dict(total=total, items=result)


def _fid(scope, path, entry):
    return plan.digest([scope, path, native.fingerprint(entry)])[:32]


async def review(center, p, drive, edits):
    """Re-read a single parent and re-check all versions before applying any change."""
    slot, config = p["slot"], p["collection"]
    items = _load(center, slot, config).copy()
    ids = {edit.item for edit in edits}
    if len(ids) != len(edits) or not ids <= items.keys():
        raise SkillError("影片已变化或重复选择，请刷新后重试。")
    parents = {PurePosixPath(items[fid]["path"]).parent for fid in ids}
    locations = {items[fid]["root"] for fid in ids}
    if len(parents) != 1 or len(locations) != 1:
        raise SkillError("一次只能纠正同一目录的影片。")
    if any(not edit.ignore for edit in edits):
        auth = (await center.journal.authorized(drive, slot))["auth"]
        api = native.for_session(drive, auth)
        path = next((root for root in index.roots(config) if index.root_key(root) in locations), None)
        if not path:
            raise SkillError(CHANGED)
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
        item = items[edit.item] = items[edit.item].copy()
        if edit.match:
            film = scan.correction(item["path"], **edit.match.model_dump())
            if not film:
                raise SkillError("请核对片名、年份和季集，避免使用私人资料或多集合并文件。")
            item.update(film=asdict(film), edited=True)
        item["ignored"] = edit.ignore
    return items


def correct(center, p, items):
    slot, config = p["slot"], p["collection"]
    with connect(center.store.database) as db:
        index.save(center.store, db, slot, config, items)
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


SUBTITLES = {".srt", ".ssa", ".ass", ".vtt", ".sub", ".idx", ".sup"}


def _directory(rows):
    """Keep only useful entries in the encrypted checkpoint, never provider tokens."""
    siblings = {e.name.casefold() for e in rows if not e.folder}
    children, files, subs = [], [], {}
    for entry in rows:
        if not plan.safe(entry.name) or entry.name.startswith(("@", "#")) or _PRIVATE.search(entry.name):
            continue
        if entry.folder:
            children.append([entry.id, entry.name, entry.identity])
        elif plan.eligible(entry) and not scan.incomplete(entry.name, siblings):
            files.append(asdict(entry))
        elif PurePosixPath(entry.name).suffix.lower() in SUBTITLES:
            parts = entry.name.casefold().split(".")[:-1]
            for trim in range(1, min(len(parts), 4) + 1):
                stem = ".".join(parts[:len(parts) + 1 - trim])
                subs.setdefault(stem, []).append(entry.name)
    for row in files:
        row["subtitles"] = subs.get(PurePosixPath(row["name"]).stem.casefold(), [])[:12]
    return dict(children=children, files=files, count=len(rows))


class Scan(native.Publisher):
    def __init__(self, center, drive, copy, *, selected=None, arrivals=None):
        self.center, self.store, self.drive = center, center.store, drive
        p = native.profile(self.store, drive)
        self.slot, self.config = p["slot"], p["collection"]
        self.copy = copy
        self.selected = selected
        self.arrivals = arrivals
        self.action = self.config["action"]
        self.scope = self.config["scope"]
        self.copied = self.conflicts = self.pending = 0
        self.progress = dict(folders=0, files=0, reused=0, remaining=0, resumed=0, root="")
        self.complete = False
        self.failed = False

    def check(self):
        p = native.profile(self.store, self.drive)
        if p.get("slot") != self.slot or p.get("collection", {}).get("action") != self.action:
            raise SkillError(CHANGED)
        if self.copy and self.config["automatic"] and fnos_steward.mode(self.store) == "cautious":
            raise SkillError("谨慎模式已暂停自动复制。")

    def inspect_file(self, previous, source, path, entry, single, subtitles):
        fid = _fid(self.scope, path, entry)
        old = previous.get(fid)
        location = index.root_key(source)
        if old and old.get("single") == single and old.get("root") == location:
            self.progress["reused"] += 1
            return fid, dict(old, subtitles=subtitles)
        rel = "/".join([*(f[1] for f in path[len(source):]), entry.name])
        # Never infer a title from a private ancestor above the selected root.
        context = source[-1][1] + "/" + rel
        film = scan.identify(context, {}, single=single)
        if not film and not scan.correction(context, title="待确认"):
            return fid, None
        item = dict(path=rel, root=location, file=plan.digest([entry.identity or entry.id, entry.size]),
                    size=entry.size, quality=fnos_quality.resolution(entry.name) or "",
                    single=single, subtitles=subtitles, film=asdict(film) if film else None)
        if old and old.get("edited"):
            item.update(film=old["film"], edited=True)
        if old and old.get("ignored"):
            item.update(ignored=True)
        return fid, item

    async def walk(self, source, previous, *, leaf=None):
        """Walk iteratively. Checkpoints contain complete pages grouped by directory.
        Re-read the selected root when resuming so removed top-level branches are not resurrected.
        """
        stage = None if leaf else index.Checkpoint(self.store, self.slot, self.scope, source)
        stack, items, queue = [leaf or source], {}, []
        seen = {native.root(self.drive), *(part[0] for part in source)}
        files_seen = {}
        visited = folders = 0
        self.progress.update(root=label(source))
        last = time.monotonic()
        try:
            while stack:
                self.check()
                path = stack.pop()
                folders += 1
                if folders > MAX_FOLDERS:
                    raise SkillError(f"本目录超过 {MAX_FOLDERS} 个文件夹，请分成多个片库目录。")
                if len(path) - len(source) > MAX_DEPTH:
                    raise SkillError(f"本目录的子目录超过 {MAX_DEPTH} 层，请改选下一级。")
                part = stage.load(path) if stage and path != source else None
                if part is None:
                    async with asyncio.timeout(120):
                        part = _directory(await self.ls(path[-1][0]))
                    self.check()
                    if stage:
                        stage.add(path, part)
                else:
                    self.progress["resumed"] += 1
                visited += part["count"]
                if visited > MAX_ENTRIES:
                    raise SkillError(f"本目录超过 {MAX_ENTRIES} 个文件及文件夹，请分开扫描。")
                if not leaf:
                    for child in part["children"]:
                        if child[0] in seen:
                            raise SkillError(CHANGED)
                        seen.add(child[0])
                        stack.append([*path, child])
                self.progress["remaining"] = len(stack)
                for i, raw in enumerate(part["files"]):
                    if i and not i % 200:
                        await asyncio.sleep(0)
                        self.check()
                    metadata = raw.copy()
                    subtitles = metadata.pop("subtitles")
                    entry = Entry(**metadata)
                    identity = entry.identity or entry.id
                    if identity in files_seen:
                        if files_seen[identity] != entry.size:
                            raise SkillError(CHANGED)
                        continue
                    files_seen[identity] = entry.size
                    if entry.id in seen:
                        raise SkillError(CHANGED)
                    fid, item = self.inspect_file(previous, source, path, entry, len(part["files"]) == 1, subtitles)
                    if not item:
                        continue
                    if len(items) >= MAX_VIDEOS:
                        raise SkillError(f"本目录超过 {MAX_VIDEOS} 个视频，请分开扫描。")
                    items[fid] = item
                    self.progress["files"] += 1
                    if self.copy and _visible(item):
                        if fid in previous:
                            queue.append((path, entry, item))
                        else:
                            self.pending += 1
                self.progress["folders"] += 1
                if folders % BATCH == 0 or time.monotonic() - last >= 3:
                    if stage:
                        stage.flush()
                    self.report()
                    await asyncio.sleep(0)
                    last = time.monotonic()
        finally:
            if stage:
                stage.flush()
        return items, queue

    def report(self):
        data = self.center.journal.read(self.slot)
        data["catalog"] = dict(self.status, progress=self.progress)
        self.center.journal.put(self.slot, data)

    async def refresh(self, items):
        """Only verified arrivals inside the selected roots, no copying or unrelated enumeration."""
        changed = items.copy()
        keys = []
        for key, path in self.arrivals.items():
            source = index.source_for(self.config, path)
            if not source:
                keys.append(key)
                continue
            try:
                await native.verify_path(self.drive, self.auth, path)
                found, _ = await self.walk(source, items, leaf=path)
                await native.verify_path(self.drive, self.auth, path)
            except (TimeoutError, SkillError):
                # A deleted/moved folder will be reconciled by the periodic full pass.
                self.check()
                keys.append(key)
                self.failed = True
                continue
            self.check()
            root = index.root_key(source)
            parent = "/".join(f[1] for f in path[len(source):])
            stale = [fid for fid, item in changed.items() if item["root"] == root
                     and item["path"].rpartition("/")[0] == parent]
            for fid in stale:
                del changed[fid]
            changed.update(found)
            keys.append(key)
        self.check()
        with connect(self.store.database) as db:
            index.save(self.store, db, self.slot, self.config, changed)
            index.acknowledge(db, self.slot, self.scope, keys)
        self.status.update(**_counts(changed))
        return "部分新片未能核实，将在定时扫描时重查。" if self.failed else "新片所在目录已更新，其他索引保留。"

    async def process(self):
        config = self.config
        if not native.installed(self.store, self.drive):
            raise SkillError("请先修复网盘连接。")
        self.auth = (await self.center.journal.authorized(self.drive, self.slot))["auth"]
        self.api = native.for_session(self.drive, self.auth)
        if self.copy:
            if not native.supports_copy(self.drive, bool(self.auth.get("cookie"))):
                raise SkillError("当前连接仅支持只读整理。")
            await native.verify_path(self.drive, self.auth, config["target"])
        items = _load(self.center, self.slot, config)
        if self.arrivals:
            return await self.refresh(items)
        queue, errors = [], []
        completed = set(self.status.get("completed", ()))
        if self.status.get("scanned") and not completed:
            completed.add(index.root_key(config["source"]))
        for source in ([self.selected] if self.selected else index.roots(config)):
            root = index.root_key(source)
            self.check()
            try:
                await native.verify_path(self.drive, self.auth, source)
                found, copies = await self.walk(source, items)
                await native.verify_path(self.drive, self.auth, source)
            except (TimeoutError, SkillError) as exc:
                self.check()
                reason = "网盘读取超时，请重试。" if isinstance(exc, TimeoutError) else str(exc)
                errors.append(f"{label(source)} · {reason}")
                continue
            self.check()
            updated = {k: v for k, v in items.items() if v["root"] != root}
            updated.update(found)
            with connect(self.store.database) as db:
                index.save(self.store, db, self.slot, config, updated)
                index.reset(db, self.slot, self.scope, root)
            items = updated
            completed.add(root)
            self.status.update(**_counts(items), scanned=True, completed=list(completed))
            queue.extend(copies)
            self.report()
        if errors:
            raise SkillError(" ".join(errors[:3]) + " 未完成目录保留上次索引。")
        self.complete = True
        self.status.update(resume=len(completed) < len(index.roots(config)))
        if not self.copy:
            return "扫描完成，未修改网盘文件。"
        marks = _receipts(self.center, self.slot, config, (row[2] for row in queue))
        waiting = [row for row in queue if _mark(config, row[2]) not in marks]
        self.pending += max(0, len(waiting) - plan.LIMIT)
        for path, entry, item in waiting[:plan.LIMIT]:
            self.check()
            proposal = _plan(entry, scan.Film(**item["film"]), item)
            mark = _mark(config, item)
            # Commit before any mutation so an interrupted copy is never reissued silently.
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
        self.status = dict(_status(data, self.config), scope=self.scope, paused=True,
                           message=native.INTERRUPTED, resume=not bool(self.arrivals))
        self.center.progress[self.drive] = self.progress
        self.report()
        failed = True
        try:
            message = await self.process()
            self.check()
            failed = False
        except SkillError as exc:
            message = str(exc)
        except Exception:
            message = native.UNCERTAIN if self.copy and self.complete else "扫描未完成，请检查网盘连接后重试。"
        finally:
            self.center.progress.pop(self.drive, None)
        due = self.status.get("due", 0) if self.arrivals else time.time() + native.INTERVAL
        self.status.update(at=int(time.time()), message=message, paused=failed, copied=self.copied,
                           conflicts=self.conflicts, pending=self.pending, due=due)
        if failed and self.config["automatic"]:
            self.status["message"] += " 自动整理已暂停。"
        self.report()


def launch(center, drive, *, copy, selected=None, arrivals=None):
    center.launch(drive, batch=Scan(center, drive, copy, selected=selected, arrivals=arrivals))


def tick(center):
    for drive in native.DRIVES:
        p = native.profile(center.store, drive)
        config = p.get("collection", {})
        if (not config.get("automatic") or drive in center.running or center.busy[drive].locked()
                or not native.installed(center.store, drive)):
            continue
        status = _status(center.journal.read(p["slot"]), config)
        if not status.get("scanned") or status.get("paused"):
            continue
        if status.get("due", 0) <= time.time():
            launch(center, drive, copy=config["copy"] and fnos_steward.mode(center.store) != "cautious")
        elif queue := index.arrivals(center.store, p["slot"], config):
            launch(center, drive, copy=False, arrivals=queue)
