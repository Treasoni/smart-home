"""Room-scoped HA inventory. Only an administrator can choose the binding."""

import asyncio
import sqlite3
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from . import ha_client, ha_store
from .ha_client import Entity, HAError, Snapshot
from .permissions import Grant
from .rooms import Room, SharedRoom, require_room_access, visible_rooms
from .security import authorized

router = APIRouter(prefix="/api", tags=["room devices"])
Kind = Literal["device", "entity"]
_CHANGED = "绑定或连接已变更，请刷新后重试"
_MISSING = "设备不存在或未绑定此房间"
_OFFLINE = "设备状态未更新，请等待 Home Assistant 恢复同步"


class Binding(BaseModel):
    id: str
    kind: Kind
    target_id: str
    room_id: str
    room_name: str
    name: str


class BindingChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Kind
    target_id: str = Field(min_length=1, max_length=255)
    previous_id: str | None = Field(max_length=64)
    room_id: str | None = Field(min_length=1, max_length=64)
    config_version: int = Field(ge=1, strict=True)


class LightCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entity_id: str = Field(pattern=r"^light\.[a-z0-9_]+$", max_length=255)
    state: Literal["on", "off"]


class RoomEntity(BaseModel):
    entity_id: str
    name: str
    state: str
    unit: str | None
    can_control: bool


class BoundDevice(BaseModel):
    binding_id: str
    name: str
    entities: list[RoomEntity]


class RoomInventory(BaseModel):
    access: Grant
    stale: bool = False
    last_sync: str | None = None
    devices: list[BoundDevice] = Field(default_factory=list)


def _bindings(db: sqlite3.Connection) -> list[Binding]:
    rows = db.execute(
        """SELECT b.*, r.name AS room_name FROM room_bindings b JOIN rooms r ON r.id=b.room_id
           ORDER BY r.position, b.rowid"""
    )
    return [Binding(**row) for row in rows]


def _check_change(db: sqlite3.Connection, change: BindingChange) -> sqlite3.Row:
    config = ha_store.config(db)
    current = db.execute(
        "SELECT id FROM room_bindings WHERE kind=? AND target_id=?", (change.kind, change.target_id),
    ).fetchone()
    if (config["config_version"] != change.config_version
            or (current["id"] if current else None) != change.previous_id):
        raise HTTPException(409, _CHANGED)
    if change.room_id is not None:
        if not db.execute("SELECT 1 FROM rooms WHERE id=?", (change.room_id,)).fetchone():
            raise HTTPException(404, "房间不存在或已被删除")
    elif not current:
        raise HTTPException(404, "绑定不存在")
    return config


def _target_name(snapshot: Snapshot | ha_store.HAState, change: BindingChange) -> str:
    if change.kind == "entity":
        for item in snapshot.entities:
            if ha_store.binding_key(item) == ("entity", change.target_id):
                return item.name
    elif any(item.device_id == change.target_id for item in snapshot.entities):
        for device in snapshot.devices:
            if device.id == change.target_id:
                return device.name
    raise HTTPException(409, "未找到可绑定的实体，请同步设备后重试")


@router.get("/bindings")
def bindings(request: Request, config_version: int) -> list[Binding]:
    with authorized(request, admin=True) as (db, _):
        if config_version != ha_store.config(db)["config_version"]:
            raise HTTPException(409, _CHANGED)
        return _bindings(db)


def _prepare(request: Request, change: BindingChange) -> sqlite3.Row:
    with authorized(request, admin=True) as (db, _):
        config = _check_change(db, change)
        if config["status"] != "connected":
            raise HTTPException(409, _OFFLINE)
        _target_name(ha_store.read(db), change)
        return config


