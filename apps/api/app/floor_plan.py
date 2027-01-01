"""Admin-managed floor plan and room-scoped views in integer centimetres."""

import json
import sqlite3
from collections import Counter, defaultdict
from itertools import combinations
from math import dist
from typing import Annotated, Literal, NamedTuple

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from . import geometry, partitions
from .security import authorized
from .structures import LevelId, Storey, Structure, VisibleStructure, validate_structures

router = APIRouter(prefix="/api/floor-plan", tags=["floor plan"])
Wall = Literal["north", "east", "south", "west"] | int
AssetId = Annotated[str, Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")]
Color = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]
DEFAULT_DIMENSIONS = {
    "sofa": (200, 85, 85), "bed": (160, 200, 106), "table": (120, 75, 77), "lamp": (40, 40, 165),
    "armchair": (85, 82, 82), "ottoman": (54, 54, 42), "bench": (120, 40, 45), "chair": (48, 52, 84),
    "coffee_table": (100, 55, 40), "desk": (140, 65, 75), "nightstand": (50, 40, 52),
    "dresser": (100, 45, 85), "wardrobe": (160, 60, 210), "bookcase": (90, 35, 180),
    "tv_console": (180, 42, 50), "single_bed": (100, 200, 96),
}


class PlanModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Point(PlanModel):
    x: int = Field(ge=0, le=5000)
    y: int = Field(ge=0, le=5000)


class Opening(PlanModel):
    wall: Wall
    kind: Literal["door", "window", "passage"]
    offset: int | None = Field(default=None, ge=0, exclude_if=lambda value: value is None)
    width: int | None = Field(default=None, ge=20, le=600, exclude_if=lambda value: value is None)
    height: int | None = Field(default=None, ge=20, le=450, exclude_if=lambda value: value is None)
    sill: int | None = Field(default=None, ge=0, le=450, exclude_if=lambda value: value is None)
    door_type: Literal["single", "double", "sliding"] | None = Field(default=None, exclude_if=lambda v: v is None)
    hinge: Literal["start", "end"] | None = Field(default=None, exclude_if=lambda value: value is None)
    direction: Literal["in", "out"] | None = Field(default=None, exclude_if=lambda value: value is None)
    slide: Literal["start", "end"] | None = Field(default=None, exclude_if=lambda value: value is None)

    def checked_width(self, wall_height: int) -> int:
        # Defaults are computed only for validation. Old plans keep their original fields.
        fields = self.model_fields_set
        if any(getattr(self, field) is None for field in fields):
            raise HTTPException(422, "门窗参数不能留空")
        if self.kind == "window":
            if fields & {"door_type", "hinge", "direction", "slide"}:
                raise HTTPException(422, "窗户不能指定门型或开门方向")
            width = self.width or 120
            sill = self.sill if self.sill is not None else 90
            top = sill + (self.height or 120)
        else:
            if self.kind == "passage" and fields & {"sill", "door_type", "hinge", "direction", "slide"}:
                raise HTTPException(422, "开放门洞不能设置窗台或门扇参数")
            kind = self.door_type or "single"
            if ("sill" in fields or ("hinge" in fields and kind != "single")
                    or ("direction" in fields and kind == "sliding")
                    or ("slide" in fields and kind != "sliding")):
                raise HTTPException(422, "门窗参数与所选门型不符")
            width = self.width or geometry.DEFAULT_DOOR_WIDTH
            top = self.height or 210
            if width < 50 or top < 100:
                raise HTTPException(422, "门宽至少 50 厘米，门高至少 100 厘米")
        if top > wall_height:
            raise HTTPException(422, "门窗顶部不能超过墙高")
        return width


class Item(Point):
    kind: Literal[
        "sofa", "bed", "table", "lamp", "armchair", "ottoman", "bench", "chair", "coffee_table",
        "desk", "nightstand", "dresser", "wardrobe", "bookcase", "tv_console", "single_bed", "custom",
    ]
    model_id: AssetId | None = Field(default=None, exclude_if=lambda value: value is None)
    rotation: int = Field(ge=0, le=359)
    width: int | None = Field(default=None, ge=10, le=2000, exclude_if=lambda value: value is None)
    depth: int | None = Field(default=None, ge=10, le=2000, exclude_if=lambda value: value is None)
    height: int | None = Field(default=None, ge=10, le=450, exclude_if=lambda value: value is None)
    material: Literal["fabric", "leather", "wood", "metal", "stone", "matte"] | None = Field(
        default=None, exclude_if=lambda value: value is None,
    )
    color: Color | None = Field(default=None, exclude_if=lambda value: value is None)
    binding_id: str | None = Field(default=None, min_length=1, max_length=128)


class Finish(PlanModel):
    material: Literal["paint", "oak", "tile", "marble", "concrete", "brick", "texture"]
    color: Color | None = Field(default=None, exclude_if=lambda v: v is None)
    texture_id: AssetId | None = Field(default=None, exclude_if=lambda v: v is None)
    scale: int | None = Field(default=None, ge=10, le=600, exclude_if=lambda v: v is None)
    tile_height: int | None = Field(default=None, ge=10, le=600, exclude_if=lambda v: v is None)
    rotation: int | None = Field(default=None, ge=0, le=359, exclude_if=lambda v: v is None)
    tiling: Literal["repeat", "mirror", "mirror-x", "mirror-y"] | None = Field(
        default=None, exclude_if=lambda v: v is None,
    )
    offset_x: int | None = Field(default=None, ge=-1000, le=1000, exclude_if=lambda v: v is None)
    offset_y: int | None = Field(default=None, ge=-1000, le=1000, exclude_if=lambda v: v is None)


