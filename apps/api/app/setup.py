"""Administrator-only first run and runtime integration management."""

import re

import httpx2
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.types import ASGIApp, Receive, Scope, Send

from .lan_authority import HOME_COOKIE, PUBLIC_HOME_COOKIE, health_probe, lan_address, public_address
from .settings import using
from .setup_store import SESSION_SECONDS, SetupStore

COOKIE = "fnos_setup_session"


def _home_cookie(request: Request) -> str:
    return PUBLIC_HOME_COOKIE if getattr(request.state, "remote", False) else HOME_COOKIE


def home_session(request: Request) -> str:
    token = request.cookies.get(_home_cookie(request), "")
    return token if re.fullmatch(r"[A-Za-z0-9_-]{43}", token) else ""


async def home_allowed(request: Request, *, manage: bool) -> bool:
    """Use only the private socket. A stale cookie never grants offline access."""
    token = home_session(request)
    if not token or not _https(request):
        return False
    path = "/internal/manage" if manage else "/internal/watch"
    headers = {"cookie": f"{_home_cookie(request)}={token}"}
    if request.app.state.auto_lan:
        # The transport is always the same Unix socket. Only the validated
        # address used to check the hub's session varies between requests.
        headers["host"] = request.state.home_authority
        if request.state.remote:
            headers["x-smart-home-public"] = "1"
    try:
        response = await request.app.state.home_bridge.get(path, headers=headers)
    except (httpx2.HTTPError, OSError):
        return False
    return response.status_code == 204


def check_lan_entry(request: Request) -> Response | None:
    """Bind the cinema entry to the corresponding hub authority and audience."""
    if health_probe(request):
        return None
    path = request.scope["path"]
    if path.startswith("/api/admin/") or path == "/internal/setup-access":
        ports = ("18621",)
    elif path == "/internal/cinema-access":
        ports = ("18622",)
    else:
        ports = ("18621", "18622")
    public_watch = "18622" in ports and public_address(request, "watch") is not None
    public_manage = "18621" in ports and public_address(request, "manage") is not None
    remote = public_watch or public_manage
    authority = request.headers["host"] if remote else lan_address(request, ports)
    if authority is None:
        return JSONResponse({"detail": "访问地址无效"}, status_code=400)
    headers = request.headers
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        if (headers.getlist("origin") != ["https://" + headers["host"]]
                or headers.getlist("sec-fetch-site") not in ([], ["none"], ["same-origin"])
                or len(headers.getlist("x-cinema-action")) > 1
                or (path.startswith("/api/admin/") and headers.getlist("x-smart-home") != ["1"])):
            return JSONResponse({"detail": "请求来源无效"}, status_code=403)
    request.state.remote = remote
    request.state.home_authority = authority if remote else f"{authority}:8443"
    request.state.viewer_entry = public_watch or headers["host"] == f"{authority}:18622"
    request.scope["scheme"] = "https"
    return None


class SettingsContext:
    """One settings snapshot per request. Never write credentials into os.environ."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        state = scope["app"].state
        if state.auto_lan:
            error = check_lan_entry(Request(scope))
            if error is not None:
                return await error(scope, receive, send)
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
    if store.combined and not await home_allowed(request, manage=True):
        raise HTTPException(403, "请先使用管理员账号登录智能家居中枢，再打开「影视墙设置」。")
    if request.url.path not in ("/api/admin/claim", "/api/admin/login") and not _signed_in(request):
        raise HTTPException(401, "请先登录影视墙管理页")


def _cookie(request: Request) -> str:
    # Different HTTPS ports on the same NAS share a browser cookie jar.
    name = getattr(request.app.state, "setup_cookie", COOKIE)
    return "__Host-" + name if getattr(request.state, "remote", False) else name


def _signed_in(request: Request) -> bool:
    return request.app.state.setup.valid(request.cookies.get(_cookie(request), ""),
                                         home_session=home_session(request))


def _forget_session(request: Request):
    token = request.cookies.get(_cookie(request), "")
    request.app.state.setup.sessions.pop(token, None)


auth = APIRouter()
internal = APIRouter(include_in_schema=False)


@internal.get("/internal/setup-access")
async def access(request: Request):
    if request.app.state.setup.combined and not await home_allowed(request, manage=True):
        return Response(status_code=403)
    return Response(status_code=204 if _signed_in(request) else 401)


@auth.get("/session")
async def session(request: Request):
    store: SetupStore = request.app.state.setup
    store.refresh_code()
    home_admin = not store.combined or await home_allowed(request, manage=True)
    return {"enabled": store.enabled, "claimed": store.claimed, "authenticated": home_admin and _signed_in(request),
            "box": store.box_mode, "combined": store.combined, "home_admin": home_admin}


class Login(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    password: str = Field(min_length=1, max_length=128)


class Claim(Login):
    code: str | None = Field(default=None, min_length=1, max_length=256)


async def _identify(body: Login, request: Request, response: Response):
    store = request.app.state.setup
    token = await store.identify(body.password, claim=isinstance(body, Claim),
                                 code=body.code if isinstance(body, Claim) else None,
                                 home_session=home_session(request))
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
