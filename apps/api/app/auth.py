import secrets
import sqlite3
import time
from typing import Annotated

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from . import claim as ownership
from .database import connect
from .security import (
    Credentials, Password, User, authorized, cinema_access, clear_session_cookie, cookie_digest, create_user,
    current_user, hash_password, issue_session,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])
internal = APIRouter(prefix="/internal", include_in_schema=False)


class Session(BaseModel):
    setup_required: bool
    claim: ownership.CardStatus | None = Field(default=None, exclude_if=lambda value: value is None)
    box: bool | None = Field(default=None, exclude_if=lambda value: value is None)
    remote: bool | None = Field(default=None, exclude_if=lambda value: value is None)
    user: User | None


class Setup(Credentials):
    claim_code: Annotated[str, Field(max_length=64)] | None = None


class ChangePassword(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: Annotated[str, Field(min_length=1, max_length=128)]
    new_password: Password


def needs_setup(db: sqlite3.Connection) -> bool:
    return db.execute("SELECT 1 FROM users LIMIT 1").fetchone() is None


def verify_credentials(
    db: sqlite3.Connection, username: str, password: str, *, changing_password: bool = False
) -> User:
    # The caller holds a write transaction, so concurrent requests share one limit.
    key = username.casefold()
    now = int(time.time())
    db.execute("DELETE FROM login_failures WHERE failed_at <= ?", (now - 60,))
    total, personal = db.execute(
        "SELECT COUNT(*), COUNT(*) FILTER (WHERE username_key = ?) FROM login_failures", (key,)
    ).fetchone()
    if total >= 30 or personal >= 5:
        raise HTTPException(429, "尝试次数过多，请一分钟后重试", headers={"Retry-After": "60"})

    row = db.execute("SELECT * FROM users WHERE username_key = ?", (key,)).fetchone()
    # Spend the same scrypt work on unknown and disabled accounts.
    stored = row["password_hash"] if row else ""
    salt = bytes.fromhex(stored.split("$")[1]) if row else None
    verified = secrets.compare_digest(hash_password(password, salt), stored)
    if not verified or not row or not row["enabled"]:
        db.execute("INSERT INTO login_failures VALUES (?, ?)", (key, now))
        db.commit()  # Keep the failure even when HTTPException unwinds the transaction.
        if changing_password:
            raise HTTPException(400, "当前密码不正确")
        raise HTTPException(401, "用户名或密码不正确")

    db.execute("DELETE FROM login_failures WHERE username_key = ?", (key,))
    return User(**row)


@router.get("/session")
def session(request: Request) -> Session:
    with connect(request.app.state.db_path) as db:
        db.execute("BEGIN")
        setup = not request.state.remote and needs_setup(db)
        card = ownership.status(db) if setup and request.app.state.claim_required else None
        return Session(setup_required=setup, claim=card, user=current_user(db, request),
                       box=True if request.state.lan and request.app.state.box else None,
                       remote=True if request.state.remote else None)


@internal.get("/watch")
@internal.get("/manage")
def check_cinema_session(request: Request) -> Response:
    # Internal gateway subrequests only. Recheck the grant for each call,
    # including requests from a tab opened before access was revoked.
    if not request.state.combined:
        return Response(status_code=404)
    with connect(request.app.state.db_path) as db:
        db.execute("BEGIN")
        user = current_user(db, request)
        if user is None:
            return Response(status_code=401)
        allowed = user.role == "admin" if request.url.path == "/internal/manage" else user.cinema
        return Response(status_code=204 if allowed else 403)


@router.post("/setup", status_code=201)
def setup(data: Setup, request: Request, response: Response) -> User:
    if request.state.remote or (request.state.lan and not request.app.state.box):
        raise HTTPException(403, "请先在服务主机上通过本机地址创建管理员")
    with connect(request.app.state.db_path) as db:
        db.execute("BEGIN IMMEDIATE")
        if not needs_setup(db):
            raise HTTPException(409, "管理员已创建，请登录")
        if request.app.state.claim_required:
            if (request.app.state.db_path.parent / ".hub-claimed").exists():
                raise HTTPException(503, "中枢已认领，请检查原数据卷")
            ownership.consume(db, data.claim_code or "")
        elif data.claim_code is not None:
            raise HTTPException(422, "此安装不接受认领码，请核对地址")
        user = create_user(db, data, "admin")
        issue_session(db, request, response, user.id)
        result = cinema_access(db, request, user)
    if request.app.state.claim_required:
        ownership.mark_claimed(request.app.state.db_path)
    return result


@router.post("/login")
def login(data: Credentials, request: Request, response: Response) -> User:
    with connect(request.app.state.db_path) as db:
        db.execute("BEGIN IMMEDIATE")
        user = verify_credentials(db, data.username, data.password)
        issue_session(db, request, response, user.id)
        return cinema_access(db, request, user)


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response) -> None:
    with authorized(request) as (db, _):
        db.execute("DELETE FROM sessions WHERE digest = ?", (cookie_digest(request),))
    clear_session_cookie(request, response)


@router.post("/password", status_code=204)
def change_password(data: ChangePassword, request: Request, response: Response) -> None:
    with authorized(request) as (db, user):
        verify_credentials(db, user.username, data.current_password, changing_password=True)
        db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(data.new_password), user.id))
        db.execute("DELETE FROM sessions WHERE user_id = ?", (user.id,))
    clear_session_cookie(request, response)
