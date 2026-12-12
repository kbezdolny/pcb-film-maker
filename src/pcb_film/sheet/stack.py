from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

from pcb_film.io.gerber_load import Bounds, FilmLayer, bounds_size, load_layer, union_bounds
from pcb_film.io.roles import LayerRole


def clone_layer(layer: FilmLayer) -> FilmLayer:
    return FilmLayer(
        path=layer.path,
        role=layer.role,
        document=layer.document,
        source_bytes=layer.source_bytes,
        visible=layer.visible,
        invert=layer.invert,
    )


def _new_id() -> str:
    return uuid4().hex[:10]


# Rectangle follows the crop box. Outline follows Edge.Cuts and is the factory choice.
# A saved rectangle omits the field so an older build still opens the file.
FRAME_RECTANGLE = "rectangle"
FRAME_OUTLINE = "outline"
# The frame stroke is 0.05 mm to 5 mm. The inspector and the overlay use the same limits.
FRAME_MIN_MM = 0.05
FRAME_MAX_MM = 5.0


@dataclass
class BoardStack:
    name: str
    layers: list[FilmLayer] = field(default_factory=list)
    id: str = field(default_factory=_new_id)
    x_mm: float = 10.0
    y_mm: float = 10.0
    rotation_deg: float = 0.0
    mirror: bool = False
    show_name: bool = True
    show_frame: bool = True
    frame_width_mm: float = 0.4
    frame_shape: str = FRAME_OUTLINE
    show_crop_marks: bool = True
    visible: bool = True
    # A pinned stack stays where it is. Copy, paste, duplicate, and Array start unpinned.
    pinned: bool = False

    def clone(self) -> BoardStack:
        """A new stack with the same files and placement. Ids are new.

        The copy is not pinned. The original keeps its own lock.
        """
        return BoardStack(
            name=self.name,
            layers=[clone_layer(layer) for layer in self.layers],
            x_mm=self.x_mm,
            y_mm=self.y_mm,
            rotation_deg=self.rotation_deg,
            mirror=self.mirror,
            show_name=self.show_name,
            show_frame=self.show_frame,
            frame_width_mm=self.frame_width_mm,
            frame_shape=self.frame_shape,
            show_crop_marks=self.show_crop_marks,
            visible=self.visible,
        )

    def add_files(self, paths: list[Path]) -> list[FilmLayer]:
        added = [load_layer(Path(path)) for path in paths]
        if self.name.startswith("Stack ") and added and not self.layers:
            self.name = added[0].path.stem
        self.layers.extend(added)
        return added

    def remove_layer(self, layer_id: str) -> bool:
        before = len(self.layers)
        self.layers = [layer for layer in self.layers if layer.id != layer_id]
        return len(self.layers) != before

    def layer_by_id(self, layer_id: str) -> FilmLayer | None:
        for layer in self.layers:
            if layer.id == layer_id:
                return layer
        return None

    def _index_of(self, layer_id: str) -> int | None:
        for index, layer in enumerate(self.layers):
            if layer.id == layer_id:
                return index
        return None

    def move_layer(self, layer_id: str, delta: int) -> bool:
        index = self._index_of(layer_id)
        if index is None:
            return False
        target = index + delta
        if target < 0 or target >= len(self.layers):
            return False
        self.layers[index], self.layers[target] = self.layers[target], self.layers[index]
        return True

    def move_layer_before(self, layer_id: str, gap_index: int) -> bool:
        """Insert the layer into the gap before ``gap_index`` (``len`` means the end)."""
        index = self._index_of(layer_id)
        if index is None:
            return False
        gap_index = max(0, min(gap_index, len(self.layers)))
        if gap_index in (index, index + 1):
            return False
        layer = self.layers.pop(index)
        if gap_index > index:
            gap_index -= 1
        self.layers.insert(gap_index, layer)
        return True

    def edge_layer(self) -> FilmLayer | None:
        for layer in self.layers:
            if layer.role is LayerRole.EDGE_CUTS:
                return layer
        return None

    def crop_bounds_mm(self) -> Bounds:
        edge = self.edge_layer()
        if edge is not None:
            return edge.bounds_mm()
        boxes = [layer.bounds_mm() for layer in self.layers if layer.visible]
        if not boxes:
            boxes = [layer.bounds_mm() for layer in self.layers]
        return union_bounds(boxes)

    def size_mm(self) -> tuple[float, float]:
        return bounds_size(self.crop_bounds_mm())