class WallOverride(PlanModel):
    wall: Wall
    finish: Finish


class Surfaces(PlanModel):
    walls: Finish | None = Field(default=None, exclude_if=lambda v: v is None)
    floor: Finish | None = Field(default=None, exclude_if=lambda v: v is None)
    ceiling: Finish | None = Field(default=None, exclude_if=lambda v: v is None)
    overrides: list[WallOverride] | None = Field(default=None, max_length=32, exclude_if=lambda v: v is None)

    def finishes(self) -> list[Finish]:
        base = [finish for finish in (self.walls, self.floor, self.ceiling) if finish is not None]
        return base + [override.finish for override in self.overrides or []]


class Location(Point):
    anchor: Literal["wall", "floor", "ceiling", "model"]
    z: int = Field(ge=0, le=450)
    item: int | None = Field(default=None, ge=0, le=31, exclude_if=lambda v: v is None)


class Placement(Location):
    revision: int = Field(ge=0)


class DevicePoint(Location):
    binding_id: str = Field(min_length=1, max_length=64)


class Partition(PlanModel):
    a: Point
    b: Point


class PlanRoom(PlanModel):
    room_id: str = Field(min_length=1, max_length=128)
    x: int = Field(ge=-5000, le=5000)
    y: int = Field(ge=-5000, le=5000)
    width: int = Field(ge=50, le=5000)
    depth: int = Field(ge=50, le=5000)
    height: int = Field(ge=220, le=450)
    vertices: list[Point] | None = Field(
        default=None, min_length=3, max_length=32, exclude_if=lambda value: value is None,
    )
    openings: list[Opening] = Field(max_length=32)
    items: list[Item] = Field(max_length=32)
    partitions: list[Partition] = Field(default_factory=list, max_length=96, exclude_if=lambda v: not v)
    points: list[DevicePoint] = Field(default_factory=list, max_length=128, exclude_if=lambda v: not v)
    open_sides: list[Annotated[str, Field(min_length=1, max_length=128)]] = Field(
        default_factory=list, max_length=39, exclude_if=lambda v: not v,
    )
    surfaces: Surfaces | None = Field(default=None, exclude_if=lambda v: v is None)

    def wall_index(self, wall: Wall) -> int:
        if self.vertices is None and isinstance(wall, str):
            return ("north", "east", "south", "west").index(wall)
        if self.vertices is not None and isinstance(wall, int) and 0 <= wall < len(self.vertices):
            return wall
        raise HTTPException(422, "请选择房间轮廓上的墙面")


class FloorPlan(PlanModel):
    revision: int = Field(ge=0)
    rooms: list[PlanRoom] = Field(max_length=40)


Version = Literal["1", "2", "3"]


class Level(PlanModel):
    id: LevelId
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20)]
    elevation: int = Field(ge=-30000, le=30000)
    rooms: list[PlanRoom] = Field(max_length=40)
    structures: list[Structure] = Field(default_factory=list, max_length=64, exclude_if=lambda v: not v)


class Building(PlanModel):
    revision: int = Field(ge=0)
    levels: list[Level] = Field(min_length=1, max_length=32)


class Design(Building):
    converted: bool
    has_backup: bool


class NewRoom(PlanModel):
    id: AssetId
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]


class Restore(PlanModel):
    revision: int = Field(ge=0)


class VisibleRoom(PlanRoom):
    # Original room origins range from -5000 to 5000 cm on each axis.
    x: int = Field(ge=0, le=10000)
    y: int = Field(ge=0, le=10000)


class VisibleLevel(PlanModel):
    id: str
    name: str
    elevation: int
    rooms: list[VisibleRoom]
    structures: list[VisibleStructure] = Field(default_factory=list, exclude_if=lambda v: not v)


class VisiblePlan(PlanModel):
    levels: list[VisibleLevel]


class BuildingUpdate(Building):
    new_rooms: list[NewRoom] = Field(default_factory=list, max_length=40)
    removed_level_ids: list[LevelId] = Field(default_factory=list, max_length=32)
    removed_point_ids: list[Annotated[str, Field(min_length=1, max_length=64)]] = Field(
        default_factory=list, max_length=5120,
    )
    removed_structure_ids: list[LevelId] = Field(default_factory=list, max_length=64)
    removed_room_ids: list[Annotated[str, Field(min_length=1, max_length=128)]] = Field(
        default_factory=list, max_length=40,
    )


def _outline(room: PlanRoom) -> geometry.Polygon:
    if room.vertices is None:
        if "vertices" in room.model_fields_set:
            raise HTTPException(422, "请提供有效的房间轮廓")
        return geometry.rectangle(0, 0, room.width, room.depth)
    points = [(point.x, point.y) for point in room.vertices]
    if not geometry.valid_outline(points, room.width, room.depth):
        raise HTTPException(422, "请检查房间轮廓、边长和外接尺寸")
    return points


