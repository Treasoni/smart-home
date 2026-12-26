"""Planar geometry for simple room outlines and rectangular furniture footprints."""

from collections.abc import Iterator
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
