"""Planar geometry for simple room outlines and rectangular furniture footprints."""

from collections.abc import Iterator
from dataclasses import dataclass
from itertools import combinations, pairwise
from math import cos, dist, pi, sin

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
    # Use half-open edges at a vertex. Divide only once so coincident slopes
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


_INSET = 1e-7  # cm of tolerated boundary contact


def _dot(a: Point, b: Point) -> float:
    return a[0] * b[0] + a[1] * b[1]


def shared_span(edge: Edge, other: Edge) -> tuple[float, float] | None:
    """Positive collinear overlap measured from the first directed edge's origin."""
    a, b = edge
    if any(_side(a, b, p) for p in other):
        return None
    direction = b[0] - a[0], b[1] - a[1]
    length = dist(a, b)
    start, end = sorted(_dot((x - a[0], y - a[1]), direction) / length for x, y in other)
    start, end = max(0, start), min(length, end)
    return (start, end) if end - start > _INSET else None


def covers_point(walls: list[Edge], point: Point) -> bool:
    """A point inside the room or exactly on its boundary."""
    x, y = point
    return any(_side(a, b, point) == 0 and min(a, b) <= point <= max(a, b) for a, b in walls) or any(
        left < x < right for left, right in _spans(walls, y)
    )


def partition_inside(walls: list[Edge], edge: Edge) -> bool:
    """All open spans must be inside, even when crossing a concavity at a vertex."""
    a, b = edge
    if any(_crosses(edge, wall) or shared_span(edge, wall) for wall in walls):
        return False
    cuts = sorted({a, b} | {p for p, _ in walls if min(a, b) < p < max(a, b) and _side(a, b, p) == 0})
    return all(covers_point(walls, p) for p in [a, b]) and all(
        covers_point(walls, ((x + u) / 2, (y + v) / 2)) for (x, y), (u, v) in pairwise(cuts)
    )


@dataclass(frozen=True)
class Footprint:
    center: Point
    half: Point
    axes: tuple[Point, Point]
    corners: Polygon
    bounds: tuple[float, float, float, float]

    def _local(self, p: Point) -> Point:
        delta = (p[0] - self.center[0], p[1] - self.center[1])
        return _dot(delta, self.axes[0]), _dot(delta, self.axes[1])

    def contains(self, p: Point) -> bool:
        x, y = self._local(p)
        return abs(x) < self.half[0] and abs(y) < self.half[1]

    def _cuts_interior(self, a: Point, b: Point) -> bool:
        # Clip the wall in furniture coordinates. Sliding along an edge or
        # touching one corner is legal, passing through the open box is not.
        lo, hi = 0.0, 1.0
        for p, q, size in zip(self._local(a), self._local(b), self.half):
            limit = size - _INSET
            if min(p, q) >= limit or max(p, q) <= -limit:
                return False
            if p != q:
                start, end = (-limit - p) / (q - p), (limit - p) / (q - p)
                lo, hi = max(lo, min(start, end)), min(hi, max(start, end))
        return lo < hi

    def fits(self, walls: list[Edge]) -> bool:
        # Corners alone miss a narrow notch in a concave floor plan.
        x, y = self.center
        return (any(left < x < right for left, right in _spans(walls, y))
                and not self.crosses(walls))

    def crosses(self, walls: list[Edge]) -> bool:
        return any(self._cuts_interior(a, b) for a, b in walls)

    def _radius(self, axis: Point) -> float:
        return (self.half[0] * abs(_dot(self.axes[0], axis))
                + self.half[1] * abs(_dot(self.axes[1], axis)))

    def collides(self, other: "Footprint") -> bool:
        # Separating axis test on the two unit axes of each rectangle.
        delta = (self.center[0] - other.center[0], self.center[1] - other.center[1])
        return all(abs(_dot(delta, axis)) < self._radius(axis) + other._radius(axis) - _INSET
                   for axis in self.axes + other.axes)


def footprint(center: Point, width: int, depth: int, rotation: int) -> Footprint:
    # Plan y grows south, so positive angles turn clockwise.
    angle = rotation * pi / 180
    c = 0 if rotation % 180 == 90 else cos(angle)
    s = 0 if rotation % 180 == 0 else sin(angle)
    w, d = width / 2, depth / 2
    corners = [(center[0] + (x * c - y * s), center[1] + (x * s + y * c))
               for x, y in ((-w, -d), (w, -d), (w, d), (-w, d))]
    xs, ys = zip(*corners)
    return Footprint(center, (w, d), ((c, s), (-s, c)), corners, (min(xs), min(ys), max(xs), max(ys)))


DEFAULT_DOOR_WIDTH = 90
# Allow roundoff when projecting the inset edge into another door frame.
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

    def hits_furniture(self, shape: Footprint) -> bool:
        if not self.reaches_box(*shape.bounds):
            return False
        # The box may cover the entire sweep without any edge entering it.
        probe = self._world(self.radius / 2, self.radius / 2)
        return shape.contains(probe) or any(self.intersects(edge) for edge in edges(shape.corners))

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
