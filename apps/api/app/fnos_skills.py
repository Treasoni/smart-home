"""Administrator-only QR pairing, opaque folder selection, and native organizer control."""
import asyncio
import json
import os
import secrets
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field

from . import cloud_oauth, fnos_drive_library as collection, fnos_drive_index as index, fnos_steward, quark_local
from .database import connect
from .transfer_types import name_key
from .fnos_requests import Body, Revision, _current, _session
from .fnos_skill_plan import digest, safe
from .fnos_skill_types import SkillError
from .fnos_skill_worker import (DRIVES, Worker, adapter, bundle, consent, installed, key, profile,
                                refresh_at, root, skill_key, supports_copy, verify_path, web_adapter)
from .transfer_types import Drive

router = APIRouter(prefix="/fnos/skills")
_EXPIRED = "操作已过期，请重新扫码或选择文件夹。"
_TICKET = r"^[0-9a-f]{32}$"


class Select(Revision):
    drive: Drive


class Start(Select):
    client_id: str = Field(default="", max_length=128, repr=False)
    client_secret: str = Field(default="", max_length=128, repr=False)


class Connect(Start):
    oauth: bool = False


class Receive(Select):
    library: str = Field(default="", max_length=32, repr=False)
    enabled: bool
    dedicated: bool = False


class Code(Select):
    ticket: str = Field(pattern=_TICKET, repr=False)


class Browse(Select):
    ticket: str = Field(default="", max_length=32, repr=False)
    offset: int = Field(default=0, ge=0, le=20_000)


class Save(Select):
    inbox: str = Field(max_length=32)
    library: str = Field(max_length=32)
    automatic: bool


class Organize(Select):
    action: Literal["preview", "preview_saved", "scan", "watch", "share_watch", "copy", "pause", "show", "hide", "remove",
                    "add", "add_saved", "forget", "restart"]
    source: str = Field(default="", max_length=32)
    target: str = Field(default="", max_length=32)
    copy_files: bool = Field(default=False, alias="copy")


class Items(Select):
    query: str = Field(default="", max_length=160)
    offset: int = Field(default=0, ge=0, le=collection.MAX_VIDEOS * collection.MAX_SOURCES)
    review: bool = False


class Match(Body):
    title: str = Field(min_length=1, max_length=160)
    year: str = Field(default="", max_length=4)
    season: int = Field(default=0, ge=0, le=99)
    episode: int = Field(default=0, ge=0, le=9999)
    tmdb: int | None = Field(default=None, gt=0, le=2147483647)


class Correction(Body):
    item: str = Field(pattern=_TICKET)
    match: Match | None = None
    ignore: bool = False


class Correct(Select, Correction):
    pass


class Group(Select):
    edits: list[Correction] = Field(min_length=2, max_length=20)


def _binding(request, edit):
    return digest([_session(request), edit.revision, edit.drive])


def _label(path):
    return "/" + "/".join(part[1] for part in path) if path else ""


def _apps(drive):
    if drive == "115":
        return os.getenv("FNOS_SKILL_115_APP_ID", ""), ""
    if drive == "baidu":
        return os.getenv("FNOS_SKILL_BAIDU_KEY", ""), os.getenv("FNOS_SKILL_BAIDU_SECRET", "")
    return "", ""


def _ready(drive):
    client, secret = _apps(drive)
    return drive == "quark" or bool(client and (drive == "115" or secret))


@dataclass(repr=False)
class Pending:
    ticket: str
    binding: str
    challenge: cloud_oauth.Challenge
    expires: float
    poll_at: float
    web: bool
    prepare: bool
    inflight: asyncio.Task | None = None


