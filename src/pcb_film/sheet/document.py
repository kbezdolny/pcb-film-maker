from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, Signal

from pcb_film.io.gerber_load import FilmLayer
from pcb_film.sheet.page import FilmPage
from pcb_film.sheet.stack import BoardStack, clone_layer

_UNDO_LIMIT = 40
# Passed as an anchor to mean "leave the shift-click anchor alone".
_KEEP = object()


class FilmDocument(QObject):
    changed = Signal()
    structure_changed = Signal()
    selection_changed = Signal()
    stack_clipboard_changed = Signal()
    dirty_changed = Signal(bool)

    def __init__(self) -> None:
        super().__init__()
        self.page = FilmPage()
        self.stacks: list[BoardStack] = []
        # selected_stack_ids is every selected stack, in sheet order.
        # selected_stack_id is the primary: the one the inspector shows.
        self.selected_stack_ids: list[str] = []
        self.selected_stack_id: str | None = None
        self.selected_layer_id: str | None = None
        self._selection_anchor_id: str | None = None
        self._stack_serial = 1
        self._stack_clipboard: tuple[BoardStack, ...] = ()
        self._layer_clipboard: FilmLayer | None = None
        self._history: list[tuple] = []
        self._redo: list[tuple] = []
        # The live sheet and the last save are the same point until an edit moves off it.
        self._state_id = 0
        self._saved_state_id = 0
        self._open_placement = False
        self._restoring = False

    def selected_stack(self) -> BoardStack | None:
        if self.selected_stack_id is None:
            return None
        return self.stack_by_id(self.selected_stack_id)

    def selected_stacks(self) -> list[BoardStack]:
        chosen = set(self.selected_stack_ids)
        return [stack for stack in self.stacks if stack.id in chosen]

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
        """Replace the selection with one stack, or clear it."""
        if stack_id is None:
            self._set_selection([], None, None, anchor=None)
            return
        self._set_selection([stack_id], stack_id, layer_id, anchor=stack_id)

    def select_stacks(
        self,
        stack_ids: list[str],
        *,
        primary_id: str | None = None,
        layer_id: str | None = None,
        keep_anchor: bool = False,
    ) -> None:
        """Select these stacks. The primary is the one the inspector shows."""
        self._set_selection(
            stack_ids,
            primary_id,
            layer_id,
            anchor=_KEEP if keep_anchor else primary_id,
        )

    def select_all_stacks(self) -> None:
        if not self.stacks:
            self.select(None, None)
            return
        primary = self.selected_stack_id
        if primary not in {stack.id for stack in self.stacks}:
            primary = self.stacks[-1].id
        layer = self.selected_layer_id if primary == self.selected_stack_id else None
        self.select_stacks(
            [stack.id for stack in self.stacks],
            primary_id=primary,
            layer_id=layer,
            keep_anchor=True,
        )

    def toggle_stack(self, stack_id: str, layer_id: str | None = None) -> None:
        if stack_id in self.selected_stack_ids:
            remaining = [sid for sid in self.selected_stack_ids if sid != stack_id]
            if self.selected_stack_id == stack_id:
                primary = remaining[-1] if remaining else None
                layer = None
            else:
                primary = self.selected_stack_id
                layer = self.selected_layer_id
            anchor = self._selection_anchor_id
            if anchor not in remaining:
                anchor = primary
            self._set_selection(remaining, primary, layer, anchor=anchor)
            return
        anchor = self._selection_anchor_id if self._selection_anchor_id in self.selected_stack_ids else stack_id
        self._set_selection([*self.selected_stack_ids, stack_id], stack_id, layer_id, anchor=anchor)

    def add_stack_to_selection(self, stack_id: str, layer_id: str | None = None) -> None:
        ids = list(self.selected_stack_ids)
        if stack_id not in ids:
            ids.append(stack_id)
        anchor = self._selection_anchor_id if self._selection_anchor_id in ids else (ids[0] if ids else None)
        self._set_selection(ids, stack_id, layer_id, anchor=anchor)

    def extend_selection_to(
        self,
        stack_id: str,
        layer_id: str | None = None,
        *,
        additive: bool = False,
    ) -> None:
        """Shift-click: stacks from the anchor through this one, in list order."""
        ids = [stack.id for stack in self.stacks]
        anchor = self._selection_anchor_id
        if anchor not in ids or stack_id not in ids:
            if additive:
                self.add_stack_to_selection(stack_id, layer_id)
            else:
                self.select(stack_id, layer_id)
            return
        start, end = sorted((ids.index(anchor), ids.index(stack_id)))
        ranged = ids[start : end + 1]
        if additive:
            merged = list(dict.fromkeys([*self.selected_stack_ids, *ranged]))
        else:
            merged = ranged
        self._set_selection(merged, stack_id, layer_id, anchor=anchor)

    def focus_stack(self, stack_id: str, layer_id: str | None = None) -> None:
        """Make this the primary stack without dropping the others already selected."""
        if stack_id in self.selected_stack_ids:
            self._set_selection(self.selected_stack_ids, stack_id, layer_id, anchor=_KEEP)
            return
        self.select(stack_id, layer_id)

    def _set_selection(
        self,
        stack_ids: list[str],
        primary_id: str | None,
        layer_id: str | None,
        *,
        anchor: str | None | object,
    ) -> None:
        if self._assign_selection(stack_ids, primary_id, layer_id, anchor=anchor):
            self.selection_changed.emit()

    def _assign_selection(
        self,
        stack_ids: list[str],
        primary_id: str | None,
        layer_id: str | None,
        *,
        anchor: str | None | object,
    ) -> bool:
        chosen = set(stack_ids)
        ordered = [stack.id for stack in self.stacks if stack.id in chosen]
        if primary_id not in ordered:
            primary_id = ordered[-1] if ordered else None
        resolved_layer: str | None = None
        if primary_id is not None:
            stack = self.stack_by_id(primary_id)
            if stack is not None and layer_id is not None and stack.layer_by_id(layer_id) is not None:
                resolved_layer = layer_id
            elif stack is not None and stack.layers:
                resolved_layer = stack.layers[0].id
        if anchor is _KEEP:
            anchor_id = self._selection_anchor_id
            if anchor_id not in ordered:
                anchor_id = primary_id
        else:
            anchor_id = anchor if isinstance(anchor, str) and anchor in ordered else primary_id
        if (
            ordered == self.selected_stack_ids
            and primary_id == self.selected_stack_id
            and resolved_layer == self.selected_layer_id
            and anchor_id == self._selection_anchor_id
        ):
            return False
        self.selected_stack_ids = ordered
        self.selected_stack_id = primary_id
        self.selected_layer_id = resolved_layer
        self._selection_anchor_id = anchor_id
        return True

    def remember(self, *, coalesce_placement: bool = False) -> bool:
        """Save the film as it is now, before the next edit. Ctrl+Z restores it."""
        if self._restoring:
            return False
        if coalesce_placement and self._open_placement:
            return False
        self._open_placement = coalesce_placement
        self._history.append((self._state_id, self._capture()))
        self._redo.clear()
        if len(self._history) > _UNDO_LIMIT:
            del self._history[:-_UNDO_LIMIT]
        self._move_state(self._state_id + 1)
        return True

    def discard_checkpoint(self) -> None:
        if not self._history:
            return
        state_id, _snap = self._history.pop()
        self._move_state(state_id)

    def snapshot(self) -> tuple:
        """The sheet as it is now, so a preview can put it back."""
        return self._capture()

    def snapshot_as_custom_page(self) -> tuple:
        """This sheet's rectangle as Custom, for undoing a preset-size edit."""
        page = self.page
        preset, landscape = page.preset, page.landscape
        page.preset = "Custom"
        page.landscape = False
        try:
            return self._capture()
        finally:
            page.preset = preset
            page.landscape = landscape

    def restore_snapshot(self, snap: tuple) -> None:
        """Put a snapshot back. This does not become an undo step."""
        self._apply(snap)

    def remember_snapshot(self, before: tuple) -> None:
        """The sheet already shows the edit. Undo returns to ``before``."""
        if self._restoring:
            return
        self._open_placement = False
        self._history.append((self._state_id, before))
        self._redo.clear()
        if len(self._history) > _UNDO_LIMIT:
            del self._history[:-_UNDO_LIMIT]
        self._move_state(self._state_id + 1)

    def select_ids(self, stack_ids: list[str]) -> bool:
        """Select these stacks. The last one is the primary."""
        if not stack_ids:
            return False
        changed = self._assign_selection(stack_ids, stack_ids[-1], None, anchor=stack_ids[0])
        if changed:
            self.selection_changed.emit()
        return changed

    def undo(self) -> bool:
        if not self._history or self._restoring:
            return False
        current_id = self._state_id
        current = self._capture()
        state_id, snap = self._history.pop()
        self._open_placement = False
        self._redo.append((current_id, current))
        self._move_state(state_id)
        self._apply(snap)
        return True

    def redo(self) -> bool:
        if not self._redo or self._restoring:
            return False
        current_id = self._state_id
        current = self._capture()
        state_id, snap = self._redo.pop()
        self._open_placement = False
        self._history.append((current_id, current))
        self._move_state(state_id)
        self._apply(snap)
        return True

    def is_dirty(self) -> bool:
        return self._state_id != self._saved_state_id

    def mark_clean(self) -> None:
        """The sheet as it is now is what the project file holds."""
        was = self.is_dirty()
        self._saved_state_id = self._state_id
        if was:
            self.dirty_changed.emit(False)

    def _move_state(self, state_id: int) -> None:
        was = self.is_dirty()
        self._state_id = state_id
        if was != self.is_dirty():
            self.dirty_changed.emit(self.is_dirty())

    def _reset_undo(self) -> None:
        was = self.is_dirty()
        self._history.clear()
        self._redo.clear()
        self._open_placement = False
        self._state_id = 0
        self._saved_state_id = 0
        if was:
            self.dirty_changed.emit(False)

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
                stack.frame_shape,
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
            tuple(self.selected_stack_ids),
            self._selection_anchor_id,
        )

    def _restore(self, snap: tuple) -> None:
        (
            stacks,
            stack_id,
            layer_id,
            serial,
            preset,
            width,
            height,
            landscape,
            selected_ids,
            anchor_id,
        ) = snap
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
            frame_shape,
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
            stack.frame_shape = frame_shape
            stack.show_crop_marks = show_crop_marks
            stack.visible = stack_visible
            restored.append(stack)
        self.stacks = restored
        self._stack_serial = serial
        self.page.preset = preset
        self.page.width_mm = width
        self.page.height_mm = height
        self.page.landscape = landscape
        self.selected_stack_ids = [sid for sid in selected_ids if any(stack.id == sid for stack in restored)]
        self.selected_stack_id = stack_id if any(stack.id == stack_id for stack in restored) else (
            self.selected_stack_ids[-1] if self.selected_stack_ids else None
        )
        if self.selected_stack_id not in self.selected_stack_ids:
            self.selected_stack_ids = [self.selected_stack_id] if self.selected_stack_id else []
        self.selected_layer_id = layer_id
        self._selection_anchor_id = anchor_id if anchor_id in self.selected_stack_ids else self.selected_stack_id

    def add_files(
        self,
        paths: list[Path],
        *,
        new_stack: bool = False,
        stack_id: str | None = None,
    ) -> BoardStack:
        self.remember()
        stack = None
        if not new_stack:
            stack = self.stack_by_id(stack_id) if stack_id is not None else self.selected_stack()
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
        self._assign_selection([stack.id], stack.id, layer_id, anchor=stack.id)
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
        self._assign_selection([stack.id], stack.id, None, anchor=stack.id)
        self.notify_structure()
        self.selection_changed.emit()
        return stack

    def invert_selected_files(self) -> bool:
        """Flip Invert on every file in the selected stacks. One undo restores the click."""
        stacks = [stack for stack in self.selected_stacks() if stack.layers]
        if not stacks:
            return False
        self.remember()
        for stack in stacks:
            for layer in stack.layers:
                layer.invert = not layer.invert
        self.notify_structure()
        return True

    def nudge_selected_stacks(self, dx_mm: float, dy_mm: float) -> bool:
        """Move every selected stack by the same amount. Repeated nudges are one undo."""
        stacks = self.selected_stacks()
        if not stacks or (dx_mm == 0.0 and dy_mm == 0.0):
            return False
        self.remember(coalesce_placement=True)
        for stack in stacks:
            stack.x_mm += dx_mm
            stack.y_mm += dy_mm
        self.notify_changed()
        return True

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
        return bool(self._stack_clipboard)

    def copy_selected_stack(self) -> bool:
        sources = self.selected_stacks()
        if not sources:
            return False
        # Snapshot now, so a later edit of the originals is not what gets pasted.
        self._stack_clipboard = tuple(source.clone() for source in sources)
        self.stack_clipboard_changed.emit()
        return True

    def paste_stack(self) -> list[BoardStack]:
        if not self._stack_clipboard:
            return []
        return self._place_stack_copies(self._stack_clipboard)

    def duplicate_selected_stack(self) -> list[BoardStack]:
        sources = self.selected_stacks()
        if not sources:
            return []
        return self._place_stack_copies(sources)

    def _place_stack_copies(self, sources: list[BoardStack] | tuple[BoardStack, ...]) -> list[BoardStack]:
        self.remember()
        dx, dy = self._group_paste_offset(sources)
        clones: list[BoardStack] = []
        for source in sources:
            clone = source.clone()
            clone.name = self._copy_name(source.name)
            clone.x_mm = source.x_mm + dx
            clone.y_mm = source.y_mm + dy
            self.stacks.append(clone)
            clones.append(clone)
        primary = clones[-1]
        self._assign_selection(
            [clone.id for clone in clones],
            primary.id,
            primary.layers[0].id if primary.layers else None,
            anchor=clones[0].id,
        )
        self.notify_structure()
        self.selection_changed.emit()
        return clones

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
        kept = self.selected_stack_ids if stack.id in self.selected_stack_ids else [stack.id]
        anchor: str | None | object = _KEEP if stack.id in self.selected_stack_ids else stack.id
        self._assign_selection(kept, stack.id, clone.id, anchor=anchor)
        self.notify_structure()
        self.selection_changed.emit()
        return clone

    def remove_selected_stack(self) -> None:
        chosen = {stack.id for stack in self.selected_stacks()}
        if not chosen:
            return
        self.remember()
        neighbor = self._neighbor_after_removal(chosen)
        self.stacks = [item for item in self.stacks if item.id not in chosen]
        if neighbor is None:
            self._assign_selection([], None, None, anchor=None)
        else:
            self._assign_selection([neighbor.id], neighbor.id, None, anchor=neighbor.id)
        self.notify_structure()
        self.selection_changed.emit()

    def _neighbor_after_removal(self, removed: set[str]) -> BoardStack | None:
        last_removed = max(
            (index for index, stack in enumerate(self.stacks) if stack.id in removed),
            default=None,
        )
        if last_removed is None:
            return None
        for stack in self.stacks[last_removed + 1 :]:
            if stack.id not in removed:
                return stack
        for stack in reversed(self.stacks[:last_removed]):
            if stack.id not in removed:
                return stack
        return None

    def _copy_name(self, name: str) -> str:
        taken = {stack.name for stack in self.stacks}
        candidate = f"{name} copy"
        if candidate not in taken:
            return candidate
        number = 2
        while f"{name} copy {number}" in taken:
            number += 1
        return f"{name} copy {number}"

    def _group_paste_offset(self, sources: list[BoardStack] | tuple[BoardStack, ...]) -> tuple[float, float]:
        """One step for the whole group, so the gaps between the copies stay put."""
        taken = {(round(stack.x_mm, 3), round(stack.y_mm, 3)) for stack in self.stacks}
        dx = 8.0
        dy = 8.0
        while any((round(source.x_mm + dx, 3), round(source.y_mm + dy, 3)) in taken for source in sources):
            dx += 8.0
            dy += 8.0
        return dx, dy

    def remove_selected_layer(self) -> None:
        stack = self.selected_stack()
        if stack is None or self.selected_layer_id is None:
            return
        self.remember()
        stack.remove_layer(self.selected_layer_id)
        if stack.layers:
            self._assign_selection(self.selected_stack_ids, stack.id, stack.layers[0].id, anchor=_KEEP)
        else:
            self.stacks = [item for item in self.stacks if item.id != stack.id]
            remaining = [sid for sid in self.selected_stack_ids if sid != stack.id]
            if remaining:
                self._assign_selection(remaining, remaining[-1], None, anchor=remaining[-1])
            elif self.stacks:
                fallback = self.stacks[0]
                self._assign_selection([fallback.id], fallback.id, None, anchor=fallback.id)
            else:
                self._assign_selection([], None, None, anchor=None)
        self.notify_structure()
        self.selection_changed.emit()

    def new_sheet(self) -> None:
        """Replace the window with a blank page. The clipboard stays."""
        self.page = FilmPage()
        self.stacks = []
        self._stack_serial = 1
        self._reset_undo()
        self._assign_selection([], None, None, anchor=None)
        self.notify_structure()
        self.selection_changed.emit()

    def replace_sheet(self, page: FilmPage, stacks: list[BoardStack], stack_serial: int) -> None:
        """Open a project into this window. Undo of the previous sheet is dropped."""
        self.page = page
        self.stacks = list(stacks)
        self._stack_serial = stack_serial
        self._reset_undo()
        self._assign_selection([], None, None, anchor=None)
        self.notify_structure()
        self.selection_changed.emit()

    def notify_changed(self) -> None:
        self.changed.emit()

    def notify_structure(self) -> None:
        self.structure_changed.emit()
        self.changed.emit()
