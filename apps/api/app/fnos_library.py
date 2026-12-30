"""Administrator grants specific folders. Viewers get opaque IDs, never paths or credentials."""
import asyncio
import json
import time
from contextlib import suppress
from urllib.parse import unquote, urlsplit
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field

from . import catalog, fnos_library_scan as scan, fnos_storage as storage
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


class Preview(Revision):
    folder: Folder
    target: Folder | None = None


class Confirm(Revision):
    ticket: str = Field(pattern=r"^[a-f0-9]{32}$")
    titles: dict[str, str] = Field(default_factory=dict, max_length=20)


class Action(Revision):
    id: str = Field(pattern=r"^[a-f0-9]{32}$")
    action: str = Field(pattern="^(pause|resume|scan|remove)$")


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
        def cancelled():
            return self.closed or self.records().get(sid) != cfg

        def update(message):
            self.status[sid] = message

        update("正在扫描")
        message = ""
        if cfg.get("target"):
            try:
                message = scan.organize(self.store, sid, cfg, cancelled, update)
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
        return dict(roots=storage.local_roots(), devices=devices, entries=entries, revision=self.store.revision)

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
    result = await checked(scan.show_preview, config)
    _current(request, edit)
    now = time.monotonic()
    lib.previews = {k: v for k, v in lib.previews.items() if v[0] > now and v[1] != _session(request)}
    ticket = uuid4().hex
    unknown = result.pop("unknown")
    lib.previews[ticket] = now + 600, _session(request), edit.revision, config, unknown
    return dict(**result, ticket=ticket, unknown=[i["path"] for i in unknown], name=label(config["folder"]),
                target=label(config["target"]) if edit.target else "")


@admin.post("/confirm")
async def confirm(request: Request, edit: Confirm):
    lib = request.app.state.library
    async with lib.store.lock:
        _current(request, edit)
        item = lib.previews.get(edit.ticket)
        if not item or item[0] <= time.monotonic() or item[1:3] != (_session(request), edit.revision):
            raise HTTPException(409, "预览已失效，请重新核对文件夹")
        config, unknown = item[3:]
        records = lib.records()
        if len(records) >= 32:
            raise HTTPException(422, "已连接 32 个文件夹，请先移除不再使用的连接")
        config = {**config, "overrides": {
            row["path"]: {"version": row["version"], "title": title.strip()}
            for row in unknown if (title := edit.titles.get(row["path"], "")) and len(title) <= 160}}
        for existing in records.values():
            if existing["folder"] == config["folder"] and existing.get("target") == config.get("target"):
                raise HTTPException(409, "这个目录已经添加过了，请在原连接上重新扫描")
            for a, b in ((config, existing), (existing, config)):
                if a.get("target") and b.get("target") and await checked(storage.overlap, a["target"], b["folder"]):
                    raise HTTPException(422, "不能将整理后的片库作为另一项下载来源")
        free = await checked(_check, config, True)
        if free is not None and free <= 0:
            raise HTTPException(422, "目标片库空间不足，请选择其他目录")
        _current(request, edit)
        sid = uuid4().hex
        records[sid] = config
        lib.store.save({scan.KEY: json.dumps(records)})
        lib.previews.pop(edit.ticket, None)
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
        if edit.action == "remove":
            if edit.id in lib.busy:
                raise HTTPException(409, "请先暂停，等待当前文件处理结束后再移除")
            del records[edit.id]
        elif edit.action != "scan":
            records[edit.id]["paused"] = edit.action == "pause"
        if edit.action != "scan":
            lib.store.save({scan.KEY: json.dumps(records)})
        if edit.action == "remove":
            with connect(lib.store.database) as db:
                for table in ("fn_local_media", "fn_local_inbox", "fn_local_imported"):
                    db.execute(f"DELETE FROM {table} WHERE source=?", (edit.id,))
        elif not records[edit.id]["paused"]:
            lib.trigger(edit.id)
        return lib.describe()


@family.get("")
def titles(request: Request):
    items = {}
    for key, _, row in request.app.state.library.media():
        item = {k: row[k] for k in ("title", "year", "season", "episode")}
        items.setdefault(tuple(item.values()), dict(id=key, **item))
    return {"items": sorted(items.values(), key=lambda x: (x["title"], x["year"], x["season"], x["episode"]))}



def match(library, batch, response):
    """Add local results to visible catalog cards without changing the cloud job state."""
    by_title = {}
    for key, _, info in library.media():
        group = catalog._text(info["title"]), bool(info["episode"])
        by_title.setdefault(group, []).append((key, info))
    for card, row in zip(batch.targets, response["results"]):
        records = by_title.get((catalog._text(card.title), card.kind == "tv"), ())
        candidates = [(key, data) for key, data in records
                      if (not card.year or not data["year"] or card.year == data["year"])
                      and (not card.episode or (card.season, card.episode) == (data["season"], data["episode"]))]
        if not candidates or len({data["year"] for _, data in candidates}) > 1:
            continue
        first = min(candidates, key=lambda item: (item[1]["season"], item[1]["episode"]))
        row.update(status="present", entry="detail", reason="本地片库已收录", local=first[0])
        if card.kind == "tv" and not card.episode:
            numbers = {(ep["season"], ep["episode"]) for ep in row["episodes"]}
            numbers.update((data["season"], data["episode"]) for _, data in candidates)
            row["episodes"] = [{"season": s, "episode": e} for s, e in sorted(numbers)]