class Center(Worker):
    def __init__(self, store):
        super().__init__(store)
        collection.initialize(self)
        self.pending = {}
        self.folders = {}

    def public(self):
        model = consent(self.store)
        drives = []
        for drive in DRIVES:
            p = profile(self.store, drive)
            active = bool(installed(self.store, drive))
            row = dict(drive=drive, app_ready=_ready(drive), connected=bool(p), installed=active,
                       web_session=False, destination=_label(p.get("destination")), receiving=False,
                       ai_supported=True, cautious=fnos_steward.mode(self.store) == "cautious",
                       inbox=_label(p.get("inbox")), library=_label(p.get("library")),
                       automatic=bool(active and model and p.get("auto") == model), running=drive in self.running)
            if p:
                data = self.journal.read(p["slot"])
                if p.get("collection"):
                    row["collection"] = collection.summary(self, drive, p["collection"], data, active)
                web = bool(data["auth"].get("cookie"))
                row.update(web_session=web, receiving=bool(web and active and p.get("receive")),
                           ai_supported=supports_copy(drive, web))
                if data.get("receipt"):
                    row["receipt"] = data["receipt"]
                result = data.get("report")
                if data.get("paused") and (not row["running"] or drive in self.indexing):
                    row["automatic"] = False
                if result:
                    row["report"] = result
            drives.append(row)
        return dict(revision=self.store.revision, drives=drives, ai_enabled=bool(model))

    def prune(self):
        now = time.monotonic()
        self.pending = {k: v for k, v in self.pending.items() if v.expires > now}
        self.folders = {k: v for k, v in self.folders.items() if v[0] > now}

    def issue(self, binding, path):
        if not path:
            return ""
        if len(self.folders) >= 8192:
            del self.folders[next(iter(self.folders))]
        ticket = secrets.token_hex(16)
        self.folders[ticket] = (time.monotonic() + 900, binding, path)
        return ticket

    def resolve(self, binding, ticket):
        self.prune()
        if not ticket:
            return []
        value = self.folders.get(ticket)
        if not value or value[1] != binding:
            raise HTTPException(422, _EXPIRED)
        return value[2]

    def tick(self):
        self.prune()
        super().tick()
        collection.tick(self)

    async def close(self):
        self.pending.clear()
        self.folders.clear()
        await super().close()


@asynccontextmanager
async def _idle(request, edit, *, connected=True, require_skill=True):
    center = request.app.state.skills
    drive = edit.drive
    _current(request, edit)
    if center.busy[drive].locked() or drive in center.running:
        raise HTTPException(422, "网盘正在处理中，请稍后再试。")
    async with center.busy[drive]:
        current = profile(center.store, drive)
        if connected is not None and connected != bool(current):
            raise HTTPException(422, "请先断开旧授权。" if current else "请先扫码授权网盘。")
        if require_skill and not installed(center.store, drive):
            raise HTTPException(422, "请先为这个网盘安装整理 Skill。")
        try:
            yield center, current
        except SkillError as exc:
            raise HTTPException(422, str(exc)) from None


@router.get("")
async def status(request: Request):
    return request.app.state.skills.public()


@router.post("/install")
async def install(request: Request, edit: Select):
    async with _idle(request, edit, connected=None, require_skill=False) as (center, current), center.store.lock:
        _current(request, edit)
        drive = edit.drive
        if not installed(center.store, drive):
            changes = {skill_key(drive): json.dumps(bundle(drive), ensure_ascii=False)}
            # A repair must not re-enable a stale automatic job on its own.
            if current.get("collection"):
                current["collection"].update(automatic=False, shared=False)
            if current.get("auto") or current.get("receive") or current.get("collection"):
                current.pop("receive", None)
                changes[key(drive)] = json.dumps(dict(current, auto=""))
            center.store.save(changes)
        return center.public()


@router.post("/start")
async def start(request: Request, edit: Start):
    return await _begin(request, edit, web=edit.drive == "quark", prepare=False)


@router.post("/connect")
async def connect_drive(request: Request, edit: Connect):
    if edit.oauth and edit.drive == "quark":
        raise HTTPException(422, "夸克请直接扫码连接。")
    return await _begin(request, edit, web=not edit.oauth, prepare=True)


def _login(drive):
    return quark_local if drive == "quark" else web_adapter(drive)


