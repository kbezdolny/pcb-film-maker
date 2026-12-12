"""The on-screen turn: the cursor, the arc, and the drag. The angle math stays in geom.rotate."""

from __future__ import annotations

import math

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QCursor, QMouseEvent, QPainter, QPen, QPixmap, QPolygonF

from pcb_film.geom.bounds import stack_page_polygon
from pcb_film.geom.rotate import (
    arrow_turn,
    corner_outward,
    group_center,
    orbit_point,
    outside_corner,
    pointer_sweep,
    rotation_delta,
)
from pcb_film.geom.rulers import RULER_PX
from pcb_film.paint.render import STACK_HIGHLIGHT
from pcb_film.sheet.stack import BoardStack

# A quarter-turn. Qt measures the arc counter-clockwise from the right.
# The head stays at the same place as the longer arrow; only the tail is shorter.
_ROTATE_ARC_START = 230.0
_ROTATE_ARC_SPAN = 90.0
# Just outside a selected corner. The interior of the board stays a move.
_ROTATE_PX = 12.0
_ROTATE_CURSORS: dict[tuple[float, int], QCursor] = {}


def _glyph_bulge_clockwise() -> float:
    """Where the arc bows, clockwise from the right, with y down."""
    mid = math.radians(_ROTATE_ARC_START + _ROTATE_ARC_SPAN / 2.0)
    return math.degrees(math.atan2(-math.sin(mid), math.cos(mid)))


_GLYPH_BULGE = _glyph_bulge_clockwise()


def _arc_point(center: QPointF, radius: float, degrees: float) -> QPointF:
    """A point on the circle. ``degrees`` matches ``QPainter.drawArc``."""
    radians = math.radians(degrees)
    return QPointF(center.x() + radius * math.cos(radians), center.y() - radius * math.sin(radians))


