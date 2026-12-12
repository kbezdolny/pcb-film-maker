from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QMouseEvent,
    QPainter,
    QPen,
    QPolygonF,
    QTransform,
    QWheelEvent,
)
from PySide6.QtWidgets import QWidget

from pcb_film.geom.align import GapGuide, SnapPull, Span, locked_delta, snap_move
from pcb_film.geom.bounds import (
    stack_contains_page_point,
    stack_intersects_page_rect,
    stack_page_polygon,
    stack_page_transform,
)
from pcb_film.sheet.document import FilmDocument
from pcb_film.paint.render import (
    PAGE_BACKDROP,
    STACK_HIGHLIGHT,
    paint_document,
)
from pcb_film.geom.rulers import RULER_PX
from pcb_film.sheet.stack import BoardStack
from pcb_film.ui.canvas.artwork_cache import REFINE_MS, ArtworkCache
from pcb_film.ui.canvas.ruler_bars import paint_rulers, ruler_fill
from pcb_film.ui.canvas.rotate_gesture import (
    arm_rotate,
    corner_turn,
    drag_rotation,
    paint_rotation_arc,
    rotate_cursor,
    rotation_corner,
    show_rotate_cursor,
)

# 1.0 is life size: one millimetre on the screen is one millimetre on the sheet.
# The wheel can go out to 20% and in to 3000% of that, whatever the paper size.
ZOOM_MIN = 0.2
ZOOM_MAX = 30.0
# A smaller move is a click. Past this, a drag moves the stacks or draws a box.
_CLICK_SLOP_PX = 4
# The magnet is a screen distance, so zooming in makes it tighter in millimetres.
_SNAP_PX = 6.0
_GUIDE = QColor(224, 48, 160)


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
        self._rebuild = False
        self._refine_now = False
        self._gesture = False
        self._array_hold = False
        self._refine = QTimer(self)
        self._refine.setSingleShot(True)
        self._refine.timeout.connect(self._refine_timeout)
        self._cache = ArtworkCache(
            self._pixels_per_mm,
            self._visible_local_rect,
            self._refine.start,
            lambda: self._rebuild,
            lambda: self._gesture or self._array_hold,
        )
        self._rasters = self._cache.rasters
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setMinimumSize(360, 360)
        # paintEvent fills every pixel itself.
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.document.changed.connect(self._on_document_changed)
        self.document.selection_changed.connect(self._on_document_changed)

    def _refine_timeout(self) -> None:
        self._array_hold = False
        self._refine_now = True
        self.update()

    def hold_array_preview(self) -> None:
        """The array dialog is shifting the grid. Keep the picture until the numbers pause."""
        self._array_hold = True
        self._refine.start(REFINE_MS)

    def release_array_preview(self) -> None:
        """The dialog closed. Sharpen now, and drop a pause that has not fired."""
        self._array_hold = False
        self._refine.stop()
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
        self._cache.clear()
        self._gesture = False
        self._array_hold = False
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

    def paintEvent(self, event) -> None:  # noqa: ANN001
        del event
        self._apply_fitted_zoom()
        self._rebuild = self._refine_now
        self._refine_now = False
        self._cache.forget_removed(self.document.stacks)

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
            paint_artwork=self._cache.paint,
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

        if not self._drag_starts:
            self.update()
            return

        if not self._drag_noted:
            self.document.remember(coalesce_placement=True)
            self._drag_noted = True
            self._gesture = True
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
            turned = self._rotate_noted
            self._rotate_armed = False
            self._rotate_noted = False
            self._gesture = False
            if turned:
                self._refine_now = True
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

        moved = self._drag_noted
        self._drag_armed = False
        self._press_stack = None
        self._collapse_on_release = False
        self._drag_starts = {}
        self._gesture = False
        self._guide_x = None
        self._guide_y = None
        self._gap_guides = []
        if moved:
            self._refine_now = True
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
            self.setCursor(rotate_cursor(self.devicePixelRatioF(), self._corner_turn(stack, index)))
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
        return rotation_corner(self, mm)

    def _arm_rotate(self, stack: BoardStack, corner: int, mm: QPointF, pos: QPoint) -> None:
        arm_rotate(self, stack, corner, mm, pos)

    def _drag_rotation(self, event: QMouseEvent) -> None:
        drag_rotation(self, event, _CLICK_SLOP_PX)

    def _corner_turn(self, stack: BoardStack, index: int) -> float:
        return corner_turn(stack, index)

    def _show_rotate_cursor(self) -> None:
        show_rotate_cursor(self)

    def _paint_rotation_arc(self, painter: QPainter) -> None:
        paint_rotation_arc(self, painter)

    def _arm_move(self, stack: BoardStack, pos: QPoint, *, collapse: bool) -> None:
        self._drag_armed = True
        self._drag_noted = False
        self._drag_origin = pos
        self._press_stack = stack
        self._collapse_on_release = collapse
        self._drag_starts = {
            item.id: QPointF(item.x_mm, item.y_mm) for item in self.document.movable_stacks()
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
        """Move the unpinned selection onto the nearest visible side, center, or repeated gap.

        A pinned stack stays put and is a snap target. Hidden stacks are not targets.
        A locked axis is the one Shift is holding still.
        """
        moving_ids = set(self._drag_starts)
        moving = [
            stack_page_polygon(stack).boundingRect()
            for stack in self.document.stacks
            if stack.id in moving_ids and stack.visible
        ]
        if not moving:
            return

        moving_x = Span(min(rect.left() for rect in moving), max(rect.right() for rect in moving))
        moving_y = Span(min(rect.top() for rect in moving), max(rect.bottom() for rect in moving))
        targets_x: list[Span] = []
        targets_y: list[Span] = []
        stationary: list[tuple[Span, Span]] = []
        for stack in self.document.stacks:
            if not stack.visible or stack.id in moving_ids:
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

        for stack in self.document.stacks:
            if stack.id not in moving_ids:
                continue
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
        paint_rulers(self, painter)

    def _ruler_fill(self) -> QColor:
        return ruler_fill(self)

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