async def _begin(request, edit, *, web, prepare):
    async with _idle(request, edit, connected=False, require_skill=not prepare) as (center, _):
        drive = edit.drive
        if prepare:
            bundle(drive)
        info = (edit.client_id.strip(), edit.client_secret.strip())
        if web and any(info):
            raise HTTPException(422, "直接扫码无需填写应用信息。")
        if not web and _ready(drive):
            if any(info):
                raise HTTPException(422, "此网盘已预设扫码方式，无需另填应用信息。")
            info = _apps(drive)
        center.pending.pop(drive, None)
        challenge = await _login(drive).start() if web else await cloud_oauth.start(drive, *info)
        _current(request, edit)
        ticket = secrets.token_hex(16)
        now = time.monotonic()
        center.pending[drive] = Pending(ticket, _binding(request, edit), challenge, now + challenge.expires_in,
                                        now + challenge.interval, web, prepare)
        return dict(ticket=ticket, interval=challenge.interval, expires_in=challenge.expires_in,
                    image=challenge.image, user_code=challenge.user_code)


def _find(center, request, edit):
    center.prune()
    pending = center.pending.get(edit.drive)
    if not pending or pending.ticket != edit.ticket or pending.binding != _binding(request, edit):
        raise HTTPException(410, _EXPIRED)
    return pending


@router.post("/cancel")
async def cancel(request: Request, edit: Code):
    _current(request, edit)
    center = request.app.state.skills
    pending = _find(center, request, edit)
    del center.pending[edit.drive]
    if pending.inflight:
        pending.inflight.cancel()
    return {"ok": True}


@router.post("/poll")
async def poll(request: Request, edit: Code):
    async with _idle(request, edit, connected=False, require_skill=False) as (center, _):
        pending = _find(center, request, edit)
        drive, challenge = edit.drive, pending.challenge
        if time.monotonic() < pending.poll_at:
            return dict(status="waiting", interval=challenge.interval)
        # A long poll can take over 30 seconds. A cancelled QR must release the
        # drive lock promptly, without cancelling the ASGI request itself.
        try:
            pending.inflight = asyncio.create_task((_login(drive) if pending.web else cloud_oauth).poll(challenge))
            auth = await pending.inflight
        except asyncio.CancelledError:
            if center.pending.get(drive) is pending or asyncio.current_task().cancelling():
                raise
            raise HTTPException(410, _EXPIRED) from None
        except HTTPException:
            center.pending.pop(drive, None)
            raise
        finally:
            pending.inflight = None
        _current(request, edit)
        _find(center, request, edit)
        if isinstance(auth, str):
            pending.poll_at = time.monotonic() + challenge.interval
            return dict(status=auth, interval=challenge.interval)
        if pending.prepare and pending.web and not auth.get("cookie"):
            center.pending.pop(drive, None)
            raise HTTPException(422, "未确认网盘登录状态，请重新扫码。")
        async with center.store.lock:
            _current(request, edit)
            _find(center, request, edit)
            del center.pending[drive]
            slot = secrets.token_hex(16)
            changes = {key(drive): json.dumps(dict(slot=slot))}
            if pending.prepare:
                changes[skill_key(drive)] = json.dumps(bundle(drive), ensure_ascii=False)
            center.journal.put(slot, dict(auth=auth, refresh=refresh_at(challenge.token_ttl)))
            try:
                center.store.save(changes)
            except Exception:
                center.journal.remove(slot)
                raise
        return dict(status="connected", interval=challenge.interval, state=center.public())


@router.post("/folders")
async def folders(request: Request, edit: Browse):
    async with _idle(request, edit) as (center, current):
        drive, binding = edit.drive, _binding(request, edit)
        path = center.resolve(binding, edit.ticket)
        auth = (await center.journal.authorized(drive, current["slot"]))["auth"]
        api = web_adapter(drive) if auth.get("cookie") else adapter(drive)
        rows = await api.listing(drive, auth, path[-1][0] if path else root(drive))
        _current(request, edit)
        ancestors = {root(drive), *(part[0] for part in path)}
        selectable = [row for row in rows if row.folder and row.id not in ancestors
                      and safe(row.name) and len(path) < 10]
        options = [dict(label=row.name, ticket=center.issue(binding, [*path, [row.id, row.name, row.identity]]))
                   for row in selectable[edit.offset:edit.offset + 100]]
        return dict(current=dict(ticket=center.issue(binding, path), label=_label(path) or "网盘根目录"),
                    parent=center.issue(binding, path[:-1]) if path else None, folders=options,
                    offset=edit.offset, total=len(selectable), entries=len(rows))