class _Layout(NamedTuple):
    room: PlanRoom
    walls: list[geometry.Edge]
    furniture: list[geometry.Footprint]


def _validate_surfaces(room: PlanRoom) -> list[str]:
    surfaces = room.surfaces
    if surfaces is None:
        if "surfaces" in room.model_fields_set:
            raise HTTPException(422, "请提供有效的空间材质")
        return []
    if any(getattr(surfaces, key) is None for key in surfaces.model_fields_set):
        raise HTTPException(422, "空间材质不能留空")
    seen = set()
    for override in surfaces.overrides or []:
        index = room.wall_index(override.wall)
        if index in seen:
            raise HTTPException(422, "同一面墙只能设置一次材质")
        seen.add(index)
    finishes = surfaces.finishes()
    if not finishes:
        raise HTTPException(422, "请指定装修材质")
    textures = []
    for finish in finishes:
        if any(getattr(finish, key) is None for key in finish.model_fields_set):
            raise HTTPException(422, "材质参数不能留空")
        if (finish.material == "texture") != (finish.texture_id is not None):
            raise HTTPException(422, "仅自定义贴图材质需要指定贴图")
        if finish.texture_id:
            textures.append(finish.texture_id)
    return textures


def _validate_openings(room: PlanRoom, sides: list[geometry.Edge]) -> list[geometry.DoorSweep]:
    spans = defaultdict(list)
    doors = []
    for opening in room.openings:
        width = opening.checked_width(room.height)
        index = room.wall_index(opening.wall)
        length = dist(*sides[index])
        half = width / 2
        center = opening.offset if opening.offset is not None else length / 2
        if not half + 10 <= center <= length - half - 10:
            raise HTTPException(422, "门窗两侧须各保留至少 10 厘米墙面")
        start, end = center - half, center + half
        if any(start < right + 10 and left < end + 10 for left, right in spans[index]):
            raise HTTPException(422, "同一墙面上的门窗之间须保留至少 10 厘米")
        spans[index].append((start, end))
        if opening.kind != "door" or opening.door_type == "sliding":
            continue
        outward = opening.direction == "out"
        if opening.door_type == "double":
            # Keep half-centimetre leaf widths. Both hinges sit at the jambs.
            doors.append(geometry.door_sweep(sides, index, center - half / 2, False, half, outward))
            doors.append(geometry.door_sweep(sides, index, center + half / 2, True, half, outward))
        else:
            doors.append(geometry.door_sweep(sides, index, center, opening.hinge == "end", width, outward))
    return doors


def _validate_sweeps(doors: list[geometry.DoorSweep], layouts: list[_Layout],
                     physical: dict[str, list[geometry.Edge]], *, restoring: bool) -> None:
    # All geometry uses world coordinates here. An outward door can enter a
    # neighbour across a shared wall and a concave room can obstruct itself.
    active: list[geometry.DoorSweep] = []
    for door in sorted(doors, key=lambda d: d.hinge[0] - d.radius):
        for room, walls, furniture in layouts:
            near = door.reaches_box(room.x, room.y, room.x + room.width, room.y + room.depth)
            if not near and not room.open_sides:
                continue
            if near and any(door.intersects(wall) for wall in physical.get(room.room_id, walls)):
                raise HTTPException(422, "门扇开启时与墙体相撞")
            if not restoring and any(door.hits_furniture(shape) for shape in furniture):
                raise HTTPException(422, "门扇开启时与家具相撞")

        # Once a disc ends left of this one it cannot reach any later leaf.
        left = door.hinge[0] - door.radius
        active = [d for d in active if d.hinge[0] + d.radius > left]
        if any(other.hits_door(door) for other in active):
            raise HTTPException(422, "门扇开启范围重叠")
        active.append(door)


def _footprint(room: PlanRoom, item: Item) -> geometry.Footprint:
    if any(getattr(item, key) is None for key in item.model_fields_set - {"binding_id"}):
        raise HTTPException(422, "家具尺寸和外观参数不能留空")
    if item.kind == "custom":
        # Saved instances retain their own measurements even when library defaults change.
        if not item.model_id or not item.width or not item.depth or not item.height:
            raise HTTPException(422, "自定义家具需要模型和完整尺寸")
        if item.binding_id is not None:
            raise HTTPException(422, "自定义家具不能绑定设备")
        width, depth, height = item.width, item.depth, item.height
    else:
        if item.model_id is not None:
            raise HTTPException(422, "内置家具不能指定自定义模型")
        w, d, h = DEFAULT_DIMENSIONS[item.kind]
        width, depth, height = item.width or w, item.depth or d, item.height or h
    if height > room.height:
        raise HTTPException(422, "家具高度不能超过墙高")
    return geometry.footprint((room.x + item.x, room.y + item.y), width, depth, item.rotation)


def _partitions(room: PlanRoom) -> list[geometry.Edge]:
    return [((w.a.x, w.a.y), (w.b.x, w.b.y)) for w in room.partitions]


