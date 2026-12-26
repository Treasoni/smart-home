"""One local, admin-only floor plan. Coordinates and dimensions are integer centimetres."""

import json
import sqlite3
from collections import defaultdict
from itertools import combinations
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from .security import authorized

router = APIRouter(prefix="/api/floor-plan", tags=["floor plan"])
FOOTPRINTS = {"sofa": (200, 85), "bed": (160, 200), "table": (120, 75), "lamp": (40, 40)}


class PlanModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Opening(PlanModel):
    wall: Literal["north", "east", "south", "west"]
    kind: Literal["door", "window"]


class Item(PlanModel):
    kind: Literal["sofa", "bed", "table", "lamp"]
    x: int = Field(ge=0, le=2000)
    y: int = Field(ge=0, le=2000)
    rotation: int = Field(ge=0, le=270, multiple_of=90)
    binding_id: str | None = Field(default=None, min_length=1, max_length=128)


class PlanRoom(PlanModel):
    room_id: str = Field(min_length=1, max_length=128)
    x: int = Field(ge=-5000, le=5000)
    y: int = Field(ge=-5000, le=5000)
    width: int = Field(ge=150, le=2000)
    depth: int = Field(ge=150, le=2000)
    height: int = Field(ge=220, le=450)
    openings: list[Opening] = Field(max_length=4)
    items: list[Item] = Field(max_length=32)


class FloorPlan(PlanModel):
    revision: int = Field(ge=0)
    rooms: list[PlanRoom] = Field(max_length=40)


def _validate(db: sqlite3.Connection, rooms: list[PlanRoom]) -> None:
    if len({room.room_id for room in rooms}) != len(rooms):
        raise HTTPException(422, "同一房间只能放置一次")
    for a, b in combinations(rooms, 2):
        if (a.x < b.x + b.width and b.x < a.x + a.width
                and a.y < b.y + b.depth and b.y < a.y + a.depth):
            raise HTTPException(422, "房间不能重叠")

    used = set()
    for room in rooms:
        if not db.execute("SELECT 1 FROM rooms WHERE id = ?", (room.room_id,)).fetchone():
            raise HTTPException(409, "房间已变更，请重新加载户型")
        if len({opening.wall for opening in room.openings}) != len(room.openings):
            raise HTTPException(422, "每面墙只能放置一扇门或窗")
        for item in room.items:
            width, depth = FOOTPRINTS[item.kind]
            if item.rotation in (90, 270):
                width, depth = depth, width
            # Item coordinates denote the centre, including for odd-sized footprints.
            if not (width / 2 <= item.x <= room.width - width / 2
                    and depth / 2 <= item.y <= room.depth - depth / 2):
                raise HTTPException(422, "请将家具完整放在房间内")
            if item.binding_id is None:
                continue
            if item.kind != "lamp" or item.binding_id in used:
                raise HTTPException(422, "每个设备只能关联一盏灯")
            used.add(item.binding_id)
            if not db.execute(
                "SELECT 1 FROM room_bindings WHERE id = ? AND room_id = ?", (item.binding_id, room.room_id)
            ).fetchone():
                raise HTTPException(409, "灯具绑定已变更，请重新加载户型")


def _revision(db: sqlite3.Connection) -> int:
    return db.execute("SELECT revision FROM floor_plan WHERE id = 1").fetchone()[0]


@router.get("")
def get_plan(request: Request) -> FloorPlan:
    with authorized(request, admin=True) as (db, _):
        items = defaultdict(list)
        for row in db.execute("SELECT * FROM floor_items ORDER BY room_id, position"):
            items[row["room_id"]].append(Item(
                kind=row["kind"], x=row["x"], y=row["y"], rotation=row["rotation"], binding_id=row["binding_id"],
            ))
        rooms = [
            PlanRoom(room_id=row["room_id"], items=items[row["room_id"]], **json.loads(row["layout"]))
            for row in db.execute("SELECT * FROM floor_rooms ORDER BY position")
        ]
        return FloorPlan(revision=_revision(db), rooms=rooms)


@router.put("")
def save_plan(request: Request, data: FloorPlan) -> FloorPlan:
    # The session check, revision check and all writes share one BEGIN IMMEDIATE.
    with authorized(request, admin=True) as (db, _):
        if data.revision != _revision(db):
            raise HTTPException(409, "户型已变更，请重新加载后再编辑")
        _validate(db, data.rooms)
        db.execute("DELETE FROM floor_rooms")
        for position, room in enumerate(data.rooms):
            db.execute(
                "INSERT INTO floor_rooms (room_id, position, layout) VALUES (?, ?, ?)",
                (room.room_id, position, room.model_dump_json(exclude={"room_id", "items"})),
            )
            db.executemany(
                """INSERT INTO floor_items (room_id, position, kind, x, y, rotation, binding_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                [(room.room_id, i, item.kind, item.x, item.y, item.rotation, item.binding_id)
                 for i, item in enumerate(room.items)],
            )
        db.execute("UPDATE floor_plan SET revision = revision + 1 WHERE id = 1")
        return FloorPlan(revision=_revision(db), rooms=data.rooms)
