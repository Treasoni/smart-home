import asyncio
import logging
import os
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from . import auth, devices, floor_plan, ha, ha_events, models, permissions, rooms, textures, users
from . import baidu_connect, cast, cinema, cloud, drive_connect, ingest, jellyfin, lan, library, native
from . import resolver, setup, setup_cloud, setup_fnos, transfers
from .database import connect, initialize
from .device_events import DeviceEvents, router as events_router
from .ha_lights import LightChannel
from .security import lan_host, local_requests
from .settings import using
from .setup_store import SetupStore


def _public_request(record: logging.LogRecord) -> bool:
    path = record.getMessage()
    return not any(secret in path for secret in (
        "/internal/cinema/", "/internal/baidu/", "/internal/quark/",
        "/cinema/receiver/", "/cinema/play/", "/cinema/cloud/play/",
    ))


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.lan_host = lan_host(os.getenv("SMART_HOME_LAN_IP"), os.getenv("SMART_HOME_HTTPS_PORT"))
    app.state.db_path = Path(os.getenv("SMART_HOME_DB", "data/smart-home.sqlite3"))
    initialize(app.state.db_path)
    app.state.setup = SetupStore(app.state.db_path)
    app.state.baidu = baidu_connect.BaiduConnect(app.state.setup)
    app.state.drive_connect = {key: drive_connect.DriveConnect(app.state.setup, key) for key in ("115", "quark")}
    app.state.cloud = cloud.Cloud()
    app.state.cloud_drafts = setup_cloud.Drafts()
    app.state.active_media = 0
    with using(app.state.setup.values):
        app.state.trending = cinema.TrendingCache()
        app.state.jellyfin = jellyfin.Jellyfin()
        app.state.casting = cast.Casting()
        app.state.native = native.Native(app.state.casting, app.state.jellyfin)
        app.state.library = library.Library(app.state.jellyfin)
        app.state.mounts = ingest.Mounts(app.state.db_path, app.state.jellyfin)
        app.state.transfers = transfers.Transfers(app.state.db_path, app.state.mounts)
    access = logging.getLogger("uvicorn.access")
    access.addFilter(_public_request)
    app.state.active_lights = set()
    app.state.light_channel = LightChannel()
    app.state.device_events = DeviceEvents()
    notify = app.state.device_events.notify
    tasks = [
        asyncio.create_task(ha.refresh_loop(app.state.db_path, notify)),
        asyncio.create_task(ha_events.listen(app.state.db_path, app.state.light_channel, notify)),
    ]
    try:
        with using(app.state.setup.values):
            app.state.mounts.resume()
        yield
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        access.removeFilter(_public_request)
        app.state.cloud_drafts.close()
        await asyncio.gather(
            app.state.light_channel.close(),
            app.state.transfers.close(),
        )
        await app.state.mounts.close()
        await app.state.jellyfin.close()


app = FastAPI(title="Smart Home", lifespan=lifespan, docs_url=None, redoc_url=None)
app.add_middleware(setup.SettingsContext)


@app.middleware("http")
async def access_boundary(request: Request, call_next):
    # The dedicated cinema gateways handle viewer/admin authorization and
    # streaming protocols. The smart-home LAN listener must never expose them.
    if request.scope["path"].startswith(("/api/cinema/", "/api/admin/", "/internal/")):
        if request.app.state.lan_host in request.headers.getlist("host"):
            return JSONResponse({"detail": "此入口未提供影院服务"}, status_code=404)
        return await call_next(request)
    return await local_requests(request, call_next)


app.include_router(auth.router)
app.include_router(users.router)
app.include_router(permissions.router)
app.include_router(rooms.router)
app.include_router(floor_plan.router)
app.include_router(models.router)
app.include_router(textures.router)
app.include_router(ha.router)
app.include_router(devices.router)
app.include_router(events_router)
app.include_router(setup.router)
app.include_router(setup_cloud.router)
app.include_router(setup_fnos.router)
app.include_router(baidu_connect.router)
app.include_router(drive_connect.router)
app.include_router(cloud.router)
app.include_router(setup.internal)
app.include_router(cinema.router)
app.include_router(cast.router)
app.include_router(native.router)
app.include_router(native.media)
app.include_router(library.router)
app.include_router(lan.router)
app.include_router(resolver.router)
app.include_router(jellyfin.router)
app.include_router(transfers.router)
app.include_router(ingest.router)


@app.get("/api/health")
def health(request: Request) -> dict[str, str]:
    with connect(request.app.state.db_path) as db:
        db.execute("SELECT 1 FROM rooms LIMIT 1").fetchone()
    return {"status": "ok"}


@app.exception_handler(RequestValidationError)
async def invalid_input(request: Request, error: RequestValidationError):
    if request.url.path.startswith("/api/models/"):
        return JSONResponse({"detail": "请检查模型名称、分类和尺寸"}, status_code=422)
    if request.url.path.startswith("/api/textures/"):
        return JSONResponse({"detail": "贴图名称需要 1 至 40 个字符"}, status_code=422)
    if request.url.path == "/api/floor-plan":
        if any("structures" in problem["loc"] or "removed_structure_ids" in problem["loc"]
               for problem in error.errors()):
            return JSONResponse({"detail": "请检查跨层结构的尺寸、方向与关联房间"}, status_code=422)
        return JSONResponse({"detail": "请检查户型尺寸、材质、门窗与家具参数"}, status_code=422)
    field = error.errors()[0]["loc"][-1]
    detail = {
        "name": "房间名称需要 1 至 40 个字符",
        "kind": "请选择有效的房间类型",
        "area": "面积须大于 0 且不超过 9999 平方米，最多保留一位小数",
        "username": "用户名需要 1 至 32 个字符",
        "password": "密码需要 10 至 128 个字符",
        "new_password": "新密码需要 10 至 128 个字符",
        "current_password": "请填写当前密码",
        "role": "请选择有效的角色",
        "enabled": "请选择有效的启用状态",
        "changes": "请至少选择一个房间，每个房间只能提交一次",
        "room_id": "请指定有效的房间",
        "previous": "请提供原有的房间权限",
        "access": "请选择有效的房间权限",
        "url": "请填写 Home Assistant 地址",
        "token": "请填写有效的 Home Assistant 长期访问令牌",
        "entity_id": "请选择合法的灯光实体",
        "state": "请选择开启或关闭",
        "target_id": "请选择要绑定的设备或实体",
        "previous_id": "请重新加载绑定信息",
        "config_version": "请重新加载连接信息",
    }.get(field, "请检查请求内容")
    return JSONResponse({"detail": detail}, status_code=422)


@app.exception_handler(sqlite3.Error)
async def database_error(request: Request, error: sqlite3.Error):
    if getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_CONSTRAINT_UNIQUE:
        return JSONResponse({"detail": "房间名称已存在"}, status_code=409)
    return JSONResponse({"detail": "数据库暂时不可用，请稍后重试"}, status_code=503)
