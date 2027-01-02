"""Dedicated fnOS deployment. Only the administrator may authorize a file save."""
import asyncio
import http.client
import json
import os
import re
import sqlite3
import tempfile
from collections import deque
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import httpx2
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import cinema, fnos_catalog, fnos_jobs, fnos_requests, lan, setup, setup_checks, setup_fnos
from . import fnos_companion, fnos_desk, fnos_drive_library, fnos_library, fnos_playback
from .database import connect
from .fnos_jobs import selection as _selection
from .lan_authority import auto_lan_enabled
from .fnos_discovery import BUNDLED_URL, bundled_available, receiving_drives
from . import fnos_cli, fnos_cloud, fnos_official, fnos_organize, fnos_picks, fnos_proxy, fnos_skills
from . import fnos_online, fnos_receive, fnos_trailers, native
from .maintenance import Gate, worker as start_worker
from .settings import using
from .setup_store import SetupStore


def _refresh(state):
    # Neither independent-mode credentials nor host environment are inherited.
    with using({"TMDB_READ_TOKEN": state.setup.values.get("FNOS_TOKEN", "")}):
        state.trending = cinema.TrendingCache()
        state.today = cinema.TrendingCache(daily=True)
    state.trailers = fnos_trailers.Trailers(state.trending.token)
    state.art.clear()


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.auto_lan = auto_lan_enabled(require_hostname=False)
    database = Path(os.getenv("SMART_HOME_DB", "data/fnos.sqlite3"))
    database.parent.mkdir(parents=True, exist_ok=True)
    store = SetupStore(database)
    if not store.enabled:
        raise RuntimeError("飞牛专属部署需要启用网页向导")
    app.state.setup = store
    app.state.official = fnos_official.Official(store)
    app.state.setup_cookie = "fnos_setup_session"
    app.state.native = native.Native()
    app.state.art = set()
    app.state.art_slots = asyncio.Semaphore(6)
    _refresh(app.state)
    app.state.jobs = fnos_jobs.Jobs(store)
    app.state.organizer = fnos_organize.Organizer(app.state.jobs)
    app.state.library = fnos_library.Library(app.state.jobs)
    app.state.local_playback = fnos_playback.Playback()
    app.state.cloud_plans = fnos_cloud.Tickets()
    app.state.skills = fnos_skills.Center(store)
    app.state.receiver = fnos_receive.Receiver(app.state.jobs, app.state.skills)
    # Preserve the preferred player of pre-existing installations without querying the NAS.
    with connect(store.database) as db:
        linked = db.execute("SELECT profile IS NOT NULL FROM fn_official WHERE id=1").fetchone()[0]
    app.state.default_player = "fnos" if linked or _selection(store) or app.state.organizer.enabled else "none"
    app.state.request_times = deque()
    if store.combined:
        app.state.home_bridge = httpx2.AsyncClient(
            base_url="http://home", trust_env=False, timeout=2, follow_redirects=False,
            transport=httpx2.AsyncHTTPTransport(uds="/run/bridge/home.sock", trust_env=False),
        )
    workers = [start_worker(fnos_companion.run_jobs, app.state.jobs, name="fnos-subscriptions")]
    workers.append(start_worker(app.state.skills.schedule, name="native-drive-skills"))
    workers.append(start_worker(app.state.receiver.run, name="receive-wall-shares"))
    workers.append(start_worker(app.state.library.run, name="local-library"))
    workers.append(start_worker(app.state.local_playback.cleanup, name="local-video"))
    workers.append(start_worker(fnos_companion.reconcile, store, name="fnos-companion"))
    if app.state.organizer.enabled:
        workers.append(start_worker(app.state.organizer.run, name="fnos-organizer"))
    try:
        yield
    finally:
        for worker in workers:
            worker.cancel()
        if store.combined:
            await app.state.home_bridge.aclose()
        await app.state.skills.close()
        for worker in workers:
            with suppress(asyncio.CancelledError):
                await worker
        app.state.local_playback.close()
        store.sessions.clear()
        app.state.official.pending.clear()


app = FastAPI(title="飞牛影视墙", lifespan=lifespan, openapi_url=None)
app.add_middleware(setup.SettingsContext)
app.add_middleware(Gate)
app.include_router(setup.internal)
admin = APIRouter(prefix="/api/admin", dependencies=[Depends(setup._guard)])
admin.include_router(setup.auth)
admin.include_router(fnos_requests.admin)
admin.include_router(fnos_desk.router)
admin.include_router(fnos_official.router)
admin.include_router(fnos_cloud.router)
admin.include_router(fnos_skills.router)
admin.include_router(fnos_online.admin)
admin.include_router(fnos_companion.router)
admin.include_router(fnos_library.admin)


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
    tmdb_token: str = Field(default="", max_length=4096, repr=False)
    family_enabled: bool
    family_password: str = Field(default="", max_length=128)
    connect: fnos_requests.Connection | None = None
    bundled: bool = False


