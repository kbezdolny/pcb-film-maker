from __future__ import annotations

from pathlib import Path

import pytest

from pcb_film.sheet.document import FilmDocument
from pcb_film.io.gerber_load import load_layer
from pcb_film.io.roles import LayerRole
from pcb_film.sheet.stack import BoardStack


def test_protel_outline_and_excellon_suffix(tmp_path: Path, fixture_dir: Path) -> None:
    outline = tmp_path / "board.gko"
    outline.write_bytes((fixture_dir / "board-Edge_Cuts.gbr").read_bytes())
    drill = tmp_path / "board.exc"
    drill.write_bytes((fixture_dir / "board.drl").read_bytes())
    stack = BoardStack(name="board")
    stack.add_files([outline, drill])
    assert stack.layers[0].role is LayerRole.EDGE_CUTS
    assert stack.edge_layer() is stack.layers[0]
    assert stack.layers[1].role is LayerRole.DRILL
    assert stack.layers[1].invert


def test_load_copper_bounds(fixture_dir: Path) -> None:
    layer = load_layer(fixture_dir / "board-F_Cu.gbr")
    assert layer.role is LayerRole.COPPER_FRONT
    x0, y0, x1, y1 = layer.bounds_mm()
    assert x0 == 8.5
    assert y1 == 11.5
    assert x1 == 31.5


def test_stack_crops_to_edge_cuts(fixture_dir: Path) -> None:
    stack = BoardStack(name="board")
    stack.add_files(
        [
            fixture_dir / "board-F_Cu.gbr",
            fixture_dir / "board-F_Mask.gbr",
            fixture_dir / "board-Edge_Cuts.gbr",
            fixture_dir / "board.drl",
        ]
    )
    assert [layer.role for layer in stack.layers] == [
        LayerRole.COPPER_FRONT,
        LayerRole.MASK_FRONT,
        LayerRole.EDGE_CUTS,
        LayerRole.DRILL,
    ]
    x0, y0, x1, y1 = stack.crop_bounds_mm()
    # Edge.Cuts is a 0.1 mm stroke, so the crop is the outline plus half-width.
    assert x0 == pytest.approx(-0.05)
    assert y0 == pytest.approx(-0.05)
    assert x1 == pytest.approx(40.05)
    assert y1 == pytest.approx(20.05)
    width, height = stack.size_mm()
    assert width == pytest.approx(40.1)
    assert height == pytest.approx(20.1)


def test_stack_without_edge_uses_copper_bbox(fixture_dir: Path) -> None:
    stack = BoardStack(name="cu")
    stack.add_files([fixture_dir / "board-F_Cu.gbr"])
    x0, y0, x1, y1 = stack.crop_bounds_mm()
    assert x0 == 8.5
    assert x1 == 31.5


def test_document_two_stacks(qapp, fixture_dir: Path) -> None:
    del qapp
    doc = FilmDocument()
    first = doc.add_files([fixture_dir / "board-F_Cu.gbr"])
    second = doc.add_files([fixture_dir / "board-Edge_Cuts.gbr"], new_stack=True)
    assert len(doc.stacks) == 2
    assert first.id != second.id
    assert doc.selected_stack_id == second.id
    copper = first.layers[0]
    copper.invert = True
    assert not second.layers[0].invert
