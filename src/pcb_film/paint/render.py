from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QTransform,
)
from gerbonara import MM
from gerbonara.graphic_primitives import ArcPoly, Circle

from pcb_film.paint.outline import Point, offset_outward, outline_loops_local
from pcb_film.io.roles import LayerRole
from pcb_film.settings.theme import FACTORY_BACKDROP
from pcb_film.sheet.stack import FRAME_OUTLINE

if TYPE_CHECKING:
    from pcb_film.sheet.document import FilmDocument
    from pcb_film.io.gerber_load import Bounds, FilmLayer
    from pcb_film.sheet.stack import BoardStack

PAPER_FILL = QColor(255, 255, 255)
PAPER_EDGE = QColor(40, 40, 40)
PAGE_BACKDROP = QColor(FACTORY_BACKDROP)
STACK_HIGHLIGHT = QColor(30, 120, 220)
MARK_COLOR = QColor(0, 0, 0)
NAME_COLOR = QColor(20, 20, 20)
_BLACK = QColor(0, 0, 0)
_WHITE = QColor(255, 255, 255)
_NAME_GAP_MM = 0.6
_NAME_SIDE_MM = 1.5
_CROP_MARK_MM = 3.0
_CROP_GAP_MM = 0.4
_CROP_PEN_MM = 0.25


class _Shape:
    __slots__ = ("dark", "path", "bounds")

    def __init__(self, dark: bool, path: QPainterPath, bounds: QRectF) -> None:
        self.dark = dark
        self.path = path
        self.bounds = bounds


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


def _bounds_key(bounds: Bounds) -> tuple[float, float, float, float]:
    return (
        round(float(bounds[0]), 5),
        round(float(bounds[1]), 5),
        round(float(bounds[2]), 5),
        round(float(bounds[3]), 5),
    )


def _primitive_local_bounds(primitive, bounds: Bounds) -> QRectF | None:
    box = primitive.bounding_box()
    if not box:
        return None

    (x0, y0), (x1, y1) = box
    if x0 is None or y0 is None or x1 is None or y1 is None:
        return None

    left = float(min(x0, x1)) - bounds[0]
    right = float(max(x0, x1)) - bounds[0]
    top = bounds[3] - float(max(y0, y1))
    bottom = bounds[3] - float(min(y0, y1))
    rect = QRectF(left, top, max(0.0, right - left), max(0.0, bottom - top))
    if rect.isEmpty():
        rect = rect.adjusted(-0.01, -0.01, 0.01, 0.01)
    return rect


def layer_shapes(layer: FilmLayer, bounds: Bounds) -> tuple[_Shape, ...]:
    """Flattened shapes in local millimetres. Built once per crop."""
    key = _bounds_key(bounds)
    cached = getattr(layer, "_shapes", None)
    if cached is not None and cached[0] == key:
        return cached[1]

    shapes: list[_Shape] = []
    for primitive in layer_primitives(layer):
        path = primitive_path(primitive, bounds)
        if path.isEmpty():
            continue

        rect = _primitive_local_bounds(primitive, bounds)
        if rect is None:
            rect = path.boundingRect()
        shapes.append(_Shape(bool(primitive.polarity_dark), path, rect))
    result = tuple(shapes)
    layer._shapes = (key, result)
    return result


def stack_artwork_signature(stack: BoardStack) -> tuple:
    """Identity of the painted copper. Placement and zoom are not part of it."""
    return (
        tuple(
            (layer.id, layer.visible, layer.invert, layer.role is LayerRole.DRILL)
            for layer in stack.layers
        ),
        _bounds_key(stack.crop_bounds_mm()),
    )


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
    width, height = stack.size_mm()
    if width <= 0 or height <= 0:
        return QRectF()

    left, top, right, bottom = 0.0, 0.0, width, height
    if stack.show_frame:
        pen = max(0.05, stack.frame_width_mm)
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


def paint_layer(
    painter: QPainter,
    layer: FilmLayer,
    bounds: Bounds,
    rect: QRectF,
    *,
    cull: QRectF | None = None,
) -> None:
    # Draw Gerber primitives ourselves. QSvgRenderer drops clear (white) fills
    # when the target is a PDF, which turns pours into solid blobs.
    painter.save()
    painter.translate(rect.left(), rect.top())
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
    # Each primitive is painted on its own. Folding them into one winding-fill
    # path turns a square pad inside a pour into a hole; a circle often winds
    # the same way as the pour and stays solid.
    shapes = layer_shapes(layer, bounds)
    if cull is not None:
        hit = cull.adjusted(-0.05, -0.05, 0.05, 0.05)
        shapes = tuple(shape for shape in shapes if shape.bounds.intersects(hit))
    for shape in shapes:
        dark = shape.dark ^ layer.invert
        painter.setBrush(_BLACK if dark else _WHITE)
        painter.drawPath(shape.path)
    painter.restore()


