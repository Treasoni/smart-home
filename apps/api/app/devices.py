"""Room-scoped HA inventory. Only an administrator can choose the binding."""

import asyncio
import math
import re
import sqlite3
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from . import floor_plan, ha_client, ha_onboarding, ha_store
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
    placement: floor_plan.Placement | None = None
    expected_entity_id: str | None = Field(default=None, min_length=1, max_length=255)


class LightTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entity_id: str = Field(pattern=r"^light\.[a-z0-9_]+$", max_length=255)


class LightCommand(LightTarget):
    state: Literal["on", "off"]


class RoomEntity(BaseModel):
    entity_id: str
    name: str
    state: str
    unit: str | None
    can_control: bool


class BoundDevice(BaseModel):
    binding_id: str
    channel: bool = Field(default=False, exclude_if=lambda value: not value)
    name: str
    entities: list[RoomEntity]


class TemperatureTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    binding_id: str = Field(min_length=1, max_length=64)
    entity_id: str = Field(pattern=r"^sensor\.[a-z0-9_]+$", max_length=255)


class TemperatureChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    previous_id: str | None = Field(max_length=64)
    target: TemperatureTarget | None


class TemperatureSource(BaseModel):
    id: str
    # A missing source is distinct from a room with no configured source.
    target: TemperatureTarget | None = None


class RoomInventory(BaseModel):
    access: Grant
    stale: bool = False
    last_sync: str | None = None
    temperature_source: TemperatureSource | None = None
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
        "SELECT id,room_id FROM room_bindings WHERE kind=? AND target_id=?", (change.kind, change.target_id),
    ).fetchone()
    if (config["config_version"] != change.config_version
            or (current["id"] if current else None) != change.previous_id):
        raise HTTPException(409, _CHANGED)
    if change.placement:
        if not change.room_id or change.kind != "entity":
            raise HTTPException(422, "请为点位指定一个实体和一个房间")
        if current and current["room_id"] != change.room_id:
            raise HTTPException(409, "实体已分配到其他房间，请在设备中心核对后再移动")
    if change.room_id is not None:
        if not db.execute("SELECT 1 FROM rooms WHERE id=?", (change.room_id,)).fetchone():
            raise HTTPException(404, "房间不存在或已被删除")
        if change.kind == "device" and db.execute(
            "SELECT 1 FROM room_bindings WHERE kind='entity' AND target_id GLOB ?",
            (ha_client.channel_prefix(change.target_id) + "*",)
        ).fetchone():
            raise HTTPException(409, "设备已按实体分配，请分别管理每一路")
        if change.kind == "entity" and change.target_id.startswith("ch:"):
            prefix = change.target_id.rpartition(":")[0] + ":"
            if any(ha_client.channel_prefix(row[0]) == prefix for row in db.execute(
                "SELECT target_id FROM room_bindings WHERE kind='device'"
            )):
                raise HTTPException(409, "该设备已整机绑定，请先确认拆分为独立实体")
    elif not current:
        raise HTTPException(404, "绑定不存在")
    return config


def _target_name(snapshot: Snapshot | ha_store.HAState, change: BindingChange) -> str:
    if change.kind == "entity":
        for item in snapshot.entities:
            if ("entity", change.target_id) in ha_store.binding_keys(item):
                if change.expected_entity_id is not None and change.expected_entity_id != item.entity_id:
                    raise HTTPException(409, "实体编号已变化，请同步后重新确认")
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
            if change.placement:
                binding_id = change.previous_id or str(uuid4())
                if not change.previous_id:
                    db.execute("INSERT INTO room_bindings (id,kind,target_id,name,room_id) VALUES (?,?,?,?,?)",
                               (binding_id, change.kind, change.target_id, name, change.room_id))
                floor_plan.place_entity(db, change.room_id, binding_id, change.placement)
                return _bindings(db)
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


class Assignment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_id: str = Field(min_length=1, max_length=255)
    room_id: str = Field(min_length=1, max_length=64)


class BatchAssignment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    config_version: int = Field(ge=1, strict=True)
    assignments: list[Assignment] = Field(min_length=1, max_length=200)


def _review_batch(db: sqlite3.Connection, changes: list[BindingChange]) -> sqlite3.Row:
    current = ha_store.config(db)
    for change in changes:
        _check_change(db, change)
    if current["status"] != "connected":
        raise HTTPException(409, _OFFLINE)
    cached = ha_store.read(db)
    for change in changes:
        _target_name(cached, change)
    return current


def _prepare_batch(request: Request, changes: list[BindingChange]) -> sqlite3.Row:
    with authorized(request, admin=True) as (db, _):
        return _review_batch(db, changes)


