"""Where a board sits on the page, and how far its drawing reaches."""

from __future__ import annotations

import math
from collections.abc import Sequence

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QPainterPath, QPolygonF, QTransform

from pcb_film.sheet.stack import FRAME_MIN_MM, BoardStack


def stack_page_transform(stack: BoardStack, *, mirror: bool | None = None) -> QTransform:
    width, height = stack.size_mm()
    transform = QTransform()
    transform.translate(stack.x_mm, stack.y_mm)
    transform.translate(width / 2.0, height / 2.0)
    transform.rotate(stack.rotation_deg)
    if stack.mirror if mirror is None else mirror:
        transform.scale(-1.0, 1.0)
    transform.translate(-width / 2.0, -height / 2.0)
    return transform


def stack_page_polygon(stack: BoardStack) -> QPolygonF:
    width, height = stack.size_mm()
    local = QPolygonF(
        [
            QPointF(0.0, 0.0),
            QPointF(width, 0.0),
            QPointF(width, height),
            QPointF(0.0, height),
        ]
    )
    return stack_page_transform(stack).map(local)


def stack_contains_page_point(stack: BoardStack, point: QPointF, slop_mm: float = 1.5) -> bool:
    polygon = stack_page_polygon(stack)
    if polygon.containsPoint(point, Qt.FillRule.OddEvenFill):
        return True

    for vertex in polygon:
        dx = vertex.x() - point.x()
        dy = vertex.y() - point.y()
        if math.hypot(dx, dy) <= slop_mm:
            return True
    return False


def _mapped_bounds(transform: QTransform, rect: QRectF) -> QRectF:
    points = (rect.topLeft(), rect.topRight(), rect.bottomLeft(), rect.bottomRight())
    mapped = [transform.map(point) for point in points]
    left = min(point.x() for point in mapped)
    top = min(point.y() for point in mapped)
    right = max(point.x() for point in mapped)
    bottom = max(point.y() for point in mapped)
    return QRectF(left, top, right - left, bottom - top)


def stack_drawing_bounds(stack: BoardStack) -> QRectF:
    """Axis-aligned page bounds of the ink: the board, and the frame, marks, and name when they are on.

    Crop marks and the frame extend past the board. The name sits above the frame, and crop
    marks do not move it. The box includes the whole stroke, so a content file does not clip them.
    """
    # The name and the crop-mark lengths stay with the painter.
    from pcb_film.paint.render import _CROP_GAP_MM, _CROP_MARK_MM, _CROP_PEN_MM, _name_clearance_mm, name_band_mm

    width, height = stack.size_mm()
    if width <= 0 or height <= 0:
        return QRectF()

    left, top, right, bottom = 0.0, 0.0, width, height
    if stack.show_frame:
        pen = max(FRAME_MIN_MM, stack.frame_width_mm)
        # The frame path is already opened by half the width, and the stroke is centered on it.
        outer = stack.frame_width_mm / 2.0 + pen / 2.0
        left = min(left, -outer)
        top = min(top, -outer)
        right = max(right, width + outer)
        bottom = max(bottom, height + outer)
    if stack.show_crop_marks:
        reach = _CROP_GAP_MM + _CROP_MARK_MM + _CROP_PEN_MM / 2.0
        left = min(left, -reach)
        top = min(top, -reach)
        right = max(right, width + reach)
        bottom = max(bottom, height + reach)
    bounds = _mapped_bounds(stack_page_transform(stack), QRectF(left, top, right - left, bottom - top))
    if stack.show_name and stack.name:
        band = name_band_mm(width, above_mm=_name_clearance_mm(stack))
        if band is not None:
            # The title ignores mirror, so its box uses the unmirrored placement.
            name_bounds = _mapped_bounds(stack_page_transform(stack, mirror=False), band)
            bounds = bounds.united(name_bounds)
    return bounds


def drawing_bounds(stacks: Sequence[BoardStack]) -> QRectF:
    """Page bounds of several drawings. The gaps between them stay as they are on the sheet."""
    united = QRectF()
    for stack in stacks:
        rect = stack_drawing_bounds(stack)
        if rect.isEmpty():
            continue

        united = rect if united.isEmpty() else united.united(rect)
    return united


def stack_intersects_page_rect(stack: BoardStack, rect: QRectF) -> bool:
    """True when the stack's placed outline meets the page rectangle, including containment."""
    if rect.isEmpty():
        return False

    outline = QPainterPath()
    outline.addPolygon(stack_page_polygon(stack))
    region = QPainterPath()
    region.addRect(rect)
    return outline.intersects(region)
