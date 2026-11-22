from __future__ import annotations

import math

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QImage,
    QMouseEvent,
    QPainter,
    QPalette,
    QPen,
    QPixmap,
    QPolygonF,
    QTransform,
    QWheelEvent,
)
from PySide6.QtWidgets import QWidget

from pcb_film.geom.align import GapGuide, SnapPull, Span, locked_delta, snap_move
from pcb_film.sheet.document import FilmDocument
from pcb_film.sheet.page import MM_PER_INCH, length_to_display
from pcb_film.paint.render import (
    PAGE_BACKDROP,
    STACK_HIGHLIGHT,
    paint_document,
    paint_stack_artwork,
    rasterize_stack_artwork,
    stack_artwork_signature,
    stack_contains_page_point,
    stack_intersects_page_rect,
    stack_page_polygon,
    stack_page_transform,
)
from pcb_film.geom.rotate import (
    arrow_turn,
    corner_outward,
    group_center,
    orbit_point,
    outside_corner,
    pointer_sweep,
    rotation_delta,
)
from pcb_film.geom.rulers import RULER_PX, format_tick, is_major, minor_step
from pcb_film.sheet.stack import BoardStack

# Keep each cached image inside a size the raster engine can blit comfortably.
_MAX_SIDE = 4096
_REFINE_MS = 90
_SHARP = 0.98
# 1.0 is life size: one millimetre on the screen is one millimetre on the sheet.
# The wheel can go out to 20% and in to 3000% of that, whatever the paper size.
ZOOM_MIN = 0.2
ZOOM_MAX = 30.0
# A smaller move is a click. Past this, a drag moves the stacks or draws a box.
_CLICK_SLOP_PX = 4
# The magnet is a screen distance, so zooming in makes it tighter in millimetres.
_SNAP_PX = 6.0
# Just outside a selected corner. The interior of the board stays a move.
_ROTATE_PX = 12.0
_ROTATE_CURSORS: dict[tuple[float, int], QCursor] = {}
_GUIDE = QColor(224, 48, 160)
_POINTER = QColor(196, 40, 40)
# Ticks stay in proportion with the 18px bar. The face is the middle of the
# 8px size that shrank with the bar and the 11px size that was too large.
_RULER_FONT_PX = 10
_TICK_MAJOR = RULER_PX * 14.0 / 24.0
_TICK_MINOR = RULER_PX * 7.0 / 24.0
_LABEL_EDGE = 9.0
_LABEL_GAP = 2.0


# A quarter-turn. Qt measures the arc counter-clockwise from the right.
# The head stays at the same place as the longer arrow; only the tail is shorter.
_ROTATE_ARC_START = 230.0
_ROTATE_ARC_SPAN = 90.0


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


def _rotate_cursor(pixel_ratio: float = 1.0, turn_deg: float = 0.0) -> QCursor:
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


class _Raster:
    """Screen copy of one stack's artwork, in local millimetres."""

    __slots__ = (
        "signature",
        "for_ppm",
        "ppm",
        "origin_x",
        "origin_y",
        "width_mm",
        "height_mm",
        "image",
    )

    def __init__(
        self,
        signature: tuple,
        for_ppm: float,
        ppm: float,
        origin_x: float,
        origin_y: float,
        width_mm: float,
        height_mm: float,
        image: QImage,
    ) -> None:
        self.signature = signature
        self.for_ppm = for_ppm
        self.ppm = ppm
        self.origin_x = origin_x
        self.origin_y = origin_y
        self.width_mm = width_mm
        self.height_mm = height_mm
        self.image = image

    def covers(self, visible: QRectF) -> bool:
        rect = QRectF(self.origin_x, self.origin_y, self.width_mm, self.height_mm)
        rect.adjust(-0.05, -0.05, 0.05, 0.05)
        return rect.contains(visible)

    def sharp_enough(self, desired_ppm: float) -> bool:
        return self.for_ppm >= desired_ppm * _SHARP