def _in_opening(rooms: list[PlanRoom], x: int, y: int, z: int) -> bool:
    # An opening can be defined on either side of a shared wall.
    for owner in rooms:
        if not owner.openings or not (owner.x <= x <= owner.x + owner.width and owner.y <= y <= owner.y + owner.depth):
            continue
        sides = geometry.edges(_outline(owner))
        for gap in owner.openings:
            bottom = (gap.sill if gap.sill is not None else 90) if gap.kind == "window" else 0
            top = bottom + (gap.height or (120 if gap.kind == "window" else 210))
            if z < bottom or z > top:
                continue
            a, b = sides[owner.wall_index(gap.wall)]
            length = dist(a, b)
            dx, dy = b[0] - a[0], b[1] - a[1]
            u, v = x - owner.x - a[0], y - owner.y - a[1]
            if abs(u * dy - v * dx) > length:
                continue
            center = gap.offset if gap.offset is not None else length / 2
            if abs((u * dx + v * dy) / length - center) < gap.checked_width(owner.height) / 2:
                return True
    return False


def _valid_point(room: PlanRoom, point: DevicePoint, physical: list[geometry.Edge] | None,
                 rooms: list[PlanRoom]) -> None:
    sides = geometry.edges(_outline(room))
    xy = (point.x, point.y)
    if not geometry.covers_point(sides, xy) or point.z > room.height:
        raise HTTPException(422, "设备位置须在房间内，且不高于天花板")
    if (point.anchor == "model") != (point.item is not None):
        raise HTTPException(422, "请选择设备要附着的模型")
    if point.item is not None:
        if point.item >= len(room.items) or xy != (room.items[point.item].x, room.items[point.item].y):
            raise HTTPException(422, "设备所在的模型已变更，请重新选择")
        model = room.items[point.item]
        if point.z != (model.height or DEFAULT_DIMENSIONS[model.kind][2]):
            raise HTTPException(422, "设备高度须与所选模型一致")
    if point.anchor == "ceiling" and point.z != room.height or point.anchor == "floor" and point.z != 0:
        raise HTTPException(422, "设备的安装高度与所选表面不符")
    if point.anchor != "wall":
        return
    if _in_opening(rooms, room.x + point.x, room.y + point.y, point.z):
        raise HTTPException(422, "壁挂设备请避开门窗或门洞")
    if physical is not None:
        sides = [((x - room.x, y - room.y), (u - room.x, v - room.y)) for (x, y), (u, v) in physical]
    if not any(
        abs((b[0] - a[0]) * (point.y - a[1]) - (b[1] - a[1]) * (point.x - a[0])) <= dist(a, b)
        and min(a[0], b[0]) <= point.x <= max(a[0], b[0]) and min(a[1], b[1]) <= point.y <= max(a[1], b[1])
        for a, b in sides + _partitions(room)
    ):
        raise HTTPException(422, "壁挂设备必须放在墙面上")


def _validate_level(db: sqlite3.Connection, rooms: list[PlanRoom], used: set[str],
                    textures: Counter[tuple[str, str]], links: list[partitions.Link] | None,
                    restoring: bool) -> Storey:
    outlines = []
    layouts = []
    doors = []
    interior: dict[str, list[geometry.Edge]] = {}
    for room in rooms:
        if links is None and (room.partitions or not 150 <= room.width <= 2000 or not 150 <= room.depth <= 2000):
            raise HTTPException(422, "此尺寸或短墙需要新版户型编辑器")
        if links is None and ("open_sides" in room.model_fields_set
                              or any(o.kind == "passage" for o in room.openings)):
            raise HTTPException(422, "开放门洞和虚线分区需要新版户型协议")
        if not db.execute("SELECT 1 FROM rooms WHERE id = ?", (room.room_id,)).fetchone():
            raise HTTPException(409, "房间已变更，请重新加载户型")
        outline = [(room.x + x, room.y + y) for x, y in _outline(room)]
        outlines.append(outline)
        walls = geometry.edges(outline)
        for texture_id in _validate_surfaces(room):
            textures[room.room_id, texture_id] += 1
        footprints = [_footprint(room, item) for item in room.items]
        if room.partitions:
            segments = interior[room.room_id] = []
            for (x, y), (u, v) in _partitions(room):
                edge = ((room.x+x, room.y+y), (room.x+u, room.y+v))
                if (dist(*edge) < 20 or not geometry.partition_inside(walls, edge)
                        or any(geometry.shared_span(edge, other) for other in segments)):
                    raise HTTPException(422, "短墙须在房间内，长至少 20 厘米，且不能重叠")
                segments.append(edge)
            if any(shape.crosses(segments) for shape in footprints):
                raise HTTPException(422, "隔墙与家具相撞，请调整位置")
        layouts.append(_Layout(room, walls, footprints))
        doors.extend(_validate_openings(room, walls))
        if not room.open_sides and not all(shape.fits(walls) for shape in footprints):
            raise HTTPException(422, "请将家具完整放在房间内")
        # Legacy plans could stack furniture or block a door. Only the original
        # server backup may retain these conflicts until the next edited save.
        if not restoring and any(a.collides(b) for a, b in combinations(footprints, 2)):
            raise HTTPException(422, "家具不能重叠")
        for point in room.points:
            if not db.execute(
                "SELECT 1 FROM room_bindings WHERE id=? AND room_id=? AND kind='entity'",
                (point.binding_id, room.room_id),
            ).fetchone():
                raise HTTPException(409, "设备归属已变更，请重新加载户型")
            if point.binding_id in used:
                raise HTTPException(422, "同一个实体只能布置一次")
            used.add(point.binding_id)
        for item in room.items:
            if item.binding_id is None:
                continue
            if item.kind != "lamp" or item.binding_id in used:
                raise HTTPException(422, "每个设备只能关联一盏灯")
            used.add(item.binding_id)
            if not db.execute(
                "SELECT 1 FROM room_bindings WHERE id = ? AND room_id = ?", (item.binding_id, room.room_id)
            ).fetchone():
                raise HTTPException(409, "灯具绑定已变更，请重新加载户型")
    if any(geometry.overlaps(a, b) for a, b in combinations(outlines, 2)):
        raise HTTPException(422, "房间不能重叠")
    physical = {}
    if links is not None:
        physical, references = partitions.resolve(layouts, strict=not restoring)
        links.extend(references)
        for layout in layouts:
            if segments := interior.get(layout.room.room_id):
                physical[layout.room.room_id] = physical.get(layout.room.room_id, layout.walls) + segments
        if any(room.open_sides for room in rooms):
            partitions.check_furniture(layouts, physical)
    for room in rooms:
        for point in room.points:
            _valid_point(room, point, physical.get(room.room_id), rooms)
    _validate_sweeps(doors, layouts, physical, restoring=restoring)
    return Storey({layout.room.room_id: layout for layout in layouts}, doors)


