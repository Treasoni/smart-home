"""Planar geometry for simple room outlines and rectangular furniture footprints."""

from collections.abc import Iterator
from dataclasses import dataclass
from itertools import combinations, pairwise
from math import dist

Point = tuple[float, float]
Polygon = list[Point]
Edge = tuple[Point, Point]


def rectangle(x: float, y: float, width: int, depth: int) -> Polygon:
    return [(x, y), (x + width, y), (x + width, y + depth), (x, y + depth)]


def edges(points: Polygon) -> list[Edge]:
    return list(pairwise(points + [points[0]]))


def _side(a: Point, b: Point, p: Point) -> float:
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


def _crosses(first: Edge, second: Edge) -> bool:
    """Proper intersection only. Endpoints on the other edge are not crossings."""
    a, b = first
    c, d = second
    return _side(a, b, c) * _side(a, b, d) < 0 and _side(c, d, a) * _side(c, d, b) < 0


def valid_outline(points: Polygon, width: int, depth: int) -> bool:
    xs, ys = zip(*points)
    if (min(xs), min(ys), max(xs), max(ys)) != (0, 0, width, depth):
        return False
    if len(set(points)) != len(points):
        return False
    sides = edges(points)
    for a, b in sides:
        if dist(a, b) < 20:
            return False
        # A third vertex on this edge implies a touch or a collinear reversal.
        for p in points:
            if p != a and p != b and _side(a, b, p) == 0 and min(a, b) < p < max(a, b):
                return False
    return not any(_crosses(a, b) for a, b in combinations(sides, 2))


def _spans(sides: list[Edge], y: float) -> list[tuple[float, float]]:
    # y is between vertex levels. Divide only once so coincident sloped walls
    # give the same intersection even with a different winding or extra vertices.
    xs = sorted(
        ((y2 - y) * x1 + (y - y1) * x2) / (y2 - y1)
        for (x1, y1), (x2, y2) in sides if (y1 < y) != (y2 < y)
    )
    return list(zip(xs[::2], xs[1::2]))


def _levels(a: Polygon, b: Polygon) -> Iterator[float]:
    # Without a proper crossing, edge order is constant between any two vertex
    # levels. One horizontal slice per band suffices, including at concavities.
    levels = sorted({y for _, y in a + b})
    return ((lo + hi) / 2 for lo, hi in pairwise(levels))


def overlaps(a: Polygon, b: Polygon) -> bool:
    """Touching boundaries alone do not count as an interior overlap."""
    ax, ay = zip(*a)
    bx, by = zip(*b)
    for first_axis, second_axis in ((ax, bx), (ay, by)):
        if max(first_axis) <= min(second_axis) or max(second_axis) <= min(first_axis):
            return False
    first, second = edges(a), edges(b)
    if any(_crosses(x, y) for x in first for y in second):
        return True
    for y in _levels(a, b):
        spans = _spans(second, y)
        if any(left < end and start < right for left, right in _spans(first, y) for start, end in spans):
            return True
    return False


def contains(room: Polygon, item: Polygon) -> bool:
    """All of the footprint must fit, even if a notch passes between corners."""
    walls, sides = edges(room), edges(item)
    if any(_crosses(x, y) for x in walls for y in sides):
        return False
    for y in _levels(room, item):
        for left, right in _spans(sides, y):
            if not any(start <= left and right <= end for start, end in _spans(walls, y)):
                return False
    return True


DEFAULT_DOOR_WIDTH = 90
# Closed tests on an inset quarter disc permit tangency. The much smaller
# tolerance covers roundoff when projecting an inset edge into another frame.
_INSET = 1e-7
_LIMIT = _INSET - 1e-10


@dataclass(frozen=True)
class DoorSweep:
    hinge: Point
    closed: Point  # unit direction from hinge to latch
    opened: Point  # normal pointing toward the open leaf
    radius: float

    def _local(self, point: Point) -> Point:
        x, y = point[0] - self.hinge[0], point[1] - self.hinge[1]
        return x * self.closed[0] + y * self.closed[1], x * self.opened[0] + y * self.opened[1]

    def _world(self, u: float, v: float) -> Point:
        return (self.hinge[0] + u * self.closed[0] + v * self.opened[0],
                self.hinge[1] + u * self.closed[1] + v * self.opened[1])

    def reaches_box(self, left: float, top: float, right: float, bottom: float) -> bool:
        x, y = self.hinge
        return (left - self.radius < x < right + self.radius
                and top - self.radius < y < bottom + self.radius)

    def intersects(self, edge: Edge) -> bool:
        """Clip a segment to the quarter plane, then test its closest point."""
        a, b = self._local(edge[0]), self._local(edge[1])
        lo, hi = 0.0, 1.0
        for start, end in zip(a, b):
            if max(start, end) < _LIMIT:
                return False
            if start < _LIMIT:
                lo = max(lo, (_LIMIT - start) / (end - start))
            elif end < _LIMIT:
                hi = min(hi, (_LIMIT - start) / (end - start))
        if lo > hi:
            return False
        du, dv = b[0] - a[0], b[1] - a[1]
        length2 = du * du + dv * dv
        t = -(a[0] * du + a[1] * dv) / length2 if length2 else 0
        t = min(hi, max(lo, t))
        return (a[0] + t * du) ** 2 + (a[1] + t * dv) ** 2 <= (self.radius - _LIMIT) ** 2

    def hits_furniture(self, shape: Polygon) -> bool:
        (left, top), (right, bottom) = shape[0], shape[2]
        if not self.reaches_box(left, top, right, bottom):
            return False
        # The box may cover the entire sweep without any edge entering it.
        x, y = self._world(self.radius / 2, self.radius / 2)
        return (left < x < right and top < y < bottom) or any(self.intersects(edge) for edge in edges(shape))

    def _radii(self) -> tuple[Edge, Edge]:
        origin = self._world(_INSET, _INSET)
        radius = self.radius - _INSET
        return (origin, self._world(radius, _INSET)), (origin, self._world(_INSET, radius))

    def hits_door(self, other: "DoorSweep") -> bool:
        total = self.radius + other.radius - 2 * _LIMIT
        dx, dy = self.hinge[0] - other.hinge[0], self.hinge[1] - other.hinge[1]
        if dx * dx + dy * dy > total * total:
            return False
        # Divide the centre line in proportion to the inset radii. This point
        # lies in both discs. If clipped away, an overlap must meet a straight edge.
        fraction = (other.radius - _LIMIT) / total
        shared = (other.hinge[0] + dx * fraction, other.hinge[1] + dy * fraction)
        return ((min(self._local(shared)) >= _LIMIT and min(other._local(shared)) >= _LIMIT)
                or any(self.intersects(edge) for edge in other._radii())
                or any(other.intersects(edge) for edge in self._radii()))


def door_sweep(
    walls: list[Edge], index: int, center: float, hinge_at_end: bool, width: float = DEFAULT_DOOR_WIDTH,
    outward: bool = False,
) -> DoorSweep:
    """One moving leaf. Its centre and width are measured along the directed wall."""
    a, b = walls[index]
    length = dist(a, b)
    dx, dy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
    winding = 1 if sum(x * v - u * y for (x, y), (u, v) in walls) > 0 else -1
    normal = -winding if outward else winding
    direction = -1 if hinge_at_end else 1
    offset = center - direction * width / 2
    return DoorSweep(
        hinge=(a[0] + offset * dx, a[1] + offset * dy),
        closed=(direction * dx, direction * dy),
        opened=(-normal * dy, normal * dx),
        radius=width,
    )