def _check_duplicates(db: sqlite3.Connection, changes: list[BindingChange], groups: dict[str, str]):
    if not groups:
        return
    occupied = set()
    channels = {ha_client.channel_prefix(device): group for device, group in groups.items()}
    for kind, target in db.execute("SELECT kind,target_id FROM room_bindings"):
        group = groups.get(target) if kind == "device" else channels.get(target.rpartition(":")[0] + ":")
        if group:
            occupied.add(group)
    for change in changes:
        group = groups.get(change.target_id)
        if group and group in occupied:
            raise HTTPException(409, "可能有同一设备的多个入口，请在完整清单中核对后只选一个")
        if group:
            occupied.add(group)


def _save_batch(
    request: Request, changes: list[BindingChange], original: sqlite3.Row, live: Snapshot | HAError,
    groups: dict[str, str],
) -> list[Binding]:
    with authorized(request, admin=True) as (db, _):
        current = _review_batch(db, changes)
        if isinstance(live, HAError):
            if current["revision"] == original["revision"]:
                ha_store.failed(db, live)
        else:
            # Resolve all targets before inserting any. A concurrent binding,
            # split or newer inventory must never be overwritten by this form.
            _check_duplicates(db, changes, groups)
            rows = [(str(uuid4()), change.target_id, _target_name(live, change), change.room_id)
                    for change in changes]
            if current["revision"] == original["revision"]:
                ha_store.save(db, current["url"], current["encrypted_token"], live)
            db.executemany(
                "INSERT INTO room_bindings (id,kind,target_id,name,room_id) VALUES (?,'device',?,?,?)",
                rows,
            )
            return _bindings(db)
    raise HTTPException(502, live.message)


@router.post("/bindings/batch")
async def assign_devices(request: Request, data: BatchAssignment) -> list[Binding]:
    changes = [
        BindingChange(kind="device", target_id=item.target_id, room_id=item.room_id,
                      previous_id=None, config_version=data.config_version)
        for item in data.assignments
    ]
    if len({change.target_id for change in changes}) != len(changes):
        raise HTTPException(422, "每台设备只能选择一个房间")
    config = await asyncio.to_thread(_prepare_batch, request, changes)
    devices = {}
    try:
        token = await asyncio.to_thread(
            ha_store.decrypt, request.app.state.db_path, config["url"], config["encrypted_token"],
        )
        result = await ha_client.fetch_snapshot(config["url"], token, device_rows=devices)
    except HAError as error:
        result = error
    groups = ha_onboarding.duplicate_groups(devices)
    return await asyncio.to_thread(_save_batch, request, changes, config, result, groups)


class SplitBinding(BaseModel):
    model_config = ConfigDict(extra="forbid")
    binding_id: str = Field(min_length=1, max_length=64)
    config_version: int = Field(ge=1, strict=True)
    channels: dict[str, str] = Field(min_length=1, max_length=1024)
    lamp_target: str | None = Field(default=None, max_length=255)


def _review_channels(db: sqlite3.Connection, data: SplitBinding, live: Snapshot | None = None):
    old = db.execute("SELECT * FROM room_bindings WHERE id=? AND kind='device'", (data.binding_id,)).fetchone()
    state = ha_store.read(db)
    if not old or state.config_version != data.config_version:
        raise HTTPException(409, _CHANGED)
    if _stale(state):
        raise HTTPException(409, _OFFLINE)
    for inventory in (state, live) if live else (state,):
        channels = [e for e in inventory.entities if e.device_id == old["target_id"]]
        if (len(data.channels) != len(channels) or
                any(not e.channel_id or data.channels.get(e.channel_id) != e.entity_id for e in channels)):
            raise HTTPException(409, "设备通道已变化或缺少稳定编号，请先同步并重新核对")
    return old, channels


def _split(request: Request, data: SplitBinding, live: Snapshot | None = None,
           initial_revision: int | None = None):
    with authorized(request, admin=True) as (db, _):
        old, channels = _review_channels(db, data, live)
        config = ha_store.config(db)
        if live is None:
            return config
        if initial_revision == config["revision"]:
            ha_store.save(db, config["url"], config["encrypted_token"], live)
        # Never silently choose one of several lights for an existing model.
        lamp = db.execute("SELECT 1 FROM floor_items WHERE binding_id=?", (old["id"],)).fetchone()
        lights = [e.channel_id for e in channels if e.entity_id.startswith("light.")]
        target = data.lamp_target or (lights[0] if len(lights) == 1 else None)
        if lamp and target not in lights:
            raise HTTPException(409, "请选择原落地灯要保留的灯光通道")
        for item in channels:
            new_id = str(uuid4())
            db.execute("INSERT INTO room_bindings (id,kind,target_id,name,room_id) VALUES (?,'entity',?,?,?)",
                       (new_id, item.channel_id, item.name, old["room_id"]))
            db.execute("UPDATE room_temperature_sources SET binding_id=? WHERE binding_id=? AND entity_id=?",
                       (new_id, old["id"], item.entity_id))
            if lamp and target == item.channel_id:
                db.execute("UPDATE floor_items SET binding_id=? WHERE binding_id=?", (new_id, old["id"]))
                db.execute("UPDATE floor_plan SET revision=revision+1 WHERE id=1")
        db.execute("DELETE FROM room_bindings WHERE id=?", (old["id"],))
        return _bindings(db)