def _overlap(first, second):
    return bool(first and second and (first[-1][0] in {part[0] for part in second}
                                     or second[-1][0] in {part[0] for part in first}))


def _check_destination(destination, inbox, library):
    if _overlap(destination, inbox) or _overlap(destination, library):
        raise HTTPException(422, "自动转存目录不能与已有文件整理的两个目录相同或互相包含。")


async def _dedicated(request, edit, drive, auth):
    """Explicitly create only this fixed child. Never take over a pre-existing folder."""
    api = web_adapter(drive)
    parent, name = root(drive), "影视墙新片"
    rows = await api.listing(drive, auth, parent)
    if any(name_key(row.name) == name_key(name) for row in rows):
        raise SkillError("网盘已有同名项目。请打开「影视墙新片」核对后选择，或改用其他目录。")
    _current(request, edit)
    fid = await api.mkdir(drive, auth, parent, name)
    if not fid or fid == parent or any(row.id == fid for row in rows):
        raise SkillError("未确认新建目录，请在网盘核对。")
    created = [r for r in await api.listing(drive, auth, parent)
               if r.folder and r.name == name and r.id == fid]
    if len(created) != 1 or await api.listing(drive, auth, fid):
        raise SkillError("未能确认新建空目录，请在网盘核对。")
    return [[fid, name, created[0].identity]]


@router.post("/receive")
async def receive(request: Request, edit: Receive):
    drive = edit.drive
    if edit.dedicated and (not edit.enabled or edit.library):
        raise HTTPException(422, "请选择创建新目录或使用已有目录。")
    if not edit.enabled:
        # Revocation must take effect even during a slow, read-only share inspection.
        center = request.app.state.skills
        async with center.store.lock:
            _current(request, edit)
            current = profile(center.store, drive)
            if current.pop("receive", None):
                center.store.save({key(drive): json.dumps(current)})
        return center.public()
    async with _idle(request, edit) as (center, current):
        if not request.app.state.jobs.wall_only:
            raise HTTPException(409, "当前启用了飞牛查库，请先在「飞牛片库」暂停查库。")
        auth = center.journal.read(current["slot"])["auth"]
        if not auth.get("cookie"):
            raise HTTPException(422, "现有授权仅支持整理，请直接扫码连接后再开启转存。")
        path = (center.resolve(_binding(request, edit), edit.library)
                if edit.library else current.get("destination"))
        if edit.dedicated:
            path = await _dedicated(request, edit, drive, auth)
        if not path:
            raise HTTPException(422, "请选择一个专用影视子目录，不能使用网盘根目录。")
        _check_destination(path, current.get("inbox"), current.get("library"))
        _check_output(current, path)
        await verify_path(drive, auth, path)
        if current.get("destination") == path and current.get("receive"):
            _current(request, edit)
            return center.public()
        current.update(destination=path, receive=secrets.token_hex(16))
        async with center.store.lock:
            _current(request, edit)
            center.store.save({key(drive): json.dumps(current)})
    return center.public()


@router.post("/save")
async def save(request: Request, edit: Save):
    async with _idle(request, edit) as (center, current):
        drive, binding = edit.drive, _binding(request, edit)
        if edit.inbox or edit.library:
            inbox = center.resolve(binding, edit.inbox)
            library = center.resolve(binding, edit.library)
            if not inbox or not library or _overlap(inbox, library):
                raise HTTPException(422, "请选两个互不包含的专用子目录。")
            _check_destination(current.get("destination"), inbox, library)
            _check_output(current, inbox, library)
            auth = (await center.journal.authorized(drive, current["slot"]))["auth"]
            if not supports_copy(drive, bool(auth.get("cookie"))):
                raise HTTPException(422, "当前连接仅支持分享转存。")
            for path in (inbox, library):
                await verify_path(drive, auth, path)
            current.update(inbox=inbox, library=library)
        if not current.get("inbox"):
            raise HTTPException(422, "请先选择两个专用子目录。")
        async with center.store.lock:
            _current(request, edit)
            current["auto"] = consent(center.store) if edit.automatic else ""
            if edit.automatic and not current["auto"]:
                raise HTTPException(422, "请先配置 AI 模型 API。")
            center.store.save({key(drive): json.dumps(current)})
    if edit.automatic and fnos_steward.mode(center.store) != "cautious":
        center.launch(drive)
    return center.public()