def _validate(db: sqlite3.Connection, levels: list[Level], links: list[partitions.Link] | None,
              restoring: bool) -> Counter[tuple[str, str]]:
    rooms = [room for level in levels for room in level.rooms]
    if len(rooms) > 40:
        raise HTTPException(422, "全屋最多放置 40 个房间")
    if len({room.room_id for room in rooms}) != len(rooms):
        raise HTTPException(422, "同一房间只能放置一次")
    # Geometry is local to each level. Bindings and asset references are shared.
    used = set()
    textures = Counter()
    plans = {level.id: _validate_level(db, level.rooms, used, textures, links, restoring) for level in levels}
    validate_structures(levels, plans)
    refs = {item.model_id for room in rooms for item in room.items if item.model_id}
    if refs and not refs.issubset(row[0] for row in db.execute("SELECT id FROM furniture_models")):
        raise HTTPException(409, "模型已删除，请重新加载模型库")
    texture_ids = {texture_id for _, texture_id in textures}
    if texture_ids and not texture_ids.issubset(row[0] for row in db.execute("SELECT id FROM surface_textures")):
        raise HTTPException(409, "贴图已删除，请重新加载贴图库")
    return textures


def _revision(db: sqlite3.Connection) -> int:
    return db.execute("SELECT revision FROM floor_plan WHERE id = 1").fetchone()[0]


def _levels(db: sqlite3.Connection, version: Version) -> list[Level]:
    levels = [
        Level(**row, rooms=[])
        for row in db.execute("SELECT id, name, elevation FROM floor_levels ORDER BY elevation")
    ]
    if version == "1" and len(levels) != 1:
        raise HTTPException(409, "多层户型需要新版编辑器，请刷新页面")
    return levels


def _conversion(db: sqlite3.Connection) -> sqlite3.Row | None:
    return db.execute("SELECT original IS NOT NULL AS has_backup FROM floor_conversion WHERE id = 1").fetchone()


def _response(db: sqlite3.Connection, version: Version, levels: list[Level]) -> FloorPlan | Building | Design:
    if version == "1":
        return FloorPlan(revision=_revision(db), rooms=levels[0].rooms)
    if version == "3":
        state = _conversion(db)
        return Design(revision=_revision(db), levels=levels, converted=state is not None,
                      has_backup=bool(state and state["has_backup"]))
    return Building(revision=_revision(db), levels=levels)


def _validate_update(db: sqlite3.Connection, saved: list[Level], data: BuildingUpdate) -> None:
    levels = data.levels
    ids = {level.id for level in levels}
    if len(ids) != len(levels):
        raise HTTPException(422, "楼层编号不能重复")
    if not any(level.id == "ground" and level.elevation == 0 for level in levels):
        raise HTTPException(422, "请保留标高为 0 的基准层")
    if len({level.elevation for level in levels}) != len(levels):
        raise HTTPException(422, "楼层标高不能重复")
    if any(not level.name.isprintable() for level in levels):
        raise HTTPException(422, "请检查楼层名称")
    if len({level.name.casefold() for level in levels}) != len(levels):
        raise HTTPException(422, "楼层名称不能重复")
    # A full replacement must explicitly describe every removal, including
    # rooms dropped from a level that the client did send.
    removed = {level.id for level in saved} - ids
    if sorted(removed) != sorted(data.removed_level_ids):
        raise HTTPException(422, "楼层移除清单与户型不符，请检查所有楼层")
    existing = dict(db.execute("SELECT room_id, level_id FROM floor_rooms"))
    if removed.intersection(existing.values()):
        raise HTTPException(422, "请先移空楼层并保存户型，再删除该楼层")
    placed = {room.room_id for level in levels for room in level.rooms}
    if sorted(existing.keys() - placed) != sorted(data.removed_room_ids):
        raise HTTPException(422, "房间移除清单与户型不符，请检查所有楼层")
    links = [link.id for level in levels for link in level.structures]
    if len(links) > 64 or len(links) != len(set(links)):
        raise HTTPException(422, "全屋最多 64 个跨层结构，编号不能重复")
    previous = {row[0] for row in db.execute("SELECT id FROM floor_structures")}
    if sorted(previous - set(links)) != sorted(data.removed_structure_ids):
        raise HTTPException(422, "结构移除清单与户型不符，请检查所有楼层")


