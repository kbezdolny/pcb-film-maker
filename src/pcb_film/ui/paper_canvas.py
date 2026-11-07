from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF, Qt, Signal
from PySide6.QtGui import QMouseEvent, QPainter, QTransform, QWheelEvent
from PySide6.QtWidgets import QWidget

from pcb_film.document import FilmDocument
from pcb_film.render import PAGE_BACKDROP, paint_document, stack_contains_page_point
from pcb_film.stack import BoardStack


class PaperCanvas(QWidget):
    stack_picked = Signal(str)

    def __init__(self, document: FilmDocument, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.document = document
        self._zoom = 1.0
        self._pan = QPointF(24.0, 24.0)
        self._drag_stack: BoardStack | None = None
        self._drag_origin = QPoint()
        self._drag_start = QPointF()
        self._panning = False
        self._pan_origin = QPoint()
        self._pan_start = QPointF()
        self.setMouseTracking(True)
        self.setMinimumSize(360, 360)
        self.document.changed.connect(self.update)
        self.document.selection_changed.connect(self.update)

    def view_transform(self) -> QTransform:
        pixels_per_mm = self._fit_scale() * self._zoom
        transform = QTransform()
        transform.translate(self._pan.x(), self._pan.y())
        transform.scale(pixels_per_mm, pixels_per_mm)
        return transform

    def _fit_scale(self) -> float:
        width, height = self.document.page.size_mm()
        margin = 48.0
        avail_w = max(1.0, self.width() - margin)
        avail_h = max(1.0, self.height() - margin)
        return min(avail_w / width, avail_h / height)

    def mm_from_widget(self, pos: QPoint) -> QPointF:
        inverted, ok = self.view_transform().inverted()
        if not ok:
            return QPointF()
        return inverted.map(QPointF(pos))

    def paintEvent(self, event) -> None:  # noqa: ANN001
        del event
        painter = QPainter(self)
        painter.fillRect(self.rect(), PAGE_BACKDROP)
        painter.setTransform(self.view_transform(), False)
        paint_document(
            painter,
            self.document,
            highlight_id=self.document.selected_stack_id,
            include_backdrop=False,
        )
        painter.end()

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if delta == 0:
            return
        factor = 1.1 if delta > 0 else 1 / 1.1
        old = self.view_transform()
        cursor = QPointF(event.position())
        mm = self.mm_from_widget(event.position().toPoint())
        self._zoom = min(8.0, max(0.2, self._zoom * factor))
        new = self.view_transform()
        mapped = new.map(mm)
        self._pan += cursor - mapped
        del old
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.MiddleButton:
            self._panning = True
            self._pan_origin = event.position().toPoint()
            self._pan_start = QPointF(self._pan)
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        mm = self.mm_from_widget(event.position().toPoint())
        hit = self._hit_stack(mm)
        if hit is None:
            self.document.select(None, None)
            return
        self.document.select(hit.id, hit.layers[0].id if hit.layers else None)
        self.stack_picked.emit(hit.id)
        self._drag_stack = hit
        self._drag_origin = event.position().toPoint()
        self._drag_start = QPointF(hit.x_mm, hit.y_mm)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._panning:
            delta = event.position().toPoint() - self._pan_origin
            self._pan = self._pan_start + QPointF(delta)
            self.update()
            return
        if self._drag_stack is None:
            return
        scale = self._fit_scale() * self._zoom
        delta = event.position().toPoint() - self._drag_origin
        self._drag_stack.x_mm = self._drag_start.x() + delta.x() / scale
        self._drag_stack.y_mm = self._drag_start.y() + delta.y() / scale
        self.document.notify_changed()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        del event
        self._drag_stack = None
        if self._panning:
            self._panning = False
            self.unsetCursor()

    def _hit_stack(self, mm: QPointF) -> BoardStack | None:
        for stack in reversed(self.document.stacks):
            if stack_contains_page_point(stack, mm):
                return stack
        return None

    def resizeEvent(self, event) -> None:  # noqa: ANN001
        super().resizeEvent(event)
        # Keep a small margin around the paper when the window changes.
        if abs(self._zoom - 1.0) < 1e-6:
            self._pan = QPointF(24.0, 24.0)
