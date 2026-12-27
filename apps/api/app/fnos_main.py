"""Dedicated fnOS deployment. Only the administrator may authorize a file save."""
import asyncio
import os
import sqlite3
from collections import deque
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import cinema, fnos_catalog, fnos_jobs, fnos_requests, lan, setup, setup_checks, setup_fnos
from .database import connect
from .fnos_jobs import selection as _selection
from .fnos_discovery import BUNDLED_URL, bundled_available
from . import fnos_official
from .settings import using
from .setup_store import SetupStore


def _trending(token: str):
    # Never inherit independent-mode credentials from a copied database or the host.
    with using({"TMDB_READ_TOKEN": token}):
        return cinema.TrendingCache()


@asynccontextmanager
async def lifespan(app: FastAPI):
    database = Path(os.getenv("SMART_HOME_DB", "data/fnos.sqlite3"))
    database.parent.mkdir(parents=True, exist_ok=True)
    store = SetupStore(database)
    if not store.enabled:
        raise RuntimeError("飞牛专属部署需要启用网页向导")
    app.state.setup = store
    app.state.official = fnos_official.Official(store)
    app.state.setup_cookie = "fnos_setup_session"
    app.state.active_media = 0
    app.state.trending = _trending(store.values.get("FNOS_TOKEN", "") if _selection(store) else "")
    app.state.jobs = fnos_jobs.Jobs(store)
    app.state.request_times = deque()
    worker = asyncio.create_task(app.state.jobs.run(), name="fnos-subscriptions")
    try:
        yield
    finally:
        worker.cancel()
        with suppress(asyncio.CancelledError):
            await worker
        store.sessions.clear()
        app.state.official.pending.clear()


app = FastAPI(title="飞牛影视墙", lifespan=lifespan, openapi_url=None)
app.add_middleware(setup.SettingsContext)
app.include_router(setup.internal)
admin = APIRouter(prefix="/api/admin", dependencies=[Depends(setup._guard)])
admin.include_router(setup.auth)
admin.include_router(fnos_requests.admin)
admin.include_router(fnos_official.router)


@app.exception_handler(RequestValidationError)
async def invalid_input(request: Request, error: RequestValidationError):
    # The default validation response may include submitted passwords or tokens.
    return JSONResponse({"detail": "请检查片库、影片编号和设置内容"}, status_code=422)


@app.exception_handler(sqlite3.Error)
async def unavailable(request: Request, error: sqlite3.Error):
    return JSONResponse({"detail": "无法读写配置，请检查数据卷"}, status_code=503)


@app.get("/api/health")
async def health(request: Request):
    with connect(request.app.state.setup.database) as db:
        db.execute("SELECT 1 FROM cinema_admin LIMIT 1")
    return {"status": "ok"}