def _paint_rotate_glyph(painter: QPainter, center: QPointF, radius: float, color: QColor, width: float) -> None:
    """A circular arrow: the arc, then a filled head that continues the sweep."""
    end = _ROTATE_ARC_START + _ROTATE_ARC_SPAN
    rect = QRectF(center.x() - radius, center.y() - radius, radius * 2.0, radius * 2.0)
    pen = QPen(color)
    pen.setWidthF(width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    # The stroke runs under the head, so the outline does not open a gap.
    painter.drawArc(rect, int(_ROTATE_ARC_START * 16), int(_ROTATE_ARC_SPAN * 16))

    neck_angle = end - 14.0
    radians = math.radians(neck_angle)
    tangent_x = -math.sin(radians)
    tangent_y = -math.cos(radians)
    normal_x = -tangent_y
    normal_y = tangent_x
    neck = _arc_point(center, radius, neck_angle)
    length = radius * 0.62
    half = max(width * 1.05, radius * 0.28)
    tip = QPointF(neck.x() + tangent_x * length, neck.y() + tangent_y * length)
    wing_a = QPointF(neck.x() + normal_x * half, neck.y() + normal_y * half)
    wing_b = QPointF(neck.x() - normal_x * half, neck.y() - normal_y * half)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    painter.drawPolygon(QPolygonF([tip, wing_a, wing_b]))


def rotate_cursor(pixel_ratio: float = 1.0, turn_deg: float = 0.0) -> QCursor:
    """A curved arrow aimed ``turn_deg`` clockwise. Qt has no stock turn cursor."""
    ratio = max(1.0, pixel_ratio)
    turn = int(round(turn_deg)) % 360
    key = (round(ratio, 2), turn)
    cached = _ROTATE_CURSORS.get(key)
    if cached is not None:
        return cached
    side = max(1, round(32.0 * ratio))
    pixmap = QPixmap(side, side)
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    center = QPointF(16.0, 16.0)
    painter.translate(center)
    painter.rotate(float(turn))
    painter.translate(-center)
    # White first, so the blue arrow stays visible on the sheet and on the margin.
    _paint_rotate_glyph(painter, center, 9.0, QColor(255, 255, 255), 3.4)
    _paint_rotate_glyph(painter, center, 9.0, STACK_HIGHLIGHT, 1.7)
    painter.end()
    cursor = QCursor(pixmap, 16, 16)
    _ROTATE_CURSORS[key] = cursor
    return cursor


def rotation_corner(canvas, mm: QPointF) -> tuple[BoardStack, int] | None:
    """The selected corner under the pointer, when the pointer is outside every board."""
    selected = canvas.document.selected_stacks()
    if not selected or all(stack.pinned for stack in selected):
        return None
    for stack in canvas.document.stacks:
        if stack_page_polygon(stack).containsPoint(mm, Qt.FillRule.OddEvenFill):
            return None
    scale = canvas._life_pixels_per_mm() * canvas._zoom
    if scale <= 0.0:
        return None
    slop = _ROTATE_PX / scale
    best: tuple[BoardStack, int] | None = None
    best_distance = slop
    for stack in selected:
        found = outside_corner(stack_page_polygon(stack), mm, slop)
        if found is None:
            continue
        index, distance = found
        if distance <= best_distance:
            best = (stack, index)
            best_distance = distance
    return best


def arm_rotate(canvas, stack: BoardStack, corner: int, mm: QPointF, pos: QPoint) -> None:
    free = canvas.document.movable_stacks()
    if not free:
        return
    canvas._rotate_armed = True
    canvas._rotate_noted = False
    canvas._rotate_stack_id = stack.id
    canvas._rotate_corner = corner
    # One pivot for the stacks that can turn. A pinned board stays out of that center.
    canvas._rotate_center = group_center(tuple(stack_page_polygon(item) for item in free))
    canvas._rotate_start_mm = QPointF(mm)
    canvas._rotate_last_mm = QPointF(mm)
    canvas._rotate_sweep = 0.0
    canvas._rotate_starts = {item.id: (item.x_mm, item.y_mm, item.rotation_deg) for item in free}
    canvas._drag_origin = pos
    canvas._drag_armed = False
    show_rotate_cursor(canvas)
    canvas.update()


def drag_rotation(canvas, event: QMouseEvent, click_slop_px: float) -> None:
    delta_px = event.position().toPoint() - canvas._drag_origin
    current = canvas.mm_from_widget(event.position().toPoint())
    if not canvas._rotate_noted:
        if delta_px.manhattanLength() < click_slop_px:
            canvas.update()
            return
        # One checkpoint for the gesture, the same as a move.
        canvas.document.remember(coalesce_placement=True)
        canvas._rotate_noted = True
        canvas._gesture = True
        canvas._rotate_last_mm = QPointF(canvas._rotate_start_mm)
        canvas._rotate_sweep = 0.0
    canvas._rotate_sweep += pointer_sweep(canvas._rotate_center, canvas._rotate_last_mm, current)
    canvas._rotate_last_mm = current
    grabbed = canvas._rotate_starts.get(canvas._rotate_stack_id or "")
    if grabbed is None:
        held = canvas.document.stack_by_id(canvas._rotate_stack_id or "")
        grabbed_rotation = 0.0 if held is None else held.rotation_deg
    else:
        grabbed_rotation = grabbed[2]
    shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
    delta = rotation_delta(grabbed_rotation, canvas._rotate_sweep, snap=shift)
    for stack in canvas.document.stacks:
        start = canvas._rotate_starts.get(stack.id)
        if start is None:
            continue
        x0, y0, rotation0 = start
        width, height = stack.size_mm()
        center = orbit_point(
            QPointF(x0 + width / 2.0, y0 + height / 2.0),
            canvas._rotate_center,
            delta,
        )
        stack.x_mm = center.x() - width / 2.0
        stack.y_mm = center.y() - height / 2.0
        stack.rotation_deg = rotation0 + delta
    canvas.document.notify_changed()
    show_rotate_cursor(canvas)


def corner_turn(stack: BoardStack, index: int) -> float:
    """Clockwise degrees that put the arc on the open side of this corner."""
    outward_x, outward_y = corner_outward(stack_page_polygon(stack), index)
    return arrow_turn(outward_x, outward_y, _GLYPH_BULGE)


def show_rotate_cursor(canvas) -> None:
    stack = canvas.document.stack_by_id(canvas._rotate_stack_id or "")
    if stack is None:
        return
    turn = corner_turn(stack, canvas._rotate_corner)
    canvas.setCursor(rotate_cursor(canvas.devicePixelRatioF(), turn))


def arc_corner(canvas) -> tuple[QPointF, float] | None:
    if canvas._rotate_armed and canvas._rotate_stack_id is not None:
        stack = canvas.document.stack_by_id(canvas._rotate_stack_id)
        if stack is None:
            return None
        polygon = stack_page_polygon(stack)
        if canvas._rotate_corner < 0 or canvas._rotate_corner >= polygon.size():
            return None
        return polygon.at(canvas._rotate_corner), corner_turn(stack, canvas._rotate_corner)
    if canvas._pointer is None or canvas._panning or canvas._drag_armed or canvas._marquee:
        return None
    found = rotation_corner(canvas, canvas.mm_from_widget(canvas._pointer))
    if found is None:
        return None
    stack, index = found
    return stack_page_polygon(stack).at(index), corner_turn(stack, index)


def paint_rotation_arc(canvas, painter: QPainter) -> None:
    placed = arc_corner(canvas)
    if placed is None:
        return
    corner, turn = placed
    widget = canvas.view_transform().map(corner)
    content = QRectF(RULER_PX, RULER_PX, max(0.0, canvas.width() - RULER_PX), max(0.0, canvas.height() - RULER_PX))
    painter.save()
    painter.setClipRect(content)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.translate(widget)
    painter.rotate(turn)
    _paint_rotate_glyph(painter, QPointF(0.0, 0.0), 13.0, QColor(255, 255, 255), 3.6)
    _paint_rotate_glyph(painter, QPointF(0.0, 0.0), 13.0, STACK_HIGHLIGHT, 1.8)
    painter.restore()
