from __future__ import annotations

import math
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF
from gerbonara.apertures import CircleAperture
from gerbonara.graphic_objects import Arc, Line, Region
from gerbonara.rs274x import GerberFile
from gerbonara.utils import MM

from pcb_film.sheet.document import FilmDocument
from pcb_film.io.gerber_load import FilmLayer
from pcb_film.paint.outline import offset_outward, outline_loops_local
from pcb_film.paint.render import outline_frame_path, rasterize_stack_artwork
from pcb_film.io.roles import LayerRole
from pcb_film.sheet.stack import FRAME_OUTLINE, FRAME_RECTANGLE, BoardStack
from pcb_film.ui.window.main_window import MainWindow


def _line(x1: float, y1: float, x2: float, y2: float, width: float | None = None) -> Line:
    aperture = None if width is None else CircleAperture(width, unit=MM)
    return Line(x1, y1, x2, y2, aperture=aperture, unit=MM)


def _square(x: float, y: float, size: float, width: float | None = None) -> list[Line]:
    x2, y2 = x + size, y + size
    return [
        _line(x, y, x2, y, width),
        _line(x2, y, x2, y2, width),
        _line(x2, y2, x, y2, width),
        _line(x, y2, x, y, width),
    ]


def _stack(objects: list) -> BoardStack:
    layer = FilmLayer(
        path=Path("board-Edge_Cuts.gbr"),
        role=LayerRole.EDGE_CUTS,
        document=GerberFile(objects=objects),
        source_bytes=b"",
    )
    return BoardStack(name="Board", layers=[layer], frame_shape=FRAME_OUTLINE)


def _bounds(loop: tuple[tuple[float, float], ...]) -> tuple[float, float, float, float]:
    xs = [point[0] for point in loop]
    ys = [point[1] for point in loop]
    return min(xs), min(ys), max(xs), max(ys)


def test_fixture_outline_follows_the_centerline(fixture_dir: Path) -> None:
    document = FilmDocument()
    stack = document.add_files([fixture_dir / "board-Edge_Cuts.gbr"])
    loops = outline_loops_local(stack)
    assert len(loops) == 1
    left, top, right, bottom = _bounds(loops[0])
    # The crop box includes the 0.05 mm pen. The centerline is inset by that.
    assert abs(left - 0.05) < 1e-6
    assert abs(top - 0.05) < 1e-6
    assert abs(right - 40.05) < 1e-6
    assert abs(bottom - 20.05) < 1e-6


def test_open_edge_has_no_outline() -> None:
    stack = _stack([_line(0, 0, 10, 0), _line(10, 0, 10, 10)])
    assert outline_loops_local(stack) == ()


def test_a_small_gap_still_closes_and_a_wider_one_does_not() -> None:
    # A hairline pen does not bridge the wider gap. Only the 0.01 mm rule does.
    closed = _square(0, 0, 10, width=0.001)
    closed[-1] = _line(0, 10, 0, 0.005, width=0.001)
    assert len(outline_loops_local(_stack(closed))) == 1
    opened = _square(0, 0, 10, width=0.001)
    opened[-1] = _line(0, 10, 0, 0.02, width=0.001)
    assert outline_loops_local(_stack(opened)) == ()


def test_touching_pen_ends_close_and_a_tail_is_cut_back() -> None:
    width = 0.254
    closed = _square(0, 0, 10, width=width)
    closed[-1] = _line(0, 10, 0, 0.2, width=width)
    assert len(outline_loops_local(_stack(closed))) == 1

    opened = _square(0, 0, 10, width=width)
    opened[-1] = _line(0, 10, 0, 1.0, width=width)
    assert outline_loops_local(_stack(opened)) == ()

    overshoot = [
        _line(0, 0, 10.2, 0, width=width),
        _line(10, 0, 10, 10, width=width),
        _line(10, 10, 0, 10, width=width),
        _line(0, 10, 0, 0, width=width),
    ]
    loops = outline_loops_local(_stack(overshoot))
    assert len(loops) == 1
    left, top, right, bottom = _bounds(loops[0])
    assert abs((right - left) - 10.0) < 0.05
    assert abs((bottom - top) - 10.0) < 0.05


def test_easyeda_outline_closes_where_the_pen_ends_touch(fixture_dir: Path) -> None:
    stack = FilmDocument().add_files([fixture_dir / "Gerber_BoardOutlineLayer.GKO"])
    loops = outline_loops_local(stack)
    assert len(loops) == 1
    left, top, right, bottom = _bounds(loops[0])
    # The board, not the open connector strokes that share the layer.
    assert abs((right - left) - 70.231) < 0.05
    assert abs((bottom - top) - 26.95) < 0.05


def test_a_hole_is_left_bare_and_separate_boards_are_both_framed() -> None:
    holed = _stack([*_square(0, 0, 20), *_square(5, 5, 10)])
    loops = outline_loops_local(holed)
    assert len(loops) == 1
    _left, _top, right, bottom = _bounds(loops[0])
    assert right > 15

    pair = outline_loops_local(_stack([*_square(0, 0, 10), *_square(30, 0, 10)]))
    assert len(pair) == 2


