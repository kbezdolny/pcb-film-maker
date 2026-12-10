"""Closed board outlines from the first Edge.Cuts layer.

Lines and arcs contribute their centerline. A filled region or a circle
contributes its boundary. Ends meet within 0.01 mm, the same error the painter
allows when it flattens an arc, or when the round ends of the two strokes touch.
A stroke that runs past that meeting and turns back is cut off there. Each
returned loop is an outermost closed outline in local millimetres, Y down, the
same space the frame is drawn in. A hole, an island inside a hole, a loop that
crosses itself, and an open scrap are left out.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import TYPE_CHECKING

from gerbonara import MM
from gerbonara.graphic_primitives import Arc, ArcPoly, Circle, Line, Rectangle
from gerbonara.utils import approximate_arc

if TYPE_CHECKING:
    from pcb_film.io.gerber_load import Bounds, FilmLayer
    from pcb_film.sheet.stack import BoardStack

Point = tuple[float, float]

# Same tolerance the painter uses when it flattens an arc to lines.
_CLOSE_MM = 0.01


def outline_loops_local(stack: BoardStack) -> tuple[tuple[Point, ...], ...]:
    """Outermost closed loops for this stack, or none when the frame stays a rectangle."""
    edge = stack.edge_layer()
    if edge is None:
        return ()
    bounds = edge.bounds_mm()
    key = (edge.id, tuple(round(float(value), 5) for value in bounds))
    cached = getattr(edge, "_outline_loops", None)
    if cached is not None and cached[0] == key:
        return cached[1]
    loops = tuple(_local_loops(edge, bounds))
    edge._outline_loops = (key, loops)
    return loops


def _local_loops(edge: FilmLayer, bounds: Bounds) -> list[tuple[Point, ...]]:
    closed, pieces = _collect(edge)
    closed.extend(_chain(pieces))
    usable = [loop for loop in (_clean(_trim_spikes(_clean(loop))) for loop in closed) if _usable(loop)]
    outermost = [
        loop
        for index, loop in enumerate(usable)
        if not any(_contains(loop, other) for other_index, other in enumerate(usable) if other_index != index)
    ]
    return [tuple(_to_local(bounds, point) for point in loop) for loop in outermost]


class _Run:
    """One open stroke chain, with the pen radius at each end."""

    __slots__ = ("points", "start_r", "end_r")

    def __init__(self, points: list[Point], radius: float) -> None:
        self.points = points
        self.start_r = radius
        self.end_r = radius

    def reversed(self) -> _Run:
        run = _Run(list(reversed(self.points)), self.end_r)
        run.end_r = self.start_r
        return run


def _collect(edge: FilmLayer) -> tuple[list[list[Point]], list[_Run]]:
    closed: list[list[Point]] = []
    pieces: list[_Run] = []
    for primitive in _primitives(edge):
        kind, points, radius = _trace(primitive)
        if kind == "closed":
            closed.append(points)
        elif kind == "open":
            pieces.append(_Run(points, radius))
    return closed, pieces


def _primitives(edge: FilmLayer) -> tuple:
    return tuple(primitive for obj in edge.document.objects for primitive in obj.to_primitives(MM))


def _pen_radius(primitive: object) -> float:
    width = getattr(primitive, "width", 0.0)
    if isinstance(width, bool) or not isinstance(width, (int, float)):
        return 0.0
    return max(0.0, float(width) * 0.5)


def _trace(primitive: object) -> tuple[str, list[Point], float]:
    if isinstance(primitive, Line):
        if math.dist((primitive.x1, primitive.y1), (primitive.x2, primitive.y2)) <= 1e-9:
            return "skip", [], 0.0
        return "open", [(primitive.x1, primitive.y1), (primitive.x2, primitive.y2)], _pen_radius(primitive)
    if isinstance(primitive, Arc):
        return _trace_arc(primitive)
    if isinstance(primitive, Circle):
        return "closed", _circle_points(primitive.x, primitive.y, primitive.r), 0.0
    if isinstance(primitive, (ArcPoly, Rectangle)):
        poly = primitive if isinstance(primitive, ArcPoly) else primitive.to_arc_poly()
        return "closed", _poly_points(poly), 0.0
    return "skip", [], 0.0


def _trace_arc(arc: Arc) -> tuple[str, list[Point], float]:
    radius = math.dist((arc.x1, arc.y1), (arc.cx, arc.cy))
    if arc.is_circle:
        return "closed", _circle_points(arc.cx, arc.cy, radius), 0.0
    if radius <= 1e-9:
        if math.dist((arc.x1, arc.y1), (arc.x2, arc.y2)) <= 1e-9:
            return "skip", [], 0.0
        return "open", [(arc.x1, arc.y1), (arc.x2, arc.y2)], _pen_radius(arc)
    return (
        "open",
        list(approximate_arc(arc.cx, arc.cy, arc.x1, arc.y1, arc.x2, arc.y2, arc.clockwise, max_error=_CLOSE_MM)),
        _pen_radius(arc),
    )


def _circle_points(cx: float, cy: float, radius: float) -> list[Point]:
    if radius <= 1e-9:
        return []
    # The sagitta of each step stays within the same 0.01 mm the arcs use.
    error = min(_CLOSE_MM, radius * 0.45)
    step = 2.0 * math.acos(max(-1.0, min(1.0, 1.0 - error / radius)))
    count = max(8, math.ceil(2.0 * math.pi / step))
    return [
        (cx + radius * math.cos(2.0 * math.pi * index / count), cy + radius * math.sin(2.0 * math.pi * index / count))
        for index in range(count)
    ]


def _poly_points(poly: ArcPoly) -> list[Point]:
    if len(poly.outline) < 3:
        return []
    points: list[Point] = []
    for (x1, y1), (x2, y2), (clockwise, center) in poly.segments:
        if clockwise is None:
            if not points:
                points.append((float(x1), float(y1)))
            points.append((float(x2), float(y2)))
            continue
        cx, cy = center
        flat = list(approximate_arc(cx, cy, x1, y1, x2, y2, clockwise, max_error=_CLOSE_MM))
        if not flat:
            continue
        if not points:
            points.extend((float(x), float(y)) for x, y in flat)
        else:
            points.extend((float(x), float(y)) for x, y in flat[1:])
    return points


def _reach(left: float, right: float) -> float:
    """How far two stroke ends may sit apart and still be the same corner.

    0.01 mm is the centerline rule. A round pen also counts as touching when the
    two caps meet, which is how an EasyEDA outline draws a closed board.
    """
    return max(_CLOSE_MM, left + right)


def _chain(pieces: list[_Run]) -> list[list[Point]]:
    closed: list[list[Point]] = []
    pending = pieces
    while pending:
        nxt: list[_Run] = []
        progressed = False
        for piece in pending:
            points = piece.points
            if len(points) >= 3 and math.dist(points[0], points[-1]) <= _reach(piece.start_r, piece.end_r):
                if math.dist(points[0], points[-1]) <= 1e-6:
                    points = points[:-1]
                closed.append(points)
                progressed = True
            else:
                nxt.append(piece)
        pending = nxt
        if progressed:
            continue
        for index in range(len(pending)):
            for other in range(index + 1, len(pending)):
                merged = _try_join(pending[index], pending[other])
                if merged is None:
                    continue
                pending = [merged, *[pending[keep] for keep in range(len(pending)) if keep not in (index, other)]]
                progressed = True
                break
            if progressed:
                break
        if not progressed:
            break
    return closed


def _try_join(left: _Run, right: _Run) -> _Run | None:
    for reverse_left, reverse_right in ((False, False), (False, True), (True, False), (True, True)):
        start = left.reversed() if reverse_left else left
        end = right.reversed() if reverse_right else right
        if math.dist(start.points[-1], end.points[0]) > _reach(start.end_r, end.start_r):
            continue
        if math.dist(start.points[-1], end.points[0]) <= 1e-6:
            points = [*start.points, *end.points[1:]]
        else:
            points = [*start.points, *end.points]
        merged = _Run(points, start.start_r)
        merged.end_r = end.end_r
        return merged
    return None


def _trim_spikes(points: list[Point]) -> list[Point]:
    """Drop a tip the path reaches and then walks back along."""
    for _ in range(len(points)):
        if len(points) < 3:
            return points
        kept: list[Point] = []
        dropped = False
        count = len(points)
        for index in range(count):
            before = points[(index - 1) % count]
            tip = points[index]
            after = points[(index + 1) % count]
            if _is_spike_tip(before, tip, after):
                dropped = True
                continue
            kept.append(tip)
        points = kept
        if not dropped:
            return points
    return points


def _is_spike_tip(before: Point, tip: Point, after: Point) -> bool:
    if math.dist(after, tip) <= _CLOSE_MM:
        return False
    return _on_segment(after, before, tip)


def _on_segment(point: Point, start: Point, end: Point) -> bool:
    vx, vy = end[0] - start[0], end[1] - start[1]
    length2 = vx * vx + vy * vy
    if length2 <= 1e-18:
        return math.dist(point, start) <= _CLOSE_MM
    scale = ((point[0] - start[0]) * vx + (point[1] - start[1]) * vy) / length2
    if scale < -1e-6 or scale > 1.0 + 1e-6:
        return False
    nearest = (start[0] + scale * vx, start[1] + scale * vy)
    return math.dist(point, nearest) <= _CLOSE_MM


def _clean(points: list[Point]) -> list[Point]:
    cleaned: list[Point] = []
    for point in points:
        if not cleaned or math.dist(cleaned[-1], point) > 1e-6:
            cleaned.append(point)
    if len(cleaned) >= 2 and math.dist(cleaned[0], cleaned[-1]) <= 1e-6:
        cleaned.pop()
    return cleaned


def _usable(loop: list[Point]) -> bool:
    return len(loop) >= 3 and _area(loop) > 1e-8 and not _self_crosses(loop)


def _area(loop: list[Point]) -> float:
    total = 0.0
    count = len(loop)
    for index in range(count):
        x1, y1 = loop[index]
        x2, y2 = loop[(index + 1) % count]
        total += x1 * y2 - x2 * y1
    return abs(total) * 0.5


def _self_crosses(loop: list[Point]) -> bool:
    count = len(loop)
    for index in range(count):
        for other in range(index + 1, count):
            if other == index + 1 or (index == 0 and other == count - 1):
                continue
            if _crosses(loop[index], loop[(index + 1) % count], loop[other], loop[(other + 1) % count]):
                return True
    return False


def _contains(inner: list[Point], outer: list[Point]) -> bool:
    """True when ``inner`` sits inside ``outer`` and the two boundaries do not cross."""
    if _boundaries_cross(inner, outer):
        return False
    return any(_strict_inside(point, outer) for point in inner)


def _boundaries_cross(left: list[Point], right: list[Point]) -> bool:
    for index in range(len(left)):
        a, b = left[index], left[(index + 1) % len(left)]
        for other in range(len(right)):
            c, d = right[other], right[(other + 1) % len(right)]
            if _crosses(a, b, c, d):
                return True
    return False


def _crosses(a: Point, b: Point, c: Point, d: Point) -> bool:
    if _apart(a, b, c, d):
        return False
    left_c = _orient(a, b, c)
    left_d = _orient(a, b, d)
    left_a = _orient(c, d, a)
    left_b = _orient(c, d, b)
    sign_c, sign_d = _sign(left_c), _sign(left_d)
    sign_a, sign_b = _sign(left_a), _sign(left_b)
    if sign_c == 0 and sign_d == 0 and sign_a == 0 and sign_b == 0:
        return _overlap(a, b, c, d)
    # A touch at an endpoint is a cut-in, not a crossing.
    if sign_c == 0 or sign_d == 0 or sign_a == 0 or sign_b == 0:
        return False
    return sign_c != sign_d and sign_a != sign_b


def _apart(a: Point, b: Point, c: Point, d: Point) -> bool:
    return (
        max(a[0], b[0]) < min(c[0], d[0]) - 1e-9
        or max(c[0], d[0]) < min(a[0], b[0]) - 1e-9
        or max(a[1], b[1]) < min(c[1], d[1]) - 1e-9
        or max(c[1], d[1]) < min(a[1], b[1]) - 1e-9
    )


def _orient(a: Point, b: Point, c: Point) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _sign(value: float) -> int:
    if abs(value) <= 1e-9:
        return 0
    return 1 if value > 0.0 else -1


def _overlap(a: Point, b: Point, c: Point, d: Point) -> bool:
    if abs(a[0] - b[0]) >= abs(a[1] - b[1]):
        start, end = sorted((a[0], b[0]))
        other_start, other_end = sorted((c[0], d[0]))
    else:
        start, end = sorted((a[1], b[1]))
        other_start, other_end = sorted((c[1], d[1]))
    return min(end, other_end) - max(start, other_start) > 1e-6


def _strict_inside(point: Point, loop: list[Point]) -> bool:
    x, y = point
    inside = False
    count = len(loop)
    for index in range(count):
        x1, y1 = loop[index]
        x2, y2 = loop[(index + 1) % count]
        if (y1 > y) == (y2 > y):
            continue
        cross = (x2 - x1) * (y - y1) / (y2 - y1) + x1
        if x < cross:
            inside = not inside
    return inside


def _to_local(bounds: Bounds, point: Point) -> Point:
    return (point[0] - bounds[0], bounds[3] - point[1])


def offset_outward(loop: Sequence[Point], width: float) -> tuple[Point, ...]:
    """A polygon ``width`` outside ``loop``.

    The join is the crossing of the two offset edges. A corner of 60° or wider
    stays sharp. A sharper one is cut flat, which keeps the new point within two
    widths of the vertex. This walks the loop once. A notch narrower than the
    frame makes the result cross itself; the painter unions that crossing.
    """
    count = len(loop)
    if count < 3 or width <= 0.0:
        return ()
    area = _signed_area(loop)
    if abs(area) <= 1e-12:
        return ()
    # Positive area is counter-clockwise, so the outside is to the right of travel.
    outward_is_right = area > 0.0
    directions: list[Point] = []
    normals: list[Point] = []
    for index in range(count):
        x1, y1 = loop[index]
        x2, y2 = loop[(index + 1) % count]
        dx, dy = x2 - x1, y2 - y1
        length = math.hypot(dx, dy)
        if length <= 1e-9:
            directions.append((0.0, 0.0))
            normals.append((0.0, 0.0))
            continue
        dx /= length
        dy /= length
        directions.append((dx, dy))
        if outward_is_right:
            normals.append((dy, -dx))
        else:
            normals.append((-dy, dx))
    limit = 2.0 * width
    offset: list[Point] = []
    for index in range(count):
        previous = (index - 1) % count
        d0, d1 = directions[previous], directions[index]
        n0, n1 = normals[previous], normals[index]
        if d0 == (0.0, 0.0) or d1 == (0.0, 0.0):
            continue
        px, py = loop[index]
        start = (px + n0[0] * width, py + n0[1] * width)
        end = (px + n1[0] * width, py + n1[1] * width)
        cross = d0[0] * d1[1] - d0[1] * d1[0]
        hit = _line_hit(start, d0, end, d1) if abs(cross) > 1e-8 else None
        if hit is None or math.dist((px, py), hit) > limit:
            _append_point(offset, start)
            _append_point(offset, end)
        else:
            _append_point(offset, hit)
    if len(offset) >= 2 and math.dist(offset[0], offset[-1]) <= 1e-6:
        offset.pop()
    if len(offset) < 3:
        return ()
    return tuple(offset)


def _signed_area(loop: Sequence[Point]) -> float:
    total = 0.0
    count = len(loop)
    for index in range(count):
        x1, y1 = loop[index]
        x2, y2 = loop[(index + 1) % count]
        total += x1 * y2 - x2 * y1
    return total * 0.5


def _append_point(points: list[Point], point: Point) -> None:
    if not points or math.dist(points[-1], point) > 1e-6:
        points.append(point)


def _line_hit(origin: Point, direction: Point, other: Point, other_direction: Point) -> Point | None:
    cross = direction[0] * other_direction[1] - direction[1] * other_direction[0]
    if abs(cross) <= 1e-12:
        return None
    dx = other[0] - origin[0]
    dy = other[1] - origin[1]
    scale = (dx * other_direction[1] - dy * other_direction[0]) / cross
    return (origin[0] + direction[0] * scale, origin[1] + direction[1] * scale)
