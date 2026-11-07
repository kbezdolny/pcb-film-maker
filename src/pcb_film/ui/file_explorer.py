from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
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

        self.list = QListWidget()
        self.list.currentItemChanged.connect(self._on_current_changed)
        layout.addWidget(self.list, 1)

        self.document.structure_changed.connect(self.refresh)
        self.document.selection_changed.connect(self._sync_selection)
        self.refresh()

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
        return item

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
