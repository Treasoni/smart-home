"""Derive physical wall spans and same-level links from validated room contours."""

from __future__ import annotations

from collections import defaultdict
from itertools import combinations
from math import dist
from typing import TYPE_CHECKING, NamedTuple

from fastapi import HTTPException

from . import geometry

if TYPE_CHECKING:
    from .floor_plan import _Layout

Link = tuple[str, int, str]
EPSILON = 1e-7


class Span(NamedTuple):
    start: float
    end: float
    peer: str


def _piece(edge: geometry.Edge, start: float, end: float) -> geometry.Edge:
    a, b = edge
    length = dist(a, b)
    dx, dy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
    return (a[0] + start * dx, a[1] + start * dy), (a[0] + end * dx, a[1] + end * dy)


def _boundaries(layouts: list[_Layout]) -> dict[tuple[str, int], list[Span]]:
    sides = defaultdict(list)
    for a, b in combinations(layouts, 2):
        r, s = a.room, b.room
        if (r.x + r.width < s.x or s.x + s.width < r.x
                or r.y + r.depth < s.y or s.y + s.depth < r.y):
            continue
        for i, first in enumerate(a.walls):
            for j, second in enumerate(b.walls):
                overlap = geometry.shared_span(first, second)
                if overlap:
                    sides[r.room_id, i].append(Span(*overlap, s.room_id))
                    reverse = geometry.shared_span(second, first)
                    if reverse:
                        sides[s.room_id, j].append(Span(*reverse, r.room_id))

    # Extra collinear vertices in a legacy polygon do not split a doorway.
    for key, pieces in sides.items():
        merged = []
        for piece in sorted(pieces):
            if merged and merged[-1].peer == piece.peer and piece.start <= merged[-1].end + EPSILON:
                piece = Span(merged.pop().start, piece.end, piece.peer)
            merged.append(piece)
        sides[key] = merged
    return sides


def _check_spacing(edge: geometry.Edge, start: float, end: float, neighbor: _Layout) -> None:
    """Opposite wall directions and local offsets may differ."""
    (x, y), (u, v) = edge
    length = dist(*edge)
    for opening in neighbor.room.openings:
        opposite = neighbor.walls[neighbor.room.wall_index(opening.wall)]
        if not geometry.shared_span(edge, opposite):
            continue
        size = dist(*opposite)
        center = opening.offset if opening.offset is not None else size / 2
        (px, py), _ = _piece(opposite, center, center)
        offset = ((px - x) * (u - x) + (py - y) * (v - y)) / length
        radius = opening.checked_width(neighbor.room.height) / 2
        if start < offset + radius + 10 - EPSILON and end > offset - radius - 10 + EPSILON:
            raise HTTPException(422, "共墙开口只需设置一次，不同开口之间至少留 10 厘米")


def resolve(layouts: list[_Layout], *, strict: bool) -> tuple[dict[str, list[geometry.Edge]], list[Link]]:
    """Physical wall pieces for collision checks, and references for permission filtering."""
    spans = _boundaries(layouts)
    by_id = {layout.room.room_id: layout for layout in layouts}
    walls = {}
    links: set[Link] = set()
    for layout in layouts:
        room = layout.room
        owner = room.room_id
        neighbors = set(room.open_sides)
        if len(neighbors) != len(room.open_sides):
            raise HTTPException(422, "同一开放分区不能重复连接")
        solid = []
        found = set()
        for index, edge in enumerate(layout.walls):
            cursor = 0
            for start, end, peer in spans[owner, index]:
                if peer not in neighbors:
                    continue
                if owner not in by_id[peer].room.open_sides:
                    raise HTTPException(422, "虚线分区须由两侧房间共同确认")
                found.add(peer)
                if start > cursor + EPSILON:
                    solid.append(_piece(edge, cursor, start))
                cursor = end
            if not cursor:
                solid.append(edge)
            elif cursor < dist(*edge) - EPSILON:
                solid.append(_piece(edge, cursor, dist(*edge)))
        if found != neighbors:
            raise HTTPException(422, "虚线只能连接同一楼层共用一段边界的房间")
        walls[owner] = solid
        links.update((owner, -1, peer) for peer in neighbors)
        for position, opening in enumerate(room.openings):
            index = room.wall_index(opening.wall)
            edge = layout.walls[index]
            center = opening.offset if opening.offset is not None else dist(*edge) / 2
            radius = opening.checked_width(room.height) / 2
            start, end = center - radius, center + radius
            for left, right, peer in spans[owner, index]:
                if end <= left + EPSILON or start >= right - EPSILON:
                    continue
                if peer in neighbors:
                    raise HTTPException(422, "虚线分区没有实体墙，不能放置门窗或门洞")
                if strict:
                    if start < left - EPSILON or end > right + EPSILON:
                        raise HTTPException(422, "开口须完整落在同一段共墙上，请先核对连接")
                    _check_spacing(edge, start, end, by_id[peer])
                # A restored legacy opening may straddle two rooms. Require
                # access to both before exposing any part of the opening.
                links.add((owner, position, peer))
    return walls, sorted(links)


def check_furniture(layouts: list[_Layout], walls: dict[str, list[geometry.Edge]]) -> None:
    """A footprint may cross a dashed boundary, its centre keeps its original room."""
    physical = [edge for edges in walls.values() for edge in edges]
    for layout in layouts:
        if not layout.room.open_sides:
            continue
        for shape in layout.furniture:
            if not geometry.covers_point(layout.walls, shape.center):
                raise HTTPException(422, "家具或灯具的中心须保留在所属分区内")
            if shape.crosses(physical):
                raise HTTPException(422, "家具不能穿过实体墙或超出楼层外框")
    # Limit costly rotated-box comparisons to shapes whose world bounds overlap.
    shapes = sorted(((shape, layout) for layout in layouts for shape in layout.furniture),
                    key=lambda pair: pair[0].bounds[0])
    for i, (shape, owner) in enumerate(shapes):
        _, top, right, bottom = shape.bounds
        for j in range(i + 1, len(shapes)):
            other, peer = shapes[j]
            if other.bounds[0] >= right:
                break
            if peer is owner or other.bounds[1] >= bottom or other.bounds[3] <= top:
                continue
            if shape.collides(other):
                raise HTTPException(422, "不同分区的家具不能重叠")
