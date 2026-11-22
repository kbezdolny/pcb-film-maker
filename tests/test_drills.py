from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPoint
from PySide6.QtGui import QColor, QImage, QPainter

from pcb_film.sheet.document import FilmDocument
from pcb_film.io.gerber_load import load_layer
from pcb_film.paint.render import paint_stack_artwork

_KICAD_DRILL = """\
M48
; DRILL file {KiCad}
; FORMAT={2:4/ absolute / metric / suppress trailing zeros}
METRIC,TZ
T1C0.800
%
T1
X105Y100000
M30
"""


def _render(stack, scale: float = 20.0) -> QImage:
    width, height = stack.size_mm()
    image = QImage(int(width * scale) + 4, int(height * scale) + 4, QImage.Format.Format_ARGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    painter.scale(scale, scale)
    painter.translate(-stack.x_mm, -stack.y_mm)
    paint_stack_artwork(painter, stack)
    painter.end()
    return image


def _pixel(image: QImage, stack, gerber_x: float, gerber_y: float, scale: float) -> QColor:
    bounds = stack.crop_bounds_mm()
    local_x = gerber_x - bounds[0]
    local_y = bounds[3] - gerber_y
    return image.pixelColor(QPoint(int((stack.x_mm + local_x) * scale), int((stack.y_mm + local_y) * scale)))


def test_drill_punches_a_hole_through_copper(qapp, fixture_dir: Path) -> None:
    del qapp
    doc = FilmDocument()
    stack = doc.add_files([fixture_dir / "board-F_Cu.gbr", fixture_dir / "board.drl"])
    stack.x_mm = 0
    stack.y_mm = 0
    scale = 20.0
    image = _render(stack, scale)
    assert _pixel(image, stack, 10.0, 10.0, scale).red() > 200
    assert _pixel(image, stack, 9.2, 10.0, scale).red() < 40


def test_drill_invert_and_order(qapp, fixture_dir: Path) -> None:
    del qapp
    doc = FilmDocument()
    stack = doc.add_files([fixture_dir / "board-F_Cu.gbr", fixture_dir / "board.drl"])
    stack.x_mm = 0
    stack.y_mm = 0
    drill = stack.layers[1]
    assert drill.invert
    scale = 20.0
    assert _pixel(_render(stack, scale), stack, 10.0, 10.0, scale).red() > 200

    drill.invert = False
    assert _pixel(_render(stack, scale), stack, 10.0, 10.0, scale).red() < 40

    drill.invert = True
    doc.select(stack.id, drill.id)
    assert doc.move_selected_layer(-1)
    assert stack.layers[0] is drill
    # Copper now paints over the holes.
    assert _pixel(_render(stack, scale), stack, 10.0, 10.0, scale).red() < 40


def test_drill_file_alone_prints_black_when_not_inverted(qapp, fixture_dir: Path) -> None:
    del qapp
    doc = FilmDocument()
    stack = doc.add_files([fixture_dir / "board.drl"])
    stack.layers[0].invert = False
    stack.x_mm = 0
    stack.y_mm = 0
    scale = 20.0
    image = _render(stack, scale)
    assert _pixel(image, stack, 10.0, 10.0, scale).red() < 40


def test_kicad_fixed_format_drill_is_scaled_in_millimetres(tmp_path: Path) -> None:
    path = tmp_path / "board-PTH.drl"
    path.write_text(_KICAD_DRILL, encoding="ascii")
    layer = load_layer(path)
    x0, y0, x1, y1 = layer.bounds_mm()
    assert x0 == 10.1
    assert y0 == 9.6
    assert x1 == 10.9
    assert y1 == 10.4
