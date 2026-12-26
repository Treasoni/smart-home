"""HTTP surface for shared requests and the separate administrator review queue."""
import time
from collections import deque
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from . import fnos_catalog as catalog, fnos_sources, setup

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


def _current(request, edit):
    store = request.app.state.setup
    if not setup._signed_in(request):
        raise HTTPException(401, "请重新登录")
    if store.revision != edit.revision:
        raise HTTPException(409, "设置已发生变化，请刷新后重新核对")


@admin.get("/search")
async def search_settings(request: Request):
    store, jobs = request.app.state.setup, request.app.state.jobs
    return {"revision": store.revision, "mode": jobs.mode, "url": store.values.get("FNOS_PANSOU_URL", ""),
            "has_token": bool(store.values.get("FNOS_PANSOU_TOKEN")), "items": jobs.listing(admin=True)}


@admin.post("/search")
async def configure(request: Request, edit: SourceConfig):
    _current(request, edit)
    store, jobs = request.app.state.setup, request.app.state.jobs
    if not store.values.get("FNOS_LIBRARY"):
        raise HTTPException(409, "请先配置片库")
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


@admin.post("/requests/{job}/manual")
async def manual(job: str, body: Manual, request: Request):
    request.app.state.jobs.manual(job, body)
    return {"ok": True}


@admin.post("/requests/{job}/retry")
async def retry(job: str, body: Body, request: Request):
    request.app.state.jobs.retry(job)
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
    return {"items": request.app.state.jobs.listing()}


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
