"""Administrator grants specific folders. Viewers get opaque IDs, never paths or credentials."""
import asyncio
import json
import time
from contextlib import suppress
from dataclasses import asdict
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field

from . import catalog, fnos_library_scan as scan, fnos_quality, fnos_storage as storage, fnos_steward
from .database import connect
from .fnos_requests import Body, Revision, _current, _session

admin = APIRouter(prefix="/fnos/folders")
family = APIRouter(prefix="/api/cinema/local")


class Folder(Body):
    kind: str = Field(default="", max_length=16)
    root: str = Field(default="", max_length=128)
    url: str = Field(default="", max_length=1024)
    user: str = Field(default="", max_length=256)
    password: str = Field(default="", max_length=1024, repr=False)
    path: str = Field(default="", max_length=2048)
    reuse: str = Field(default="", max_length=40)


class Page(Revision):
    page: int = Field(default=0, ge=0, le=scan.LIMIT // scan.PAGE)
    query: str = Field(default="", max_length=160)
    unresolved: bool = False


class Preview(Page):
    folder: Folder
    target: Folder | None = None


class Review(Page):
    id: str = Field(pattern=r"^[a-f0-9]{32}$")
    target: bool = False


class Match(Body):
    title: str = Field(min_length=1, max_length=160)
    year: str = Field(default="", max_length=4)
    season: int = Field(default=0, ge=0, le=99)
    episode: int = Field(default=0, ge=0, le=9999)
    tmdb: int | None = Field(default=None, ge=1, le=2147483647)


class Confirm(Revision):
    ticket: str = Field(pattern=r"^[a-f0-9]{32}$")
    titles: dict[str, str] = Field(default_factory=dict, max_length=20)
    edits: dict[str, Match] = Field(default_factory=dict, max_length=scan.PAGE)
    ignored: dict[str, bool] = Field(default_factory=dict, max_length=scan.PAGE)


class Action(Revision):
    id: str = Field(pattern=r"^[a-f0-9]{32}$")
    action: str = Field(pattern="^(pause|resume|scan|remove|copy_once)$")
    confirmed: bool = False


def label(folder):
    if folder["kind"] == "local":
        root = storage.local_roots().get(folder.get("root"), "本机")
    else:
        address = urlsplit(folder["url"])
        root = address.netloc + unquote(address.path)
    return f"{root} / {folder['path']}" if folder.get("path") else root


def resolve(folder, records):
    if not folder.reuse:
        return storage.validate(folder.model_dump(exclude_defaults=True) | {"path": folder.path})
    sid, _, which = folder.reuse.partition(":")
    saved = records.get(sid, {}).get(which)
    if which not in ("folder", "target") or not saved:
        raise storage.StorageError("连接已变更，请重新选择")
    # Never combine a saved password with a URL supplied by the browser.
    return storage.validate({**saved, "path": folder.path})


def _browse(folder, records):
    config = resolve(folder, records)
    with storage.connect(config) as fs:
        return {"folders": sorted(row.name for row in fs.list() if row.is_dir and not row.name.startswith((".", "@", "#"))),
                "label": label(config)}


def _check(config, write=False):
    if config.get("target"):
        if storage.overlap(config["folder"], config["target"]):
            raise storage.StorageError("下载目录和片库不能相同或互相包含，请重新选择")
        if write:
            with storage.connect(config["target"]) as fs:
                return fs.check(write=True)


async def checked(fn, *args):
    try:
        return await asyncio.to_thread(fn, *args)
    except storage.StorageError as exc:
        raise HTTPException(422, str(exc)) from None
    except (OSError, ValueError, TimeoutError):
        raise HTTPException(422, "暂时无法访问文件夹，请检查连接和权限") from None


class Library:
    def __init__(self, jobs):
        self.store, self.jobs = jobs.store, jobs
        scan.initialize(self.store)
        self.status = {}
        self.pending = set()
        self.once = {}
        self.previews = {}
        self.wake = asyncio.Event()
        self.closed = False
        self.busy = set()

    def records(self):
        return json.loads(self.store.values.get(scan.KEY) or "{}")

    def trigger(self, sid):
        self.status[sid] = "等待扫描"
        self.pending.add(sid)
        self.wake.set()

    async def run(self):
        try:
            while True:
                now = time.monotonic()
                self.previews = {key: item for key, item in self.previews.items()
                                 if item[0] > now and item[2] == self.store.revision}
                if not self.pending:
                    self.pending.update(self.records())
                while self.pending:
                    sid = self.pending.pop()
                    cfg = self.records().get(sid)
                    if cfg and not cfg["paused"]:
                        self.busy.add(sid)
                        try:
                            scope = self.jobs.scope
                        except HTTPException:
                            scope = ""
                        try:
                            await asyncio.to_thread(self.refresh, sid, cfg, scope)
                        except Exception:
                            self.status[sid] = "暂时无法扫描，已保留原片库，请重试"
                        finally:
                            self.busy.discard(sid)
                self.wake.clear()
                with suppress(TimeoutError):
                    await asyncio.wait_for(self.wake.wait(), 90)
        finally:
            self.closed = True

    def refresh(self, sid, cfg, scope):
        current = object()

        def cancelled():
            nonlocal current
            # The copy loop checks this once per block. Parse a potentially
            # large set of saved corrections only after preferences change.
            value = self.store.values.get(scan.KEY)
            if value is not current:
                if self.records().get(sid) != cfg:
                    return True
                current = value
            return self.closed

        def update(message):
            self.status[sid] = message

        update("正在扫描")
        message = ""
        if cfg.get("target"):
            try:
                observe = (self.once.pop(sid, None) != self.store.revision
                           and fnos_steward.mode(self.store) == "cautious")
                message = scan.organize(self.store, sid, cfg, cancelled, update, observe_only=observe)
            except storage.StorageError as exc:
                message = str(exc)
            except OSError:
                message = "下载目录不可用，已暂停复制"
        if cancelled():
            return
        update("正在收录影片")
        try:
            result = scan.scan_folder(self.store, sid, cfg, scope, cancelled)
            if result:
                count, review = result
                update(f"片库 {count} 个视频，待核对 {review} 个" + (" · " + message if message else ""))
        except (storage.StorageError, OSError):
            update("片库暂时无法访问，已保留记录，请检查设备和权限")

    def describe(self):
        entries, devices = [], []
        for sid, config in self.records().items():
            for key in ("folder", "target"):
                if folder := config.get(key):
                    if folder["kind"] != "local":
                        devices.append({"id": sid + ":" + key, "name": label(folder), "kind": folder["kind"]})
            entries.append(dict(id=sid, name=label(config["folder"]), paused=config["paused"],
                                target=label(config["target"]) if config.get("target") else "",
                                status=self.status.get(sid, "等待扫描"), busy=sid in self.busy))
        return dict(roots=storage.local_roots(), devices=devices, entries=entries, revision=self.store.revision,
                    cautious=fnos_steward.mode(self.store) == "cautious")

    def media(self, key=None):
        records = self.records()
        with connect(self.store.database) as db:
            rows = db.execute("SELECT * FROM fn_local_media WHERE id=?", (key,)) if key else db.execute("SELECT * FROM fn_local_media")
            for row in rows:
                source = records.get(row["source"])
                if not source or source["paused"]:
                    continue
                data = json.loads(self.store.box.decrypt(row["info"]))
                yield row["id"], source.get("target") or source["folder"], data


@admin.get("")
async def folders(request: Request):
    return request.app.state.library.describe()


@admin.post("/browse")
async def browse(request: Request, folder: Folder):
    return await checked(_browse, folder, request.app.state.library.records())


@admin.post("/preview")
async def preview(request: Request, edit: Preview):
    _current(request, edit)
    lib = request.app.state.library
    records = lib.records()
    config = dict(folder=await checked(resolve, edit.folder, records), paused=False)
    if edit.target:
        config["target"] = await checked(resolve, edit.target, records)
        await checked(_check, config)
    return await _preview(request, edit, config)


@admin.post("/review")
async def review(request: Request, edit: Review):
    _current(request, edit)
    config = request.app.state.library.records().get(edit.id)
    if not config or (edit.target and not config.get("target")):
        raise HTTPException(404, "文件夹连接已移除")
    return await _preview(request, edit, config, edit.id, edit.target)


async def _preview(request, edit, config, sid="", target=False):
    lib = request.app.state.library
    view = dict(folder=config["target"], overrides=config.get("target_overrides")) if target else config
    imported = await checked(scan.imports, lib.store, sid) if target else None
    result = await checked(scan.show_preview, view, edit.page, edit.query, edit.unresolved, imported)
    _current(request, edit)
    now = time.monotonic()
    lib.previews = {k: v for k, v in lib.previews.items() if v[0] > now and v[1] != _session(request)}
    ticket = uuid4().hex
    unknown = result.pop("unknown")
    versions = {row["path"]: row.pop("version") for row in result["rows"]}
    lib.previews[ticket] = now + 600, _session(request), edit.revision, config, unknown, versions, sid, target
    return dict(**result, ticket=ticket, unknown=[i["path"] for i in unknown], name=label(view["folder"]),
                target=label(view["target"]) if view.get("target") else "")


def _corrections(config, edit, unknown, versions, target):
    changes = {}
    key = "target_overrides" if target else "overrides"
    old = {row["path"]: row["version"] for row in unknown}
    for path, title in edit.titles.items():
        if not title.strip():
            continue
        if path not in old or not scan.correction(path, title=title):
            raise storage.StorageError("请核对预览中的文件和片名")
        changes[path] = {"version": old[path], "title": title.strip()}
    for path, values in edit.edits.items():
        film = scan.correction(path, **values.model_dump()) if path in versions else None
        if not film:
            raise storage.StorageError("请核对预览中的文件、片名和季集")
        changes[path] = {"version": versions[path], "match": asdict(film)}
    for path, ignored in edit.ignored.items():
        if path not in versions:
            raise storage.StorageError("请重新核对要跳过或恢复的文件")
        previous = changes.get(path, config.get(key, {}).get(path, {}))
        if previous.get("version") != versions[path]:
            previous = {"version": versions[path]}
        changes[path] = {**previous, "ignored": ignored}
    if changes:
        with storage.connect(config["target" if target else "folder"]) as fs:
            for path, change in changes.items():
                entry = fs.stat(path)
                if entry.is_dir or entry.version != change["version"]:
                    raise storage.StorageError("文件已变化，请刷新预览后重新核对")
    return {**config, key: {**config.get(key, {}), **changes}}


@admin.post("/confirm")
async def confirm(request: Request, edit: Confirm):
    lib = request.app.state.library
    async with lib.store.lock:
        _current(request, edit)
        item = lib.previews.get(edit.ticket)
        if not item or item[0] <= time.monotonic() or item[1:3] != (_session(request), edit.revision):
            raise HTTPException(409, "预览已失效，请重新核对文件夹")
        config, unknown, versions, sid, target = item[3:]
        records = lib.records()
        if sid and records.get(sid) != config:
            raise HTTPException(409, "连接已变更，请重新核对")
        if not sid and len(records) >= 32:
            raise HTTPException(422, "已连接 32 个文件夹，请先移除不再使用的连接")
        config = await checked(_corrections, config, edit, unknown, versions, target)
        for existing in (() if sid else records.values()):
            if existing["folder"] == config["folder"] and existing.get("target") == config.get("target"):
                raise HTTPException(409, "这个目录已经添加过了，请在原连接上重新扫描")
            for a, b in ((config, existing), (existing, config)):
                if a.get("target") and b.get("target") and await checked(storage.overlap, a["target"], b["folder"]):
                    raise HTTPException(422, "不能将整理后的片库作为另一项下载来源")
        free = None if sid else await checked(_check, config, True)
        if free is not None and free <= 0:
            raise HTTPException(422, "目标片库空间不足，请选择其他目录")
        _current(request, edit)
        if item[0] <= time.monotonic() or lib.previews.get(edit.ticket) is not item:
            raise HTTPException(409, "预览已失效，请重新核对文件夹")
        sid = sid or uuid4().hex
        records[sid] = config
        lib.store.save({scan.KEY: json.dumps(records)})
        lib.previews.pop(edit.ticket, None)
        if not config["paused"]:
            lib.trigger(sid)
        return lib.describe()


@admin.post("/action")
async def change(request: Request, edit: Action):
    lib = request.app.state.library
    async with lib.store.lock:
        _current(request, edit)
        records = lib.records()
        if edit.id not in records:
            raise HTTPException(404, "文件夹连接已移除")
        if edit.action == "copy_once":
            record = records[edit.id]
            if (not edit.confirmed or not record.get("target") or record["paused"]
                    or edit.id in lib.busy or edit.id in lib.once or fnos_steward.mode(lib.store) != "cautious"):
                raise HTTPException(409, "请核对模式与目录状态，确认本次整理。")
            lib.once[edit.id] = lib.store.revision
            lib.trigger(edit.id)
            return lib.describe()
        if edit.action == "remove":
            if edit.id in lib.busy:
                raise HTTPException(409, "请先暂停，等待当前文件处理结束后再移除")
            del records[edit.id]
        elif edit.action != "scan":
            records[edit.id]["paused"] = edit.action == "pause"
        if edit.action != "scan":
            lib.once.pop(edit.id, None)
            lib.store.save({scan.KEY: json.dumps(records)})
        if edit.action == "remove":
            with connect(lib.store.database) as db:
                for table in ("fn_local_media", "fn_local_series", "fn_local_inbox", "fn_local_imported"):
                    db.execute(f"DELETE FROM {table} WHERE source=?", (edit.id,))
        elif not records[edit.id]["paused"]:
            lib.trigger(edit.id)
        return lib.describe()


def _videos(library):
    physical = {}
    for key, folder, row in library.media():
        # A copy target may also be connected as a read-only directory.
        identity = (folder["kind"], folder.get("root") or folder.get("url"), folder.get("path"),
                    row["path"], row["version"])
        if identity in physical and (physical[identity]["tmdb"] or not row.get("tmdb")):
            continue
        item = {k: row.get(k) for k in ("title", "year", "season", "episode", "tmdb", "size")}
        physical[identity] = dict(id=key, **item, quality=fnos_quality.resolution(PurePosixPath(row["path"]).name))

    # A manually matched edition can group sibling editions, but never infer
    # an ID if the same name and year are already used by two distinct works.
    def signature(item):
        return catalog._text(item["title"]), item["year"], bool(item["episode"])

    known = {}
    for item in physical.values():
        if item["tmdb"]:
            known.setdefault(signature(item), set()).add(item["tmdb"])
    for item in physical.values():
        ids = known.get(signature(item), ())
        if len(ids) == 1 and not item["tmdb"]:
            item["group"] = next(iter(ids))
        if len(ids) > 1:
            item["ambiguous"] = True
        yield item


def _order(item):
    return item["season"], item["episode"], fnos_quality.rank(item["quality"]), -item["size"], item["id"]


@family.get("")
def titles(request: Request):
    items = _videos(request.app.state.library)
    return {"items": sorted(items, key=lambda x: (x["title"], x["year"], *_order(x)))}


def match(library, batch, response):
    """Add local results to visible catalog cards without changing the cloud job state."""
    by_title = {}
    for info in _videos(library):
        if info.get("ambiguous") and not info["tmdb"]:
            continue
        group = info["tmdb"] or info.get("group") or catalog._text(info["title"]), bool(info["episode"])
        by_title.setdefault(group, []).append(info)
    for card, row in zip(batch.targets, response["results"]):
        records = by_title.get((catalog._text(card.title), card.kind == "tv"), ())
        exact = by_title.get((card.number, card.kind == "tv"), ())
        candidates = [data for data in (*exact, *records)
                      if (data["tmdb"] or not card.year or not data["year"] or card.year == data["year"])
                      and fnos_quality.accepts(card.quality, data["quality"])
                      and (not card.episode or (card.season, card.episode) == (data["season"], data["episode"]))]
        if not candidates or len({data["year"] for data in candidates if data["year"]}) > 1:
            continue
        first = min(candidates, key=_order)
        row.update(status="present", entry="detail", reason="本地片库已收录", local=first["id"])
        if card.kind == "tv" and not card.episode:
            numbers = {(ep["season"], ep["episode"]) for ep in row["episodes"]}
            numbers.update((data["season"], data["episode"]) for data in candidates)
            row["episodes"] = [{"season": s, "episode": e} for s, e in sorted(numbers)]
