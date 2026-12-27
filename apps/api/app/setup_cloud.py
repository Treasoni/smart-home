"""Short-lived, owner-only drive setup. Publishing is a separate explicit action."""
from __future__ import annotations

import asyncio
import secrets
from dataclasses import dataclass, field
from time import monotonic
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from . import baidu_connect, cloud_oauth, managed_openlist, setup, setup_checks, setup_openlist, webdav
from .settings import using
from .transfer_types import Drive, name_key

router = APIRouter(prefix="/api/admin/cloud", dependencies=[Depends(setup._guard)], include_in_schema=False)
LIFETIME = 600


class Action(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    drive: Drive
    revision: int = Field(ge=0)


class Connect(Action):
    method: Literal["manual", "saved", "reuse", "builtin", "qr", "unified", "resume"]
    local_consent: bool = False
    url: str = Field(default="", max_length=2048)
    username: str = Field(default="", max_length=128)
    password: str = Field(default="", max_length=512)
    client_id: str = Field(default="", max_length=256)
    client_secret: str = Field(default="", max_length=512)


class Step(Action):
    id: str = Field(min_length=1, max_length=64)


class Directory(Step):
    path: str = Field(max_length=2048)


@dataclass(repr=False)
class Draft:
    drive: Drive
    revision: int
    credentials: dict[str, str]
    id: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    expires: float = field(default_factory=lambda: monotonic() + LIFETIME)
    admin: str = ""
    mounts: tuple[str, ...] = ()
    root: str = ""
    unified: bool = False
    challenge: cloud_oauth.Challenge | baidu_connect.Session | None = None
    next_poll: float = 0
    busy: bool = False
    selected: str | None = None
    label_prefix: str = ""
    readers: dict[str, dict[str, str]] = field(default_factory=dict)
    timer: asyncio.TimerHandle | None = None


class Drafts:
    """At most one pending selection per signed-in administrator session."""
    def __init__(self):
        self.items: dict[str, Draft] = {}

    def discard(self, owner: str):
        old = self.items.pop(owner, None)
        if old and old.timer:
            old.timer.cancel()

    def put(self, owner: str, item: Draft):
        self.discard(owner)
        self.items[owner] = item
        item.timer = asyncio.get_running_loop().call_later(max(0, item.expires - monotonic()), self.discard, owner)

    def close(self):
        for owner in list(self.items):
            self.discard(owner)


def _owner(request: Request, body: Action) -> str:
    if not setup._signed_in(request):
        raise HTTPException(401, "请重新登录")
    if request.app.state.setup.revision != body.revision:
        raise HTTPException(409, "设置已更改，请刷新页面重新选择")
    return request.cookies[setup.COOKIE]


def _get(request: Request, body: Step) -> Draft:
    item = request.app.state.cloud_drafts.items.get(_owner(request, body))
    if (not item or item.id != body.id or item.drive != body.drive or item.revision != body.revision
            or item.expires <= monotonic()):
        raise HTTPException(410, "本次连接已过期，请重新连接网盘")
    return item


def _keys(drive: Drive):
    return "CLOUD_" + drive.upper() + "_"


def _connector(state, drive: Drive):
    return state.baidu if drive == "baidu" else state.drive_connect[drive]


def _dav(url: str, user: str, password: str):
    if not user or not password or not (password + user).isprintable() or ":" in user:
        raise HTTPException(422, "请填写 WebDAV 只读账号和密码")
    setup_checks._address(url)
    return {"URL": url, "USER": user, "PASSWORD": password}


@router.post("/connect")
async def connect(body: Connect, request: Request):
    state = request.app.state
    store = state.setup
    _owner(request, body)
    local_scan = (body.drive == "quark" and body.method == "unified"
                  and state.drive_connect["quark"].local)
    if local_scan != body.local_consent:
        raise HTTPException(422, "请核对本机登录方式，并确认仅连接你自己的夸克账号")
    item = Draft(body.drive, body.revision, {})
    result = {"id": item.id, "status": "ready"}
    if body.method == "manual":
        item.credentials = _dav(body.url.strip(), body.username.strip(), body.password)
    elif body.method in ("saved", "reuse"):
        if body.method == "reuse":
            source, prefix = store.effective(), "CINEMA_DAV_"
        else:
            source, prefix = store.values, _keys(body.drive)
            label = source.get(prefix + "LABEL", "")
            previous = source.get(prefix + "PATH", "").rstrip("/")
            if label and label != previous:
                item.label_prefix = label.removesuffix(previous).rstrip("/")
        # Reuse a complete credential tuple only. A client-supplied URL cannot redirect it.
        item.credentials = _dav(*(source.get(prefix + key, "") for key in ("URL", "USER", "PASSWORD")))
    else:
        if not store.bundled:
            raise HTTPException(422, "此部署没有内置 OpenList，请使用已有的 WebDAV")
        if body.method == "qr" and body.drive == "quark":
            raise HTTPException(422, "夸克请连接已授权的 OpenList 或 WebDAV")
        item.unified = body.method in ("unified", "resume")
        if item.unified:
            if body.client_id or body.client_secret or body.url:
                raise HTTPException(422, "统一授权请勿填写应用或服务地址")
            connector = _connector(state, body.drive)
            connector.require()
            if body.method == "resume" and not connector.status()["resumable"]:
                raise HTTPException(410, "没有可继续的授权，请先扫码")
        if item.unified or managed_openlist.managed(store):
            item.admin, user, password = await managed_openlist.login(store, body.username, body.password)
        else:
            user, password = body.username, body.password
            item.admin = await setup_openlist.login(user, password, initialize=body.method == "qr")
        item.credentials = _dav(setup_openlist.DAV, user, password)
        _owner(request, body)
        if body.method == "resume":
            item.root = await connector.provision(item.admin)
        elif body.method in ("qr", "unified"):
            await setup_openlist.check_access(item.admin)
            challenge = (await connector.start() if item.unified else
                         await cloud_oauth.start(body.drive, body.client_id, body.client_secret))
            item.challenge = challenge
            ttl = min(LIFETIME, challenge.expires_in)
            item.expires = monotonic() + ttl
            item.next_poll = monotonic() + challenge.interval
            result.update(status="waiting", image=challenge.image, expires_in=ttl, interval=challenge.interval)
            if body.drive in ("baidu", "quark") and challenge.user_code:
                result["user_code"] = challenge.user_code
            if body.drive == "quark" and challenge.verification_uri:
                result["verification_uri"] = challenge.verification_uri
        else:
            item.mounts = await setup_openlist.mounts(item.admin, item.drive)
    state.cloud_drafts.put(_owner(request, body), item)
    return result


@router.post("/poll")
async def poll(body: Step, request: Request):
    item = _get(request, body)
    challenge = item.challenge
    if not challenge:
        return {"status": "ready"}
    if item.busy or monotonic() < item.next_poll:
        return {"status": "waiting"}
    item.busy = True
    try:
        if item.unified:
            connector = _connector(request.app.state, item.drive)
            answer = await connector.poll(challenge)
        else:
            answer = await cloud_oauth.poll(challenge)
        _get(request, body)
        if isinstance(answer, str):
            return {"status": answer, "interval": challenge.interval}
        # A provider grant can be exchanged only once. Never retry a storage creation blindly.
        if item.unified:
            item.root = await connector.provision(item.admin, challenge, answer)
        else:
            item.mounts = (await setup_openlist.mount(item.admin, item.drive, answer),)
        item.challenge = None
        item.expires = monotonic() + LIFETIME
        request.app.state.cloud_drafts.put(_owner(request, body), _get(request, body))
        return {"status": "ready"}
    except HTTPException:
        drafts = request.app.state.cloud_drafts
        if drafts.items.get(request.cookies[setup.COOKIE]) is item:
            drafts.discard(request.cookies[setup.COOKIE])
        raise
    finally:
        item.next_poll = monotonic() + challenge.interval
        item.busy = False


@router.post("/cancel")
async def cancel(body: Step, request: Request):
    item = _get(request, body)
    request.app.state.cloud_drafts.discard(_owner(request, body))
    if isinstance(item.challenge, baidu_connect.Session):
        await request.app.state.baidu.cancel(item.challenge)
    return {"status": "cancelled"}


async def _read(drive: Drive, credentials: dict[str, str], path: str):
    values = {"CINEMA_DAV_" + k: v for k, v in credentials.items()}
    values.update({key: path if drive == d else "" for d, key in webdav.PATHS.items()})
    with using(values), setup_checks._errors("webdav"):
        dav = webdav.WebDAV()
        try:
            return await dav.entries(drive)
        finally:
            await dav.close()


async def _browse(item: Draft, path: str):
    if item.challenge:
        raise HTTPException(409, "请先完成扫码确认")
    try:
        parts = webdav._parts(path, absolute=True)
    except ValueError:
        raise HTTPException(422, "请选择有效文件夹") from None
    if path != "/" + "/".join(parts):
        raise HTTPException(422, "请选择有效文件夹")
    if item.root:
        return await _read(item.drive, item.credentials, item.root + path.rstrip("/")), True
    if item.admin and not any(path == m or path.startswith(m + "/") for m in item.mounts):
        # Show one virtual level of matching mounts only, never list the administrator's root.
        prefix = path.rstrip("/") + "/"
        children = {m[len(prefix):].split("/", 1)[0]: True for m in item.mounts if m.startswith(prefix)}
        if children:
            return children, False
        raise HTTPException(422, "请从已授权的网盘选择文件夹")
    return await _read(item.drive, item.credentials, path), True


@router.post("/folders")
async def folders(body: Directory, request: Request):
    item = _get(request, body)
    entries, selectable = await _browse(item, body.path)
    _get(request, body)
    item.selected = body.path if selectable else None
    return {
        "path": body.path, "selectable": selectable,
        "folders": sorted([name for name, folder in entries.items() if folder], key=name_key),
        "videos": sum(not folder and name.lower().endswith(webdav.VIDEO) for name, folder in entries.items()),
    }


@router.post("/publish")
async def publish(body: Directory, request: Request):
    state = request.app.state
    async with state.setup.lock:
        item = _get(request, body)
        if not item.selected or item.selected != body.path:
            raise HTTPException(409, "请先打开要共享的文件夹")
        await _browse(item, body.path)
        _get(request, body)
        path, credentials = body.path, item.credentials
        if item.admin:
            # The saved reader has no admin privileges and is jailed to the chosen subtree.
            if path not in item.readers:
                actual = item.root + path.rstrip("/") if item.root else path
                user, password = await setup_openlist.reader(item.admin, actual)
                item.readers[path] = _dav(setup_openlist.DAV, user, password)
            credentials = item.readers[path]
            path = "/"
            await _read(item.drive, credentials, path)
        _get(request, body)
        label = item.label_prefix + body.path.rstrip("/") or "/"
        values = {**credentials, "PATH": path, "LABEL": label}
        state.setup.save({_keys(item.drive) + key: value for key, value in values.items()})
        state.cloud.revoke(body.drive)
        state.cloud_drafts.close()
        return {"message": "已共享所选目录，可在影院的「网盘」中打开影片"}


@router.post("/disable")
async def disable(body: Action, request: Request):
    state = request.app.state
    async with state.setup.lock:
        _owner(request, body)
        state.setup.save({_keys(body.drive) + key: "" for key in ("URL", "USER", "PASSWORD", "PATH", "LABEL")})
        state.cloud.revoke(body.drive)
        state.cloud_drafts.close()
        return {"message": "已停止共享。原始文件和 OpenList 中的授权未变更"}