def _save_binding(
    request: Request, change: BindingChange, original: sqlite3.Row | None = None, snapshot: Snapshot | None = None,
) -> list[Binding]:
    with authorized(request, admin=True) as (db, _):
        config = _check_change(db, change)
        if change.room_id is None:
            db.execute("DELETE FROM room_bindings WHERE id=?", (change.previous_id,))
        else:
            # No transaction is held during the live probe. Revalidate the target
            # against a newer sync too, and never overwrite its snapshot.
            assert original is not None and snapshot is not None
            name = _target_name(snapshot, change)
            if original["revision"] == config["revision"]:
                ha_store.save(db, config["url"], config["encrypted_token"], snapshot)
            elif config["status"] == "connected":
                name = _target_name(ha_store.read(db), change)
            else:
                raise HTTPException(409, _OFFLINE)
            # A move creates a new opaque ID. Old controls cannot follow a device
            # to its new room, even if it is subsequently moved back.
            db.execute(
                """INSERT INTO room_bindings (id,kind,target_id,name,room_id) VALUES (?,?,?,?,?)
                   ON CONFLICT(kind,target_id) DO UPDATE SET
                   id=excluded.id, name=excluded.name, room_id=excluded.room_id""",
                (str(uuid4()), change.kind, change.target_id, name, change.room_id),
            )
        return _bindings(db)


@router.put("/bindings")
async def bind(request: Request, data: BindingChange) -> list[Binding]:
    if data.room_id is None:
        return await asyncio.to_thread(_save_binding, request, data)
    config = await asyncio.to_thread(_prepare, request, data)
    try:
        token = await asyncio.to_thread(
            ha_store.decrypt, request.app.state.db_path, config["url"], config["encrypted_token"],
        )
        snapshot = await ha_client.fetch_snapshot(config["url"], token)
    except HAError as error:
        with authorized(request, admin=True) as (db, _):
            if _check_change(db, data)["revision"] == config["revision"]:
                ha_store.failed(db, error)
        raise HTTPException(502, error.message) from None
    return await asyncio.to_thread(_save_binding, request, data, config, snapshot)


def _stale(state: ha_store.HAState) -> bool:
    return (state.status != "connected" or not state.last_sync
            or datetime.now(UTC) - datetime.fromisoformat(state.last_sync) > timedelta(seconds=150))


def _inventories(db: sqlite3.Connection, grants: dict[str, Grant]) -> dict[str, RoomInventory]:
    """Read one local snapshot for the entire authorized set, without contacting HA."""
    result = {key: RoomInventory(access=access) for key, access in grants.items()}
    if not grants:
        return result
    placeholders = ",".join("?" for _ in grants)
    rows = db.execute(
        f"SELECT id, kind, target_id, room_id FROM room_bindings WHERE room_id IN ({placeholders}) ORDER BY rowid",
        tuple(grants),
    ).fetchall()
    if not rows:
        return result
    state = ha_store.read(db)
    stale = _stale(state)
    names = {device.id: device.name for device in state.devices}
    groups: dict[tuple[str, str], list[Entity]] = defaultdict(list)
    for item in state.entities:
        if key := ha_store.binding_key(item):
            groups[key].append(item)
    for row in rows:
        items = groups.get((row["kind"], row["target_id"]))
        if not items:
            continue  # Only admins can see orphaned bindings for cleanup.
        name = names[row["target_id"]] if row["kind"] == "device" else items[0].name
        inventory = result[row["room_id"]]
        inventory.stale = stale
        inventory.last_sync = state.last_sync
        inventory.devices.append(BoundDevice(
            binding_id=row["id"], name=name, entities=[
                RoomEntity(entity_id=item.entity_id, name=item.name, state=item.state, unit=item.unit,
                           can_control=inventory.access == "control" and item.can_control and not stale)
                for item in items
            ],
        ))
    return result


@router.get("/rooms/{room_id}/devices")
def in_room(room_id: str, request: Request) -> RoomInventory:
    with authorized(request) as (db, actor):
        room = require_room_access(db, actor.id, room_id)
        access = room.access if isinstance(room, SharedRoom) else "control"
        return _inventories(db, {room.id: access})[room.id]


RoomIds = Annotated[list[str], Query(min_length=1, max_length=40)]


def visible_inventories(
    db: sqlite3.Connection, catalog: list[Room | SharedRoom], requested: set[str],
) -> dict[str, RoomInventory]:
    """Use the same authorized room intersection for snapshots and live events."""
    return _inventories(db, {
        room.id: room.access if isinstance(room, SharedRoom) else "control"
        for room in catalog if room.id in requested
    })


