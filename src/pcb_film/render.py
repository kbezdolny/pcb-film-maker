from __future__ import annotations

import math
from typing import TYPE_CHECKING

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPolygonF, QTransform
from gerbonara import MM
from gerbonara.graphic_primitives import ArcPoly, Circle

from pcb_film.roles import LayerRole

if TYPE_CHECKING:
    from pcb_film.document import FilmDocument
    from pcb_film.gerber_load import Bounds, FilmLayer
    from pcb_film.stack import BoardStack

PAPER_FILL = QColor(255, 255, 255)
PAPER_EDGE = QColor(40, 40, 40)
PAGE_BACKDROP = QColor(82, 86, 92)
STACK_HIGHLIGHT = QColor(30, 120, 220)
MARK_COLOR = QColor(0, 0, 0)
NAME_COLOR = QColor(20, 20, 20)
_NAME_GAP_MM = 0.6


def layer_primitives(layer: FilmLayer) -> tuple:
    cached = getattr(layer, "_primitives", None)
    if cached is None:
        cached = tuple(
            primitive
            for obj in layer.document.objects
            for primitive in obj.to_primitives(MM)
        )
        layer._primitives = cached
    return cached


def _map_gerber_point(bounds: Bounds, x: float, y: float) -> QPointF:
    """Gerber Y grows upward; the page Y grows downward."""
    return QPointF(x - bounds[0], bounds[3] - y)


def primitive_path(primitive, bounds: Bounds) -> QPainterPath:
    path = QPainterPath()
    if isinstance(primitive, Circle):
        if primitive.r <= 0:
            return path
        path.addEllipse(_map_gerber_point(bounds, primitive.x, primitive.y), primitive.r, primitive.r)
        return path
    polygon = primitive if isinstance(primitive, ArcPoly) else primitive.to_arc_poly()
    outline = polygon.approximate_arcs(max_error=0.01).outline
    if len(outline) < 3:
        return path
    path.moveTo(_map_gerber_point(bounds, outline[0][0], outline[0][1]))
    for x, y in outline[1:]:
        path.lineTo(_map_gerber_point(bounds, x, y))
    path.closeSubpath()
    path.setFillRule(Qt.FillRule.WindingFill)
    return path


def stack_local_size(stack: BoardStack) -> tuple[float, float]:
    return stack.size_mm()


def stack_page_transform(stack: BoardStack) -> QTransform:
    width, height = stack.size_mm()
    transform = QTransform()
    transform.translate(stack.x_mm, stack.y_mm)
    transform.translate(width / 2.0, height / 2.0)
    transform.rotate(stack.rotation_deg)
    if stack.mirror:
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


def paint_layer(painter: QPainter, layer: FilmLayer, bounds: Bounds, rect: QRectF) -> None:
    # Draw Gerber primitives ourselves. QSvgRenderer drops clear (white) fills
    # when the target is a PDF, which turns pours into solid blobs.
    painter.save()
    painter.translate(rect.left(), rect.top())
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
    for primitive in layer_primitives(layer):
        path = primitive_path(primitive, bounds)
        if path.isEmpty():
            continue
        dark = bool(primitive.polarity_dark) ^ layer.invert
        painter.setBrush(QColor(0, 0, 0) if dark else QColor(255, 255, 255))
        painter.drawPath(path)
    painter.restore()


def paint_stack_artwork(painter: QPainter, stack: BoardStack) -> None:
    width, height = stack.size_mm()
    if width <= 0 or height <= 0:
        return
    bounds = stack.crop_bounds_mm()
    local_rect = QRectF(0.0, 0.0, width, height)
    painter.save()
    painter.setTransform(stack_page_transform(stack), True)
    clip = QPainterPath()
    clip.addRect(local_rect)
    painter.setClipPath(clip, Qt.ClipOperation.IntersectClip)
    # Later files paint over earlier ones. Invert flips that file only.
    # A drill file does not flood the page when inverted; only its holes flip.
    for layer in stack.layers:
        if layer.visible and layer.invert and layer.role is not LayerRole.DRILL:
            painter.fillRect(local_rect, Qt.GlobalColor.black)
            break
    for layer in stack.layers:
        if not layer.visible:
            continue
        paint_layer(painter, layer, bounds, local_rect)
    painter.restore()


def paint_stack_overlays(painter: QPainter, stack: BoardStack) -> None:
    width, height = stack.size_mm()
    if width <= 0 or height <= 0:
        return
    painter.save()
    painter.setTransform(stack_page_transform(stack), True)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    if stack.show_frame:
        pen = QPen(MARK_COLOR)
        pen.setWidthF(max(0.05, stack.frame_width_mm))
        pen.setCosmetic(False)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        # Stroke sits outside the artwork so a thick frame does not cover copper.
        half = stack.frame_width_mm / 2.0
        painter.drawRect(QRectF(-half, -half, width + stack.frame_width_mm, height + stack.frame_width_mm))
    if stack.show_crop_marks:
        _draw_crop_marks(painter, width, height)
    if stack.show_name and stack.name:
        _draw_stack_name(painter, stack.name, width)
    painter.restore()


