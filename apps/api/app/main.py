import asyncio
import os
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from . import auth, devices, floor_plan, ha, ha_events, mobile_access, models, permissions, rooms, textures, updates, users
from . import connect as lan_connect, remote_access
from .database import connect, initialize
from .device_events import DeviceEvents, router as events_router
from .ha_lights import LightChannel
from .lan_authority import auto_lan_enabled
from .maintenance import Gate, worker
from .security import lan_host, local_requests


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.auto_lan = auto_lan_enabled()
    app.state.lan_host = None if app.state.auto_lan else lan_host(
        os.getenv("SMART_HOME_LAN_IP"), os.getenv("SMART_HOME_HTTPS_PORT"))
    app.state.box = os.getenv("SMART_HOME_BOX") == "1"
    app.state.combined = app.state.box and os.getenv("SMART_HOME_COMBINED") == "1"
    mobile_dir = os.getenv("SMART_HOME_MOBILE_DIR")
    if mobile_dir and (app.state.lan_host or app.state.box):
        raise ValueError("Mac 动态入口不能与固定地址或盒子入口同时启用")
    app.state.mobile_dir = Path(mobile_dir) if mobile_dir else None
    app.state.mobile_grant = None
    app.state.db_path = Path(os.getenv("SMART_HOME_DB", "data/smart-home.sqlite3"))
    initialize(app.state.db_path)
    if os.getenv("SMART_HOME_UPDATES") == "1" and (app.state.db_path.parent / ".hub-claimed").exists():
        with connect(app.state.db_path) as db:
            if not db.execute("SELECT 1 FROM users WHERE role='admin' AND enabled=1").fetchone():
                raise RuntimeError("中枢管理员记录缺失，请检查原数据卷")
    app.state.active_lights = set()
    app.state.light_channel = LightChannel()
    app.state.device_events = DeviceEvents()
    notify = app.state.device_events.notify
    tasks = [
        worker(ha.refresh_loop, app.state.db_path, notify),
        worker(ha_events.listen, app.state.db_path, app.state.light_channel, notify),
    ]
    if app.state.auto_lan and os.getenv("SMART_HOME_REMOTE_CAPABLE") == "1":
        tasks.append(asyncio.create_task(remote_access.follow_binding(app.state.db_path.parent)))
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await app.state.light_channel.close()


app = FastAPI(title="Smart Home", lifespan=lifespan, docs_url=None, redoc_url=None)
app.middleware("http")(local_requests)
app.add_middleware(Gate)
app.include_router(updates.router)
app.include_router(lan_connect.router)
app.include_router(remote_access.router)
app.include_router(auth.router)
app.include_router(auth.internal)
app.include_router(users.router)
app.include_router(permissions.router)
app.include_router(rooms.router)
app.include_router(floor_plan.router)
app.include_router(models.router)
app.include_router(textures.router)
app.include_router(ha.router)
app.include_router(devices.router)
app.include_router(events_router)
app.include_router(mobile_access.router)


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
