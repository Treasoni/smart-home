"""Cross-level openings and their approach areas in world centimetres."""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING, Annotated, Literal, NamedTuple

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import geometry

if TYPE_CHECKING:
    from .floor_plan import Level, _Layout

LevelId = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]
RoomId = Annotated[str, Field(min_length=1, max_length=128)]


class Structure(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: LevelId
    kind: Literal["stairs", "opening", "void"]
    upper_level_id: LevelId
    lower_room_id: RoomId
    upper_room_id: RoomId
    x: int = Field(ge=-5000, le=7000)
    y: int = Field(ge=-5000, le=7000)
    width: int = Field(ge=30, le=2000)
    depth: int = Field(ge=30, le=2000)
    direction: Literal["north", "east", "south", "west"] | None = Field(
        default=None, exclude_if=lambda v: v is None,
    )

    def check_dimensions(self, rise: int, height: int) -> None:
        if not height + 15 <= rise <= 600:
            raise HTTPException(422, "层间高差须容纳下层净高和 15 厘米楼板，且不能超过 6 米")
        if self.kind == "stairs":
            if not self.direction:
                raise HTTPException(422, "请指定楼梯上行方向")
            run, width = self.width, self.depth
            if self.direction in ("north", "south"):
                run, width = width, run
            if width < 70 or run * 5 < rise * 4:
                raise HTTPException(422, "楼梯宽度至少 70 厘米，水平长度至少为层间高差的 80%")
        elif "direction" in self.model_fields_set:
            raise HTTPException(422, "只有楼梯可以指定上行方向")
        if self.kind == "void" and min(self.width, self.depth) < 100:
            raise HTTPException(422, "挑空区域的长和宽均须至少 1 米")

    def footprint(self, upper: bool, margin: int = 0) -> geometry.Footprint:
        # The lower landing extends behind the first step and the upper one
        # beyond the last. Neither extension cuts a hole through the slab.
        x, y, w, d = self.x, self.y, self.width, self.depth
        if self.direction in ("east", "west"):
            if (self.direction == "west") == upper:
                x -= 50
            w += 50
        elif self.direction in ("north", "south"):
            if (self.direction == "north") == upper:
                y -= 50
            d += 50
        return geometry.footprint((x + w / 2, y + d / 2), w + 2 * margin, d + 2 * margin, 0)


class VisibleStructure(Structure):
    # Each authorized level has an independent origin, up to 10,000 cm
    # from the furthest room, with another 2,000 cm for the room interior.
    x: int = Field(ge=0, le=12000)
    y: int = Field(ge=0, le=12000)
    upper_x: int = Field(ge=0, le=12000)
    upper_y: int = Field(ge=0, le=12000)


class Storey(NamedTuple):
    layouts: dict[str, _Layout]
    doors: list[geometry.DoorSweep]


def validate_structures(levels: list[Level], plans: dict[str, Storey]) -> None:
    """Validate both endpoints against the same proposed, elevation-sorted plan."""
    occupied: dict[str, list[tuple[Structure, bool, geometry.Footprint]]] = defaultdict(list)
    for index, level in enumerate(levels):
        for link in level.structures:
            if index + 1 == len(levels) or levels[index + 1].id != link.upper_level_id:
                raise HTTPException(422, "跨层结构只能连接相邻的上一层，请检查标高与楼层顺序")
            above = levels[index + 1]
            lower = plans[level.id].layouts.get(link.lower_room_id)
            upper = plans[above.id].layouts.get(link.upper_room_id)
            if lower is None or upper is None:
                raise HTTPException(422, "跨层结构关联的房间不在对应楼层，请先调整或移除结构")
            link.check_dimensions(above.elevation - level.elevation, lower.room.height)

            for target, layout, top in ((level, lower, False), (above, upper, True)):
                area = link.footprint(top)
                padded = link.footprint(top, margin=10)
                partitions = [((layout.room.x + w.a.x, layout.room.y + w.a.y),
                               (layout.room.x + w.b.x, layout.room.y + w.b.y)) for w in layout.room.partitions]
                if not padded.fits(layout.walls) or padded.crosses(partitions):
                    raise HTTPException(422, "结构及楼梯落脚区须在上下对应房间内，距墙至少 10 厘米")
                if top or link.kind == "stairs":
                    if any(area.collides(item) for candidate in plans[target.id].layouts.values()
                           if candidate is layout or candidate.room.open_sides for item in candidate.furniture):
                        raise HTTPException(422, "家具与楼板洞口、楼梯或落脚区冲突")
                    if any(door.hits_furniture(area) for door in plans[target.id].doors):
                        raise HTTPException(422, "门扇开启范围与楼板洞口、楼梯或落脚区冲突")
                for other, other_top, box in occupied[target.id]:
                    # Only a through-void can continue across the same slab.
                    if (link.kind == other.kind == "void" and top != other_top
                            and area.bounds == box.bounds):
                        continue
                    if padded.collides(box):
                        raise HTTPException(422, "同层结构之间须至少保留 10 厘米间距")
                occupied[target.id].append((link, top, area))
