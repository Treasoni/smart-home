"""Local-only request checks and persistent, revocable sessions."""

import hashlib
import re
import secrets
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .database import connect

COOKIE = "smart_home_session"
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


async def local_requests(request: Request, call_next):
    headers = request.headers
    host = headers.get("host", "")
    if len(headers.getlist("host")) != 1 or not LOCAL_HOST.fullmatch(host):
        return JSONResponse({"detail": "请从本机地址访问"}, status_code=400)
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        origins = headers.getlist("origin")
        if (
            headers.getlist("x-smart-home") != ["1"]
            or headers.get("sec-fetch-site") not in {None, "none", "same-origin"}
            or (origins and origins != [f"{request.url.scheme}://{host}"])
        ):
            return JSONResponse({"detail": "请求来源无效"}, status_code=403)
    response = await call_next(request)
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


def cookie_digest(request: Request) -> bytes:
    return hashlib.sha256(request.cookies.get(COOKIE, "").encode()).digest()


def issue_session(db: sqlite3.Connection, request: Request, response: Response, user_id: str) -> None:
    now = int(time.time())
    db.execute("DELETE FROM sessions WHERE expires_at <= ? OR digest = ?", (now, cookie_digest(request)))
    token = secrets.token_urlsafe(32)
    db.execute(
        "INSERT INTO sessions (digest, user_id, expires_at) VALUES (?, ?, ?)",
        (hashlib.sha256(token.encode()).digest(), user_id, now + SESSION_SECONDS),
    )
    response.set_cookie(
        COOKIE, token, path="/api", max_age=SESSION_SECONDS, httponly=True,
        secure=request.url.scheme == "https", samesite="strict",
    )


def current_user(db: sqlite3.Connection, request: Request) -> User | None:
    row = db.execute(
        """SELECT id, username, role, enabled FROM sessions JOIN users ON users.id = user_id
           WHERE digest = ? AND expires_at > ? AND enabled = 1""",
        (cookie_digest(request), int(time.time())),
    ).fetchone()
    return User(**row) if row else None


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