def paint_stack_artwork_local(painter: QPainter, stack: BoardStack, cull: QRectF | None = None) -> None:
    width, height = stack.size_mm()
    if width <= 0 or height <= 0:
        return

    bounds = stack.crop_bounds_mm()
    local_rect = QRectF(0.0, 0.0, width, height)
    painter.save()
    painter.setClipRect(local_rect if cull is None else cull, Qt.ClipOperation.IntersectClip)
    # Later files paint over earlier ones. Invert flips that file only.
    # A drill file does not flood the page when inverted; only its holes flip.
    for layer in stack.layers:
        if layer.visible and layer.invert and layer.role is not LayerRole.DRILL:
            painter.fillRect(local_rect, _BLACK)
            break
    for layer in stack.layers:
        if not layer.visible:
            continue

        paint_layer(painter, layer, bounds, local_rect, cull=cull)
    painter.restore()


def paint_stack_artwork(painter: QPainter, stack: BoardStack) -> None:
    width, height = stack.size_mm()
    if width <= 0 or height <= 0:
        return

    painter.save()
    painter.setTransform(stack_page_transform(stack), True)
    paint_stack_artwork_local(painter, stack)
    painter.restore()


def rasterize_stack_artwork(stack: BoardStack, region: QRectF, pixels_per_mm: float) -> QImage:
    """Paint one stack's artwork into an image. `region` is in local millimetres."""
    width = max(region.width(), 0.0)
    height = max(region.height(), 0.0)
    if width <= 0.0 or height <= 0.0 or pixels_per_mm <= 0.0:
        image = QImage(1, 1, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        return image

    pixel_w = max(1, int(math.ceil(width * pixels_per_mm - 1e-9)))
    pixel_h = max(1, int(math.ceil(height * pixels_per_mm - 1e-9)))
    image = QImage(pixel_w, pixel_h, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    board_w, board_h = stack.size_mm()
    full = (
        region.left() <= 1e-4
        and region.top() <= 1e-4
        and region.right() >= board_w - 1e-4
        and region.bottom() >= board_h - 1e-4
    )
    painter = QPainter(image)

    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.scale(pixel_w / width, pixel_h / height)
        painter.translate(-region.left(), -region.top())
        paint_stack_artwork_local(painter, stack, None if full else region)
    finally:
        painter.end()
    return image


def paint_stack_overlays(painter: QPainter, stack: BoardStack) -> None:
    width, height = stack.size_mm()
    if width <= 0 or height <= 0:
        return

    painter.save()
    painter.setTransform(stack_page_transform(stack), True)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    if stack.show_frame:
        loops = outline_loops_local(stack) if stack.frame_shape == FRAME_OUTLINE else ()
        if loops:
            _paint_outline_frame(painter, loops, stack.frame_width_mm)
        else:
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
    painter.restore()
    if stack.show_name and stack.name:
        # Mirror flips the artwork. The title stays on the left and still reads left to right.
        painter.save()
        painter.setTransform(stack_page_transform(stack, mirror=False), True)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        _draw_stack_name(painter, stack.name, width, above_mm=_name_clearance_mm(stack))
        painter.restore()


# The hairline repaints the sheet on every mouse move. The band depends only on
# the loop and the width, so the path built for one of those stays for the next.
_FRAME_BANDS: dict[int, tuple[tuple[Point, ...], float, QPainterPath]] = {}


def outline_frame_path(loops: Sequence[Sequence[Point]], width_mm: float) -> QPainterPath:
    """Filled band of ``width_mm`` outside each loop. The inner edge is the loop."""
    pen = max(0.05, width_mm)
    result = QPainterPath()
    result.setFillRule(Qt.FillRule.OddEvenFill)
    for loop in loops:
        if len(loop) < 3:
            continue

        result.addPath(_frame_band(loop, pen))
    return result


def _frame_band(loop: Sequence[Point], width_mm: float) -> QPainterPath:
    found = _FRAME_BANDS.get(id(loop))
    if found is not None and found[0] is loop and found[1] == width_mm:
        return found[2]

    outer = offset_outward(loop, width_mm)
    path = QPainterPath()
    if len(outer) >= 3:
        # A wide frame crosses itself at a tight notch or fillet. Winding keeps
        # that overlap solid; odd-even would leave a white gap. Subtracting the
        # board clears any part of the crossing that landed on copper.
        cover = QPainterPath()
        cover.setFillRule(Qt.FillRule.WindingFill)
        cover.moveTo(outer[0][0], outer[0][1])
        for x, y in outer[1:]:
            cover.lineTo(x, y)
        cover.closeSubpath()
        board = QPainterPath()
        board.moveTo(loop[0][0], loop[0][1])
        for x, y in loop[1:]:
            board.lineTo(x, y)
        board.closeSubpath()
        path = cover.subtracted(board)
    if len(_FRAME_BANDS) > 128:
        _FRAME_BANDS.clear()
    _FRAME_BANDS[id(loop)] = (loop, width_mm, path)
    return path


def _paint_outline_frame(painter: QPainter, loops: Sequence[Sequence[Point]], width_mm: float) -> None:
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(MARK_COLOR)
    # Each loop is its own fill. One combined odd-even path would knock a hole
    # where two frames cross.
    for loop in loops:
        painter.drawPath(outline_frame_path((loop,), width_mm))


def _name_clearance_mm(stack: BoardStack) -> float:
    """How far the name must sit above the board so it clears the frame.

    Crop marks do not add to this. Two boards at the same height then share a name line
    whether or not the marks are on.
    """
    if stack.show_frame:
        return stack.frame_width_mm

    return 0.0


def _draw_crop_marks(painter: QPainter, width: float, height: float) -> None:
    mark = _CROP_MARK_MM
    gap = _CROP_GAP_MM
    pen = QPen(MARK_COLOR)
    pen.setWidthF(_CROP_PEN_MM)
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


def name_band_mm(width_mm: float, *, above_mm: float = 0.0) -> QRectF | None:
    """Label band above the board, in local millimetres. None when the board is too narrow."""
    if width_mm < 6.0:
        return None

    band = min(3.0, max(1.8, width_mm * 0.08))
    side = min(_NAME_SIDE_MM, max(0.4, (width_mm - 3.0) / 2.0))
    # above_mm clears the frame. Crop marks do not add to it. The gap keeps the title off that line.
    bottom = -(above_mm + _NAME_GAP_MM)
    return QRectF(side, bottom - band, width_mm - 2.0 * side, band)


def _draw_stack_name(painter: QPainter, name: str, width: float, *, above_mm: float = 0.0) -> None:
    band = name_band_mm(width, above_mm=above_mm)
    if band is None:
        return

    # Outlines in millimetres. PDF text-to-path under a scaled painter blows
    # the glyphs up into page-sized filled shapes. Segoe UI is the Windows
    # face; the others are scalable faces for Linux, where a bitmap fallback
    # would change size with the painter's zoom.
    font = QFont()
    font.setFamilies(["Segoe UI", "DejaVu Sans", "Liberation Sans"])
    font.setStyleStrategy(QFont.StyleStrategy.PreferOutline)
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


def paint_selection(painter: QPainter, stack: BoardStack, *, primary: bool = False) -> None:
    polygon = stack_page_polygon(stack)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(STACK_HIGHLIGHT)
    # A millimetre width grows with the view zoom. A cosmetic pen stays one pixel.
    pen.setCosmetic(True)
    pen.setWidthF(1.5 if primary else 1.0)
    # One stack keeps the dashed outline. In a group the primary is solid so the
    # inspector's stack is the one you can pick out.
    pen.setStyle(Qt.PenStyle.SolidLine if primary else Qt.PenStyle.DashLine)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPolygon(polygon)
    painter.restore()


def paint_paper(
    painter: QPainter,
    document: FilmDocument,
    *,
    highlight_id: str | None,
    highlight_ids: Sequence[str] | None = None,
    paint_artwork: Callable[[QPainter, BoardStack], None] = paint_stack_artwork,
    stacks: Sequence[BoardStack] | None = None,
    include_paper: bool = True,
) -> None:
    if include_paper:
        width, height = document.page.size_mm()
        paper = QRectF(0.0, 0.0, width, height)
        painter.fillRect(paper, PAPER_FILL)
        pen = QPen(PAPER_EDGE)
        pen.setWidthF(0.2)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(paper)

    for stack in document.stacks if stacks is None else stacks:
        if not stack.visible:
            continue

        paint_artwork(painter, stack)
        paint_stack_overlays(painter, stack)
    ids = list(highlight_ids) if highlight_ids is not None else ([highlight_id] if highlight_id else [])
    grouped = len(ids) > 1
    for stack_id in ids:
        selected = document.stack_by_id(stack_id)
        if selected is not None:
            paint_selection(painter, selected, primary=grouped and stack_id == highlight_id)


def paint_document(
    painter: QPainter,
    document: FilmDocument,
    *,
    highlight_id: str | None,
    include_backdrop: bool = False,
    highlight_ids: Sequence[str] | None = None,
    paint_artwork: Callable[[QPainter, BoardStack], None] = paint_stack_artwork,
    stacks: Sequence[BoardStack] | None = None,
    include_paper: bool = True,
    clip: QRectF | None = None,
) -> None:
    if include_backdrop:
        painter.fillRect(painter.viewport(), PAGE_BACKDROP)
    painter.save()
    if clip is None:
        clip = QRectF(0.0, 0.0, document.page.width_mm, document.page.height_mm)
    painter.setClipRect(clip)
    paint_paper(
        painter,
        document,
        highlight_id=highlight_id,
        highlight_ids=highlight_ids,
        paint_artwork=paint_artwork,
        stacks=stacks,
        include_paper=include_paper,
    )
    painter.restore()
