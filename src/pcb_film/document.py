from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, Signal

from pcb_film.gerber_load import FilmLayer
from pcb_film.page import FilmPage
from pcb_film.stack import BoardStack, clone_layer

_UNDO_LIMIT = 40


class FilmDocument(QObject):
    changed = Signal()
    structure_changed = Signal()
    selection_changed = Signal()
    stack_clipboard_changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.page = FilmPage()
        self.stacks: list[BoardStack] = []
        self.selected_stack_id: str | None = None
        self.selected_layer_id: str | None = None
        self._stack_serial = 1
        self._stack_clipboard: BoardStack | None = None
        self._layer_clipboard: FilmLayer | None = None
        self._history: list[tuple] = []
        self._redo: list[tuple] = []
        self._open_placement = False
        self._restoring = False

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

    def remember(self, *, coalesce_placement: bool = False) -> bool:
        """Save the film as it is now, before the next edit. Ctrl+Z restores it."""
        if self._restoring:
            return False
        if coalesce_placement and self._open_placement:
            return False
        self._open_placement = coalesce_placement
        self._history.append(self._capture())
        self._redo.clear()
        if len(self._history) > _UNDO_LIMIT:
            del self._history[:-_UNDO_LIMIT]
        return True

    def discard_checkpoint(self) -> None:
        if self._history:
            self._history.pop()

    def undo(self) -> bool:
        if not self._history or self._restoring:
            return False
        current = self._capture()
        snap = self._history.pop()
        self._open_placement = False
        self._apply(snap)
        self._redo.append(current)
        return True

    def redo(self) -> bool:
        if not self._redo or self._restoring:
            return False
        current = self._capture()
        snap = self._redo.pop()
        self._open_placement = False
        self._apply(snap)
        self._history.append(current)
        return True

    def _apply(self, snap: tuple) -> None:
        self._restoring = True
        try:
            self._restore(snap)
        finally:
            self._restoring = False
        self.notify_structure()
        self.selection_changed.emit()

    def _capture(self) -> tuple:
        stacks = tuple(
            (
                stack,
                stack.name,
                tuple((layer, layer.visible, layer.invert) for layer in stack.layers),
                stack.x_mm,
                stack.y_mm,
                stack.rotation_deg,
                stack.mirror,
                stack.show_name,
                stack.show_frame,
                stack.frame_width_mm,
                stack.show_crop_marks,
                stack.visible,
            )
            for stack in self.stacks
        )
        page = self.page
        return (
            stacks,
            self.selected_stack_id,
            self.selected_layer_id,
            self._stack_serial,
            page.preset,
            page.width_mm,
            page.height_mm,
            page.landscape,
        )

    def _restore(self, snap: tuple) -> None:
        stacks, stack_id, layer_id, serial, preset, width, height, landscape = snap
        restored: list[BoardStack] = []
        for (
            stack,
            name,
            layers,
            x_mm,
            y_mm,
            rotation_deg,
            mirror,
            show_name,
            show_frame,
            frame_width_mm,
            show_crop_marks,
            stack_visible,
        ) in stacks:
            stack.name = name
            stack.layers = []
            for layer, layer_visible, invert in layers:
                layer.visible = layer_visible
                layer.invert = invert
                stack.layers.append(layer)
            stack.x_mm = x_mm
            stack.y_mm = y_mm
            stack.rotation_deg = rotation_deg
            stack.mirror = mirror
            stack.show_name = show_name
            stack.show_frame = show_frame
            stack.frame_width_mm = frame_width_mm
            stack.show_crop_marks = show_crop_marks
            stack.visible = stack_visible
            restored.append(stack)
        self.stacks = restored
        self._stack_serial = serial
        self.page.preset = preset
        self.page.width_mm = width
        self.page.height_mm = height
        self.page.landscape = landscape
        self.selected_stack_id = stack_id
        self.selected_layer_id = layer_id

    def add_files(self, paths: list[Path], *, new_stack: bool = False) -> BoardStack:
        self.remember()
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
        self.remember()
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
        noted = self.remember()
        if not stack.move_layer(layer.id, delta):
            if noted:
                self.discard_checkpoint()
            return False
        self.notify_structure()
        return True

    def has_stack_clipboard(self) -> bool:
        return self._stack_clipboard is not None

    def copy_selected_stack(self) -> bool:
        source = self.selected_stack()
        if source is None:
            return False
        # Snapshot now, so a later edit of the original is not what gets pasted.
        self._stack_clipboard = source.clone()
        self.stack_clipboard_changed.emit()
        return True

    def paste_stack(self) -> BoardStack | None:
        source = self._stack_clipboard
        if source is None:
            return None
        return self._place_stack_copy(source)

    def duplicate_selected_stack(self) -> BoardStack | None:
        source = self.selected_stack()
        if source is None:
            return None
        return self._place_stack_copy(source)

    def _place_stack_copy(self, source: BoardStack) -> BoardStack:
        self.remember()
        clone = source.clone()
        clone.name = self._copy_name(source.name)
        clone.x_mm, clone.y_mm = self._paste_position(source)
        self.stacks.append(clone)
        self.selected_stack_id = clone.id
        self.selected_layer_id = clone.layers[0].id if clone.layers else None
        self.notify_structure()
        self.selection_changed.emit()
        return clone

    def has_layer_clipboard(self) -> bool:
        return self._layer_clipboard is not None

    def copy_selected_layer(self) -> bool:
        layer = self.selected_layer()
        if layer is None:
            return False
        self._layer_clipboard = clone_layer(layer)
        return True

    def paste_layer(self) -> FilmLayer | None:
        source = self._layer_clipboard
        stack = self.selected_stack()
        if source is None or stack is None:
            return None
        return self._place_layer_copy(source, stack, self.selected_layer_id)

    def duplicate_selected_layer(self) -> FilmLayer | None:
        layer = self.selected_layer()
        stack = self.selected_stack()
        if layer is None or stack is None:
            return None
        return self._place_layer_copy(layer, stack, layer.id)

    def _place_layer_copy(self, source: FilmLayer, stack: BoardStack, after_id: str | None) -> FilmLayer:
        self.remember()
        clone = clone_layer(source)
        index = len(stack.layers)
        if after_id is not None:
            for position, layer in enumerate(stack.layers):
                if layer.id == after_id:
                    index = position + 1
                    break
        stack.layers.insert(index, clone)
        self.selected_stack_id = stack.id
        self.selected_layer_id = clone.id
        self.notify_structure()
        self.selection_changed.emit()
        return clone

    def remove_selected_stack(self) -> None:
        stack = self.selected_stack()
        if stack is None:
            return
        self.remember()
        index = next(i for i, item in enumerate(self.stacks) if item.id == stack.id)
        self.stacks = [item for item in self.stacks if item.id != stack.id]
        if self.stacks:
            neighbor = self.stacks[min(index, len(self.stacks) - 1)]
            self.selected_stack_id = neighbor.id
            self.selected_layer_id = neighbor.layers[0].id if neighbor.layers else None
        else:
            self.selected_stack_id = None
            self.selected_layer_id = None
        self.notify_structure()
        self.selection_changed.emit()

    def _copy_name(self, name: str) -> str:
        taken = {stack.name for stack in self.stacks}
        candidate = f"{name} copy"
        if candidate not in taken:
            return candidate
        number = 2
        while f"{name} copy {number}" in taken:
            number += 1
        return f"{name} copy {number}"

    def _paste_position(self, source: BoardStack) -> tuple[float, float]:
        x = source.x_mm + 8.0
        y = source.y_mm + 8.0
        taken = {(round(stack.x_mm, 3), round(stack.y_mm, 3)) for stack in self.stacks}
        while (round(x, 3), round(y, 3)) in taken:
            x += 8.0
            y += 8.0
        return x, y

    def remove_selected_layer(self) -> None:
        stack = self.selected_stack()
        if stack is None or self.selected_layer_id is None:
            return
        self.remember()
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