def _draw_crop_marks(painter: QPainter, width: float, height: float) -> None:
    mark = 3.0
    gap = 0.4
    pen = QPen(MARK_COLOR)
    pen.setWidthF(0.25)
    painter.setPen(pen)
    # Four corners, outside the board.
    pairs = [
        (QPointF(-gap, 0.0), QPointF(-gap - mark, 0.0), QPointF(0.0, -gap), QPointF(0.0, -gap - mark)),
        (QPointF(width + gap, 0.0), QPointF(width + gap + mark, 0.0), QPointF(width, -gap), QPointF(width, -gap - mark)),
        (QPointF(-gap, height), QPointF(-gap - mark, height), QPointF(0.0, height + gap), QPointF(0.0, height + gap + mark)),
        (
            QPointF(width + gap, height),
            QPointF(width + gap + mark, height),
            QPointF(width, height + gap),
            QPointF(width, height + gap + mark),
        ),
    ]
    for a, b, c, d in pairs:
        painter.drawLine(a, b)
        painter.drawLine(c, d)


def name_band_mm(width_mm: float) -> QRectF | None:
    """Label band above the board, in local millimetres. None when the board is too narrow."""
    if width_mm < 6.0:
        return None
    band = min(3.0, max(1.8, width_mm * 0.08))
    return QRectF(0.0, -(band + _NAME_GAP_MM), width_mm, band)


def _draw_stack_name(painter: QPainter, name: str, width: float) -> None:
    band = name_band_mm(width)
    if band is None:
        return
    # Outlines in millimetres. PDF text-to-path under a scaled painter blows
    # the glyphs up into page-sized filled shapes.
    font = QFont("Segoe UI")
    font.setPixelSize(64)
    metrics = QFontMetricsF(font)
    text = metrics.elidedText(name, Qt.TextElideMode.ElideRight, band.width() / band.height() * 64 * 0.85)
    glyph = QPainterPath()
    glyph.addText(0, 0, font, text)
    # PDF export breaks cubic glyph outlines. Flatten them to straight segments.
    glyph.setFillRule(Qt.FillRule.OddEvenFill)
    flat = QPainterPath()
    flat.setFillRule(Qt.FillRule.OddEvenFill)
    for polygon in glyph.toSubpathPolygons():
        if polygon.size() < 3:
            continue
        flat.moveTo(polygon[0])
        for index in range(1, polygon.size()):
            flat.lineTo(polygon[index])
        flat.closeSubpath()
    bounds = flat.boundingRect()
    if bounds.isEmpty() or bounds.height() <= 0:
        return
    scale = min(band.height() * 0.72 / bounds.height(), band.width() / max(bounds.width(), 1e-6))
    placed = QTransform()
    placed.translate(band.left(), band.center().y())
    placed.scale(scale, scale)
    placed.translate(-bounds.left(), -bounds.center().y())
    painter.save()
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(NAME_COLOR)
    painter.setClipRect(band, Qt.ClipOperation.IntersectClip)
    painter.drawPath(placed.map(flat))
    painter.restore()


def paint_selection(painter: QPainter, stack: BoardStack) -> None:
    polygon = stack_page_polygon(stack)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(STACK_HIGHLIGHT)
    pen.setWidthF(0.45)
    pen.setStyle(Qt.PenStyle.DashLine)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPolygon(polygon)
    painter.restore()


def paint_paper(painter: QPainter, document: FilmDocument, *, highlight_id: str | None) -> None:
    width, height = document.page.size_mm()
    paper = QRectF(0.0, 0.0, width, height)
    painter.fillRect(paper, PAPER_FILL)
    pen = QPen(PAPER_EDGE)
    pen.setWidthF(0.2)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRect(paper)

    for stack in document.stacks:
        paint_stack_artwork(painter, stack)
        paint_stack_overlays(painter, stack)
    if highlight_id:
        selected = document.stack_by_id(highlight_id)
        if selected is not None:
            paint_selection(painter, selected)


def paint_document(
    painter: QPainter,
    document: FilmDocument,
    *,
    highlight_id: str | None,
    include_backdrop: bool = False,
) -> None:
    if include_backdrop:
        painter.fillRect(painter.viewport(), PAGE_BACKDROP)
    painter.save()
    painter.setClipRect(QRectF(0.0, 0.0, document.page.width_mm, document.page.height_mm))
    paint_paper(painter, document, highlight_id=highlight_id)
    painter.restore()