def _libretv_address(value: str) -> str:
    if not value:
        return ""
    if (len(value) > 2048 or any(char.isspace() or not char.isprintable() for char in value)
            or any(mark in value for mark in "\\?#")):
        raise ValueError
    address = urlsplit(value)
    if (address.scheme not in ("http", "https") or not address.hostname or address.port == 0
            or address.netloc.endswith(":") or any(mark in address.netloc for mark in "@%<>^|")):
        raise ValueError
    url = str(httpx2.URL(value))
    if len(url) > 2048:
        raise ValueError
    return url


def _libretv_url(store: SetupStore) -> str:
    # An empty user preference restores the address from the deployment.
    for value in (store.values.get("FNOS_LIBRETV_URL"), os.getenv("FNOS_LIBRETV_URL")):
        if value:
            try:
                return _libretv_address(value)
            except (ValueError, httpx2.InvalidURL):
                continue
    return ""


def _libretv_port() -> int | None:
    value = os.getenv("FNOS_LIBRETV_PORT", "")
    if re.fullmatch(r"[0-9]{1,5}", value):
        port = int(value)
        if 1 <= port <= 65535:
            return port
    return None


def _libretv_password_file() -> Path | None:
    directory = os.getenv("FNOS_LIBRETV_PASSWORD_DIR")
    return Path(directory) / "password.json" if directory and _libretv_port() else None


def _valid_libretv_password(password: object) -> bool:
    return (isinstance(password, str) and 12 <= len(password) <= 128
            and password.isprintable() and bool(password.strip()))


def _libretv_password_configured(path: Path) -> bool:
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        return isinstance(saved, dict) and _valid_libretv_password(saved.get("password"))
    except FileNotFoundError:
        return os.getenv("FNOS_LIBRETV_HAS_ENV_PASSWORD") == "1"
    except (OSError, ValueError):
        return False


def _public(state):
    store = state.setup
    selected = _selection(store)
    libretv_url = _libretv_url(store)
    libretv_password = None if libretv_url else _libretv_password_file()
    return {
        "bundled_pansou": bundled_available() and not fnos_companion.managed(), "cli_available": fnos_cli.available(),
        "player": store.values.get("FNOS_PLAYER", "fnos" if selected else state.default_player),
        "player_drives": store.values.get("FNOS_PLAYER_DRIVES", "").split(),
        "receiving_drives": receiving_drives(store),
        "player_environment": store.values.get("FNOS_PLAYER_ENVIRONMENT", "direct"),
        "wall_only": state.jobs.wall_only, "proxy": store.values.get("FNOS_PROXY", ""),
        "libretv_url": libretv_url, "libretv_port": None if libretv_url else _libretv_port(),
        "libretv_password_managed": libretv_password is not None,
        "libretv_password_configured": bool(libretv_password and _libretv_password_configured(libretv_password)),
        "organizer_enabled": state.organizer.enabled,
        "mode": "live" if store.values.get("FNOS_LIVE") else "simulation",
        "live": bool(store.values.get("FNOS_LIVE")), "configured": selected is not None, "revision": store.revision,
        "libraries": fnos_catalog.LIBRARIES, "library_id": selected.library_id if selected else "family",
        "scenario": selected.scenario if selected else "normal", "imported": bool(selected and selected.imported),
        "family_port": os.getenv("CINEMA_LAN_PORT", "18622"),
        "tmdb_enabled": bool(store.values.get("FNOS_TOKEN")),
        "combined": store.combined,
        "family_enabled": not store.combined and bool(store.values.get("FNOS_PASSWORD")),
    }


@admin.get("/fnos/config")
async def settings(request: Request):
    return _public(request.app.state)


