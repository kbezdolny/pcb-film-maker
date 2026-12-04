"""The on-screen ruler bars. They are not printed or exported."""

from __future__ import annotations

import math

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPalette, QPen

from pcb_film.geom.rulers import RULER_PX, format_tick, is_major, minor_step
from pcb_film.sheet.page import MM_PER_INCH, length_to_display

_RULER_FONT_PX = 10
_TICK_MAJOR = RULER_PX * 14.0 / 24.0
_TICK_MINOR = RULER_PX * 7.0 / 24.0
_LABEL_EDGE = 9.0
_LABEL_GAP = 2.0
_POINTER = QColor(196, 40, 40)


def ruler_fill(canvas) -> QColor:
    """The ruler is the strip behind the sheet, a step darker than the panels."""
    return canvas.palette().color(QPalette.ColorRole.Base)


def _ruler_ink(canvas) -> QColor:
    return canvas.palette().color(QPalette.ColorRole.WindowText)


def _ruler_edge(canvas) -> QColor:
    return canvas.palette().color(QPalette.ColorRole.Shadow)


def _tick_step_mm(canvas) -> float:
    pixels_per_mm = canvas._life_pixels_per_mm() * canvas._zoom
    if canvas._unit == "in":
        return minor_step(pixels_per_mm * MM_PER_INCH, inches=True) * MM_PER_INCH
    return minor_step(pixels_per_mm, inches=False)


def paint_rulers(canvas, painter: QPainter) -> None:
    painter.save()
    fill = ruler_fill(canvas)
    ink = _ruler_ink(canvas)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(fill)
    painter.drawRect(QRectF(0.0, 0.0, canvas.width(), RULER_PX))
    painter.drawRect(QRectF(0.0, 0.0, RULER_PX, canvas.height()))
    font = painter.font()
    font.setPixelSize(_RULER_FONT_PX)
    painter.setFont(font)
    _paint_horizontal_ticks(canvas, painter, ink)
    _paint_vertical_ticks(canvas, painter, ink)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(fill)
    painter.drawRect(QRectF(0.0, 0.0, RULER_PX, RULER_PX))
    painter.setPen(ink)
    unit = "in" if canvas._unit == "in" else "mm"
    painter.drawText(QRectF(0.0, 0.0, RULER_PX, RULER_PX), Qt.AlignmentFlag.AlignCenter, unit)
    if canvas._pointer is not None:
        pen = QPen(_POINTER)
        pen.setWidthF(1.0)
        painter.setPen(pen)
        painter.drawLine(canvas._pointer.x(), 0, canvas._pointer.x(), int(RULER_PX))
        painter.drawLine(0, canvas._pointer.y(), int(RULER_PX), canvas._pointer.y())
    edge = QPen(_ruler_edge(canvas))
    edge.setWidthF(1.0)
    painter.setPen(edge)
    # Sit the hairline on the last pixel of the bar, not across the gray margin.
    inner = RULER_PX - 0.5
    painter.drawLine(QPointF(0.0, inner), QPointF(canvas.width(), inner))
    painter.drawLine(QPointF(inner, 0.0), QPointF(inner, canvas.height()))
    painter.restore()


def _paint_horizontal_ticks(canvas, painter: QPainter, ink: QColor) -> None:
    step_mm = _tick_step_mm(canvas)
    if step_mm <= 0.0 or canvas.width() <= RULER_PX:
        return
    left = canvas.mm_from_widget(QPoint(int(RULER_PX), int(RULER_PX))).x()
    right = canvas.mm_from_widget(QPoint(canvas.width(), int(RULER_PX))).x()
    painter.save()
    painter.setClipRect(QRectF(RULER_PX, 0.0, canvas.width() - RULER_PX, RULER_PX))
    painter.setPen(ink)
    start = math.floor(left / step_mm) * step_mm
    guard = 0
    page_mm = start
    while page_mm <= right + step_mm and guard < 4000:
        guard += 1
        x = canvas.view_transform().map(QPointF(page_mm, 0.0)).x()
        major = is_major(page_mm, step_mm)
        painter.drawLine(QPointF(x, RULER_PX), QPointF(x, RULER_PX - (_TICK_MAJOR if major else _TICK_MINOR)))
        if major:
            label = format_tick(
                length_to_display(page_mm, canvas._unit),
                length_to_display(step_mm, canvas._unit),
            )
            painter.drawText(QPointF(x + _LABEL_GAP, _LABEL_EDGE), label)
        page_mm += step_mm
    painter.restore()


def _paint_vertical_ticks(canvas, painter: QPainter, ink: QColor) -> None:
    step_mm = _tick_step_mm(canvas)
    if step_mm <= 0.0 or canvas.height() <= RULER_PX:
        return
    top = canvas.mm_from_widget(QPoint(int(RULER_PX), int(RULER_PX))).y()
    bottom = canvas.mm_from_widget(QPoint(int(RULER_PX), canvas.height())).y()
    painter.save()
    painter.setClipRect(QRectF(0.0, RULER_PX, RULER_PX, canvas.height() - RULER_PX))
    painter.setPen(ink)
    start = math.floor(top / step_mm) * step_mm
    guard = 0
    page_mm = start
    while page_mm <= bottom + step_mm and guard < 4000:
        guard += 1
        y = canvas.view_transform().map(QPointF(0.0, page_mm)).y()
        major = is_major(page_mm, step_mm)
        painter.drawLine(QPointF(RULER_PX, y), QPointF(RULER_PX - (_TICK_MAJOR if major else _TICK_MINOR), y))
        if major:
            label = format_tick(
                length_to_display(page_mm, canvas._unit),
                length_to_display(step_mm, canvas._unit),
            )
            painter.save()
            painter.translate(_LABEL_EDGE, y - _LABEL_GAP)
            painter.rotate(-90.0)
            painter.drawText(QPointF(0.0, 0.0), label)
            painter.restore()
        page_mm += step_mm
    painter.restore()
