from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QDragEnterEvent,
    QPalette,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QFontMetrics,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QListWidget,
    QListWidgetItem,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
)

ROLE_STACK = Qt.ItemDataRole.UserRole
ROLE_LAYER = Qt.ItemDataRole.UserRole + 1
# True on a folded stack header, False on an open one. File rows leave it unset.
ROLE_FOLDED = Qt.ItemDataRole.UserRole + 2
# True when the row is shown, False when it is hidden. Unset on the empty-stack placeholder.
ROLE_SHOWN = Qt.ItemDataRole.UserRole + 3
# The quiet text after a file name: its role, and "inverted" when that file is flipped.
ROLE_SUFFIX = Qt.ItemDataRole.UserRole + 4
# True when that stack is pinned. File rows leave it unset.
ROLE_PINNED = Qt.ItemDataRole.UserRole + 5
# The chevron column is shared by the stack name and the files under it, so the names line up.
_CHEVRON = 14
# Space between the arrow and the name. The fold hit still covers everything left of the name.
_CHEVRON_GAP = 6
_EYE = 16
# A long file name keeps its start and its end inside this width.
FILE_NAME_PX = 160


def shorten_file_name(name: str) -> str:
    return QFontMetrics(QApplication.font()).elidedText(name, Qt.TextElideMode.ElideMiddle, FILE_NAME_PX)


# Same blue as the paper outline, at 10% opacity, so the list only hints at the selection.
_GROUP_BACKGROUND = QBrush(QColor(30, 120, 220, 26))
_SELECTION_LINE = QColor(30, 120, 220, 170)
# The name sits inside the wash, and the wash sits inside the row. A full-row wash
# hides this, because the row and the list are the same colour until a stack is selected.
_ROW_PAD_X = 12
_ROW_PAD_Y = 8
_SELECTION_INSET_X = 6
_SELECTION_INSET_Y = 4
# The window shortcut moves the selected stacks. The list would otherwise keep these
# keys for changing the current row, and that shortcut would never run.
_NUDGE_KEYS = frozenset(
    {
        Qt.Key.Key_Left,
        Qt.Key.Key_Right,
        Qt.Key.Key_Up,
        Qt.Key.Key_Down,
    }
)


def _item_text_rect(view: QListWidget, item_rect: QRect) -> QRect:
    option = QStyleOptionViewItem()
    view.initViewItemOption(option)
    option.rect = item_rect
    text = view.style().subElementRect(QStyle.SubElement.SE_ItemViewItemText, option, view)
    # A long name lays the row out past the viewport. Keep the drawn part on screen.
    visible = view.viewport().rect().adjusted(0, 0, -_ROW_PAD_X, 0)
    return text.intersected(visible)


def _eye_rect(text_rect: QRect) -> QRect:
    """The eye sits just left of the name, after the chevron column."""
    left = text_rect.left() + _CHEVRON + _CHEVRON_GAP
    return QRect(left, text_rect.top(), _EYE, text_rect.height())


def _name_left(text_rect: QRect) -> int:
    return _eye_rect(text_rect).right() + 1 + _CHEVRON_GAP


def _pin_rect(text_rect: QRect) -> QRect:
    """The pin sits on the right of a stack row, opposite the eye."""
    return QRect(text_rect.right() - _EYE + 1, text_rect.top(), _EYE, text_rect.height())


def _pushpin_path() -> QPainterPath:
    """The reference thumbtack: a small cap on a wider head, then the needle."""
    cached = getattr(_pushpin_path, "path", None)
    if cached is not None:
        return cached
    cap = QPainterPath()
    cap.addRoundedRect(QRectF(-1.85, -6.55, 3.7, 2.35), 0.7, 0.7)
    head = QPainterPath()
    head.addRoundedRect(QRectF(-3.35, -4.45, 6.7, 2.55), 0.75, 0.75)
    needle = QPainterPath()
    needle.moveTo(-0.36, -2.05)
    needle.lineTo(0.36, -2.05)
    needle.lineTo(0.05, 5.7)
    needle.lineTo(-0.05, 5.7)
    needle.closeSubpath()
    path = cap.united(head).united(needle)
    _pushpin_path.path = path  # type: ignore[attr-defined]
    return path