class LibreTvPasswordEdit(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    password: str = Field(max_length=128, repr=False)
    confirmation: str = Field(max_length=128, repr=False)


@admin.post("/fnos/libretv/password")
async def configure_libretv_password(request: Request, edit: LibreTvPasswordEdit, response: Response):
    store = request.app.state.setup
    async with store.lock:
        if not setup._signed_in(request):
            raise HTTPException(401, "请重新登录")
        path = _libretv_password_file()
        if path is None or _libretv_url(store):
            raise HTTPException(409, "此地址的观看密码请在对应的 LibreTV 部署中管理")
        if not _valid_libretv_password(edit.password):
            raise HTTPException(422, "请输入 12 至 128 个可见字符作为 LibreTV 观看密码")
        if edit.password != edit.confirmation:
            raise HTTPException(422, "两次输入的观看密码不一致")
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                             prefix=".password-", delete=False) as stream:
                temporary = Path(stream.name)
                json.dump({"password": edit.password}, stream, ensure_ascii=False)
                stream.flush()
                os.fchmod(stream.fileno(), 0o640)
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        except OSError:
            raise HTTPException(503, "无法保存 LibreTV 观看密码，请检查配套服务的数据卷") from None
        finally:
            if temporary is not None:
                with suppress(OSError):
                    temporary.unlink(missing_ok=True)
    response.headers["Cache-Control"] = "private, no-store"
    return {"configured": True}