class Edit(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    revision: int = Field(ge=0)
    library_id: str = Field(max_length=32)
    scenario: setup_fnos.Scenario
    imported: bool
    tmdb_enabled: bool
    tmdb_token: str = Field(default="", max_length=4096)
    family_enabled: bool
    family_password: str = Field(default="", max_length=128)
    connect: fnos_requests.Connection | None = None
    bundled: bool = False


def _public(store: SetupStore):
    selected = _selection(store)
    return {
        "bundled_pansou": bundled_available(),
        "mode": "live" if store.values.get("FNOS_LIVE") else "simulation",
        "live": bool(store.values.get("FNOS_LIVE")), "configured": selected is not None, "revision": store.revision,
        "libraries": fnos_catalog.LIBRARIES, "library_id": selected.library_id if selected else "family",
        "scenario": selected.scenario if selected else "normal", "imported": bool(selected and selected.imported),
        "family_port": os.getenv("CINEMA_LAN_PORT", "18622"),
        "tmdb_enabled": bool(selected and store.values.get("FNOS_TOKEN")),
        "family_enabled": bool(selected and store.values.get("FNOS_PASSWORD")),
    }


@admin.get("/fnos/config")
async def settings(request: Request):
    return _public(request.app.state.setup)


def _current(request: Request, edit: Edit):
    if not setup._signed_in(request):
        raise HTTPException(401, "请重新登录")
    if request.app.state.setup.revision != edit.revision:
        raise HTTPException(409, "其他页面已修改设置，请刷新后再试")


async def _validate(request: Request, edit: Edit, *, retest: bool):
    _current(request, edit)
    if edit.bundled and not edit.connect:
        raise HTTPException(422, "请在管理自动找片中选择配套服务")
    if edit.connect:
        if retest or _selection(request.app.state.setup):
            raise HTTPException(409, "已有设置，请在管理自动找片中修改飞牛连接")
        if not edit.connect.enabled or not edit.tmdb_enabled or edit.connect.revision != edit.revision:
            raise HTTPException(422, "首次连接请填写 TMDB 和飞牛片库信息")
    try:
        selection = fnos_catalog.Selection(library_id=edit.library_id, scenario=edit.scenario, imported=edit.imported)
    except ValidationError:
        raise HTTPException(422, "请选择可用的模拟片库和模拟场景") from None
    store = request.app.state.setup
    saved = store.values if _selection(store) else {}
    if saved.get("FNOS_LIVE") and not edit.tmdb_enabled:
        raise HTTPException(409, "请先切回模拟片库再停用 TMDB")
    password = token = ""
    if edit.family_enabled:
        password = edit.family_password or saved.get("FNOS_PASSWORD", "")
        await setup_checks.verify("lan", {"CINEMA_LAN_PASSWORD": password, "CINEMA_LAN_IP": ""})
    if edit.tmdb_enabled:
        token = edit.tmdb_token.strip() or saved.get("FNOS_TOKEN", "")
        if not token or not token.isascii() or not token.isprintable() or " " in token:
            raise HTTPException(422, "请填写 TMDB 的 API Read Access Token")
        # A TMDB outage must not prevent disabling the family listener or changing scope.
        if retest or token != saved.get("FNOS_TOKEN"):
            await setup_checks.verify("tmdb", {"TMDB_READ_TOKEN": token})
    changes = {"FNOS_LIBRARY": selection.model_dump_json(), "FNOS_TOKEN": token, "FNOS_PASSWORD": password}
    if edit.connect:
        # Keep the family listener closed until the library and services are verified.
        if edit.bundled:
            await fnos_requests.check_bundled()
        config = await fnos_requests.verify_connection(request, edit.connect)
        changes.update(FNOS_LIVE=config.model_dump_json(), FNOS_SEARCH_MODE="pansou" if edit.bundled else "manual",
                       FNOS_PANSOU_BUNDLED="1" if edit.bundled else "", FNOS_PANSOU_TOKEN="",
                       FNOS_PANSOU_URL=BUNDLED_URL if edit.bundled else "")
    return changes


@admin.post("/fnos/check")
async def check(request: Request, edit: Edit):
    await _validate(request, edit, retest=True)
    _current(request, edit)
    if request.app.state.setup.values.get("FNOS_LIVE"):
        return {"message": "TMDB 和家庭入口设置已检查，飞牛连接请在管理自动找片中核对"}
    return {"message": "已获取 TMDB 周榜，模拟设置有效" if edit.tmdb_enabled else "模拟设置有效，未连接真实飞牛"}


@admin.post("/fnos/config")
async def apply(request: Request, edit: Edit):
    store = request.app.state.setup
    changes = await _validate(request, edit, retest=False)
    async with store.lock:
        _current(request, edit)
        store.save(changes)
        request.app.state.trending = _trending(changes["FNOS_TOKEN"])
        request.app.state.jobs.changed()
        return _public(store)


app.include_router(admin)


@app.get("/internal/cinema-access")
async def family_access(request: Request):
    store = request.app.state.setup
    password = store.values.get("FNOS_PASSWORD", "") if _selection(store) else ""
    with using({"CINEMA_LAN_PASSWORD": password}):
        return await lan.cinema_access(request)


async def _audience(request: Request):
    if setup._signed_in(request):
        return
    access = await family_access(request)
    if access.status_code != 204:
        raise HTTPException(access.status_code, "请使用已开启的家庭入口或登录管理员账号",
                            headers={"WWW-Authenticate": access.headers["www-authenticate"]}
                            if "www-authenticate" in access.headers else None)


wall = APIRouter(dependencies=[Depends(_audience)])
wall.include_router(fnos_requests.family)


@wall.get("/api/cinema/trending")
async def trending(request: Request):
    return request.app.state.jobs.remember(await cinema.trending(request))


@wall.post("/api/cinema/search")
async def search(body: cinema.TitleSearch, request: Request, response: Response):
    return request.app.state.jobs.remember(await cinema.search(body, request, response))


@wall.post("/api/cinema/fnos/availability")
async def availability(request: Request, body: fnos_catalog.Batch):
    return await request.app.state.jobs.lookup(body)


app.include_router(wall)
