"""Loopback and opt-in LAN request checks, with revocable sessions."""

import asyncio
import hashlib
import re
import secrets
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from ipaddress import IPv4Address
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .database import connect
from .lan_authority import HOME_COOKIE, PRIVATE_IPV4, PUBLIC_HOME_COOKIE, health_probe, lan_address, mobile_state, public_address

COOKIE = HOME_COOKIE
SESSION_SECONDS = 12 * 60 * 60
LOCAL_HOST = re.compile(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::\d{1,5})?", re.I)

Role = Literal["admin", "member"]
Password = Annotated[str, Field(min_length=10, max_length=128)]


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]
    password: Password


class User(BaseModel):
    id: str
    username: str
    role: Role
    enabled: bool
    # Only the combined LAN gateway advertises the cinema capability.
    cinema: bool | None = Field(default=None, exclude_if=lambda value: value is None)


def cinema_access(db: sqlite3.Connection, request: Request, user: User) -> User:
    if request.state.combined:
        user.cinema = user.role == "admin" or db.execute(
            "SELECT 1 FROM user_cinema_access WHERE user_id = ?", (user.id,)
        ).fetchone() is not None
    return user


def lan_host(address: str | None, port: str | None) -> str | None:
    """Return the single external HTTPS authority. Invalid settings fail startup."""
    if address is None and port is None:
        return None
    try:
        ip = IPv4Address(address or "")
    except ValueError:
        raise ValueError("SMART_HOME_LAN_IP 必须是家庭局域网的 IPv4 地址") from None
    if not any(ip in network for network in PRIVATE_IPV4):
        raise ValueError("SMART_HOME_LAN_IP 必须是 RFC 1918 私网地址")
    if port is None:
        port = "8443"
    if not re.fullmatch(r"[1-9][0-9]{0,4}", port) or int(port) > 65535:
        raise ValueError("SMART_HOME_HTTPS_PORT 必须是 1 至 65535 的端口号")
    return str(ip) if port == "443" else f"{ip}:{port}"


async def local_requests(request: Request, call_next):
    headers = request.headers
    host = headers.get("host", "")
    remote = False
    if request.app.state.auto_lan:
        remote = public_address(request) is not None
        lan = remote or lan_address(request, ("8443",)) is not None
        allowed = lan or health_probe(request)
    elif request.app.state.mobile_dir and not LOCAL_HOST.fullmatch(host):
        current = await asyncio.to_thread(mobile_state, request.app.state.mobile_dir)
        # During a switch only the TLS probe can reach the new authority.
        checking = current.state == "checking" and request.method == "GET" and request.scope["path"] == "/api/health"
        lan = host == current.host and (current.state == "ready" or checking)
        allowed = lan and lan_address(request, ("8443",)) == current.ip
    else:
        lan = host == request.app.state.lan_host
        allowed = len(headers.getlist("host")) == 1 and (lan or LOCAL_HOST.fullmatch(host))
    if not allowed:
        return JSONResponse({"detail": "访问地址无效"}, status_code=400)
    # Only the Web proxy can reach this internal port. It overwrites the
    # protocol header and Uvicorn does not process client-sent proxy headers.
    protocols = headers.getlist("x-forwarded-proto")
    scheme = "https" if lan else request.scope["scheme"]
    if request.app.state.mobile_dir and not lan and protocols and protocols != ["http"]:
        return JSONResponse({"detail": "访问协议无效"}, status_code=400)
    if (lan or protocols) and protocols != [scheme]:
        return JSONResponse({"detail": "访问协议无效"}, status_code=400)
    request.state.lan = lan
    request.state.remote = remote
    request.state.lan_host = host if lan else None
    request.state.combined = lan and request.app.state.combined
    request.scope["scheme"] = scheme
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        origins = headers.getlist("origin")
        if (
            headers.getlist("x-smart-home") != ["1"]
            or headers.getlist("sec-fetch-site") not in ([], ["none"], ["same-origin"])
            or ((lan or origins) and origins != [f"{scheme}://{host}"])
        ):
            return JSONResponse({"detail": "请求来源无效"}, status_code=403)
    response = await call_next(request)
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        # All local writes have left their DB transactions. A failed device
        # request can commit a disconnect, so recheck even on error responses.
        request.app.state.device_events.notify()
    response.headers["Cache-Control"] = "no-store"
    return response


