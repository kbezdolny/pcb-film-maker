"""Where a paste lands, and the name it is given."""

from __future__ import annotations

from typing import TYPE_CHECKING

from pcb_film.io.gerber_load import FilmLayer
from pcb_film.sheet.stack import BoardStack, clone_layer

if TYPE_CHECKING:
    from pcb_film.sheet.document import FilmDocument


def place_stack_copies(
    document: FilmDocument,
    sources: list[BoardStack] | tuple[BoardStack, ...],
) -> list[BoardStack]:
    """Paste the sources as one group. The gaps between them stay."""
    document.remember()
    dx, dy = group_paste_offset(document.stacks, sources)
    clones: list[BoardStack] = []
    for source in sources:
        clone = source.clone()
        clone.name = copy_name(document.stacks, source.name)
        clone.x_mm = source.x_mm + dx
        clone.y_mm = source.y_mm + dy
        document.stacks.append(clone)
        clones.append(clone)
    primary = clones[-1]
    document._assign_selection(
        [clone.id for clone in clones],
        primary.id,
        primary.layers[0].id if primary.layers else None,
        anchor=clones[0].id,
    )
    document.notify_structure()
    document.selection_changed.emit()
    return clones


def place_layer_copy(
    document: FilmDocument,
    source: FilmLayer,
    stack: BoardStack,
    after_id: str | None,
    keep_anchor: object,
) -> FilmLayer:
    """Insert a copy of one file after ``after_id``, or at the end of the stack."""
    document.remember()
    clone = clone_layer(source)
    index = len(stack.layers)
    if after_id is not None:
        for position, layer in enumerate(stack.layers):
            if layer.id == after_id:
                index = position + 1
                break
    stack.layers.insert(index, clone)
    kept = document.selected_stack_ids if stack.id in document.selected_stack_ids else [stack.id]
    anchor: str | None | object = keep_anchor if stack.id in document.selected_stack_ids else stack.id
    document._assign_selection(kept, stack.id, clone.id, anchor=anchor)
    document.notify_structure()
    document.selection_changed.emit()
    return clone


def copy_name(stacks: list[BoardStack], name: str) -> str:
    """``Name copy``, then ``Name copy 2``, and so on."""
    taken = {stack.name for stack in stacks}
    candidate = f"{name} copy"
    if candidate not in taken:
        return candidate
    number = 2
    while f"{name} copy {number}" in taken:
        number += 1
    return f"{name} copy {number}"


def group_paste_offset(
    stacks: list[BoardStack],
    sources: list[BoardStack] | tuple[BoardStack, ...],
) -> tuple[float, float]:
    """One step for the whole group, so the gaps between the copies stay put."""
    taken = {(round(stack.x_mm, 3), round(stack.y_mm, 3)) for stack in stacks}
    dx = 8.0
    dy = 8.0
    while any((round(source.x_mm + dx, 3), round(source.y_mm + dy, 3)) in taken for source in sources):
        dx += 8.0
        dy += 8.0
    return dx, dy