def _private_openings(db: sqlite3.Connection, visible: set[str]) -> dict[str, set[int]]:
    """A member cannot infer an adjacent private room from a one-sided doorway."""
    hidden = defaultdict(set)
    if _conversion(db):
        for row in db.execute("SELECT owner_id, position, neighbor_id FROM floor_neighbors WHERE position >= 0"):
            if row["neighbor_id"] not in visible:
                hidden[row["owner_id"]].add(row["position"])
        return hidden

    # Pre-upgrade diagrams have no neighbour index. Derive it without inserting
    # a conversion row, taking a backup or bumping the household revision.
    grouped = defaultdict(list)
    for row in db.execute("SELECT level_id, room_id, layout FROM floor_rooms"):
        room = PlanRoom(room_id=row["room_id"], items=[], **json.loads(row["layout"]))
        walls = geometry.edges([(room.x + x, room.y + y) for x, y in _outline(room)])
        grouped[row["level_id"]].append(_Layout(room, walls, []))
    for layouts in grouped.values():
        if not any(r.room.room_id in visible and r.room.openings for r in layouts):
            continue
        _, links = partitions.resolve(layouts, strict=False)
        for owner, position, neighbor in links:
            if neighbor not in visible:
                hidden[owner].add(position)
    return hidden


def _points(db: sqlite3.Connection, rooms: set[str]) -> dict[str, list[DevicePoint]]:
    result = defaultdict(list)
    if rooms:
        placeholders = ",".join("?" for _ in rooms)
        for row in db.execute(
            f"""SELECT p.* FROM floor_points p JOIN room_bindings b ON b.id=p.binding_id
                AND b.room_id=p.room_id AND b.kind='entity'
                WHERE p.room_id IN ({placeholders}) ORDER BY p.rowid""", tuple(rooms)
        ):
            result[row["room_id"]].append(DevicePoint(binding_id=row["binding_id"], **json.loads(row["location"])))
    return result


@router.get("/visible")
def get_visible_plan(request: Request) -> VisiblePlan:
    """Project only authorized placements into per-floor coordinates in one read transaction."""
    with authorized(request) as (db, actor):
        rows = db.execute(
            """SELECT f.room_id, f.layout, l.elevation
               FROM floor_rooms f JOIN floor_levels l ON l.id = f.level_id
               WHERE ? OR EXISTS (
                   SELECT 1 FROM room_permissions p
                   WHERE p.user_id = ? AND p.room_id = f.room_id AND p.access IN ('view', 'control')
               )
               ORDER BY l.elevation, f.position""", (actor.role == "admin", actor.id),
        ).fetchall()
        if not rows:
            return VisiblePlan(levels=[])

        # Keep dimensions for placeholder models. Never borrow a binding from another room.
        items = defaultdict(list)
        placeholders = ",".join("?" for _ in rows)
        for item in db.execute(
            f"""SELECT i.room_id, i.kind, i.x, i.y, i.rotation, i.width, i.depth, i.height,
                       i.material, i.color, b.id AS binding_id
                FROM floor_items i LEFT JOIN room_bindings b
                  ON i.kind = 'lamp' AND b.id = i.binding_id AND b.room_id = i.room_id
                WHERE i.room_id IN ({placeholders}) ORDER BY i.room_id, i.position""",
            [row["room_id"] for row in rows],
        ):
            fields = dict(item)
            room_id = fields.pop("room_id")
            items[room_id].append(Item(**fields))

        # Hidden floors and rooms do not affect numbering, spacing or the local origins.
        visible = {row["room_id"] for row in rows}
        locations = _points(db, visible)
        private_openings = {} if actor.role == "admin" else _private_openings(db, visible)
        groups = defaultdict(list)
        for row in rows:
            groups[row["elevation"]].append((row["room_id"], json.loads(row["layout"])))
        levels = []
        projected = {}
        for index, group in enumerate(groups.values(), start=1):
            left = min(layout["x"] for _, layout in group)
            top = min(layout["y"] for _, layout in group)
            rooms = []
            for room_id, layout in group:
                if "open_sides" in layout:
                    layout["open_sides"] = [other for other in layout["open_sides"] if other in visible]
                if room_id in private_openings:
                    layout["openings"] = [
                        o for i, o in enumerate(layout["openings"]) if i not in private_openings[room_id]
                    ]
                layout["x"] -= left
                layout["y"] -= top
                room = VisibleRoom(room_id=room_id, items=items[room_id], points=locations[room_id], **layout)
                if room.surfaces:
                    for finish in room.surfaces.finishes():
                        if finish.texture_id:
                            finish.material = "paint"
                            finish.texture_id = None
                rooms.append(room)
            level = VisibleLevel(id=f"view-{index}", name=f"楼层 {index}", elevation=(index - 1) * 300, rooms=rooms)
            levels.append(level)
            for room in rooms:
                projected[room.room_id] = (level, left, top)
        # Only reveal a link when both rooms were authorized in this snapshot.
        # Alias indices count visible structures only, with no private IDs or elevations.
        for row in db.execute(
            f"""SELECT lower_room_id, upper_room_id, kind, x, y, width, depth, direction
                FROM floor_structures
                WHERE lower_room_id IN ({placeholders}) AND upper_room_id IN ({placeholders})
                ORDER BY position""", list(projected) * 2,
        ):
            lower, x, y = projected[row["lower_room_id"]]
            upper, ux, uy = projected[row["upper_room_id"]]
            fields = dict(row)
            fields.update(x=row["x"] - x, y=row["y"] - y, upper_x=row["x"] - ux, upper_y=row["y"] - uy)
            lower.structures.append(VisibleStructure(
                id=f"{lower.id}-link-{len(lower.structures) + 1}", upper_level_id=upper.id, **fields,
            ))
        return VisiblePlan(levels=levels)


