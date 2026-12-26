from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .database import connect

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


@router.get("")
def list_rooms(request: Request) -> list[Room]:
    with connect(request.app.state.db_path) as db:
        rows = db.execute("SELECT id, name, kind, area FROM rooms ORDER BY position")
        return [Room(**row) for row in rows]


@router.get("/{room_id}")
def get_room(room_id: str, request: Request) -> Room:
    with connect(request.app.state.db_path) as db:
        row = db.execute(
            "SELECT id, name, kind, area FROM rooms WHERE id = ?", (room_id,)
        ).fetchone()
    if row is None:
        raise HTTPException(404, "房间不存在或已被删除")
    return Room(**row)


@router.post("", status_code=201)
def create_room(data: RoomInput, request: Request) -> Room:
    room = Room(id=str(uuid4()), **data.model_dump())
    with connect(request.app.state.db_path) as db:
        db.execute(
            "INSERT INTO rooms (id, name, kind, area) VALUES (?, ?, ?, ?)",
            (room.id, room.name, room.kind, room.area),
        )
    return room


@router.put("/{room_id}")
def update_room(room_id: str, data: RoomInput, request: Request) -> Room:
    with connect(request.app.state.db_path) as db:
        result = db.execute(
            "UPDATE rooms SET name = ?, kind = ?, area = ? WHERE id = ?",
            (data.name, data.kind, data.area, room_id),
        )
    if result.rowcount == 0:
        raise HTTPException(404, "房间不存在或已被删除")
    return Room(id=room_id, **data.model_dump())


@router.delete("/{room_id}", status_code=204)
def delete_room(room_id: str, request: Request) -> None:
    with connect(request.app.state.db_path) as db:
        result = db.execute("DELETE FROM rooms WHERE id = ?", (room_id,))
    if result.rowcount == 0:
        raise HTTPException(404, "房间不存在或已被删除")
