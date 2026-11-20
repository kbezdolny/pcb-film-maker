"""Turn a stack from a corner. The sweep is screen-only; the stored angle is degrees."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QPolygonF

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
    delta is what every other selected stack receives, so those stacks do not
    snap on their own.
    """
    angle = start_rotation + sweep
    if snap:
        angle = snap_degrees(angle, step)
    return angle - start_rotation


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
