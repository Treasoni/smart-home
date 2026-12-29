from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, StrictBool, model_validator

from .security import Credentials, Password, Role, User, authorized, cinema_access, create_user, hash_password

router = APIRouter(prefix="/api/users", tags=["users"])


class NewUser(Credentials):
    role: Role = "member"


class UserUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Role | None = None
    enabled: StrictBool | None = None
    cinema: StrictBool | None = None
    password: Password | None = None

    @model_validator(mode="after")
    def require_change(self):
        if not self.model_fields_set or any(getattr(self, key) is None for key in self.model_fields_set):
            raise ValueError("需要提供角色、启用状态、影视权限或新密码")
        return self


@router.get("")
def list_users(request: Request) -> list[User]:
    with authorized(request, admin=True) as (db, _):
        rows = db.execute("SELECT id, username, role, enabled FROM users ORDER BY rowid")
        return [cinema_access(db, request, User(**row)) for row in rows]


@router.post("", status_code=201)
def add_user(data: NewUser, request: Request) -> User:
    with authorized(request, admin=True) as (db, _):
        return cinema_access(db, request, create_user(db, data, data.role))


@router.patch("/{user_id}")
def update_user(user_id: str, data: UserUpdate, request: Request) -> User:
    with authorized(request, admin=True) as (db, actor):
        # The requesting administrator remains enabled even during simultaneous edits.
        if actor.id == user_id:
            raise HTTPException(403, "不能在成员管理中修改自己的账号")
        password_hash = hash_password(data.password) if data.password is not None else None
        row = db.execute(
            """UPDATE users SET role = COALESCE(?, role), enabled = COALESCE(?, enabled),
               password_hash = COALESCE(?, password_hash) WHERE id = ?
               RETURNING id, username, role, enabled""",
            (data.role, data.enabled, password_hash, user_id),
        ).fetchone()
        if not row:
            raise HTTPException(404, "用户不存在")
        if data.cinema is not None:
            if not request.state.combined:
                raise HTTPException(404, "此中枢未启用影视墙")
            if row["role"] != "member":
                raise HTTPException(409, "管理员已有影视访问权限")
            if data.cinema:
                db.execute("INSERT OR IGNORE INTO user_cinema_access (user_id) VALUES (?)", (user_id,))
            else:
                db.execute("DELETE FROM user_cinema_access WHERE user_id = ?", (user_id,))
        # Changing only a viewing grant must not sign the member out of the home.
        if data.model_fields_set - {"cinema"}:
            db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        return cinema_access(db, request, User(**row))
