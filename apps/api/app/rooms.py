import sqlite3
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .permissions import Grant
from .security import authorized

router = APIRouter(prefix="/api/rooms", tags=["rooms"])


class RoomInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=40)
    kind: Literal["living", "bedroom", "kitchen", "dining", "study", "bath", "balcony", "other"] = "other"
    area: float | None = Field(default=None, strict=True, gt=0, le=9999)

    @field_validator("area")
    @classmethod
    def validate_precision(cls, value: float | None) -> float | None:
        if value is not None and round(value, 1) != value:
            raise ValueError("面积最多保留一位小数")
        return value


class Room(RoomInput):
    id: str


class SharedRoom(Room):
    access: Grant


def visible_rooms(
    db: sqlite3.Connection, user_id: str, room_id: str | None = None
) -> list[Room | SharedRoom]:
    rows = db.execute(
        """SELECT r.id, r.name, r.kind, r.area, u.role, p.access
           FROM rooms r JOIN users u ON u.id = :user_id AND u.enabled = 1
           LEFT JOIN room_permissions p ON p.user_id = u.id AND p.room_id = r.id
           WHERE (u.role = 'admin' OR p.access IS NOT NULL)
             AND (:room_id IS NULL OR r.id = :room_id)
           ORDER BY r.position""",
        {"user_id": user_id, "room_id": room_id},
    )
    result = []
    for row in rows:
        room = {key: row[key] for key in ("id", "name", "kind", "area")}
        if row["role"] == "admin":
            result.append(Room(**room))
        else:
            result.append(SharedRoom(**room, access=row["access"]))
    return result


def require_room_access(
    db: sqlite3.Connection, user_id: str, room_id: str | None, *, required: Grant = "view"
) -> Room | SharedRoom:
    """Call inside authorized() with the current actor's ID, never a client-supplied user ID."""
    # An unbound device must never inherit access to the first visible room.
    rooms = visible_rooms(db, user_id, room_id) if room_id else []
    if not rooms:
        raise HTTPException(404, "房间不存在或已被删除")
    if required not in ("view", "control"):
        raise HTTPException(403, "不支持的房间操作")
    room = rooms[0]
    if required == "control" and isinstance(room, SharedRoom) and room.access != "control":
        raise HTTPException(403, "此房间仅可查看")
    return room


@router.get("")
def list_rooms(request: Request) -> list[Room | SharedRoom]:
    with authorized(request) as (db, actor):
        return visible_rooms(db, actor.id)


@router.get("/{room_id}")
def get_room(room_id: str, request: Request) -> Room | SharedRoom:
    with authorized(request) as (db, actor):
        return require_room_access(db, actor.id, room_id)


@router.post("", status_code=201)
def create_room(data: RoomInput, request: Request) -> Room:
    room = Room(id=str(uuid4()), **data.model_dump())
    with authorized(request, admin=True) as (db, _):
        db.execute(
            "INSERT INTO rooms (id, name, kind, area) VALUES (?, ?, ?, ?)",
            (room.id, room.name, room.kind, room.area),
        )
    return room


@router.put("/{room_id}")
def update_room(room_id: str, data: RoomInput, request: Request) -> Room:
    with authorized(request, admin=True) as (db, _):
        result = db.execute(
            "UPDATE rooms SET name = ?, kind = ?, area = ? WHERE id = ?",
            (data.name, data.kind, data.area, room_id),
        )
    if result.rowcount == 0:
        raise HTTPException(404, "房间不存在或已被删除")
    return Room(id=room_id, **data.model_dump())


@router.delete("/{room_id}", status_code=204)
def delete_room(room_id: str, request: Request) -> None:
    with authorized(request, admin=True) as (db, _):
        if db.execute(
            "SELECT 1 FROM floor_structures WHERE lower_room_id = ? OR upper_room_id = ?",
            (room_id, room_id),
        ).fetchone():
            raise HTTPException(409, "此房间仍关联跨层结构，请先在户型设计中移除相关结构并保存")
        if db.execute(
            "SELECT 1 FROM floor_neighbors WHERE owner_id = ? OR neighbor_id = ?", (room_id, room_id)
        ).fetchone():
            raise HTTPException(409, "此房间仍有共墙开口或开放分区，请先在户型设计中解除连接并保存")
        result = db.execute("DELETE FROM rooms WHERE id = ?", (room_id,))
    if result.rowcount == 0:
        raise HTTPException(404, "房间不存在或已被删除")