class PaperCanvas(QWidget):
    stack_picked = Signal(str)
    stack_menu_requested = Signal(str, QPoint)

    def __init__(self, document: FilmDocument, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.document = document
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._open_stack_menu)
        self._unit = "mm"
        self._backdrop = QColor(PAGE_BACKDROP)
        self._zoom = 1.0
        # Until the wheel is used, the sheet is fitted in the window.
        self._fitted = True
        self._pan = QPointF(24.0, 24.0)
        self._drag_armed = False
        self._drag_noted = False
        self._drag_origin = QPoint()
        self._drag_starts: dict[str, QPointF] = {}
        self._rotate_armed = False
        self._rotate_noted = False
        self._rotate_stack_id: str | None = None
        self._rotate_corner = 0
        self._rotate_center = QPointF()
        self._rotate_start_mm = QPointF()
        self._rotate_last_mm = QPointF()
        self._rotate_sweep = 0.0
        self._rotate_starts: dict[str, tuple[float, float, float]] = {}
        self._press_stack: BoardStack | None = None
        # A click on one of several selected stacks selects only that one,
        # unless the pointer actually moves, in which case the group moves.
        self._collapse_on_release = False
        self._marquee = False
        self._marquee_moved = False
        self._marquee_additive = False
        self._marquee_origin = QPointF()
        self._marquee_current = QPointF()
        self._marquee_base: list[str] = []
        self._panning = False
        self._pan_origin = QPoint()
        self._pan_start = QPointF()
        self._pointer: QPoint | None = None
        self._guide_x: float | None = None
        self._guide_y: float | None = None
        self._gap_guides: list[GapGuide] = []
        self._rasters: dict[str, _Raster] = {}
        self._rebuild = False
        self._refine_now = False
        self._refine = QTimer(self)
        self._refine.setSingleShot(True)
        self._refine.timeout.connect(self._refine_timeout)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setMinimumSize(360, 360)
        # paintEvent fills every pixel itself.
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.document.changed.connect(self._on_document_changed)
        self.document.selection_changed.connect(self._on_document_changed)

    def _refine_timeout(self) -> None:
        self._refine_now = True
        self.update()

    def _life_pixels_per_mm(self) -> float:
        """Logical pixels for one real millimetre on this screen."""
        screen = self.screen()
        dpi = 96.0
        if screen is not None:
            dpi = screen.physicalDotsPerInch()
            if dpi < 10:
                dpi = screen.logicalDotsPerInch()
        logical_dpi = dpi / max(self.devicePixelRatioF(), 1.0)
        return max(0.5, logical_dpi / 25.4)

    def set_display_unit(self, unit: str) -> None:
        self._unit = unit

    def set_backdrop(self, color: QColor) -> None:
        """The on-screen margin around the sheet. Print and PDF do not use it."""
        self._backdrop = QColor(color)
        self._backdrop.setAlpha(255)
        self.update()

    def changeEvent(self, event) -> None:  # noqa: ANN001, N802
        super().changeEvent(event)
        # Rulers read the theme from the palette, so a settings change has to redraw them.
        if event.type() == QEvent.Type.PaletteChange:
            self.update()
        self.update()

    def _page_fit_pixels_per_mm(self) -> float:
        width, height = self.document.page.size_mm()
        margin = 48.0
        # The rulers stay pinned, so the sheet fits in what is left beside them.
        avail_w = max(1.0, self.width() - RULER_PX - margin)
        avail_h = max(1.0, self.height() - RULER_PX - margin)
        return min(avail_w / width, avail_h / height)

    def _fit_zoom(self) -> float:
        return self._page_fit_pixels_per_mm() / self._life_pixels_per_mm()

    def _clamp_zoom(self, zoom: float) -> float:
        # Always allow the whole sheet on screen, and a little further out.
        lower = min(ZOOM_MIN, self._fit_zoom() * ZOOM_MIN)
        return min(ZOOM_MAX, max(lower, zoom))

    def _apply_fitted_zoom(self) -> None:
        if not self._fitted:
            return
        self._zoom = self._clamp_zoom(self._fit_zoom())
        self._pan = QPointF(24.0, 24.0)

    def fit_sheet(self) -> None:
        """Show the whole page again. A new or opened sheet has its own view."""
        self._fitted = True
        self._apply_fitted_zoom()
        self.update()

    def capture_view(self) -> tuple[bool, float, float, float]:
        return (self._fitted, self._zoom, self._pan.x(), self._pan.y())

    def apply_view(self, fitted: bool, zoom: float, pan_x: float, pan_y: float) -> None:
        self._fitted = fitted
        self._zoom = zoom
        self._pan = QPointF(pan_x, pan_y)
        if fitted:
            self._apply_fitted_zoom()
        self.update()

    def set_document(self, document: FilmDocument) -> None:
        if document is not self.document:
            self.document.changed.disconnect(self._on_document_changed)
            self.document.selection_changed.disconnect(self._on_document_changed)
            self.document = document
            self.document.changed.connect(self._on_document_changed)
            self.document.selection_changed.connect(self._on_document_changed)
        self._refine.stop()
        self._rasters.clear()
        self._drag_armed = False
        self._drag_noted = False
        self._press_stack = None
        self._collapse_on_release = False
        self._rotate_armed = False
        self._rotate_noted = False
        self._rotate_stack_id = None
        self._marquee = False
        self._panning = False
        self._guide_x = None
        self._guide_y = None
        self._gap_guides = []
        self.unsetCursor()
        self.update()

    def _on_document_changed(self) -> None:
        self.update()

    def _set_zoom(self, zoom: float, anchor_px: QPointF, anchor_mm: QPointF) -> None:
        self._zoom = self._clamp_zoom(zoom)
        mapped = self.view_transform().map(anchor_mm)
        self._pan += anchor_px - mapped
        self.update()

    def view_transform(self) -> QTransform:
        pixels_per_mm = self._life_pixels_per_mm() * self._zoom
        transform = QTransform()
        # Pan is the gray margin. The ruler thickness is added here so a saved
        # view does not change when the bars are on screen.
        transform.translate(self._pan.x() + RULER_PX, self._pan.y() + RULER_PX)
        transform.scale(pixels_per_mm, pixels_per_mm)
        return transform

    def mm_from_widget(self, pos: QPoint) -> QPointF:
        inverted, ok = self.view_transform().inverted()
        if not ok:
            return QPointF()
        return inverted.map(QPointF(pos))

    def _pixels_per_mm(self) -> float:
        # Physical pixels, so a HiDPI screen does not upscale a soft image.
        return max(0.05, self._life_pixels_per_mm() * self._zoom * max(1.0, self.devicePixelRatioF()))

    def _visible_local_rect(self, stack: BoardStack) -> QRectF:
        width, height = stack.size_mm()
        board = QRectF(0.0, 0.0, width, height)
        if self.width() <= 1 or self.height() <= 1:
            return board
        # Painter applies the stack transform and then the view. Match that.
        combined = stack_page_transform(stack) * self.view_transform()
        inverse, ok = combined.inverted()
        if not ok:
            return board
        local = inverse.map(QPolygonF(QRectF(self.rect()))).boundingRect()
        return board.intersected(local)

    def _plan_region(self, stack: BoardStack, visible: QRectF, desired: float) -> tuple[QRectF, float]:
        width, height = stack.size_mm()
        board = QRectF(0.0, 0.0, width, height)
        if width * desired <= _MAX_SIDE and height * desired <= _MAX_SIDE:
            return board, desired
        max_w = _MAX_SIDE / desired
        max_h = _MAX_SIDE / desired
        if visible.width() > max_w or visible.height() > max_h:
            ppm = min(
                desired,
                _MAX_SIDE / max(visible.width(), 1e-6),
                _MAX_SIDE / max(visible.height(), 1e-6),
            )
            return visible.intersected(board), ppm
        margin_x = min(max(0.0, (max_w - visible.width()) / 2.0), max(visible.width() * 0.85, 1.0))
        margin_y = min(max(0.0, (max_h - visible.height()) / 2.0), max(visible.height() * 0.85, 1.0))
        region = visible.adjusted(-margin_x, -margin_y, margin_x, margin_y).intersected(board)
        if region.width() < 1e-4 or region.height() < 1e-4:
            region = visible
        return region, desired

    def _forget_removed_stacks(self) -> None:
        live = {stack.id for stack in self.document.stacks}
        for stack_id in list(self._rasters):
            if stack_id not in live:
                del self._rasters[stack_id]

    def _ensure_raster(self, stack: BoardStack, visible: QRectF) -> _Raster | None:
        if visible.isEmpty():
            return None
        signature = stack_artwork_signature(stack)
        desired = self._pixels_per_mm()
        entry = self._rasters.get(stack.id)
        if (
            entry is not None
            and entry.signature == signature
            and entry.covers(visible)
            and entry.sharp_enough(desired)
        ):
            return entry
        # Zoom can scale the previous image for a moment. Panning off it, or
        # editing the film, has to draw again immediately or a strip goes blank.
        if (
            entry is not None
            and entry.signature == signature
            and entry.covers(visible)
            and not self._rebuild
        ):
            self._refine.start(_REFINE_MS)
            return entry
        region, ppm = self._plan_region(stack, visible, desired)
        if region.width() <= 0.0 or region.height() <= 0.0 or ppm <= 0.0:
            return None
        image = rasterize_stack_artwork(stack, region, ppm)
        raster = _Raster(
            signature,
            desired,
            image.width() / region.width(),
            region.left(),
            region.top(),
            region.width(),
            region.height(),
            image,
        )
        self._rasters[stack.id] = raster
        return raster

    def _paint_cached_artwork(self, painter: QPainter, stack: BoardStack) -> None:
        width, height = stack.size_mm()
        if width <= 0.0 or height <= 0.0:
            return
        visible = self._visible_local_rect(stack)
        if visible.isEmpty():
            return
        raster = self._ensure_raster(stack, visible)
        if raster is None or raster.image.isNull():
            paint_stack_artwork(painter, stack)
            return
        painter.save()
        painter.setTransform(stack_page_transform(stack), True)
        desired = self._pixels_per_mm()
        turned = abs(stack.rotation_deg % 90.0) > 0.05
        soft = turned or abs(raster.ppm - desired) / desired > 0.08
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, soft)
        target = QRectF(raster.origin_x, raster.origin_y, raster.width_mm, raster.height_mm)
        painter.drawImage(target, raster.image)
        painter.restore()

    def paintEvent(self, event) -> None:  # noqa: ANN001
        del event
        self._apply_fitted_zoom()
        self._rebuild = self._refine_now
        self._refine_now = False
        self._forget_removed_stacks()
        painter = QPainter(self)
        painter.fillRect(self.rect(), self._backdrop)
        content = QRectF(RULER_PX, RULER_PX, max(0.0, self.width() - RULER_PX), max(0.0, self.height() - RULER_PX))
        painter.save()
        painter.setClipRect(content)
        painter.setTransform(self.view_transform())
        paint_document(
            painter,
            self.document,
            highlight_id=self.document.selected_stack_id,
            highlight_ids=self.document.selected_stack_ids,
            include_backdrop=False,
            paint_artwork=self._paint_cached_artwork,
        )
        self._paint_marquee(painter)
        self._paint_guides(painter)
        painter.restore()
        self._paint_rotation_arc(painter)
        self._paint_rulers(painter)
        painter.end()
        self._rebuild = False

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if delta == 0:
            return
        factor = 1.1 if delta > 0 else 1 / 1.1
        cursor = QPointF(event.position())
        mm = self.mm_from_widget(event.position().toPoint())
        self._fitted = False
        self._set_zoom(self._zoom * factor, cursor, mm)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.MiddleButton:
            self._fitted = False
            self._panning = True
            self._pan_origin = event.position().toPoint()
            self._pan_start = QPointF(self._pan)
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self._hover_cursor(event.position().toPoint())
        mm = self.mm_from_widget(event.position().toPoint())
        corner = self._rotation_corner(mm)
        if corner is not None:
            self._arm_rotate(corner[0], corner[1], mm, event.position().toPoint())
            return
        hit = self._hit_stack(mm)
        ctrl, shift = self._click_modifiers(event)
        if hit is None:
            self._begin_marquee(mm, event.position().toPoint(), additive=ctrl or shift)
            return
        self._marquee = False
        layer_id = hit.layers[0].id if hit.layers else None
        if ctrl:
            self.document.toggle_stack(hit.id, layer_id)
            if hit.id not in self.document.selected_stack_ids:
                self._drag_armed = False
                self._collapse_on_release = False
                self._press_stack = None
                return
            self.stack_picked.emit(hit.id)
            self._arm_move(hit, event.position().toPoint(), collapse=False)
            return
        if shift:
            self.document.add_stack_to_selection(hit.id, layer_id)
            self.stack_picked.emit(hit.id)
            self._arm_move(hit, event.position().toPoint(), collapse=False)
            return
        grouped = hit.id in self.document.selected_stack_ids and len(self.document.selected_stack_ids) > 1
        if grouped:
            self._arm_move(hit, event.position().toPoint(), collapse=True)
            return
        self.document.select(hit.id, layer_id)
        self.stack_picked.emit(hit.id)
        self._arm_move(hit, event.position().toPoint(), collapse=False)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        self._pointer = event.position().toPoint()
        if self._panning:
            delta = event.position().toPoint() - self._pan_origin
            self._pan = self._pan_start + QPointF(delta)
            self.update()
            return
        if self._rotate_armed:
            self._drag_rotation(event)
            return
        if self._marquee:
            self._marquee_current = self.mm_from_widget(event.position().toPoint())
            moved = (event.position().toPoint() - self._drag_origin).manhattanLength() >= _CLICK_SLOP_PX
            if moved:
                self._marquee_moved = True
                self._apply_marquee(keep_anchor=True)
            self.update()
            return
        if not self._drag_armed:
            self._hover_cursor(self._pointer)
            self.update()
            return
        delta_px = event.position().toPoint() - self._drag_origin
        if not self._drag_noted and delta_px.manhattanLength() < _CLICK_SLOP_PX:
            self.update()
            return
        if not self._drag_noted:
            self.document.remember(coalesce_placement=True)
            self._drag_noted = True
            self._collapse_on_release = False
        scale = self._life_pixels_per_mm() * self._zoom
        shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        dx, dy = locked_delta(delta_px.x() / scale, delta_px.y() / scale, shift=shift)
        for stack in self.document.stacks:
            start = self._drag_starts.get(stack.id)
            if start is None:
                continue
            stack.x_mm = start.x() + dx
            stack.y_mm = start.y() + dy
        self._guide_x = None
        self._guide_y = None
        self._gap_guides = []
        if not (event.modifiers() & Qt.KeyboardModifier.ControlModifier):
            self._snap_drag(
                _SNAP_PX / scale,
                lock_x=shift and dx == 0.0,
                lock_y=shift and dy == 0.0,
            )
        self.document.notify_changed()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.MiddleButton:
            self._panning = False
            self._hover_cursor(event.position().toPoint())
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self._rotate_armed:
            self._rotate_armed = False
            self._rotate_noted = False
            self._hover_cursor(event.position().toPoint())
            self.update()
            return
        if self._marquee:
            if self._marquee_moved:
                self._apply_marquee(keep_anchor=self._marquee_additive)
            elif not self._marquee_additive:
                self.document.select(None, None)
            self._marquee = False
            self._marquee_moved = False
            self.update()
        elif self._collapse_on_release and not self._drag_noted and self._press_stack is not None:
            hit = self._press_stack
            layer_id = hit.layers[0].id if hit.layers else None
            self.document.select(hit.id, layer_id)
            self.stack_picked.emit(hit.id)
        self._drag_armed = False
        self._press_stack = None
        self._collapse_on_release = False
        self._drag_starts = {}
        self._guide_x = None
        self._guide_y = None
        self._gap_guides = []
        self._hover_cursor(event.position().toPoint())
        self.update()

    def leaveEvent(self, event) -> None:  # noqa: ANN001, N802
        self._pointer = None
        if not self._panning and not self._rotate_armed:
            self.unsetCursor()
        self.update()
        super().leaveEvent(event)

    def _hover_cursor(self, pos: QPoint) -> None:
        """A corner of a selected stack offers a turn. The board itself still moves."""
        if self._panning or self._rotate_armed:
            return
        found = self._rotation_corner(self.mm_from_widget(pos))
        if found is not None:
            stack, index = found
            self.setCursor(_rotate_cursor(self.devicePixelRatioF(), self._corner_turn(stack, index)))
            return
        if self._hit_stack(self.mm_from_widget(pos)) is not None:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.unsetCursor()

    def _click_modifiers(self, event: QMouseEvent) -> tuple[bool, bool]:
        flags = event.modifiers()
        return (
            bool(flags & Qt.KeyboardModifier.ControlModifier),
            bool(flags & Qt.KeyboardModifier.ShiftModifier),
        )

    def _rotation_corner(self, mm: QPointF) -> tuple[BoardStack, int] | None:
        """The selected corner under the pointer, when the pointer is outside every board."""
        selected = self.document.selected_stacks()
        if not selected:
            return None
        for stack in self.document.stacks:
            if stack_page_polygon(stack).containsPoint(mm, Qt.FillRule.OddEvenFill):
                return None
        scale = self._life_pixels_per_mm() * self._zoom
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

    def _arm_rotate(self, stack: BoardStack, corner: int, mm: QPointF, pos: QPoint) -> None:
        selected = self.document.selected_stacks()
        self._rotate_armed = True
        self._rotate_noted = False
        self._rotate_stack_id = stack.id
        self._rotate_corner = corner
        # One pivot for the whole selection. A single board's box center is its own center.
        self._rotate_center = group_center(tuple(stack_page_polygon(item) for item in selected))
        self._rotate_start_mm = QPointF(mm)
        self._rotate_last_mm = QPointF(mm)
        self._rotate_sweep = 0.0
        self._rotate_starts = {item.id: (item.x_mm, item.y_mm, item.rotation_deg) for item in selected}
        self._drag_origin = pos
        self._drag_armed = False
        self._show_rotate_cursor()
        self.update()

    def _drag_rotation(self, event: QMouseEvent) -> None:
        delta_px = event.position().toPoint() - self._drag_origin
        current = self.mm_from_widget(event.position().toPoint())
        if not self._rotate_noted:
            if delta_px.manhattanLength() < _CLICK_SLOP_PX:
                self.update()
                return
            # One checkpoint for the gesture, the same as a move.
            self.document.remember(coalesce_placement=True)
            self._rotate_noted = True
            self._rotate_last_mm = QPointF(self._rotate_start_mm)
            self._rotate_sweep = 0.0
        self._rotate_sweep += pointer_sweep(self._rotate_center, self._rotate_last_mm, current)
        self._rotate_last_mm = current
        grabbed = self._rotate_starts.get(self._rotate_stack_id or "")
        grabbed_rotation = 0.0 if grabbed is None else grabbed[2]
        shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        delta = rotation_delta(grabbed_rotation, self._rotate_sweep, snap=shift)
        for stack in self.document.stacks:
            start = self._rotate_starts.get(stack.id)
            if start is None:
                continue
            x0, y0, rotation0 = start
            width, height = stack.size_mm()
            center = orbit_point(
                QPointF(x0 + width / 2.0, y0 + height / 2.0),
                self._rotate_center,
                delta,
            )
            stack.x_mm = center.x() - width / 2.0
            stack.y_mm = center.y() - height / 2.0
            stack.rotation_deg = rotation0 + delta
        self.document.notify_changed()
        self._show_rotate_cursor()

    def _corner_turn(self, stack: BoardStack, index: int) -> float:
        """Clockwise degrees that put the arc on the open side of this corner."""
        outward_x, outward_y = corner_outward(stack_page_polygon(stack), index)
        return arrow_turn(outward_x, outward_y, _GLYPH_BULGE)

    def _show_rotate_cursor(self) -> None:
        stack = self.document.stack_by_id(self._rotate_stack_id or "")
        if stack is None:
            return
        turn = self._corner_turn(stack, self._rotate_corner)
        self.setCursor(_rotate_cursor(self.devicePixelRatioF(), turn))

    def _arc_corner(self) -> tuple[QPointF, float] | None:
        if self._rotate_armed and self._rotate_stack_id is not None:
            stack = self.document.stack_by_id(self._rotate_stack_id)
            if stack is None:
                return None
            polygon = stack_page_polygon(stack)
            if self._rotate_corner < 0 or self._rotate_corner >= polygon.size():
                return None
            return polygon.at(self._rotate_corner), self._corner_turn(stack, self._rotate_corner)
        if self._pointer is None or self._panning or self._drag_armed or self._marquee:
            return None
        found = self._rotation_corner(self.mm_from_widget(self._pointer))
        if found is None:
            return None
        stack, index = found
        return stack_page_polygon(stack).at(index), self._corner_turn(stack, index)

    def _paint_rotation_arc(self, painter: QPainter) -> None:
        placed = self._arc_corner()
        if placed is None:
            return
        corner, turn = placed
        widget = self.view_transform().map(corner)
        content = QRectF(RULER_PX, RULER_PX, max(0.0, self.width() - RULER_PX), max(0.0, self.height() - RULER_PX))
        painter.save()
        painter.setClipRect(content)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.translate(widget)
        painter.rotate(turn)
        _paint_rotate_glyph(painter, QPointF(0.0, 0.0), 13.0, QColor(255, 255, 255), 3.6)
        _paint_rotate_glyph(painter, QPointF(0.0, 0.0), 13.0, STACK_HIGHLIGHT, 1.8)
        painter.restore()

    def _arm_move(self, stack: BoardStack, pos: QPoint, *, collapse: bool) -> None:
        self._drag_armed = True
        self._drag_noted = False
        self._drag_origin = pos
        self._press_stack = stack
        self._collapse_on_release = collapse
        self._drag_starts = {
            item.id: QPointF(item.x_mm, item.y_mm) for item in self.document.selected_stacks()
        }

    def _begin_marquee(self, origin_mm: QPointF, pos: QPoint, *, additive: bool) -> None:
        self._drag_armed = False
        self._marquee = True
        self._marquee_moved = False
        self._marquee_additive = additive
        self._marquee_origin = origin_mm
        self._marquee_current = origin_mm
        self._drag_origin = pos
        self._marquee_base = list(self.document.selected_stack_ids) if additive else []

    def _apply_marquee(self, *, keep_anchor: bool) -> None:
        rect = QRectF(self._marquee_origin, self._marquee_current).normalized()
        # Hidden stacks stay off the sheet, so a box should not scoop them up.
        hits = [
            stack.id
            for stack in self.document.stacks
            if stack.visible and stack_intersects_page_rect(stack, rect)
        ]
        if self._marquee_additive:
            ids = list(dict.fromkeys([*self._marquee_base, *hits]))
        else:
            ids = hits
        primary = hits[-1] if hits else (ids[-1] if ids else None)
        layer = self.document.selected_layer_id if primary == self.document.selected_stack_id else None
        self.document.select_stacks(ids, primary_id=primary, layer_id=layer, keep_anchor=keep_anchor)

    def _paint_marquee(self, painter: QPainter) -> None:
        if not self._marquee or not self._marquee_moved:
            return
        rect = QRectF(self._marquee_origin, self._marquee_current).normalized()
        painter.save()
        pen = QPen(STACK_HIGHLIGHT)
        pen.setCosmetic(True)
        pen.setWidthF(1.0)
        fill = QColor(STACK_HIGHLIGHT)
        fill.setAlpha(36)
        painter.setPen(pen)
        painter.setBrush(fill)
        painter.drawRect(rect)
        painter.restore()

    def _snap_drag(self, threshold_mm: float, *, lock_x: bool = False, lock_y: bool = False) -> None:
        """Move the selection onto the nearest visible side, center, or repeated gap.

        Hidden stacks are not targets and do not extend the box, but they still ride along.
        A locked axis is the one Shift is holding still.
        """
        moving = [
            stack_page_polygon(stack).boundingRect()
            for stack in self.document.selected_stacks()
            if stack.visible
        ]
        if not moving:
            return
        moving_x = Span(min(rect.left() for rect in moving), max(rect.right() for rect in moving))
        moving_y = Span(min(rect.top() for rect in moving), max(rect.bottom() for rect in moving))
        selected = {stack.id for stack in self.document.selected_stacks()}
        targets_x: list[Span] = []
        targets_y: list[Span] = []
        stationary: list[tuple[Span, Span]] = []
        for stack in self.document.stacks:
            if not stack.visible or stack.id in selected:
                continue
            rect = stack_page_polygon(stack).boundingRect()
            span_x = Span(rect.left(), rect.right())
            span_y = Span(rect.top(), rect.bottom())
            targets_x.append(span_x)
            targets_y.append(span_y)
            stationary.append((span_x, span_y))
        width, height = self.document.page.size_mm()
        targets_x.append(Span(0.0, width))
        targets_y.append(Span(0.0, height))
        pull_x = (
            SnapPull(0.0, None)
            if lock_x
            else snap_move(moving_x, moving_y, targets_x, stationary, threshold_mm, horizontal=True)
        )
        pull_y = (
            SnapPull(0.0, None)
            if lock_y
            else snap_move(
                moving_y,
                moving_x,
                targets_y,
                [(span_y, span_x) for span_x, span_y in stationary],
                threshold_mm,
                horizontal=False,
            )
        )
        for stack in self.document.selected_stacks():
            stack.x_mm += pull_x.delta
            stack.y_mm += pull_y.delta
        self._guide_x = pull_x.guide
        self._guide_y = pull_y.guide
        self._gap_guides = [*pull_x.gaps, *pull_y.gaps]

    def _paint_guides(self, painter: QPainter) -> None:
        if self._guide_x is None and self._guide_y is None and not self._gap_guides:
            return
        painter.save()
        pen = QPen(_GUIDE)
        pen.setCosmetic(True)
        pen.setWidthF(1.0)
        painter.setPen(pen)
        if self._guide_x is not None:
            painter.drawLine(QPointF(self._guide_x, -1.0e6), QPointF(self._guide_x, 1.0e6))
        if self._guide_y is not None:
            painter.drawLine(QPointF(-1.0e6, self._guide_y), QPointF(1.0e6, self._guide_y))
        scale = abs(painter.transform().m11())
        cap = 8.0 / scale if scale > 1.0e-6 else 0.0
        for mark in self._gap_guides:
            if mark.horizontal:
                y = mark.cross
                painter.drawLine(QPointF(mark.start, y), QPointF(mark.end, y))
                painter.drawLine(QPointF(mark.start, y - cap), QPointF(mark.start, y + cap))
                painter.drawLine(QPointF(mark.end, y - cap), QPointF(mark.end, y + cap))
            else:
                x = mark.cross
                painter.drawLine(QPointF(x, mark.start), QPointF(x, mark.end))
                painter.drawLine(QPointF(x - cap, mark.start), QPointF(x + cap, mark.start))
                painter.drawLine(QPointF(x - cap, mark.end), QPointF(x + cap, mark.end))
        painter.restore()

    def _paint_rulers(self, painter: QPainter) -> None:
        painter.save()
        fill = self._ruler_fill()
        ink = self._ruler_ink()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        painter.drawRect(QRectF(0.0, 0.0, self.width(), RULER_PX))
        painter.drawRect(QRectF(0.0, 0.0, RULER_PX, self.height()))
        font = painter.font()
        font.setPixelSize(_RULER_FONT_PX)
        painter.setFont(font)
        self._paint_horizontal_ticks(painter, ink)
        self._paint_vertical_ticks(painter, ink)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        painter.drawRect(QRectF(0.0, 0.0, RULER_PX, RULER_PX))
        painter.setPen(ink)
        unit = "in" if self._unit == "in" else "mm"
        painter.drawText(QRectF(0.0, 0.0, RULER_PX, RULER_PX), Qt.AlignmentFlag.AlignCenter, unit)
        if self._pointer is not None:
            pen = QPen(_POINTER)
            pen.setWidthF(1.0)
            painter.setPen(pen)
            painter.drawLine(self._pointer.x(), 0, self._pointer.x(), int(RULER_PX))
            painter.drawLine(0, self._pointer.y(), int(RULER_PX), self._pointer.y())
        edge = QPen(self._ruler_edge())
        edge.setWidthF(1.0)
        painter.setPen(edge)
        # Sit the hairline on the last pixel of the bar, not across the gray margin.
        inner = RULER_PX - 0.5
        painter.drawLine(QPointF(0.0, inner), QPointF(self.width(), inner))
        painter.drawLine(QPointF(inner, 0.0), QPointF(inner, self.height()))
        painter.restore()

    def _tick_step_mm(self) -> float:
        pixels_per_mm = self._life_pixels_per_mm() * self._zoom
        if self._unit == "in":
            return minor_step(pixels_per_mm * MM_PER_INCH, inches=True) * MM_PER_INCH
        return minor_step(pixels_per_mm, inches=False)

    def _ruler_fill(self) -> QColor:
        # The ruler is the strip behind the sheet, a step darker than the panels.
        return self.palette().color(QPalette.ColorRole.Base)

    def _ruler_ink(self) -> QColor:
        return self.palette().color(QPalette.ColorRole.WindowText)

    def _ruler_edge(self) -> QColor:
        return self.palette().color(QPalette.ColorRole.Shadow)

    def _paint_horizontal_ticks(self, painter: QPainter, ink: QColor) -> None:
        step_mm = self._tick_step_mm()
        if step_mm <= 0.0 or self.width() <= RULER_PX:
            return
        left = self.mm_from_widget(QPoint(int(RULER_PX), int(RULER_PX))).x()
        right = self.mm_from_widget(QPoint(self.width(), int(RULER_PX))).x()
        painter.save()
        painter.setClipRect(QRectF(RULER_PX, 0.0, self.width() - RULER_PX, RULER_PX))
        painter.setPen(ink)
        start = math.floor(left / step_mm) * step_mm
        guard = 0
        page_mm = start
        while page_mm <= right + step_mm and guard < 4000:
            guard += 1
            x = self.view_transform().map(QPointF(page_mm, 0.0)).x()
            major = is_major(page_mm, step_mm)
            painter.drawLine(QPointF(x, RULER_PX), QPointF(x, RULER_PX - (_TICK_MAJOR if major else _TICK_MINOR)))
            if major:
                label = format_tick(length_to_display(page_mm, self._unit), length_to_display(step_mm, self._unit))
                painter.drawText(QPointF(x + _LABEL_GAP, _LABEL_EDGE), label)
            page_mm += step_mm
        painter.restore()

    def _paint_vertical_ticks(self, painter: QPainter, ink: QColor) -> None:
        step_mm = self._tick_step_mm()
        if step_mm <= 0.0 or self.height() <= RULER_PX:
            return
        top = self.mm_from_widget(QPoint(int(RULER_PX), int(RULER_PX))).y()
        bottom = self.mm_from_widget(QPoint(int(RULER_PX), self.height())).y()
        painter.save()
        painter.setClipRect(QRectF(0.0, RULER_PX, RULER_PX, self.height() - RULER_PX))
        painter.setPen(ink)
        start = math.floor(top / step_mm) * step_mm
        guard = 0
        page_mm = start
        while page_mm <= bottom + step_mm and guard < 4000:
            guard += 1
            y = self.view_transform().map(QPointF(0.0, page_mm)).y()
            major = is_major(page_mm, step_mm)
            painter.drawLine(QPointF(RULER_PX, y), QPointF(RULER_PX - (_TICK_MAJOR if major else _TICK_MINOR), y))
            if major:
                label = format_tick(length_to_display(page_mm, self._unit), length_to_display(step_mm, self._unit))
                painter.save()
                painter.translate(_LABEL_EDGE, y - _LABEL_GAP)
                painter.rotate(-90.0)
                painter.drawText(QPointF(0.0, 0.0), label)
                painter.restore()
            page_mm += step_mm
        painter.restore()

    def _open_stack_menu(self, pos: QPoint) -> None:
        # The bars are drawn over the page. A click there is the ruler, not a board.
        if pos.x() < RULER_PX or pos.y() < RULER_PX:
            return
        hit = self._hit_stack(self.mm_from_widget(pos))
        if hit is None:
            return
        self.stack_menu_requested.emit(hit.id, self.mapToGlobal(pos))

    def _hit_stack(self, mm: QPointF) -> BoardStack | None:
        for stack in reversed(self.document.stacks):
            if stack_contains_page_point(stack, mm):
                return stack
        return None

    def resizeEvent(self, event) -> None:  # noqa: ANN001
        super().resizeEvent(event)
        self._apply_fitted_zoom()
