from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPainter, QPen, QPolygonF, QTransform, QWheelEvent
from PySide6.QtWidgets import QWidget

from pcb_film.document import FilmDocument
from pcb_film.render import (
    PAGE_BACKDROP,
    STACK_HIGHLIGHT,
    paint_document,
    paint_stack_artwork,
    rasterize_stack_artwork,
    stack_artwork_signature,
    stack_contains_page_point,
    stack_intersects_page_rect,
    stack_page_transform,
)
from pcb_film.stack import BoardStack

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

    def __init__(self, document: FilmDocument, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.document = document
        self._zoom = 1.0
        # Until the wheel is used, the sheet is fitted in the window.
        self._fitted = True
        self._pan = QPointF(24.0, 24.0)
        self._drag_armed = False
        self._drag_noted = False
        self._drag_origin = QPoint()
        self._drag_starts: dict[str, QPointF] = {}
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

    def _page_fit_pixels_per_mm(self) -> float:
        width, height = self.document.page.size_mm()
        margin = 48.0
        avail_w = max(1.0, self.width() - margin)
        avail_h = max(1.0, self.height() - margin)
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
        self._marquee = False
        self._panning = False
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
        transform.translate(self._pan.x(), self._pan.y())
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
        painter.fillRect(self.rect(), PAGE_BACKDROP)
        painter.setTransform(self.view_transform(), False)
        paint_document(
            painter,
            self.document,
            highlight_id=self.document.selected_stack_id,
            highlight_ids=self.document.selected_stack_ids,
            include_backdrop=False,
            paint_artwork=self._paint_cached_artwork,
        )
        self._paint_marquee(painter)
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
        mm = self.mm_from_widget(event.position().toPoint())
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
        if self._panning:
            delta = event.position().toPoint() - self._pan_origin
            self._pan = self._pan_start + QPointF(delta)
            self.update()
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
            return
        delta_px = event.position().toPoint() - self._drag_origin
        if not self._drag_noted and delta_px.manhattanLength() < _CLICK_SLOP_PX:
            return
        if not self._drag_noted:
            self.document.remember(coalesce_placement=True)
            self._drag_noted = True
            self._collapse_on_release = False
        scale = self._life_pixels_per_mm() * self._zoom
        dx = delta_px.x() / scale
        dy = delta_px.y() / scale
        for stack in self.document.stacks:
            start = self._drag_starts.get(stack.id)
            if start is None:
                continue
            stack.x_mm = start.x() + dx
            stack.y_mm = start.y() + dy
        self.document.notify_changed()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.MiddleButton:
            self._panning = False
            self.unsetCursor()
            return
        if event.button() != Qt.MouseButton.LeftButton:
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

    def _click_modifiers(self, event: QMouseEvent) -> tuple[bool, bool]:
        flags = event.modifiers()
        return (
            bool(flags & Qt.KeyboardModifier.ControlModifier),
            bool(flags & Qt.KeyboardModifier.ShiftModifier),
        )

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

    def _hit_stack(self, mm: QPointF) -> BoardStack | None:
        for stack in reversed(self.document.stacks):
            if stack_contains_page_point(stack, mm):
                return stack
        return None

    def resizeEvent(self, event) -> None:  # noqa: ANN001
        super().resizeEvent(event)
        self._apply_fitted_zoom()
