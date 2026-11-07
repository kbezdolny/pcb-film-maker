from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, Signal

from pcb_film.gerber_load import FilmLayer
from pcb_film.page import FilmPage
from pcb_film.stack import BoardStack


class FilmDocument(QObject):
    changed = Signal()
    structure_changed = Signal()
    selection_changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.page = FilmPage()
        self.stacks: list[BoardStack] = []
        self.selected_stack_id: str | None = None
        self.selected_layer_id: str | None = None
        self._stack_serial = 1

    def selected_stack(self) -> BoardStack | None:
        if self.selected_stack_id is None:
            return None
        for stack in self.stacks:
            if stack.id == self.selected_stack_id:
                return stack
        return None

    def selected_layer(self) -> FilmLayer | None:
        stack = self.selected_stack()
        if stack is None or self.selected_layer_id is None:
            return None
        return stack.layer_by_id(self.selected_layer_id)

    def stack_by_id(self, stack_id: str) -> BoardStack | None:
        for stack in self.stacks:
            if stack.id == stack_id:
                return stack
        return None

    def select(self, stack_id: str | None, layer_id: str | None = None) -> None:
        if stack_id == self.selected_stack_id and layer_id == self.selected_layer_id:
            return
        self.selected_stack_id = stack_id
        self.selected_layer_id = layer_id
        if stack_id and layer_id is None:
            stack = self.stack_by_id(stack_id)
            if stack and stack.layers:
                self.selected_layer_id = stack.layers[0].id
        self.selection_changed.emit()

    def add_files(self, paths: list[Path], *, new_stack: bool = False) -> BoardStack:
        stack = None if new_stack else self.selected_stack()
        if stack is None:
            stack = BoardStack(name=f"Stack {self._stack_serial}")
            self._stack_serial += 1
            # Offset extra stacks so they do not sit on top of each other.
            index = len(self.stacks)
            stack.x_mm = 10.0 + index * 8.0
            stack.y_mm = 10.0 + index * 8.0
            self.stacks.append(stack)
        added = stack.add_files(paths)
        layer_id = added[-1].id if added else None
        self.selected_stack_id = stack.id
        self.selected_layer_id = layer_id
        self.notify_structure()
        self.selection_changed.emit()
        return stack

    def create_stack(self) -> BoardStack:
        stack = BoardStack(name=f"Stack {self._stack_serial}")
        self._stack_serial += 1
        index = len(self.stacks)
        stack.x_mm = 10.0 + index * 8.0
        stack.y_mm = 10.0 + index * 8.0
        self.stacks.append(stack)
        self.selected_stack_id = stack.id
        self.selected_layer_id = None
        self.notify_structure()
        self.selection_changed.emit()
        return stack

    def move_selected_layer(self, delta: int) -> bool:
        stack = self.selected_stack()
        layer = self.selected_layer()
        if stack is None or layer is None:
            return False
        if not stack.move_layer(layer.id, delta):
            return False
        self.notify_structure()
        return True

    def remove_selected_layer(self) -> None:
        stack = self.selected_stack()
        if stack is None or self.selected_layer_id is None:
            return
        stack.remove_layer(self.selected_layer_id)
        if not stack.layers:
            self.stacks = [item for item in self.stacks if item.id != stack.id]
            self.selected_stack_id = self.stacks[0].id if self.stacks else None
            self.selected_layer_id = (
                self.stacks[0].layers[0].id if self.stacks and self.stacks[0].layers else None
            )
        else:
            self.selected_layer_id = stack.layers[0].id
        self.notify_structure()
        self.selection_changed.emit()

    def notify_changed(self) -> None:
        self.changed.emit()

    def notify_structure(self) -> None:
        self.structure_changed.emit()
        self.changed.emit()
