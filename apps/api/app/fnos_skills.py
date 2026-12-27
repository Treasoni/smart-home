"""Administrator-only QR pairing, opaque folder selection, and native organizer control."""
import json
import os
import secrets
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field

from . import cloud_oauth, quark_local
from .fnos_requests import Revision, _current, _session
from .fnos_skill_plan import digest, safe
from .fnos_skill_types import SkillError
from .fnos_skill_worker import (DRIVES, Worker, adapter, bundle, consent, installed, key, profile,
                                refresh_at, root, skill_key, verify_path)
from .transfer_types import Drive

router = APIRouter(prefix="/fnos/skills")
_EXPIRED = "操作已过期，请重新扫码或选择文件夹。"
_TICKET = r"^[0-9a-f]{32}$"


class Select(Revision):
    drive: Drive


class Start(Select):
    client_id: str = Field(default="", max_length=128, repr=False)
    client_secret: str = Field(default="", max_length=128, repr=False)


class Code(Select):
    ticket: str = Field(pattern=_TICKET, repr=False)


class Browse(Select):
    ticket: str = Field(default="", max_length=32, repr=False)


class Save(Select):
    inbox: str = Field(max_length=32)
    library: str = Field(max_length=32)
    automatic: bool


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


class Center(Worker):
    def __init__(self, store):
        super().__init__(store)
        self.pending = {}
        self.folders = {}

    def public(self):
        model = consent(self.store)
        drives = []
        for drive in DRIVES:
            p = profile(self.store, drive)
            active = bool(installed(self.store, drive))
            row = dict(drive=drive, app_ready=_ready(drive), connected=bool(p), installed=active,
                       inbox=_label(p.get("inbox")), library=_label(p.get("library")),
                       automatic=bool(active and model and p.get("auto") == model), running=drive in self.running)
            if p:
                data = self.journal.read(p["slot"])
                result = data.get("report")
                if data.get("paused") and not row["running"]:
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
            if current.get("auto"):
                changes[key(drive)] = json.dumps(dict(current, auto=""))
            center.store.save(changes)
        return center.public()


@router.post("/start")
async def start(request: Request, edit: Start):
    async with _idle(request, edit, connected=False) as (center, _):
        drive = edit.drive
        info = (edit.client_id.strip(), edit.client_secret.strip())
        if _ready(drive):
            if any(info):
                raise HTTPException(422, "此网盘已预设扫码方式，无需另填应用信息。")
            info = _apps(drive)
        challenge = (await quark_local.start() if drive == "quark"
                     else await cloud_oauth.start(drive, *info))
        _current(request, edit)
        ticket = secrets.token_hex(16)
        now = time.monotonic()
        center.pending[drive] = Pending(ticket, _binding(request, edit), challenge, now + challenge.expires_in,
                                        now + challenge.interval)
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
    _find(center, request, edit)
    del center.pending[edit.drive]
    return {"ok": True}


@router.post("/poll")
async def poll(request: Request, edit: Code):
    async with _idle(request, edit, connected=False) as (center, _):
        pending = _find(center, request, edit)
        drive, challenge = edit.drive, pending.challenge
        if time.monotonic() < pending.poll_at:
            return dict(status="waiting", interval=challenge.interval)
        try:
            auth = await (quark_local.poll(challenge) if drive == "quark" else cloud_oauth.poll(challenge))
        except HTTPException:
            center.pending.pop(drive, None)
            raise
        _current(request, edit)
        _find(center, request, edit)
        if isinstance(auth, str):
            pending.poll_at = time.monotonic() + challenge.interval
            return dict(status=auth, interval=challenge.interval)
        async with center.store.lock:
            _current(request, edit)
            _find(center, request, edit)
            del center.pending[drive]
            slot = secrets.token_hex(16)
            center.journal.put(slot, dict(auth=auth, refresh=refresh_at(challenge.token_ttl)))
            try:
                center.store.save({key(drive): json.dumps(dict(slot=slot))})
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
        rows = await adapter(drive).listing(drive, auth, path[-1][0] if path else root(drive))
        _current(request, edit)
        ancestors = {root(drive), *(part[0] for part in path)}
        options = [dict(label=row.name, ticket=center.issue(binding, [*path, [row.id, row.name, row.identity]]))
                   for row in rows if row.folder and row.id not in ancestors and safe(row.name) and len(path) < 10]
        return dict(current=dict(ticket=center.issue(binding, path), label=_label(path) or "网盘根目录"),
                    parent=center.issue(binding, path[:-1]) if path else None, folders=options)


@router.post("/save")
async def save(request: Request, edit: Save):
    async with _idle(request, edit) as (center, current):
        drive, binding = edit.drive, _binding(request, edit)
        if edit.inbox or edit.library:
            inbox = center.resolve(binding, edit.inbox)
            library = center.resolve(binding, edit.library)
            if (not inbox or not library or inbox[-1][0] in {part[0] for part in library}
                    or library[-1][0] in {part[0] for part in inbox}):
                raise HTTPException(422, "请选两个互不包含的专用子目录。")
            auth = (await center.journal.authorized(drive, current["slot"]))["auth"]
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
    if edit.automatic:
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
        center.folders.clear()
    return center.public()