def _read(db: sqlite3.Connection, levels: list[Level]) -> list[Level]:
    by_id = {level.id: level for level in levels}
    items = defaultdict(list)
    for row in db.execute("SELECT * FROM floor_items ORDER BY room_id, position"):
        items[row["room_id"]].append(Item(
            kind=row["kind"], x=row["x"], y=row["y"], rotation=row["rotation"], binding_id=row["binding_id"],
            width=row["width"], depth=row["depth"], height=row["height"],
            material=row["material"], color=row["color"], model_id=row["model_id"],
        ))
    rows = db.execute("SELECT * FROM floor_rooms ORDER BY level_id, position").fetchall()
    locations = _points(db, {row["room_id"] for row in rows})
    for row in rows:
        by_id[row["level_id"]].rooms.append(
            PlanRoom(room_id=row["room_id"], items=items[row["room_id"]], points=locations[row["room_id"]],
                     **json.loads(row["layout"]))
        )
    for row in db.execute(
        """SELECT a.level_id, b.level_id AS upper_level_id, s.id, s.lower_room_id, s.upper_room_id,
                  s.kind, s.x, s.y, s.width, s.depth, s.direction
           FROM floor_structures s
           JOIN floor_rooms a ON a.room_id = s.lower_room_id
           JOIN floor_rooms b ON b.room_id = s.upper_room_id ORDER BY s.position"""
    ):
        fields = dict(row)
        by_id[fields.pop("level_id")].structures.append(Structure(**fields))
    return levels


@router.get("")
def get_plan(request: Request, version: Version = "1") -> FloorPlan | Design | Building:
    with authorized(request, admin=True) as (db, _):
        return _response(db, version, _read(db, _levels(db, version)))


def _store_point(db: sqlite3.Connection, room_id: str, point: DevicePoint) -> None:
    db.execute("INSERT INTO floor_points (binding_id, room_id, location) VALUES (?,?,?)",
               (point.binding_id, room_id, point.model_dump_json(exclude={"binding_id"})))


def place_entity(db: sqlite3.Connection, room_id: str, binding_id: str, location: Placement) -> None:
    # The binding change and this placement share one write transaction.
    if _revision(db) != location.revision:
        raise HTTPException(409, "户型已变更，请重新加载后布置")
    levels = _read(db, _levels(db, "3"))
    level = next((l for l in levels if any(r.room_id == room_id for r in l.rooms)), None)
    if not level:
        raise HTTPException(409, "请先在户型设计中保存这个房间")
    if db.execute("SELECT 1 FROM floor_items WHERE binding_id=?", (binding_id,)).fetchone():
        raise HTTPException(409, "已关联落地灯，请先在户型设计中解除模型关联")
    point = DevicePoint(**location.model_dump(exclude={"revision"}), binding_id=binding_id)
    room = next(r for r in level.rooms if r.room_id == room_id)
    physical = None
    if point.anchor == "wall" and room.open_sides:
        layouts = [_Layout(r, geometry.edges([(r.x + x, r.y + y) for x, y in _outline(r)]), []) for r in level.rooms]
        physical = partitions.resolve(layouts, strict=False)[0][room_id]
    _valid_point(room, point, physical, level.rooms)
    if len(room.points) >= 128 and not any(p.binding_id == binding_id for p in room.points):
        raise HTTPException(422, "每个房间最多可布置 128 个设备点位")
    db.execute("DELETE FROM floor_points WHERE binding_id=? AND room_id=?", (binding_id, room_id))
    _store_point(db, room_id, point)
    db.execute("UPDATE floor_plan SET revision=revision+1 WHERE id=1")


