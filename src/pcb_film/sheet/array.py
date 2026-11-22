"""Copy a tile of boards into a rectangular grid.

The original tile stays the first cell. Each other cell is a new stack, translated
on the page by the upright board box plus the gap. The box is the one snapping
uses: the crop rectangle after rotation, not the frame, the name, or the crop marks.
"""

from __future__ import annotations

from pcb_film.sheet.document import FilmDocument
from pcb_film.paint.render import stack_page_polygon
from pcb_film.sheet.stack import BoardStack

MAX_CELLS = 100
DEFAULT_GAP_MM = 2.0


def eligible_stack(stack: BoardStack) -> bool:
    """A visible board with an outline. Hidden and empty stacks are left out."""
    if not stack.visible:
        return False
    width, height = stack.size_mm()
    return width > 0.0 and height > 0.0


def board_bounds(stack: BoardStack) -> tuple[float, float, float, float]:
    """Upright page box of the board outline: left, top, right, bottom."""
    rect = stack_page_polygon(stack).boundingRect()
    return (rect.left(), rect.top(), rect.right(), rect.bottom())


def tile_size(stacks: list[BoardStack]) -> tuple[float, float]:
    """Width and height of the upright box around every board in the tile."""
    boxes = [board_bounds(stack) for stack in stacks]
    left = min(box[0] for box in boxes)
    top = min(box[1] for box in boxes)
    right = max(box[2] for box in boxes)
    bottom = max(box[3] for box in boxes)
    return right - left, bottom - top


class ArrayEdit:
    """Live copies of one tile. OK keeps them. Cancel puts the sheet back.

    The tile is fixed when the edit starts, so the copies are never arrayed again.
    """

    def __init__(self, document: FilmDocument) -> None:
        self.document = document
        self.sources = [stack for stack in document.selected_stacks() if eligible_stack(stack)]
        self._by_id = {stack.id: stack for stack in self.sources}
        self._before = document.snapshot()
        self._clones: dict[tuple[int, int, str], BoardStack] = {}

    def update(self, columns: int, rows: int, gap_x_mm: float, gap_y_mm: float) -> None:
        columns, rows = _limited(columns, rows)
        changed = self._place(self._targets(columns, rows, gap_x_mm, gap_y_mm))
        ids = [stack.id for stack in self.sources]
        ids.extend(clone.id for clone in self._ordered_clones(columns, rows))
        if ids:
            self.document.select_ids(ids)
        if changed:
            self.document.notify_structure()

    def commit(self) -> None:
        """Keep the copies. One undo removes the whole grid."""
        if self._clones:
            self.document.remember_snapshot(self._before)

    def cancel(self) -> None:
        """Drop the copies and put the selection back."""
        self.document.restore_snapshot(self._before)

    def _targets(
        self,
        columns: int,
        rows: int,
        gap_x_mm: float,
        gap_y_mm: float,
    ) -> list[tuple[tuple[int, int, str], float, float]]:
        if not self.sources:
            return []
        width, height = tile_size(self.sources)
        step_x = width + gap_x_mm
        step_y = height + gap_y_mm
        targets: list[tuple[tuple[int, int, str], float, float]] = []
        for row in range(rows):
            for column in range(columns):
                if column == 0 and row == 0:
                    continue
                dx = column * step_x
                dy = row * step_y
                for source in self.sources:
                    key = (column, row, source.id)
                    targets.append((key, source.x_mm + dx, source.y_mm + dy))
        return targets

    def _place(self, targets: list[tuple[tuple[int, int, str], float, float]]) -> bool:
        wanted = {key: (x_mm, y_mm) for key, x_mm, y_mm in targets}
        changed = False
        missing = [key for key in self._clones if key not in wanted]
        if missing:
            drop = {self._clones[key].id for key in missing}
            self.document.stacks = [stack for stack in self.document.stacks if stack.id not in drop]
            for key in missing:
                del self._clones[key]
            changed = True
        created = False
        for key, x_mm, y_mm in targets:
            clone = self._clones.get(key)
            if clone is None:
                clone = self._by_id[key[2]].clone()
                clone.x_mm = x_mm
                clone.y_mm = y_mm
                self._clones[key] = clone
                created = True
                changed = True
            elif clone.x_mm != x_mm or clone.y_mm != y_mm:
                clone.x_mm = x_mm
                clone.y_mm = y_mm
                changed = True
        if created or missing:
            clone_ids = {clone.id for clone in self._clones.values()}
            kept = [stack for stack in self.document.stacks if stack.id not in clone_ids]
            kept.extend(self._clones[key] for key, _x, _y in targets if key in self._clones)
            self.document.stacks = kept
            changed = True
        return changed

    def _ordered_clones(self, columns: int, rows: int) -> list[BoardStack]:
        ordered: list[BoardStack] = []
        for row in range(rows):
            for column in range(columns):
                for source in self.sources:
                    clone = self._clones.get((column, row, source.id))
                    if clone is not None:
                        ordered.append(clone)
        return ordered


def _limited(columns: int, rows: int) -> tuple[int, int]:
    columns = max(1, int(columns))
    rows = max(1, int(rows))
    if columns * rows > MAX_CELLS:
        rows = max(1, MAX_CELLS // columns)
    return columns, rows