@router.post("/run")
async def run(request: Request, edit: Select):
    async with _idle(request, edit) as (center, current):
        if not current.get("inbox") or not consent(center.store):
            raise HTTPException(422, "请先配置 AI 模型 API 并选好待整理和影视库目录。")
        # A one-off run after a failed schedule must never opt the household back in.
        if current.get("auto"):
            async with center.store.lock:
                _current(request, edit)
                center.store.save({key(edit.drive): json.dumps(dict(current, auto=""))})
    center.launch(edit.drive, manual=True)
    return center.public()


@router.post("/disconnect")
async def disconnect(request: Request, edit: Select):
    async with _idle(request, edit, require_skill=False) as (center, current), center.store.lock:
        _current(request, edit)
        changes = {key(edit.drive): ""}
        package = installed(center.store, edit.drive)
        if package and skill_key(edit.drive) not in center.store.values:
            changes[skill_key(edit.drive)] = json.dumps(package, ensure_ascii=False)
        center.store.save(changes)
        center.journal.remove(current["slot"])
        collection.clear(center, current["slot"], disconnect=True)
        center.folders.clear()
    return center.public()


def _check_output(current, *paths):
    target = current.get("collection", {}).get("target")
    if any(_overlap(target, path) for path in paths):
        raise HTTPException(422, "请和智能整理的副本目录分开，避免重复整理。")


def _collection(current):
    if not current.get("collection"):
        raise HTTPException(422, "请先选择一个影视子目录并扫描。")
    return current["collection"]


@router.post("/collection/items")
async def items(request: Request, edit: Items):
    async with _idle(request, edit) as (center, current):
        _collection(current)
        return collection.page(center, current, query=edit.query.strip(), offset=edit.offset, review=edit.review)


async def _correct(request, edit, changes):
    async with _idle(request, edit) as (center, current):
        _collection(current)
        items = await collection.review(center, current, edit.drive, changes)
        async with center.store.lock:
            _current(request, edit)
            collection.correct(center, current, items)
            center.store.save({key(edit.drive): json.dumps(current)})
            return center.public()


@router.post("/collection/correct")
async def correct(request: Request, edit: Correct):
    if edit.ignore and edit.match:
        raise HTTPException(422, "请分别修正或忽略影片。")
    return await _correct(request, edit, [edit])


@router.post("/collection/group")
async def correct_group(request: Request, edit: Group):
    if any(e.ignore or not e.match for e in edit.edits):
        raise HTTPException(422, "请核对所有勾选的影片。")
    rows = [e.match for e in edit.edits]
    if len({(r.title, r.year, r.tmdb, r.season, bool(r.episode)) for r in rows}) != 1:
        raise HTTPException(422, "只可同时纠正同一部电影或同一季剧集。")
    return await _correct(request, edit, edit.edits)