def _write(db: sqlite3.Connection, levels: list[Level], version: Version, *, restoring: bool = False) -> None:
    links = [] if version == "3" else None
    textures = _validate(db, levels, links, restoring)
    db.execute("DELETE FROM floor_neighbors")
    db.execute("DELETE FROM floor_structures")
    db.execute("DELETE FROM floor_rooms")
    # Replacing metadata together permits swapping two names or elevations
    # without transient UNIQUE conflicts. Version 1 never changes metadata.
    if version != "1":
        db.execute("DELETE FROM floor_levels")
        db.executemany(
            "INSERT INTO floor_levels (id, name, elevation) VALUES (?, ?, ?)",
            [(level.id, level.name, level.elevation) for level in levels],
        )
    # Basement edits must not renumber rooms on any other level.
    placements = ((level.id, i, room) for level in levels for i, room in enumerate(level.rooms))
    for level_id, position, room in placements:
        db.execute(
            "INSERT INTO floor_rooms (room_id, position, layout, level_id) VALUES (?, ?, ?, ?)",
            (room.room_id, position, room.model_dump_json(exclude={"room_id", "items", "points"}), level_id),
        )
        for point in room.points:
            _store_point(db, room.room_id, point)
        db.executemany(
            """INSERT INTO floor_items
               (room_id, position, kind, x, y, rotation, binding_id, width, depth, height, material, color, model_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [(room.room_id, i, item.kind, item.x, item.y, item.rotation, item.binding_id,
              item.width, item.depth, item.height, item.material, item.color, item.model_id)
             for i, item in enumerate(room.items)],
        )
    if links:
        db.executemany(
            "INSERT INTO floor_neighbors (owner_id, position, neighbor_id) VALUES (?, ?, ?)", links,
        )
    db.executemany(
        """INSERT INTO floor_structures
           (id, position, lower_room_id, upper_room_id, kind, x, y, width, depth, direction)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [(s.id, i, s.lower_room_id, s.upper_room_id, s.kind, s.x, s.y, s.width, s.depth, s.direction)
         for level in levels for i, s in enumerate(level.structures)],
    )
    db.executemany(
        "INSERT INTO floor_texture_refs (room_id, texture_id, uses) VALUES (?, ?, ?)",
        [(room_id, texture_id, uses) for (room_id, texture_id), uses in textures.items()],
    )
    db.execute("UPDATE floor_plan SET revision = revision + 1 WHERE id = 1")


def _create_rooms(db: sqlite3.Connection, data: BuildingUpdate) -> None:
    placed = {r.room_id for level in data.levels for r in level.rooms}
    for new in data.new_rooms:
        if new.id not in placed or not new.name.isprintable():
            raise HTTPException(422, "请为新建区域命名并放入户型")
        result = db.execute(
            "INSERT INTO rooms (id, name, kind) VALUES (?, ?, 'other') ON CONFLICT DO NOTHING",
            (new.id, new.name),
        )
        if not result.rowcount:
            if db.execute("SELECT 1 FROM rooms WHERE id = ?", (new.id,)).fetchone():
                raise HTTPException(409, "房间编号已存在，请重新加载户型")
            # Corrections to a name should not force the editor to reload and lose its draft.
            raise HTTPException(422, f"「{new.name}」已存在，请修改名称或关联已有房间")


@router.put("")
def save_plan(request: Request, data: FloorPlan | BuildingUpdate, version: Version = "1") -> FloorPlan | Design | Building:
    # Check authorization and revision, create new rooms and preserve the old
    # layout in the same transaction as the first successful design save.
    with authorized(request, admin=True) as (db, _):
        state = _conversion(db)
        if version != "3" and state:
            raise HTTPException(409, "户型已升级，请刷新页面后使用新版编辑器")
        saved = _levels(db, version)
        if (version == "1") != isinstance(data, FloorPlan):
            raise HTTPException(422, "户型数据与接口版本不符")
        if data.revision != _revision(db):
            raise HTTPException(409, "户型已变更，请重新加载后再编辑")
        if isinstance(data, BuildingUpdate):
            _validate_update(db, saved, data)
            if version != "3" and "new_rooms" in data.model_fields_set:
                raise HTTPException(422, "新建区域需要新版户型协议")
            if version == "3" and not state:
                previous = _read(db, saved)
                original = None
                if len(previous) > 1 or previous[0].rooms or previous[0].name != "1F":
                    original = Building(revision=data.revision, levels=previous).model_dump_json()
                db.execute("INSERT INTO floor_conversion (id, original) VALUES (1, ?)", (original,))
            _create_rooms(db, data)
            levels = sorted(data.levels, key=lambda level: level.elevation)
        else:
            levels = saved
            levels[0].rooms = data.rooms
        # An old editor must not silently erase a freshly placed marker.
        stored = {r[0] for r in db.execute("SELECT binding_id FROM floor_points")}
        kept = {p.binding_id for level in levels for room in level.rooms for p in room.points}
        removed = data.removed_point_ids if isinstance(data, BuildingUpdate) else []
        if stored - kept != set(removed) or len(removed) != len(set(removed)):
            raise HTTPException(409, "设备点位已变化，请重新加载并确认移除的标记")
        _write(db, levels, version)
        return _response(db, version, levels)


@router.post("/restore")
def restore_plan(request: Request, data: Restore) -> Design:
    """Restore only the original layout. Never roll back grants or recreate a device binding."""
    with authorized(request, admin=True) as (db, _):
        if data.revision != _revision(db):
            raise HTTPException(409, "户型已变更，请重新加载后再恢复")
        backup = db.execute("SELECT original FROM floor_conversion WHERE id = 1").fetchone()
        if not backup or not backup["original"]:
            raise HTTPException(404, "没有可恢复的原户型")
        original = Building.model_validate_json(backup["original"])
        _write(db, original.levels, "3", restoring=True)
        return Design(revision=_revision(db), levels=original.levels, converted=True, has_backup=True)