def hash_password(password: str, salt: bytes | None = None) -> str:
    # v1 uses the OWASP 32 MiB scrypt profile for small home servers.
    salt = salt or secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode(), salt=salt, n=2**15, r=8, p=3, dklen=32, maxmem=64 * 1024**2
    )
    return f"scrypt-v1${salt.hex()}${derived.hex()}"


def create_user(db: sqlite3.Connection, data: Credentials, role: Role) -> User:
    user = User(id=str(uuid4()), username=data.username, role=role, enabled=True)
    result = db.execute(
        """INSERT INTO users (id, username, username_key, password_hash, role)
           VALUES (?, ?, ?, ?, ?) ON CONFLICT(username_key) DO NOTHING""",
        (user.id, user.username, user.username.casefold(), hash_password(data.password), role),
    )
    if not result.rowcount:
        raise HTTPException(409, "用户名已存在")
    return user


def cookie_digest(request: Request, token: str | None = None) -> bytes:
    if token is None:
        token = request.cookies.get(session_cookie(request), "")
    # Preserve local digests. The leading 0xff cannot occur in a UTF-8 cookie,
    # and each HTTPS authority gets a separate session scope.
    scope = b"\xff" + request.state.lan_host.encode() + b"\0" if request.state.lan else b""
    # A legacy /api cookie cannot satisfy a cinema request. Require a fresh
    # sign-in on switching modes, even when the IP, port and data are reused.
    if request.state.combined:
        scope += b"combined\0"
        if request.app.state.auto_lan:
            scope += b"auto-lan\0"
    return hashlib.sha256(scope + token.encode()).digest()


def session_cookie(request: Request) -> str:
    return PUBLIC_HOME_COOKIE if getattr(request.state, "remote", False) else COOKIE


def issue_session(db: sqlite3.Connection, request: Request, response: Response, user_id: str) -> None:
    now = int(time.time())
    db.execute("DELETE FROM sessions WHERE expires_at <= ? OR digest = ?", (now, cookie_digest(request)))
    token = secrets.token_urlsafe(32)
    db.execute(
        "INSERT INTO sessions (digest, user_id, expires_at) VALUES (?, ?, ?)",
        (cookie_digest(request, token), user_id, now + SESSION_SECONDS),
    )
    if request.state.lan and not request.state.remote and COOKIE in request.cookies:
        # Remove the other path before switching between standalone and
        # combined installations. Both ports share the same host cookie jar.
        response.delete_cookie(COOKIE, path="/api" if request.state.combined else "/",
                               httponly=True, secure=True, samesite="strict")
    response.set_cookie(
        session_cookie(request), token, path="/" if request.state.combined else "/api",
        max_age=SESSION_SECONDS, httponly=True,
        secure=request.url.scheme == "https", samesite="strict",
    )


def clear_session_cookie(request: Request, response: Response) -> None:
    response.delete_cookie(
        session_cookie(request), path="/" if request.state.combined else "/api", httponly=True,
        secure=request.url.scheme == "https", samesite="strict",
    )


def current_user(db: sqlite3.Connection, request: Request) -> User | None:
    # A streaming request may outlive the public domain it started on.
    if getattr(request.state, "remote", False) and public_address(request) is None:
        return None
    row = db.execute(
        """SELECT id, username, role, enabled FROM sessions JOIN users ON users.id = user_id
           WHERE digest = ? AND expires_at > ? AND enabled = 1""",
        (cookie_digest(request), int(time.time())),
    ).fetchone()
    return cinema_access(db, request, User(**row)) if row else None


@contextmanager
def authorized(request: Request, *, admin: bool = False) -> Iterator[tuple[sqlite3.Connection, User]]:
    with connect(request.app.state.db_path) as db:
        # Read the current role and perform the mutation in one transaction.
        db.execute("BEGIN" if request.method == "GET" else "BEGIN IMMEDIATE")
        user = current_user(db, request)
        if user is None:
            raise HTTPException(401, "请重新登录")
        if admin and user.role != "admin":
            raise HTTPException(403, "此操作需要管理员权限")
        yield db, user
