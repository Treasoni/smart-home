import logging
import os
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from . import baidu_connect, cast, cinema, cloud, drive_connect, ingest, jellyfin, lan, library, native
from . import resolver, rooms, setup, setup_cloud, setup_fnos, transfers
from .database import connect, initialize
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
    try:
        with using(app.state.setup.values):
            app.state.mounts.resume()
        yield
    finally:
        app.state.cloud_drafts.close()
        await app.state.transfers.close()
        await app.state.mounts.close()
        await app.state.jellyfin.close()
        access.removeFilter(_public_request)


app = FastAPI(title="Smart Home", lifespan=lifespan)
app.add_middleware(setup.SettingsContext)
app.include_router(setup.router)
app.include_router(setup_cloud.router)
app.include_router(setup_fnos.router)
app.include_router(baidu_connect.router)
app.include_router(drive_connect.router)
app.include_router(cloud.router)
app.include_router(setup.internal)
app.include_router(rooms.router)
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
    field = error.errors()[0]["loc"][-1]
    detail = {
        "name": "房间名称需要 1 至 40 个字符",
        "kind": "请选择有效的房间类型",
        "area": "面积须大于 0 且不超过 9999 平方米，最多保留一位小数",
    }.get(field, "请检查请求内容")
    return JSONResponse({"detail": detail}, status_code=422)


@app.exception_handler(sqlite3.Error)
async def database_error(request: Request, error: sqlite3.Error):
    if getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_CONSTRAINT_UNIQUE:
        return JSONResponse({"detail": "房间名称已存在"}, status_code=409)
    return JSONResponse({"detail": "数据库暂时不可用，请稍后重试"}, status_code=503)
