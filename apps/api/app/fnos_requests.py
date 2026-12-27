"""HTTP surface for shared requests and the separate administrator review queue."""
import time
from collections import deque
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from . import fnos_acquire as acquire, fnos_catalog as catalog, fnos_live, fnos_sources, setup
from .transfer_types import Drive
from .fnos_follows import Preview, Rule

admin = APIRouter(prefix="/fnos")
family = APIRouter(prefix="/api/cinema/requests")


class Body(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class SourceConfig(Body):
    revision: int = Field(ge=0)
    mode: Literal["demo", "pansou", "manual"]
    url: str = Field(default="", max_length=1024)
    token: str = Field(default="", max_length=4096)
    clear_token: bool = False


class Manual(Body):
    url: str = Field(min_length=1, max_length=4096)
    label: str = Field(min_length=1, max_length=256)
    files: list[str] = Field(default_factory=list, max_length=100)
    code: str = Field(default="", max_length=16)


class Revision(Body):
    revision: int = Field(ge=0)


class Discovery(Revision):
    url: str = Field(min_length=1, max_length=1024)
    username: str = Field(default="", max_length=128)
    password: str = Field(default="", max_length=256, repr=False)
    token: str = Field(default="", max_length=4096, repr=False)


class Connection(Revision):
    enabled: bool
    url: str = Field(default="", max_length=1024)
    token: str = Field(default="", max_length=4096, repr=False)
    ticket: str = Field(default="", max_length=32)
    library: str = Field(default="", max_length=128)


class Destination(Revision):
    drive: Drive
    enabled: bool
    credential: str = Field(default="", max_length=16384, repr=False)
    destination: str = Field(default="", max_length=512)


class Save(Revision):
    ticket: str = Field(pattern=r"^[0-9a-f]{32}$")
    authorized: bool


def _session(request):
    return request.cookies.get(setup._cookie(request), "")


def _current(request, edit):
    store = request.app.state.setup
    if not setup._signed_in(request):
        raise HTTPException(401, "请重新登录")
    if store.revision != edit.revision:
        raise HTTPException(409, "设置已发生变化，请刷新后重新核对")


@admin.get("/search")
async def search_settings(request: Request):
    store, jobs = request.app.state.setup, request.app.state.jobs
    return {**acquire.settings(store), "revision": store.revision, "follows": jobs.follows.listing(admin=True),
            "mode": jobs.mode, "url": store.values.get("FNOS_PANSOU_URL", ""),
            "has_token": bool(store.values.get("FNOS_PANSOU_TOKEN")), "items": jobs.listing(admin=True)}


@admin.post("/search")
async def configure(request: Request, edit: SourceConfig):
    _current(request, edit)
    store, jobs = request.app.state.setup, request.app.state.jobs
    if not store.values.get("FNOS_LIBRARY"):
        raise HTTPException(409, "请先配置片库")
    if edit.mode == "demo" and acquire.live(store):
        raise HTTPException(409, "请先切回模拟片库再使用离线演示")
    url = token = ""
    if edit.mode == "pansou":
        url = edit.url.strip().rstrip("/")
        token = "" if edit.clear_token else edit.token.strip()
        if not token and not edit.clear_token and url == store.values.get("FNOS_PANSOU_URL"):
            token = store.values.get("FNOS_PANSOU_TOKEN", "")
        if not url or (token and token in url):
            raise HTTPException(422, "请填写独立的 PanSou 地址和可选令牌")
        try:
            # Use a fixed synthetic query, not a family member's search history.
            await fnos_sources.search(catalog.Card(id="sample-tide", kind="movie", title="连接测试", year="2026"),
                                      url, token)
        except (TimeoutError, ValueError, OSError):
            raise HTTPException(422, "PanSou 检查失败，请核对服务地址、令牌和网络") from None
    async with store.lock:
        _current(request, edit)
        store.save({"FNOS_SEARCH_MODE": edit.mode, "FNOS_PANSOU_URL": url, "FNOS_PANSOU_TOKEN": token})
        jobs.changed(source=True)
        return await search_settings(request)


@admin.post("/libraries")
async def libraries(edit: Discovery, request: Request):
    _current(request, edit)
    store, jobs = request.app.state.setup, request.app.state.jobs
    current = acquire.live(store)
    url = edit.url.strip()
    try:
        if edit.username or edit.password:
            token = await fnos_live.authorize(url, edit.username, edit.password)
        else:
            token = edit.token.strip() or (current.token if current and current.url == url else "")
        if not token:
            raise ValueError
        rows = await fnos_live.libraries(url, token)
    except ValueError:
        raise HTTPException(422, "无法获取片库，请核对 HTTPS 地址、证书、影视账号及兼容服务") from None
    _current(request, edit)
    ticket = jobs.tickets.issue((_session(request), edit.revision, "login", url),
                                (token, {row["id"] for row in rows}))
    return {"ticket": ticket, "libraries": rows}


@admin.post("/live")
async def connection(edit: Connection, request: Request):
    _current(request, edit)
    store, jobs = request.app.state.setup, request.app.state.jobs
    current, config = acquire.live(store), None
    if edit.enabled:
        if not store.values.get("FNOS_TOKEN") or jobs.mode == "demo":
            raise HTTPException(409, "请先设置 TMDB 和非演示找片来源")
        url = edit.url.strip()
        token = edit.token.strip()
        if edit.ticket:
            token, ids = jobs.tickets.take(edit.ticket, (_session(request), edit.revision, "login", url))
            if edit.library not in ids:
                raise HTTPException(409, "请重新选择共享片库")
        elif not token and current and (url, edit.library) == (current.url, current.library_id):
            token = current.token
        try:
            config = fnos_live.Config(url=url, library_id=edit.library, token=token)
            await fnos_live.probe(config)
        except ValueError:
            raise HTTPException(422, "无法核对指定片库，请检查地址、兼容服务和授权范围后重新连接") from None
    async with store.lock:
        _current(request, edit)
        changes = {"FNOS_LIVE": config.model_dump_json() if config else ""}
        if not config or not current or acquire.scope(current) != acquire.scope(config):
            changes.update({acquire.key(provider): "" for provider in acquire.DRIVES})
        store.save(changes)
        jobs.changed()
        return await search_settings(request)


@admin.post("/drives")
async def configure_drive(edit: Destination, request: Request):
    store = request.app.state.setup
    async with store.lock:
        _current(request, edit)
        changes = acquire.drive_change(store, edit)
        if changes:
            store.save(changes)
            request.app.state.jobs.changed(source=False)
        return await search_settings(request)


@admin.post("/candidates/{candidate}/inspect")
async def inspect(candidate: str, edit: Revision, request: Request):
    _current(request, edit)
    result = await request.app.state.jobs.inspect(candidate, edit.revision, _session(request))
    _current(request, edit)
    return result


@admin.post("/candidates/{candidate}/save", status_code=202)
async def save(candidate: str, edit: Save, request: Request):
    _current(request, edit)
    if not edit.authorized:
        raise HTTPException(422, "请先核对文件和接收目录并确认授权")
    request.app.state.jobs.enqueue(candidate, edit, _session(request))
    return {"ok": True}


@admin.post("/requests/{job}/manual")
async def manual(job: str, body: Manual, request: Request):
    request.app.state.jobs.manual(job, body)
    return {"ok": True}


@admin.post("/requests/{job}/retry")
async def retry(job: str, body: Body, request: Request):
    request.app.state.jobs.retry(job)
    return {"ok": True}


@admin.post("/follows/{follow}/release")
async def release(follow: str, body: Body, request: Request):
    request.app.state.jobs.follows.refresh(follow, release=True)
    return {"ok": True}


@admin.post("/candidates/{candidate}/confirm")
async def confirm(candidate: str, body: Body, request: Request):
    request.app.state.jobs.confirm(candidate)
    return {"ok": True}


async def _write(request: Request):
    headers = request.headers
    host = headers.get("host", "").lower()
    origin = ("https://" if setup._https(request) else "http://") + host
    if (not host or headers.get("origin", "").lower() != origin
            or headers.get("sec-fetch-site", "same-origin") != "same-origin"
            or headers.get("x-cinema-action") != "request"
            or headers.get("content-type", "").split(";")[0].strip().lower() != "application/json"):
        raise HTTPException(403, "请从当前影视墙操作")
    # One household, one budget. Never trust a user-provided device or forwarding header.
    recent: deque = request.app.state.request_times
    now = time.monotonic()
    while recent and recent[0] <= now - 60:
        recent.popleft()
    if len(recent) >= 60:
        raise HTTPException(429, "操作频繁，请稍后再试")
    recent.append(now)


@family.get("")
async def subscriptions(request: Request):
    jobs = request.app.state.jobs
    return {"items": jobs.listing(), "follows": jobs.follows.listing(), "live": bool(acquire.live(jobs.store))}


@family.post("/episodes", dependencies=[Depends(_write)])
async def episodes(body: Preview, request: Request):
    return await request.app.state.jobs.follows.preview(body.target)


@family.post("/follows", dependencies=[Depends(_write)])
async def follow(body: Rule, request: Request, response: Response):
    result, created = await request.app.state.jobs.follows.create(body)
    response.status_code = 201 if created else 200
    return result


@family.post("/follows/{follow}/refresh", dependencies=[Depends(_write)])
async def refresh_follow(follow: str, body: Body, request: Request):
    request.app.state.jobs.follows.refresh(follow)
    return {"ok": True}


@family.post("/follows/{follow}/cancel", dependencies=[Depends(_write)])
async def cancel_follow(follow: str, body: Body, request: Request):
    request.app.state.jobs.follows.cancel(follow)
    return {"ok": True}


@family.get("/{job}")
async def subscription(job: str, request: Request):
    return request.app.state.jobs.get(job)


@family.post("", dependencies=[Depends(_write)])
async def subscribe(card: catalog.Card, request: Request, response: Response):
    result, created = request.app.state.jobs.subscribe(card)
    response.status_code = 202 if created else 200
    return result


@family.post("/{job}/cancel", dependencies=[Depends(_write)])
async def cancel(job: str, body: Body, request: Request):
    return request.app.state.jobs.cancel(job)
