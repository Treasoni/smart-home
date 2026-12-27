"""Administrator-only first run and runtime integration management."""
import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.types import ASGIApp, Receive, Scope, Send

from . import cinema, ingest, jellyfin, library, native, setup_checks, setup_jellyfin, transfers
from .settings import using
from .setup_store import SESSION_SECONDS, SetupStore

COOKIE = "cinema_setup_session"


class SettingsContext:
    """One settings snapshot per request. Never write credentials into os.environ."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        state = scope["app"].state
        path = scope["path"]
        send_response = send
        if path.startswith("/api/admin/"):
            async def no_store(message):
                if message["type"] == "http.response.start":
                    message["headers"].append((b"cache-control", b"private, no-store"))
                await send(message)

            send_response = no_store

        store = getattr(state, "setup", None)
        if not store or not store.enabled:
            return await self.app(scope, receive, send_response)
        # Don't swap out a client while a stream, resolve or transfer is using it.
        media = path.startswith(("/api/cinema/", "/internal/cinema/"))
        if media:
            state.active_media += 1
        try:
            with using(store.values):
                return await self.app(scope, receive, send_response)
        finally:
            if media:
                state.active_media -= 1


def _https(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"


async def _guard(request: Request):
    if request.method == "GET" and request.url.path == "/api/admin/session":
        return
    store = request.app.state.setup
    if not store.enabled:
        raise HTTPException(404, "此部署未启用网页向导")
    host = request.headers.get("host", "")
    if not _https(request) and request.url.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise HTTPException(403, "请通过安全管理入口访问")
    if request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
        raise HTTPException(403, "请从本机管理页操作")
    origin = request.headers.get("origin")
    if origin and origin.lower() != ("https://" if _https(request) else "http://") + host.lower():
        raise HTTPException(403, "请从同一管理地址操作")
    if request.method != "GET":
        if (not origin or request.headers.get("x-smart-home") != "1"
                or request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json"):
            raise HTTPException(403, "请使用配置向导提交")
    if request.url.path not in ("/api/admin/claim", "/api/admin/login") and not _signed_in(request):
        raise HTTPException(401, "请先登录家庭影院管理页")


def _cookie(request: Request) -> str:
    # Different HTTPS ports on the same NAS share a browser cookie jar.
    return getattr(request.app.state, "setup_cookie", COOKIE)


def _signed_in(request: Request) -> bool:
    return request.app.state.setup.valid(request.cookies.get(_cookie(request), ""))


def _forget_session(request: Request):
    token = request.cookies.get(_cookie(request), "")
    drafts = getattr(request.app.state, "cloud_drafts", None)
    if drafts is not None:
        drafts.discard(token)
    request.app.state.setup.sessions.pop(token, None)


router = APIRouter(prefix="/api/admin", dependencies=[Depends(_guard)], include_in_schema=False)
auth = APIRouter()
internal = APIRouter(include_in_schema=False)


@internal.get("/internal/setup-access")
async def access(request: Request):
    return Response(status_code=204 if _signed_in(request) else 401)


@auth.get("/session")
async def session(request: Request):
    store: SetupStore = request.app.state.setup
    store.refresh_code()
    return {"enabled": store.enabled, "claimed": store.claimed,
            "authenticated": _signed_in(request), "bundled": store.bundled}


class Login(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    password: str = Field(min_length=1, max_length=128)


class Claim(Login):
    code: str = Field(min_length=1, max_length=256)


async def _identify(body: Login, request: Request, response: Response):
    store = request.app.state.setup
    token = await store.identify(body.password, body.code if isinstance(body, Claim) else None)
    _forget_session(request)
    response.set_cookie(_cookie(request), token, httponly=True, secure=_https(request),
                        samesite="strict", max_age=SESSION_SECONDS)
    return {"enabled": True, "claimed": True, "authenticated": True, "bundled": store.bundled}


@auth.post("/claim")
async def claim(body: Claim, request: Request, response: Response):
    return await _identify(body, request, response)


@auth.post("/login")
async def login(body: Login, request: Request, response: Response):
    return await _identify(body, request, response)


@auth.post("/logout")
async def logout(request: Request, response: Response):
    _forget_session(request)
    response.delete_cookie(_cookie(request), secure=_https(request), httponly=True, samesite="strict")
    return await session(request)


router.include_router(auth)


@router.get("/settings")
async def settings(request: Request):
    store = request.app.state.setup
    shared = {}
    for drive in ("115", "quark", "baidu"):
        key = "CLOUD_" + drive.upper()
        if store.values.get(key + "_PATH"):
            shared[drive] = store.values.get(key + "_LABEL") or store.values[key + "_PATH"]
    return {**store.public(), "cloud": shared, "baidu_connect": request.app.state.baidu.status(),
            "drive_connect": {key: value.status() for key, value in request.app.state.drive_connect.items()}}


class Edit(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    service: str = Field(min_length=1, max_length=32)
    revision: int = Field(ge=0)
    values: dict[str, str] = Field(default_factory=dict, max_length=12)
    disable: bool = False


def _current(request: Request, edit: Edit):
    if not _signed_in(request):
        raise HTTPException(401, "请重新登录")
    if request.app.state.setup.revision != edit.revision:
        raise HTTPException(409, "其他页面已修改设置，请刷新后再试")


def _idle(state):
    if state.transfers.jobs or state.mounts.jobs or state.active_media:
        raise HTTPException(409, "影片正在读取或入库，请停止播放或等待任务完成后重试")


async def _commit(state, service: str, changes: dict[str, str]):
    store = state.setup
    with using(store.values | changes):
        if service == "tmdb":
            cache = cinema.TrendingCache()
            store.save(changes)
            state.trending = cache
            return
        if service in {"pansou", "tvbox", "lan"}:
            store.save(changes)
            return

        _idle(state)
        replace_library = service in ("jellyfin", "builtin")
        old_jelly, old_mounts, old_transfers = state.jellyfin, state.mounts, state.transfers
        client = jellyfin.Jellyfin() if replace_library else old_jelly
        mounts = ingest.Mounts(state.db_path, client)
        try:
            worker = transfers.Transfers(state.db_path, mounts)
            store.save(changes)
        except Exception:
            await mounts.close()
            if replace_library:
                await client.close()
            raise
        # No await between the final idle check, database commit and client swap.
        state.mounts, state.transfers = mounts, worker
        if replace_library:
            state.jellyfin = client
            state.library = library.Library(client)
            state.native = native.Native(state.casting, client)
        mounts.resume()
        await old_transfers.close()
        await old_mounts.close()
        if replace_library:
            await old_jelly.close()


@router.post("/test")
async def test_service(edit: Edit, request: Request):
    _current(request, edit)
    if edit.disable or edit.service == "builtin":
        raise HTTPException(422, "此操作需要单独确认")
    values = setup_checks.draft(edit.service, edit.values, request.app.state.setup.effective(), False)
    return {"message": await setup_checks.verify(edit.service, values)}


@router.post("/apply")
async def apply(edit: Edit, request: Request):
    state = request.app.state
    store: SetupStore = state.setup
    async with store.lock:
        _current(request, edit)
        if edit.service == "builtin" and not edit.disable:
            if not store.bundled or set(edit.values) != {"PASSWORD"}:
                raise HTTPException(422, "此部署无法配置内置片库")
            _idle(state)
            with setup_checks._errors("builtin"):
                async with asyncio.timeout(65):
                    changes = await setup_jellyfin.setup_bundled(edit.values["PASSWORD"])
            changes["JELLYFIN_USER_ID"] = ""
            message = "已连接内置片库，正在扫描电影文件夹"
        else:
            service = "jellyfin" if edit.service == "builtin" else edit.service
            changes = setup_checks.draft(service, edit.values, store.effective(), edit.disable)
            message = "已停用，原始文件未变更" if edit.disable else await setup_checks.verify(service, changes)
        _current(request, edit)
        await _commit(state, edit.service, changes)
        return {"message": message, "revision": store.revision}
