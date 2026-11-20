"""Turn a stack from a corner. The sweep is screen-only; the stored angle is degrees."""

from __future__ import annotations

import math
from collections.abc import Sequence

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QPolygonF, QTransform

# A drag past a half turn keeps the direction it has been going.
_SWEEP_LIMIT = 180.0


def wrap_degrees(angle: float) -> float:
    """Shortest signed angle, in (-180, 180]."""
    return (angle + _SWEEP_LIMIT) % 360.0 - _SWEEP_LIMIT


def snap_degrees(angle: float, step: float = 15.0) -> float:
    """Nearest multiple of ``step``. A tie rounds away from zero."""
    if step == 0.0:
        return angle
    quot = angle / step
    magnitude = math.floor(abs(quot) + 0.5)
    if magnitude == 0.0:
        return 0.0
    return math.copysign(magnitude, quot) * step


def pointer_sweep(center: QPointF, start: QPointF, current: QPointF) -> float:
    """Signed degrees from ``start`` to ``current`` about ``center``.

    Page Y grows downward, and so does the stack rotation, so this sweep can be
    added to ``rotation_deg``. A pointer sitting on the center contributes nothing.
    """
    sx = start.x() - center.x()
    sy = start.y() - center.y()
    cx = current.x() - center.x()
    cy = current.y() - center.y()
    if math.hypot(sx, sy) < 1e-9 or math.hypot(cx, cy) < 1e-9:
        return 0.0
    start_deg = math.degrees(math.atan2(sy, sx))
    current_deg = math.degrees(math.atan2(cy, cx))
    return wrap_degrees(current_deg - start_deg)


def rotation_delta(start_rotation: float, sweep: float, *, snap: bool, step: float = 15.0) -> float:
    """How far ``start_rotation`` moves after ``sweep``.

    With snap, the grabbed stack lands on a multiple of ``step``. The returned
    delta is the turn of the whole selection about the shared center, so the
    other stacks do not snap on their own.
    """
    angle = start_rotation + sweep
    if snap:
        angle = snap_degrees(angle, step)
    return angle - start_rotation


def group_center(polygons: Sequence[QPolygonF]) -> QPointF:
    """The middle of the boards, from the box around their placed outlines."""
    left = top = math.inf
    right = bottom = -math.inf
    for polygon in polygons:
        rect = polygon.boundingRect()
        if rect.isEmpty():
            continue
        left = min(left, rect.left())
        top = min(top, rect.top())
        right = max(right, rect.right())
        bottom = max(bottom, rect.bottom())
    if left is math.inf:
        return QPointF()
    return QPointF((left + right) / 2.0, (top + bottom) / 2.0)


def orbit_point(point: QPointF, center: QPointF, degrees: float) -> QPointF:
    """``point`` turned about ``center`` by ``degrees``, clockwise on the page.

    The same direction as ``QTransform.rotate``, which is how a stack turns.
    """
    transform = QTransform()
    transform.translate(center.x(), center.y())
    transform.rotate(degrees)
    transform.translate(-center.x(), -center.y())
    return transform.map(point)


def corner_outward(polygon: QPolygonF, index: int) -> tuple[float, float]:
    """Unit vector from a corner into the open side, along the angle bisector.

    The two edges leave the corner into the board, so their sum points inward.
    The opposite direction is the middle of the open quadrant.
    """
    count = polygon.size()
    if count < 3 or index < 0 or index >= count:
        return (0.0, -1.0)
    corner = polygon.at(index)
    edges: list[tuple[float, float]] = []
    for neighbor in ((index - 1) % count, (index + 1) % count):
        other = polygon.at(neighbor)
        dx = other.x() - corner.x()
        dy = other.y() - corner.y()
        length = math.hypot(dx, dy)
        if length == 0.0:
            return (0.0, -1.0)
        edges.append((dx / length, dy / length))
    inward_x = edges[0][0] + edges[1][0]
    inward_y = edges[0][1] + edges[1][1]
    length = math.hypot(inward_x, inward_y)
    if length == 0.0:
        return (0.0, -1.0)
    return (-inward_x / length, -inward_y / length)


def arrow_turn(outward_x: float, outward_y: float, bulge_clockwise: float) -> float:
    """Clockwise degrees that aim a mark onto ``(outward_x, outward_y)``.

    ``bulge_clockwise`` is where the mark already points, measured clockwise
    from the right, with y down. ``QPainter.rotate`` uses that same sense.
    """
    if outward_x == 0.0 and outward_y == 0.0:
        return 0.0
    desired = math.degrees(math.atan2(outward_y, outward_x))
    return desired - bulge_clockwise


def outside_corner(polygon: QPolygonF, point: QPointF, slop_mm: float) -> tuple[int, float] | None:
    """The nearest corner within ``slop_mm``, when ``point`` is outside the board.

    The interior belongs to a move. A point on the artwork, even next to a corner,
    is not a rotation handle.
    """
    if slop_mm < 0.0 or polygon.size() == 0:
        return None
    if polygon.containsPoint(point, Qt.FillRule.OddEvenFill):
        return None
    best_index: int | None = None
    best = slop_mm
    for index in range(polygon.size()):
        corner = polygon.at(index)
        distance = math.hypot(corner.x() - point.x(), corner.y() - point.y())
        if distance <= best:
            best_index = index
            best = distance
    if best_index is None:
        return None
    return best_index, best