@router.post("/collection")
async def organize(request: Request, edit: Organize):
    drive, action = edit.drive, edit.action
    center = request.app.state.skills
    if action in ("pause", "hide"):
        # Revoking the next scan or family view must not wait for a slow provider.
        async with center.store.lock:
            _current(request, edit)
            current = profile(center.store, drive)
            config = _collection(current)
            if action == "pause":
                config.update(automatic=False, action=secrets.token_hex(16))
            else:
                config["shared"] = False
            center.store.save({key(drive): json.dumps(current)})
        return center.public()

    async with _idle(request, edit, require_skill=action != "remove") as (center, current):
        binding = _binding(request, edit)
        selected = removed = None
        if action in ("preview_saved", "share_watch", "add_saved") and (edit.source or edit.target or edit.copy_files):
            raise HTTPException(422, "此操作仅使用已选目录，只读扫描。")
        if action in ("preview", "preview_saved"):
            # Reuse the same account-bound folder identity. Scan revalidates
            # every ancestor before reading and again before saving its index.
            source = current.get("destination") if action == "preview_saved" else center.resolve(binding, edit.source)
            if not source or current.get("collection") or edit.target or edit.copy_files:
                raise HTTPException(422, "请选择一个专用影视子目录。更换前请先移除旧索引。")
            config = current["collection"] = dict(scope=secrets.token_hex(16), action=secrets.token_hex(16),
                                                  source=source, shared=False, automatic=False, copy=False)
        else:
            config = _collection(current)
            status = collection.summary(center, drive, config, center.journal.read(current["slot"]), True)
            if action in ("add", "add_saved", "forget"):
                if status["automatic"] or edit.copy_files or edit.target:
                    raise HTTPException(422, "请先暂停定时整理，单独管理片库目录。")
                roots = index.roots(config)
                if action == "forget":
                    kept = [r for r in roots if index.root_key(r) != edit.source]
                    if not kept or len(kept) != len(roots) - 1:
                        raise HTTPException(422, "请保留至少一个目录，或使用移除索引。")
                    removed = edit.source
                    original = config["source"]
                    config["source"], config["extra"] = kept[0], kept[1:]
                    config["private"] = [k for k in config.get("private", []) if k != removed]
                else:
                    selected = (current.get("destination") if action == "add_saved"
                                else center.resolve(binding, edit.source))
                    if not selected or any(_overlap(selected, r) for r in roots):
                        raise HTTPException(422, "请选择与已有片库互不包含的目录。")
                    if len(roots) >= collection.MAX_SOURCES:
                        raise HTTPException(422, "一个网盘最多添加 12 个片库目录。")
                    _check_output(current, selected)
                    config.setdefault("extra", []).append(selected)
                    if config.get("shared"):
                        config.setdefault("private", []).append(index.root_key(selected))
                config.update(action=secrets.token_hex(16), automatic=False, copy=False)
            elif action == "remove":
                del current["collection"]
            elif action == "show":
                if not any(root["scanned"] for root in status["sources"]):
                    raise HTTPException(422, "请先完成至少一个目录的预览。")
                config["shared"] = True
                config["private"] = [root["key"] for root in status["sources"] if not root["scanned"]]
            else:
                if status["automatic"]:
                    raise HTTPException(422, "请先暂停自动整理。")
                if action not in ("scan", "restart") and not all(root["scanned"] for root in status["sources"]):
                    raise HTTPException(422, "请先完成预览。")
                if edit.copy_files:
                    if action not in ("copy", "watch"):
                        raise HTTPException(422, "只读扫描不支持复制。")
                    target = center.resolve(binding, edit.target) if edit.target else config.get("target")
                    if not target or any(_overlap(r, target) for r in index.roots(config)) or any(
                            _overlap(current.get(k), target) for k in ("destination", "inbox", "library")):
                        raise HTTPException(422, "请选择独立的副本目录，不能与来源、转存或 AI 目录互相包含。")
                    config["target"] = target
                elif action == "copy" or edit.target:
                    raise HTTPException(422, "请先确认复制到指定网盘目录。")
                if action == "share_watch":
                    config.update(shared=True, private=[])
                config.update(action=secrets.token_hex(16), automatic=action in ("watch", "share_watch"),
                              copy=edit.copy_files)

        async with center.store.lock:
            _current(request, edit)
            center.store.save({key(drive): json.dumps(current)})
            if action == "remove":
                collection.clear(center, current["slot"])
            elif removed:
                collection.forget(center, current["slot"], config, removed, original)
            elif action == "restart":
                with connect(center.store.database) as db:
                    index.reset(db, current["slot"], config["scope"])
    if action in ("preview", "preview_saved", "scan", "copy", "watch", "share_watch", "add", "add_saved", "restart"):
        copy = config["copy"] and (not config["automatic"] or fnos_steward.mode(center.store) != "cautious")
        collection.launch(center, drive, copy=copy, selected=selected)
    return center.public()