class WallEdit(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    revision: int = Field(ge=0)
    player: Literal["none", "fnos", "infuse", "filmly", "quark"] | None = None
    player_drives: list[Literal["115", "quark", "baidu"]] | None = Field(default=None, max_length=3)
    player_environment: Literal["direct", "fnos", "apple_share"] | None = None
    wall_only: bool | None = None
    proxy: str | None = Field(default=None, max_length=128)
    libretv_url: str | None = Field(default=None, max_length=2048, repr=False)
    tmdb_token: str = Field(default="", max_length=4096, repr=False)
    clear_token: bool = False
    family_enabled: bool | None = None
    family_password: str = Field(default="", max_length=128, repr=False)


def _current(request: Request, edit: Edit | WallEdit):
    if not setup._signed_in(request):
        raise HTTPException(401, "请重新登录")
    if request.app.state.setup.combined and (edit.family_enabled or edit.family_password):
        raise HTTPException(403, "请在智能家居中枢的「成员管理」中设置影视访问权限")
    if request.app.state.setup.revision != edit.revision:
        raise HTTPException(409, "其他页面已修改设置，请刷新后再试")


async def _validate(request: Request, edit: Edit, *, retest: bool):
    _current(request, edit)
    if edit.bundled and fnos_companion.managed():
        raise HTTPException(409, "请在自动找片中单独启用配套服务")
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
    saved = store.values
    if saved.get("FNOS_LIVE") and not edit.tmdb_enabled:
        raise HTTPException(409, "请先切回模拟片库再停用 TMDB")
    password = token = ""
    if edit.family_enabled:
        password = edit.family_password or saved.get("FNOS_PASSWORD", "")
        await setup_checks.verify("lan", {"CINEMA_LAN_PASSWORD": password, "CINEMA_LAN_IP": ""})
    if edit.tmdb_enabled:
        token = setup_checks.tmdb_token(edit.tmdb_token or saved.get("FNOS_TOKEN", ""))
        # A TMDB outage must not prevent disabling the family listener or changing scope.
        if retest or token != saved.get("FNOS_TOKEN"):
            await setup_checks.verify("tmdb", {"TMDB_READ_TOKEN": token, "FNOS_PROXY": saved.get("FNOS_PROXY", "")})
    changes = {"FNOS_LIBRARY": selection.model_dump_json(), "FNOS_TOKEN": token}
    if not store.combined:
        changes["FNOS_PASSWORD"] = password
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
    return {"message": "已连接 TMDB，模拟设置有效" if edit.tmdb_enabled else "模拟设置有效，未连接真实飞牛"}


class TmdbCheck(fnos_requests.Revision):
    tmdb_token: str = Field(default="", max_length=4096, repr=False)


@admin.post("/fnos/tmdb/test")
async def test_tmdb(request: Request, edit: TmdbCheck):
    fnos_requests._current(request, edit)
    saved = request.app.state.setup.values
    token = setup_checks.tmdb_token(edit.tmdb_token or saved.get("FNOS_TOKEN", ""))
    message = await setup_checks.verify("tmdb", {"TMDB_READ_TOKEN": token, "FNOS_PROXY": saved.get("FNOS_PROXY", "")})
    fnos_requests._current(request, edit)
    return {"message": message}


@admin.post("/fnos/config")
async def apply(request: Request, edit: Edit):
    store = request.app.state.setup
    changes = await _validate(request, edit, retest=False)
    async with store.lock:
        _current(request, edit)
        store.save(changes | {"FNOS_WALL_ONLY": "", "FNOS_PLAYER": "fnos"})
        _refresh(request.app.state)
        request.app.state.jobs.changed()
        return _public(request.app.state)


@admin.post("/fnos/wall")
async def configure_wall(request: Request, edit: WallEdit):
    _current(request, edit)
    state = request.app.state
    store = state.setup
    saved = store.values
    changes = {}
    if edit.player is not None:
        if edit.player != "fnos" and not state.jobs.wall_only:
            raise HTTPException(409, "请先在「飞牛片库」查看如何暂停片库查找，已有文件和任务将保留")
        changes["FNOS_PLAYER"] = edit.player
    if edit.player_drives is not None:
        if len(set(edit.player_drives)) != len(edit.player_drives):
            raise HTTPException(422, "请勿重复选择网盘")
        changes["FNOS_PLAYER_DRIVES"] = " ".join(edit.player_drives)
    if edit.player_environment is not None:
        changes["FNOS_PLAYER_ENVIRONMENT"] = edit.player_environment
    if edit.wall_only is not None:
        if not edit.wall_only and (edit.player or saved.get("FNOS_PLAYER", "fnos")) != "fnos":
            raise HTTPException(409, "请先选择飞牛影视")
        if not _selection(store) or saved.get("FNOS_LIVE"):
            raise HTTPException(409, "只有已配置的模拟片库可切换，请先断开兼容片库")
        changes["FNOS_WALL_ONLY"] = "1" if edit.wall_only else ""
    if edit.proxy is not None:
        try:
            changes["FNOS_PROXY"] = fnos_proxy.normalize(edit.proxy)
        except ValueError:
            raise HTTPException(422, "请输入 HTTP 代理的 IPv4 地址，可附带端口，如 192.168.1.20:7890") from None
    if edit.libretv_url is not None:
        try:
            changes["FNOS_LIBRETV_URL"] = _libretv_address(edit.libretv_url)
        except (ValueError, httpx2.InvalidURL):
            raise HTTPException(422, "请输入完整的 LibreTV HTTP 或 HTTPS 地址，请勿包含账号、查询参数或片段。") from None
    if edit.family_enabled is not None and not store.combined:
        password = ""
        if edit.family_enabled:
            password = edit.family_password or saved.get("FNOS_PASSWORD", "")
            await setup_checks.verify("lan", {"CINEMA_LAN_PASSWORD": password, "CINEMA_LAN_IP": ""})
        changes["FNOS_PASSWORD"] = password
    if edit.clear_token:
        if saved.get("FNOS_LIVE") or edit.tmdb_token.strip():
            raise HTTPException(409, "请先断开旧片库，且不要同时提交新密钥")
        changes["FNOS_TOKEN"] = ""
    elif edit.tmdb_token:
        token = setup_checks.tmdb_token(edit.tmdb_token)
        proxy = changes.get("FNOS_PROXY", saved.get("FNOS_PROXY", ""))
        await setup_checks.verify("tmdb", {"TMDB_READ_TOKEN": token, "FNOS_PROXY": proxy})
        changes["FNOS_TOKEN"] = token
    async with store.lock:
        _current(request, edit)
        if changes:
            store.save(changes)
            if ("FNOS_PLAYER_DRIVES" in changes and
                    set(changes["FNOS_PLAYER_DRIVES"].split()) != set(saved.get("FNOS_PLAYER_DRIVES", "").split())):
                state.jobs.preferences_changed()
            if "FNOS_WALL_ONLY" in changes:
                state.jobs.seen.clear()
                state.jobs.wake.set()
            if "FNOS_TOKEN" in changes or "FNOS_PROXY" in changes:
                _refresh(state)
        return _public(state)


@admin.get("/fnos/organizer")
async def organization(request: Request):
    return request.app.state.organizer.status()


app.include_router(admin)


@app.get("/internal/cinema-access")
async def family_access(request: Request):
    store = request.app.state.setup
    if store.combined:
        headers = {"Cache-Control": "private, no-store"}
        if not store.claimed:
            headers["X-Wall-Status"] = "unconfigured"
        elif await setup.home_allowed(request, manage=False):
            return Response(status_code=204, headers=headers)
        else:
            headers["X-Wall-Status"] = "no-access"
        return Response(status_code=403, headers=headers)
    password = store.values.get("FNOS_PASSWORD", "")
    with using({"CINEMA_LAN_PASSWORD": password}):
        return await lan.cinema_access(request)


async def _audience(request: Request):
    if request.app.state.auto_lan:
        # The management port must never fall back to member permissions.
        if not request.state.viewer_entry:
            if not setup._signed_in(request) or not await setup.home_allowed(request, manage=True):
                raise HTTPException(403, "请先登录影视墙管理页")
            return
    elif setup._signed_in(request):
        if request.app.state.setup.combined and not await setup.home_allowed(request, manage=True):
            raise HTTPException(403, "请重新登录智能家居中枢")
        return
    access = await family_access(request)
    if access.status_code != 204:
        if request.app.state.setup.combined:
            raise HTTPException(403, "请登录中枢并确认管理员已开通影视访问")
        raise HTTPException(access.status_code, "请使用已开启的家庭入口或登录管理员账号",
                            headers={"WWW-Authenticate": access.headers["www-authenticate"]}
                            if "www-authenticate" in access.headers else None)


wall = APIRouter(dependencies=[Depends(_audience)])
wall.include_router(fnos_library.family)
wall.include_router(fnos_playback.router)
wall.include_router(fnos_requests.family)
wall.include_router(fnos_online.family)
wall.include_router(native.router)
wall.include_router(fnos_trailers.family)


@wall.get("/api/cinema/libretv")
async def libretv(request: Request, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    url = _libretv_url(request.app.state.setup)
    port = None if url else _libretv_port()
    path = _libretv_password_file() if port else None
    if port and (path is None or _libretv_password_configured(path)):
        return {"url": url, "port": port}
    return {"url": url}


def _wall_feed(state, feed, *, curated=False):
    state.jobs.remember(feed)
    items = []
    for film in feed.items:
        row = film.model_dump() | {"released": film.released}
        if curated and not state.trending.token:
            row["trailer"] = film.id in fnos_trailers.PRESETS
        if fnos_proxy.proxy():
            for key in ("poster", "backdrop"):
                if row[key]:
                    path = row[key].removeprefix("https://image.tmdb.org/t/p/")
                    if len(state.art) >= 8192:
                        state.art.pop()
                    state.art.add(path)
                    row[key] = "/api/cinema/art/" + path
        items.append(row)
    return {"source": "collection" if curated else feed.source, "items": items}


@wall.get("/api/cinema/trending")
async def trending(request: Request, period: Literal["day", "week"] = "day"):
    state = request.app.state
    daily = state.today if period == "day" else state.trending
    if not daily.token and state.jobs.wall_only:
        return _wall_feed(state, fnos_picks.SELECTION, curated=True)
    try:
        feed = await daily.get()
    except HTTPException as error:
        if error.status_code != 503 or not state.jobs.wall_only:
            raise
        return _wall_feed(state, fnos_picks.SELECTION, curated=True) | {"offline": True}
    return _wall_feed(state, feed)


@wall.post("/api/cinema/search")
async def search(body: cinema.TitleSearch, request: Request, response: Response):
    return _wall_feed(request.app.state, await cinema.search(body, request, response))


def _read_art(path):
    connection = fnos_proxy.https("image.tmdb.org")
    try:
        connection.request("GET", "/t/p/" + path, headers={"Accept": "image/*"})
        reply = connection.getresponse()
        mime = reply.getheader("Content-Type", "").split(";")[0]
        if reply.status != 200 or mime not in {"image/jpeg", "image/png", "image/webp"}:
            raise ValueError
        body = reply.read(4_194_305)
        if len(body) > 4_194_304:
            raise ValueError
        return Response(body, media_type=mime, headers={"Cache-Control": "private, max-age=86400",
                                                       "X-Content-Type-Options": "nosniff"})
    finally:
        connection.close()


@wall.get("/api/cinema/art/{size}/{file}")
async def artwork(request: Request, size: str, file: str):
    state = request.app.state
    path = f"{size}/{file}"
    if (not fnos_proxy.proxy() or path not in state.art or size not in {"w500", "w1280"}
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}[.](?:jpg|jpeg|png|webp)", file)):
        raise HTTPException(404)
    try:
        async with state.art_slots:
            return await asyncio.to_thread(_read_art, path)
    except (OSError, http.client.HTTPException, ValueError):
        raise HTTPException(502, "无法加载海报") from None


@wall.get("/api/cinema/local/cloud")
async def shared_drive_titles(request: Request, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    rows = await asyncio.to_thread(fnos_drive_library.titles, request.app.state.skills)
    fields = ("id", "drive", "title", "year", "season", "episode", "quality", "size", "tmdb")
    return {"items": [{key: row[key] for key in fields if key in row} for row in rows]}


@wall.post("/api/cinema/fnos/availability")
async def availability(request: Request, body: fnos_catalog.Batch):
    result = await request.app.state.jobs.lookup(body)
    library = request.app.state.library
    if library.records():
        await asyncio.to_thread(fnos_library.match, library, body, result)
    return result


app.include_router(wall)
