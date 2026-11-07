from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from pcb_film.document import FilmDocument
from pcb_film.gerber_load import FilmLayer
from pcb_film.stack import BoardStack

ROLE_STACK = Qt.ItemDataRole.UserRole
ROLE_LAYER = Qt.ItemDataRole.UserRole + 1


class LayerList(QListWidget):
    """Drag a file within its stack. A line shows the gap it will land in."""

    layer_moved = Signal(str, int)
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


class FileExplorer(QWidget):
    add_files_requested = Signal()
    new_stack_requested = Signal()
    remove_requested = Signal()

    def __init__(self, document: FilmDocument, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.document = document
        self._refreshing = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        title = QLabel("Uploaded files")
        title.setStyleSheet("font-weight: 600;")
        layout.addWidget(title)

        buttons = QHBoxLayout()
        self.add_button = QPushButton("Add files")
        self.new_stack_button = QPushButton("New stack")
        self.remove_button = QPushButton("Remove")
        self.add_button.clicked.connect(self.add_files_requested.emit)
        self.new_stack_button.clicked.connect(self.new_stack_requested.emit)
        self.remove_button.clicked.connect(self.remove_requested.emit)
        buttons.addWidget(self.add_button)
        buttons.addWidget(self.new_stack_button)
        buttons.addWidget(self.remove_button)
        layout.addLayout(buttons)

        stack_row = QHBoxLayout()
        self.copy_button = QPushButton("Copy")
        self.paste_button = QPushButton("Paste")
        self.copy_button.setToolTip("Copy the selected stack (Ctrl+C)")
        self.paste_button.setToolTip("Paste the copied stack (Ctrl+V)")
        self.copy_button.clicked.connect(self.document.copy_selected_stack)
        self.paste_button.clicked.connect(self.document.paste_stack)
        stack_row.addWidget(self.copy_button)
        stack_row.addWidget(self.paste_button)
        stack_row.addStretch(1)
        layout.addLayout(stack_row)

        order_row = QHBoxLayout()
        self.up_button = QPushButton("↑")
        self.down_button = QPushButton("↓")
        self.up_button.setToolTip("Move file up. Files higher in the list are painted first.")
        self.down_button.setToolTip("Move file down. The bottom file is painted last and covers the ones above.")
        self.up_button.clicked.connect(lambda: self.document.move_selected_layer(-1))
        self.down_button.clicked.connect(lambda: self.document.move_selected_layer(1))
        order_row.addWidget(self.up_button)
        order_row.addWidget(self.down_button)
        order_row.addStretch(1)
        layout.addLayout(order_row)

        self.list = LayerList()
        self.list.currentItemChanged.connect(self._on_current_changed)
        self.list.layer_moved.connect(self._on_layer_moved)
        layout.addWidget(self.list, 1)

        self.document.structure_changed.connect(self.refresh)
        self.document.selection_changed.connect(self._sync_selection)
        self.document.selection_changed.connect(self._sync_stack_actions)
        self.document.stack_clipboard_changed.connect(self._sync_stack_actions)
        self.refresh()
        self._sync_stack_actions()

    def refresh(self) -> None:
        self._refreshing = True
        self.list.clear()
        for stack in self.document.stacks:
            header = QListWidgetItem(f"▾ {stack.name}")
            header.setData(ROLE_STACK, stack.id)
            header.setData(ROLE_LAYER, None)
            header.setFlags(header.flags() | Qt.ItemFlag.ItemIsSelectable)
            font = header.font()
            font.setBold(True)
            header.setFont(font)
            self.list.addItem(header)
            if not stack.layers:
                empty = QListWidgetItem("    (empty stack)")
                empty.setData(ROLE_STACK, stack.id)
                empty.setData(ROLE_LAYER, None)
                empty.setFlags(Qt.ItemFlag.NoItemFlags)
                self.list.addItem(empty)
            for layer in stack.layers:
                self.list.addItem(self._layer_item(stack, layer))
        self._refreshing = False
        self._sync_selection()

    def _layer_item(self, stack: BoardStack, layer: FilmLayer) -> QListWidgetItem:
        mark = "●" if layer.visible else "○"
        invert = "  inverted" if layer.invert else ""
        text = f"    {mark} {layer.name}  [{layer.role.value}]{invert}"
        item = QListWidgetItem(text)
        item.setData(ROLE_STACK, stack.id)
        item.setData(ROLE_LAYER, layer.id)
        item.setFlags(
            item.flags()
            | Qt.ItemFlag.ItemIsDragEnabled
            | Qt.ItemFlag.ItemIsDropEnabled
        )
        return item

    def _on_layer_moved(self, layer_id: str, new_index: int) -> None:
        stack = self.document.selected_stack()
        if stack is None or stack.layer_by_id(layer_id) is None:
            stack = next((item for item in self.document.stacks if item.layer_by_id(layer_id)), None)
        if stack is None:
            return
        noted = self.document.remember()
        if not stack.move_layer_before(layer_id, new_index):
            if noted:
                self.document.discard_checkpoint()
            return
        self.document.selected_stack_id = stack.id
        self.document.selected_layer_id = layer_id
        self.document.notify_structure()
        self.document.selection_changed.emit()

    def _sync_stack_actions(self) -> None:
        self.copy_button.setEnabled(self.document.selected_stack() is not None)
        self.paste_button.setEnabled(self.document.has_stack_clipboard())

    def _sync_selection(self) -> None:
        self._refreshing = True
        target_stack = self.document.selected_stack_id
        target_layer = self.document.selected_layer_id
        chosen: QListWidgetItem | None = None
        for row in range(self.list.count()):
            item = self.list.item(row)
            if item.data(ROLE_STACK) != target_stack:
                continue
            if target_layer and item.data(ROLE_LAYER) == target_layer:
                chosen = item
                break
            if target_layer is None and item.data(ROLE_LAYER) is None:
                chosen = item
                break
        if chosen is not None:
            self.list.setCurrentItem(chosen)
        self._refreshing = False

    def _on_current_changed(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        if self._refreshing or current is None:
            return
        stack_id = current.data(ROLE_STACK)
        layer_id = current.data(ROLE_LAYER)
        self.document.select(stack_id, layer_id)