@router.post("/bindings/split")
async def split_binding(request: Request, data: SplitBinding) -> list[Binding]:
    config = await asyncio.to_thread(_split, request, data)
    try:
        token = await asyncio.to_thread(ha_store.decrypt, request.app.state.db_path, config["url"],
                                        config["encrypted_token"])
        live = await ha_client.fetch_snapshot(config["url"], token)
    except HAError as error:
        raise HTTPException(502, error.message) from None
    return await asyncio.to_thread(_split, request, data, live, config["revision"])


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
        f"""SELECT b.id, b.kind, b.target_id, b.room_id, t.id AS source_id, t.entity_id AS source_entity
            FROM room_bindings b LEFT JOIN room_temperature_sources t
              ON t.binding_id = b.id AND t.room_id = b.room_id
            WHERE b.room_id IN ({placeholders}) ORDER BY b.rowid""",
        tuple(grants),
    ).fetchall()
    if not rows:
        return result
    state = ha_store.read(db)
    stale = _stale(state)
    names = {device.id: device.name for device in state.devices}
    groups: dict[tuple[str, str], list[Entity]] = defaultdict(list)
    for item in state.entities:
        for key in ha_store.binding_keys(item):
            groups[key].append(item)
    for row in rows:
        items = groups.get((row["kind"], row["target_id"]))
        inventory = result[row["room_id"]]
        if row["source_id"]:
            # Never disclose a sensor that now belongs to another binding.
            source = TemperatureSource(id=row["source_id"])
            if items and any(item.entity_id == row["source_entity"] for item in items):
                source.target = TemperatureTarget(binding_id=row["id"], entity_id=row["source_entity"])
            inventory.temperature_source = source
        if not items:
            continue  # Only admins can see orphaned bindings for cleanup.
        name = names[row["target_id"]] if row["kind"] == "device" else items[0].name
        channel = row["kind"] == "entity" and bool(items[0].channel_id)
        # Keep the appliance's familiar name for a single circuit. Never
        # expose a parent with other circuits, even when they are offline.
        parent = items[0].device_id
        if channel and parent and len(groups[("device", parent)]) == 1:
            name = names.get(parent, name)
        inventory.stale = stale
        inventory.last_sync = state.last_sync
        inventory.devices.append(BoundDevice(
            binding_id=row["id"], name=name, channel=channel,
            entities=[
                RoomEntity(entity_id=item.entity_id, name=item.name, state=item.state, unit=item.unit,
                           can_control=inventory.access == "control" and item.can_control and not stale)
                for item in items
            ],
        ))
    return result


def _valid_temperature(item: RoomEntity) -> bool:
    value = item.state.strip()
    # Constrain both Python and JS to the same finite decimal readings.
    if item.unit not in ("°C", "°F") or not re.fullmatch(r"[0-9.eE+-]+", value):
        return False
    try:
        return math.isfinite(float(value))
    except ValueError:
        return False


@router.put("/rooms/{room_id}/temperature-source", status_code=204)
def set_temperature_source(room_id: str, data: TemperatureChange, request: Request):
    with authorized(request, admin=True) as (db, actor):
        require_room_access(db, actor.id, room_id)
        room = _inventories(db, {room_id: "control"})[room_id]
        if data.previous_id != (room.temperature_source.id if room.temperature_source else None):
            raise HTTPException(409, "室温来源已变更，请重新选择")
        target = data.target
        if target is None:
            db.execute("DELETE FROM room_temperature_sources WHERE room_id=?", (room_id,))
            return
        if room.stale or not any(
            item.entity_id == target.entity_id and _valid_temperature(item)
            for device in room.devices if device.binding_id == target.binding_id for item in device.entities
        ):
            raise HTTPException(409, "室温传感器不可用，请检查房间绑定和最新读数")
        db.execute(
            """INSERT INTO room_temperature_sources (room_id, id, binding_id, entity_id) VALUES (?, ?, ?, ?)
               ON CONFLICT(room_id) DO UPDATE SET id=excluded.id,
               binding_id=excluded.binding_id, entity_id=excluded.entity_id""",
            (room_id, str(uuid4()), target.binding_id, target.entity_id),
        )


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
    snapshot: Snapshot | ha_store.HAState, binding: sqlite3.Row, command: LightTarget,
) -> Entity:
    for item in snapshot.entities:
        if (item.entity_id == command.entity_id
                and (binding["kind"], binding["target_id"]) in ha_store.binding_keys(item)):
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
    request: Request, room_id: str, binding_id: str, command: LightTarget, fresh: Snapshot | None = None,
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