def test_a_loop_that_crosses_itself_is_dropped_and_crossing_boards_both_stay() -> None:
    bowtie = _stack(
        [
            _line(0, 0, 10, 0),
            _line(10, 0, 0, 10),
            _line(0, 10, 10, 10),
            _line(10, 10, 0, 0),
        ]
    )
    assert outline_loops_local(bowtie) == ()
    crossing = outline_loops_local(_stack([*_square(0, 0, 10), *_square(5, 5, 10)]))
    assert len(crossing) == 2


def test_an_inverted_outline_does_not_fill_the_crop_box(qapp) -> None:
    del qapp
    stack = _stack([Arc.from_circle(0, 0, 5, aperture=CircleAperture(0.1, unit=MM))])
    stack.layers[0].invert = True
    stack.show_name = False
    stack.show_crop_marks = False
    width, height = stack.size_mm()
    ppm = 8.0
    region = QRectF(0.0, 0.0, width, height)
    outlined = rasterize_stack_artwork(stack, region, ppm)
    # The corner of the square crop sits outside the circle.
    assert outlined.pixelColor(2, 2).alpha() == 0
    center = outlined.pixelColor(int(width * ppm / 2), int(height * ppm / 2))
    assert center.alpha() > 200
    assert center.red() < 40

    stack.frame_shape = FRAME_RECTANGLE
    boxed = rasterize_stack_artwork(stack, region, ppm)
    assert boxed.pixelColor(2, 2).alpha() > 200


def test_a_circle_and_an_arc_are_closed_outlines() -> None:
    circle = outline_loops_local(_stack([Arc.from_circle(0, 0, 5, aperture=None)]))
    assert len(circle) == 1
    assert len(circle[0]) > 8

    arc = Arc(10, 0, 12, 2, 0, 2, clockwise=False, aperture=None, unit=MM)
    rounded = _stack(
        [
            _line(0, 0, 10, 0),
            arc,
            _line(12, 2, 12, 10),
            _line(12, 10, 0, 10),
            _line(0, 10, 0, 0),
        ]
    )
    loops = outline_loops_local(rounded)
    assert len(loops) == 1
    assert len(loops[0]) > 6


def test_a_filled_region_uses_its_boundary() -> None:
    region = Region(outline=[(0, 0), (8, 0), (8, 4), (0, 4)], unit=MM)
    loops = outline_loops_local(_stack([region]))
    assert len(loops) == 1
    left, top, right, bottom = _bounds(loops[0])
    assert right - left == 8
    assert bottom - top == 4


def test_outline_stroke_stays_outside_the_centerline(qapp) -> None:
    del qapp
    stack = _stack(_square(0, 0, 10))
    loops = outline_loops_local(stack)
    band = outline_frame_path(loops, 0.4)
    left, top, right, _bottom = _bounds(loops[0])
    mid_x = (left + right) / 2.0
    assert band.contains(QPointF(mid_x, top - 0.2))
    assert not band.contains(QPointF(mid_x, top + 0.2))
    assert not band.contains(QPointF(mid_x, top - 0.6))
    # A right angle stays sharp: ink sits in the outside corner, not inside the board.
    assert band.contains(QPointF(left - 0.15, top - 0.15))
    assert not band.contains(QPointF(left + 0.15, top + 0.15))


def test_shape_is_one_undo_and_copies_with_the_stack(qapp) -> None:
    del qapp
    document = FilmDocument()
    stack = document.create_stack()
    assert stack.frame_shape == FRAME_OUTLINE
    document.remember()
    stack.frame_shape = FRAME_RECTANGLE
    assert document.undo()
    assert stack.frame_shape == FRAME_OUTLINE
    copy = stack.clone()
    assert copy.frame_shape == FRAME_OUTLINE
    copy.frame_shape = FRAME_RECTANGLE
    assert stack.frame_shape == FRAME_OUTLINE


def test_shape_applies_to_every_selected_stack_and_warns(qapp, fixture_dir: Path) -> None:
    window = MainWindow()
    window._new_sheet()
    window.show()
    copper = window.document.add_files([fixture_dir / "board-F_Cu.gbr"])
    edge = window.document.add_files([fixture_dir / "board-Edge_Cuts.gbr"], new_stack=True)
    window.document.select_stacks([copper.id, edge.id], primary_id=copper.id)
    qapp.processEvents()

    inspector = window.inspector
    assert "shape apply" in inspector.group_hint.text()
    assert inspector.frame_shape.currentData() == FRAME_OUTLINE
    assert inspector.frame_note.isVisible()
    assert inspector.frame_note.text() == "No closed outline. The frame is a rectangle."
    assert inspector.frame_note.styleSheet() == "color: #c42828;"

    inspector.frame_shape.setCurrentIndex(inspector.frame_shape.findData(FRAME_RECTANGLE))
    assert copper.frame_shape == FRAME_RECTANGLE
    assert edge.frame_shape == FRAME_RECTANGLE
    assert not inspector.frame_note.isVisible()

    window.document.select_stacks([edge.id])
    qapp.processEvents()
    inspector.frame_shape.setCurrentIndex(inspector.frame_shape.findData(FRAME_OUTLINE))
    qapp.processEvents()
    assert edge.frame_shape == FRAME_OUTLINE
    assert not inspector.frame_note.isVisible()

    edge.show_frame = False
    window.document.notify_changed()
    qapp.processEvents()
    assert not inspector.frame_shape.isEnabled()
    assert not inspector.frame_note.isVisible()

    empty = window.document.create_stack()
    qapp.processEvents()
    assert empty.frame_shape == FRAME_OUTLINE
    assert not inspector.frame_note.isVisible()
    window.close()


