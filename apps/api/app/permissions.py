"""Explicit grants for members. A missing grant means no room access."""

import sqlite3
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .security import authorized

router = APIRouter(prefix="/api/users", tags=["room permissions"])
Grant = Literal["view", "control"]
Access = Literal["none", "view", "control"]


class RoomPermission(BaseModel):
    room_id: str
    name: str
    kind: str
    access: Access


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid")
    room_id: str = Field(pattern=r"^\S+$")
    previous: Access
    access: Access


class PermissionPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    changes: list[Change] = Field(min_length=1)

    @field_validator("changes")
    @classmethod
    def unique_rooms(cls, changes: list[Change]) -> list[Change]:
        if len({change.room_id for change in changes}) != len(changes):
            raise ValueError("同一房间不能重复提交")
        return changes


def require_member(db: sqlite3.Connection, user_id: str) -> None:
    target = db.execute("SELECT role FROM users WHERE id = ?", (user_id,)).fetchone()
    if target is None:
        raise HTTPException(404, "用户不存在")
    if target["role"] != "member":
        raise HTTPException(409, "管理员拥有全部房间权限，无需单独设置")


def permissions_for(db: sqlite3.Connection, user_id: str) -> list[RoomPermission]:
    rows = db.execute(
        """SELECT r.id AS room_id, r.name, r.kind, COALESCE(p.access, 'none') AS access
           FROM rooms r LEFT JOIN room_permissions p ON p.room_id = r.id AND p.user_id = ?
           ORDER BY r.position""",
        (user_id,),
    )
    return [RoomPermission(**row) for row in rows]


@router.get("/{user_id}/room-permissions")
def list_permissions(user_id: str, request: Request) -> list[RoomPermission]:
    with authorized(request, admin=True) as (db, _):
        require_member(db, user_id)
        return permissions_for(db, user_id)


@router.patch("/{user_id}/room-permissions")
def update_permissions(user_id: str, data: PermissionPatch, request: Request) -> list[RoomPermission]:
    # authorized() opens BEGIN IMMEDIATE before reading the actor and target.
    with authorized(request, admin=True) as (db, _):
        require_member(db, user_id)
        current = {item.room_id: item.access for item in permissions_for(db, user_id)}
        if any(current.get(change.room_id) != change.previous for change in data.changes):
            raise HTTPException(409, "房间或权限已变更，请刷新后重试")

        for change in data.changes:
            if change.access == "none":
                db.execute(
                    "DELETE FROM room_permissions WHERE user_id = ? AND room_id = ?",
                    (user_id, change.room_id),
                )
            else:
                db.execute(
                    """INSERT INTO room_permissions (user_id, room_id, access) VALUES (?, ?, ?)
                       ON CONFLICT(user_id, room_id) DO UPDATE SET access = excluded.access""",
                    (user_id, change.room_id, change.access),
                )
        return permissions_for(db, user_id)