@router.get("/room-devices")
def overview(request: Request, room_id: RoomIds) -> dict[str, RoomInventory]:
    with authorized(request) as (db, actor):
        return visible_inventories(db, visible_rooms(db, actor.id), set(room_id))


def _light(
    snapshot: Snapshot | ha_store.HAState, binding: sqlite3.Row, command: LightCommand,
) -> Entity:
    for item in snapshot.entities:
        if (item.entity_id == command.entity_id
                and ha_store.binding_key(item) == (binding["kind"], binding["target_id"])):
            if not item.can_control or item.state not in {"on", "off"}:
                raise HTTPException(409, "当前灯具不可控制")
            return item
    raise HTTPException(404, _MISSING)


def _check_control(
    db: sqlite3.Connection, actor_id: str, room_id: str, binding_id: str,
) -> sqlite3.Row:
    binding = db.execute("SELECT * FROM room_bindings WHERE id=?", (binding_id,)).fetchone()
    if not binding or binding["room_id"] != room_id:
        raise HTTPException(404, _MISSING)
    try:
        require_room_access(db, actor_id, binding["room_id"], required="control")
    except HTTPException as error:
        if error.status_code == 404:
            raise HTTPException(404, _MISSING) from None
        raise
    return binding


def _authorize(
    request: Request, room_id: str, binding_id: str, command: LightCommand, fresh: Snapshot | None = None,
) -> sqlite3.Row:
    with authorized(request) as (db, actor):
        binding = _check_control(db, actor.id, room_id, binding_id)
        state = ha_store.read(db)
        if _stale(state):
            raise HTTPException(409, _OFFLINE)
        _light(state, binding, command)
        if fresh is not None:
            _light(fresh, binding, command)
        return ha_store.config(db)


def _finish_control(
    request: Request, room_id: str, binding_id: str, command: LightCommand, config: sqlite3.Row,
    result: Snapshot | HAError,
) -> bool:
    with authorized(request) as (db, actor):
        binding = _check_control(db, actor.id, room_id, binding_id)
        current = ha_store.config(db)
        if current["config_version"] != config["config_version"]:
            raise HTTPException(409, _CHANGED)
        if isinstance(result, HAError):
            if current["revision"] == config["revision"] and result.code in ("offline", "auth_failed"):
                ha_store.failed(db, result)
            return False
        actual = ha_store.read(db)
        if _stale(actual):
            return False
        observed = _light(result, binding, command)
        target = _light(actual, binding, command)
        # Another lamp may have finished first. Merge into the latest row, but
        # never override a newer full sync or extend its freshness deadline.
        if current["last_sync"] == config["last_sync"] and target.state != observed.state:
            target.state = observed.state
            ha_store.save_light(db, actual)
        return target.state == observed.state == command.state


@router.post("/rooms/{room_id}/devices/{binding_id}/control")
async def control(room_id: str, binding_id: str, command: LightCommand, request: Request) -> dict[str, bool]:
    args = (request, room_id, binding_id, command)
    config = await asyncio.to_thread(_authorize, *args)
    active = request.app.state.active_lights
    if command.entity_id in active:
        raise HTTPException(409, "操作正在进行，请稍后再试")
    active.add(command.entity_id)
    try:
        async def before_send(snapshot: Snapshot) -> None:
            # Recheck the session, live membership and grant after HA network I/O.
            nonlocal config
            checked = await asyncio.to_thread(_authorize, *args, snapshot)
            if checked["config_version"] != config["config_version"]:
                raise HTTPException(409, _CHANGED)
            config = checked

        try:
            token = await asyncio.to_thread(
                ha_store.decrypt, request.app.state.db_path, config["url"], config["encrypted_token"],
            )
            result = await ha_client.set_light(
                config["url"], token, command.entity_id, command.state, before_send,
                channel=request.app.state.light_channel, config_version=config["config_version"],
            )
        except HAError as error:
            await asyncio.to_thread(_finish_control, *args, config, error)
            raise HTTPException(502, "无法确认灯光状态，请刷新后核对。") from None
        confirmed = await asyncio.to_thread(_finish_control, *args, config, result)
        if confirmed:
            request.app.state.light_channel.saved(config["config_version"], command.entity_id, result)
        return {"confirmed": confirmed}
    finally:
        active.discard(command.entity_id)