def test_hidden_edge_still_outlines_the_frame(fixture_dir: Path) -> None:
    document = FilmDocument()
    stack = document.add_files([fixture_dir / "board-Edge_Cuts.gbr"])
    stack.layers[0].visible = False
    assert len(outline_loops_local(stack)) == 1


def test_an_arc_is_flattened_onto_the_centerline() -> None:
    objects = [
        _line(0, 0, 10, 0),
        Arc(10, 0, 12, 2, 0, 2, clockwise=False, aperture=None, unit=MM),
        _line(12, 2, 12, 10),
        _line(12, 10, 0, 10),
        _line(0, 10, 0, 0),
    ]
    stack = _stack(objects)
    loops = outline_loops_local(stack)
    assert len(loops) == 1
    bounds = stack.edge_layer().bounds_mm()
    # Midpoint of the quarter circle from (10, 0) to (12, 2) about (10, 2).
    target = (10 + 2 * math.cos(math.radians(-45)), 2 + 2 * math.sin(math.radians(-45)))
    local = (target[0] - bounds[0], bounds[3] - target[1])
    nearest = min(math.dist(local, point) for point in loops[0])
    assert nearest < 0.02


def test_a_sharp_corner_stays_within_two_widths() -> None:
    angle = math.radians(20)
    loop = ((0.0, 0.0), (10.0, 0.0), (10.0 * math.cos(angle), 10.0 * math.sin(angle)))
    width = 1.0
    outer = offset_outward(loop, width)
    assert outer
    for point in outer:
        assert min(math.dist(point, vertex) for vertex in loop) <= 2.0 * width + 1e-6


def test_a_wide_frame_stays_solid_where_it_crosses_itself(qapp) -> None:
    del qapp
    # A 2 mm slot. Each wall's 3 mm frame covers the slot and crosses the other
    # wall. The overlap stays filled. The copper beside the slot stays clear.
    slot = (
        (0.0, 0.0),
        (30.0, 0.0),
        (30.0, 20.0),
        (16.0, 20.0),
        (16.0, 8.0),
        (14.0, 8.0),
        (14.0, 20.0),
        (0.0, 20.0),
    )
    band = outline_frame_path((slot,), 3.0)
    assert band.contains(QPointF(15.0, 12.0))
    assert not band.contains(QPointF(13.0, 12.0))
    assert not band.contains(QPointF(17.0, 12.0))
    assert not band.contains(QPointF(5.0, 10.0))
    assert band.contains(QPointF(-1.0, 10.0))

    # A concave fillet tighter than the frame. The straight wall beside it is
    # still covered; the overlap used to punch a white gap there.
    radius = 1.5
    center = 16.0 + radius
    fillet = [(0.0, 0.0), (40.0, 0.0), (40.0, 16.0), (center, 16.0)]
    steps = 48
    for index in range(1, steps):
        angle = -math.pi / 2.0 + (-math.pi - (-math.pi / 2.0)) * index / steps
        fillet.append((center + radius * math.cos(angle), center + radius * math.sin(angle)))
    fillet.extend([(16.0, 16.0 + radius), (16.0, 40.0), (0.0, 40.0)])
    curved = outline_frame_path((tuple(fillet),), 4.0)
    assert curved.contains(QPointF(18.0, 20.0))
    assert not curved.contains(QPointF(14.0, 20.0))
    assert not curved.contains(QPointF(22.0, 20.0))


def test_a_notch_is_framed_outside_the_board(qapp) -> None:
    del qapp
    # An L. The missing quadrant is outside the board, next to the inside corner.
    loop = ((0.0, 0.0), (20.0, 0.0), (20.0, 8.0), (8.0, 8.0), (8.0, 20.0), (0.0, 20.0))
    band = outline_frame_path((loop,), 0.4)
    assert band.contains(QPointF(8.2, 8.2))
    assert band.contains(QPointF(20.2, 4.0))
    assert not band.contains(QPointF(7.5, 7.5))
    assert not band.contains(QPointF(19.5, 4.0))


def test_a_wide_frame_on_a_fine_outline_stays_small(qapp) -> None:
    del qapp
    count = 3000
    loop = tuple(
        (40.0 * math.cos(2.0 * math.pi * index / count), 40.0 * math.sin(2.0 * math.pi * index / count))
        for index in range(count)
    )
    band = outline_frame_path((loop,), 4.0)
    # The old centered-stroke boolean grew with every crossing. This stays one ring.
    assert band.elementCount() < count * 4