def _finish_light(
    request: Request, room_id: str, binding_id: str, command: LightTarget, config: sqlite3.Row,
    result: Snapshot | HAError,
) -> str | None:
    with authorized(request) as (db, actor):
        binding = _check_control(db, actor.id, room_id, binding_id)
        current = ha_store.config(db)
        if current["config_version"] != config["config_version"]:
            raise HTTPException(409, _CHANGED)
        if isinstance(result, HAError):
            if current["revision"] == config["revision"] and result.code in ("offline", "auth_failed"):
                ha_store.failed(db, result)
            return None
        actual = ha_store.read(db)
        if _stale(actual):
            return None
        observed = _light(result, binding, command)
        target = _light(actual, binding, command)
        # Another lamp may have finished first. Merge into the latest row, but
        # never override a newer full sync or extend its freshness deadline.
        # Even when a query confirms the previous value, advance the revision
        # so an older in-flight sync cannot replace that verification.
        if current["last_sync"] == config["last_sync"] and (
            target.state != observed.state or not isinstance(command, LightCommand)
        ):
            target.state = observed.state
            ha_store.save_light(db, actual)
        return target.state if target.state == observed.state else None


async def _run_light(
    request: Request, room_id: str, binding_id: str, command: LightTarget,
) -> str | None:
    args = (request, room_id, binding_id, command)
    config = await asyncio.to_thread(_authorize, *args)
    active = request.app.state.active_lights
    if command.entity_id in active:
        raise HTTPException(409, "操作正在进行，请稍后再试")
    active.add(command.entity_id)
    try:
        may_have_sent = False

        async def before_send(snapshot: Snapshot) -> None:
            # Recheck the session, live membership and grant after HA network I/O.
            nonlocal config, may_have_sent
            checked = await asyncio.to_thread(_authorize, *args, snapshot)
            if checked["config_version"] != config["config_version"]:
                raise HTTPException(409, _CHANGED)
            config = checked
            may_have_sent = True

        try:
            token = await asyncio.to_thread(
                ha_store.decrypt, request.app.state.db_path, config["url"], config["encrypted_token"],
            )
            if isinstance(command, LightCommand):
                result = await ha_client.set_light(
                    config["url"], token, command.entity_id, command.state, before_send,
                    channel=request.app.state.light_channel, config_version=config["config_version"],
                )
            else:
                # A manual query must verify membership as well as state with HA.
                # Never use the previous command's receipt or dispatch a service.
                result = await ha_client.fetch_snapshot(config["url"], token)
        except HAError as error:
            await asyncio.to_thread(_finish_light, *args, config, error)
            # Both HA transports must pass before_send before a service call.
            # Never suggest a retry once a write could have left this process.
            if isinstance(command, LightCommand) and (not may_have_sent or error.code == "not_sent"):
                raise HTTPException(502, "灯具核实未完成，未发送指令。请核对设备状态。",
                                    headers={"X-Error-Code": "light_not_sent"}) from None
            raise HTTPException(502, "无法确认灯光状态，请刷新后核对。") from None
        observed = await asyncio.to_thread(_finish_light, *args, config, result)
        if isinstance(command, LightCommand) and observed == command.state:
            request.app.state.light_channel.saved(config["config_version"], command.entity_id, result)
        return observed
    finally:
        active.discard(command.entity_id)


@router.post("/rooms/{room_id}/devices/{binding_id}/control")
async def control(room_id: str, binding_id: str, command: LightCommand, request: Request) -> dict[str, bool]:
    observed = await _run_light(request, room_id, binding_id, command)
    return {"confirmed": observed == command.state}


@router.post("/rooms/{room_id}/devices/{binding_id}/query")
async def query_light(room_id: str, binding_id: str, target: LightTarget, request: Request) -> dict[str, str]:
    observed = await _run_light(request, room_id, binding_id, target)
    if observed is None:
        raise HTTPException(409, "灯光状态已变更，请重新查询。")
    return {"state": observed}