def _draw_pin(painter: QPainter, rect: QRect, color: QColor, *, filled: bool) -> None:
    """The pushpin from the reference: head up-right, needle down-left."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.translate(float(rect.center().x()), float(rect.center().y()) + 0.2)
    painter.rotate(40)
    pen = QPen(color)
    pen.setWidthF(1.05)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(Qt.PenStyle.NoPen if filled else pen)
    painter.setBrush(color if filled else Qt.BrushStyle.NoBrush)
    painter.drawPath(_pushpin_path())
    painter.restore()


def _draw_chevron(painter: QPainter, rect: QRect, folded: bool, color: QColor) -> None:
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(color)
    pen.setWidthF(1.4)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    center_x = rect.center().x()
    center_y = rect.center().y()
    if folded:
        points = (
            QPointF(center_x - 2, center_y - 4),
            QPointF(center_x + 3, center_y),
            QPointF(center_x - 2, center_y + 4),
        )
    else:
        points = (
            QPointF(center_x - 4, center_y - 2),
            QPointF(center_x, center_y + 3),
            QPointF(center_x + 4, center_y - 2),
        )
    painter.drawPolyline(points)
    painter.restore()


def _draw_eye(painter: QPainter, rect: QRect, color: QColor, *, closed: bool) -> None:
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(color)
    pen.setWidthF(1.2)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    center_x = float(rect.center().x())
    center_y = float(rect.center().y())
    painter.drawEllipse(QPointF(center_x, center_y), 6.0, 3.5)
    painter.setBrush(color)
    painter.drawEllipse(QPointF(center_x, center_y), 1.6, 1.6)
    if closed:
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawLine(QPointF(center_x - 7, center_y - 5), QPointF(center_x + 7, center_y + 5))
    painter.restore()


def _yields_arrow_to_nudge(event: QKeyEvent) -> bool:
    """An arrow, or Shift+arrow. Ctrl and Alt stay with the list."""
    if event.key() not in _NUDGE_KEYS:
        return False
    extra = event.modifiers()
    extra &= ~Qt.KeyboardModifier.ShiftModifier
    extra &= ~Qt.KeyboardModifier.KeypadModifier
    return extra == Qt.KeyboardModifier.NoModifier


class LayerList(QListWidget):
    """Drag a file within its stack. A line shows the gap it will land in."""

    layer_moved = Signal(str, int)
    multi_clicked = Signal(QListWidgetItem, int)
    fold_clicked = Signal(str)
    eye_clicked = Signal(QListWidgetItem)
    pin_clicked = Signal(QListWidgetItem)
    _LINE = QColor(30, 120, 220)

    def __init__(self) -> None:
        super().__init__()
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(False)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        # CopyAction, not MoveAction: a move makes Qt delete the dragged row
        # after the drop, while the stack still has the file.
        self.setDefaultDropAction(Qt.DropAction.CopyAction)
        self._drop_gap: int | None = None
        self._drop_line_y: int | None = None
        self._drop_layer_id: str | None = None
        self._handled_press = 0

    def event(self, event: QEvent) -> bool:  # noqa: N802
        if (
            event.type() == QEvent.Type.ShortcutOverride
            and isinstance(event, QKeyEvent)
            and _yields_arrow_to_nudge(event)
        ):
            event.ignore()
            return False
        return super().event(event)

    def viewportEvent(self, event: QEvent) -> bool:  # noqa: N802
        if isinstance(event, QMouseEvent) and event.type() == QEvent.Type.MouseButtonRelease:
            self._handled_press = 0
        if event.type() == QEvent.Type.MouseButtonPress and isinstance(event, QMouseEvent):
            if self._modified_press(event):
                return True
        return super().viewportEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        # Clicks arrive here. A modified click is also offered to viewportEvent,
        # so the same event must not toggle twice.
        if self._modified_press(event):
            event.accept()
            return
        if self._pin_press(event) or self._eye_press(event) or self._fold_press(event):
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self._handled_press = 0
        super().mouseReleaseEvent(event)

    def _modified_press(self, event: QMouseEvent) -> bool:
        if self._handled_press == id(event):
            return True
        if event.button() != Qt.MouseButton.LeftButton:
            return False
        modifiers = event.modifiers()
        if not (modifiers & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)):
            return False
        item = self.itemAt(event.position().toPoint())
        if item is None or not (item.flags() & Qt.ItemFlag.ItemIsSelectable):
            return False
        self._handled_press = id(event)
        self.setFocus()
        self.multi_clicked.emit(item, int(modifiers.value))
        return True

    def _row_at(self, event: QMouseEvent) -> tuple[QListWidgetItem, QPoint] | None:
        if event.button() != Qt.MouseButton.LeftButton:
            return None
        modifiers = event.modifiers()
        if modifiers & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier):
            return None
        pos = event.position().toPoint()
        item = self.itemAt(pos)
        if item is None:
            return None
        return item, pos

    def _eye_press(self, event: QMouseEvent) -> bool:
        """The eye left of a name shows or hides that stack or file."""
        found = self._row_at(event)
        if found is None:
            return False
        item, pos = found
        if item.data(ROLE_SHOWN) is None:
            return False
        text_rect = _item_text_rect(self, self.visualItemRect(item))
        if not _eye_rect(text_rect).contains(pos):
            return False
        self.eye_clicked.emit(item)
        return True

    def _pin_press(self, event: QMouseEvent) -> bool:
        """The pin on the right of a stack row locks or unlocks that stack."""
        found = self._row_at(event)
        if found is None:
            return False
        item, pos = found
        if item.data(ROLE_PINNED) is None:
            return False
        text_rect = _item_text_rect(self, self.visualItemRect(item))
        if not _pin_rect(text_rect).contains(pos):
            return False
        self.pin_clicked.emit(item)
        return True

    def _fold_press(self, event: QMouseEvent) -> bool:
        """The chevron before a stack name hides or shows that stack's files."""
        found = self._row_at(event)
        if found is None:
            return False
        item, pos = found
        if item.data(ROLE_FOLDED) is None:
            return False
        text_rect = _item_text_rect(self, self.visualItemRect(item))
        if pos.x() >= _name_left(text_rect):
            return False
        self.fold_clicked.emit(item.data(ROLE_STACK))
        return True

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if event.source() is self:
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
            return
        event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # noqa: N802
        source = self.currentItem()
        gap, line_y = self._gap_at(event.position().toPoint(), source)
        if gap is None or line_y is None or source is None:
            self._clear_drop_line()
            event.ignore()
            return
        self._drop_gap = gap
        self._drop_line_y = line_y
        self._drop_layer_id = source.data(ROLE_LAYER)
        self.viewport().update()
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:  # noqa: N802
        self._clear_drop_line()
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        source = self.currentItem()
        gap = self._drop_gap
        layer_id = self._drop_layer_id
        if gap is None and source is not None:
            gap, _line_y = self._gap_at(event.position().toPoint(), source)
            layer_id = source.data(ROLE_LAYER)
        self._clear_drop_line()
        if gap is None or not layer_id:
            event.ignore()
            return
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        self.layer_moved.emit(layer_id, gap)

    def paintEvent(self, event) -> None:  # noqa: ANN001, N802
        super().paintEvent(event)
        if self._drop_line_y is None:
            return
        painter = QPainter(self.viewport())
        pen = QPen(self._LINE)
        pen.setWidth(2)
        painter.setPen(pen)
        painter.drawLine(8, self._drop_line_y, self.viewport().width() - 8, self._drop_line_y)
        painter.end()

    def _clear_drop_line(self) -> None:
        self._drop_gap = None
        self._drop_line_y = None
        self._drop_layer_id = None
        self.viewport().update()

    def _stack_layer_rows(self, stack_id: str) -> list[int]:
        return [
            row
            for row in range(self.count())
            if self.item(row).data(ROLE_STACK) == stack_id and self.item(row).data(ROLE_LAYER)
        ]

    def _gap_at(self, pos, source: QListWidgetItem | None) -> tuple[int | None, int | None]:
        if source is None or not source.data(ROLE_LAYER):
            return None, None
        stack_id = source.data(ROLE_STACK)
        rows = self._stack_layer_rows(stack_id)
        if not rows:
            return None, None
        target = self.itemAt(pos)
        if target is not None and target.data(ROLE_STACK) == stack_id and target.data(ROLE_LAYER):
            index = rows.index(self.row(target))
            rect = self.visualItemRect(target)
            if pos.y() < rect.center().y():
                return index, rect.top()
            return index + 1, rect.bottom()
        if target is not None and target.data(ROLE_STACK) == stack_id and not target.data(ROLE_LAYER):
            rect = self.visualItemRect(self.item(rows[0]))
            return 0, rect.top()
        last = self.visualItemRect(self.item(rows[-1]))
        if pos.y() >= last.bottom():
            return len(rows), last.bottom()
        return None, None


