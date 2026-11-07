from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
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

    def __init__(self, document: FilmDocument, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.document = document
        self._refreshing = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        title = QLabel("Uploaded files")
        title.setStyleSheet("font-weight: 600;")
        layout.addWidget(title)

        self.new_stack_button = QPushButton("New stack")
        self.new_stack_button.clicked.connect(self.new_stack_requested.emit)
        layout.addWidget(self.new_stack_button)

        self.list = LayerList()
        # The scroll area takes the viewport's right-click, so the menu policy
        # has to sit on the list itself or the click never opens a menu.
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._open_menu)
        self.list.currentItemChanged.connect(self._on_current_changed)
        self.list.layer_moved.connect(self._on_layer_moved)
        layout.addWidget(self.list, 1)

        self.document.structure_changed.connect(self.refresh)
        self.document.selection_changed.connect(self._sync_selection)
        self.refresh()

    def refresh(self) -> None:
        self._refreshing = True
        self.list.clear()
        for stack in self.document.stacks:
            mark = "●" if stack.visible else "○"
            header = QListWidgetItem(f"▾ {mark} {stack.name}")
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

    def _open_menu(self, pos) -> None:  # noqa: ANN001
        item = self.list.itemAt(pos)
        if item is None or item.data(ROLE_STACK) is None:
            return
        menu = self.menu_for(item)
        menu.exec(self.list.viewport().mapToGlobal(pos))

    def menu_for(self, item: QListWidgetItem) -> QMenu:
        self._select_item(item)
        menu = QMenu(self)
        if item.data(ROLE_LAYER):
            self._file_menu(menu)
        else:
            self._stack_menu(menu)
        return menu

    def _select_item(self, item: QListWidgetItem) -> None:
        if item.flags() & Qt.ItemFlag.ItemIsSelectable:
            self.list.setCurrentItem(item)
        self.document.select(item.data(ROLE_STACK), item.data(ROLE_LAYER))

    def _stack_menu(self, menu: QMenu) -> None:
        self._visible_action(menu, self._selected_stack_visible(), self._set_stack_visible)
        add_file = menu.addAction("Add file")
        add_file.triggered.connect(self.add_files_requested.emit)
        remove = menu.addAction("Remove stack")
        remove.triggered.connect(self.document.remove_selected_stack)
        menu.addSeparator()
        self._clipboard_actions(
            menu,
            copy=self.document.copy_selected_stack,
            paste=self.document.paste_stack,
            duplicate=self.document.duplicate_selected_stack,
            can_paste=self.document.has_stack_clipboard(),
        )

    def _file_menu(self, menu: QMenu) -> None:
        self._visible_action(menu, self._selected_layer_visible(), self._set_layer_visible)
        remove = menu.addAction("Remove file")
        remove.triggered.connect(self.document.remove_selected_layer)
        menu.addSeparator()
        self._clipboard_actions(
            menu,
            copy=self.document.copy_selected_layer,
            paste=self.document.paste_layer,
            duplicate=self.document.duplicate_selected_layer,
            can_paste=self.document.has_layer_clipboard(),
        )
        menu.addSeparator()
        stack = self.document.selected_stack()
        layer = self.document.selected_layer()
        index = -1
        count = 0
        if stack is not None and layer is not None:
            count = len(stack.layers)
            index = next((i for i, item in enumerate(stack.layers) if item.id == layer.id), -1)
        move_up = menu.addAction("Move up")
        move_up.setEnabled(index > 0)
        move_up.triggered.connect(lambda: self.document.move_selected_layer(-1))
        move_down = menu.addAction("Move down")
        move_down.setEnabled(0 <= index < count - 1)
        move_down.triggered.connect(lambda: self.document.move_selected_layer(1))

    def _visible_action(self, menu: QMenu, checked: bool, apply) -> None:  # noqa: ANN001
        action = menu.addAction("Visible")
        action.setCheckable(True)
        action.setChecked(checked)
        action.triggered.connect(apply)

    def _selected_stack_visible(self) -> bool:
        stack = self.document.selected_stack()
        return stack is None or stack.visible

    def _selected_layer_visible(self) -> bool:
        layer = self.document.selected_layer()
        return layer is None or layer.visible

    def _set_stack_visible(self, checked: bool) -> None:
        stack = self.document.selected_stack()
        if stack is None or stack.visible == checked:
            return
        self.document.remember()
        stack.visible = checked
        self.document.notify_structure()

    def _set_layer_visible(self, checked: bool) -> None:
        layer = self.document.selected_layer()
        if layer is None or layer.visible == checked:
            return
        self.document.remember()
        layer.visible = checked
        self.document.notify_structure()

    def _clipboard_actions(self, menu: QMenu, *, copy, paste, duplicate, can_paste: bool) -> None:  # noqa: ANN001
        copy_action = menu.addAction("Copy")
        copy_action.triggered.connect(copy)
        paste_action = menu.addAction("Paste")
        paste_action.setEnabled(can_paste)
        paste_action.triggered.connect(paste)
        duplicate_action = menu.addAction("Copy and paste")
        duplicate_action.triggered.connect(duplicate)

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
