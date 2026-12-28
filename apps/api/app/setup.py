"""Administrator-only first run and runtime integration management."""

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.types import ASGIApp, Receive, Scope, Send

from .settings import using
from .setup_store import SESSION_SECONDS, SetupStore

COOKIE = "fnos_setup_session"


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
        with using(store.values):
            return await self.app(scope, receive, send_response)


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
        raise HTTPException(401, "请先登录影视墙管理页")


def _cookie(request: Request) -> str:
    # Different HTTPS ports on the same NAS share a browser cookie jar.
    return getattr(request.app.state, "setup_cookie", COOKIE)


def _signed_in(request: Request) -> bool:
    return request.app.state.setup.valid(request.cookies.get(_cookie(request), ""))


def _forget_session(request: Request):
    token = request.cookies.get(_cookie(request), "")
    request.app.state.setup.sessions.pop(token, None)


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
            "authenticated": _signed_in(request)}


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
    return {"enabled": True, "claimed": True, "authenticated": True}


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