class _InsetSelectionDelegate(QStyledItemDelegate):
    """Draw the stack wash inside the row so a selected file keeps its padding."""

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:  # noqa: ANN001
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        brush = QBrush(opt.backgroundBrush)
        opt.backgroundBrush = QBrush()
        # The style's own selection bar and focus rectangle fill the whole row.
        opt.state &= ~QStyle.StateFlag.State_Selected
        opt.state &= ~QStyle.StateFlag.State_HasFocus
        if brush.style() != Qt.BrushStyle.NoBrush:
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            pen = QPen(_SELECTION_LINE)
            pen.setWidthF(1.0)
            painter.setPen(pen)
            painter.setBrush(brush)
            painter.drawRoundedRect(
                opt.rect.adjusted(
                    _SELECTION_INSET_X,
                    _SELECTION_INSET_Y,
                    -_SELECTION_INSET_X,
                    -_SELECTION_INSET_Y,
                ),
                4,
                4,
            )
            painter.restore()
        widget = opt.widget
        style = widget.style() if widget is not None else QApplication.style()
        # The style would draw the raw name on the row's edge. The chevron, eye, and suffix
        # are drawn below, and the name starts after them.
        opt.text = ""
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, widget)
        if widget is None:
            return
        text_rect = _item_text_rect(widget, opt.rect)
        folded = index.data(ROLE_FOLDED)
        shown = index.data(ROLE_SHOWN)
        suffix = index.data(ROLE_SUFFIX) or ""
        name = index.data(Qt.ItemDataRole.DisplayRole) or ""
        palette = opt.palette
        ink = palette.color(QPalette.ColorRole.WindowText)
        muted = palette.color(QPalette.ColorRole.PlaceholderText)
        if folded is not None:
            _draw_chevron(
                painter,
                QRect(text_rect.left(), text_rect.top(), _CHEVRON, text_rect.height()),
                bool(folded),
                muted,
            )
        if shown is not None:
            _draw_eye(painter, _eye_rect(text_rect), muted, closed=shown is False)
        metrics = QFontMetrics(opt.font)
        pinned = index.data(ROLE_PINNED)
        suffix_width = metrics.horizontalAdvance(suffix) + 8 if suffix else 0
        pin_reserve = _EYE + 2 if pinned is not None else 0
        name_width = max(0, text_rect.right() - _name_left(text_rect) - suffix_width - pin_reserve)
        shown_name = metrics.elidedText(name, Qt.TextElideMode.ElideMiddle, name_width)
        name_rect = QRect(_name_left(text_rect), text_rect.top(), name_width, text_rect.height())
        painter.setFont(opt.font)
        painter.setPen(muted if shown is False else ink)
        painter.drawText(name_rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), shown_name)
        if suffix and suffix_width:
            suffix_rect = QRect(
                name_rect.left() + metrics.horizontalAdvance(shown_name) + 8,
                text_rect.top(),
                metrics.horizontalAdvance(suffix) + 2,
                text_rect.height(),
            )
            painter.setPen(muted)
            painter.drawText(
                suffix_rect,
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                suffix,
            )
        if pinned is not None:
            _draw_pin(painter, _pin_rect(text_rect), ink if pinned else muted, filled=bool(pinned))
