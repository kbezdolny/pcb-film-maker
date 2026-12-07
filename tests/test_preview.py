from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QColor, QImage, QPainter

import pcb_film.ui.canvas.artwork_cache as artwork_cache
from pcb_film.sheet.document import FilmDocument
from pcb_film.paint.render import layer_shapes, paint_selection, rasterize_stack_artwork
from pcb_film.ui.canvas.artwork_cache import ArtworkCache
from pcb_film.ui.window.main_window import MainWindow


def _local_color(image, bounds, gerber_x: float, gerber_y: float, ppm: float) -> QColor:
    local_x = gerber_x - bounds[0]
    local_y = bounds[3] - gerber_y
    return image.pixelColor(int(local_x * ppm), int(local_y * ppm))


def _selection_thickness(stack, scale: float) -> int:
    image = QImage(700, 400, QImage.Format.Format_ARGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    painter.translate(24, 30)
    painter.scale(scale, scale)
    paint_selection(painter, stack)
    painter.end()
    runs: list[int] = []
    for x in range(0, image.width(), 3):
        run = 0
        best = 0
        for y in range(image.height()):
            color = image.pixelColor(x, y)
            if color.blue() > 150 and color.red() < 100:
                run += 1
                best = max(best, run)
            else:
                run = 0
        if best:
            runs.append(best)
    assert runs
    runs.sort()
    return runs[len(runs) // 2]


def test_selection_line_does_not_thicken_when_zoomed(qapp, fixture_dir: Path) -> None:
    del qapp
    doc = FilmDocument()
    stack = doc.add_files([fixture_dir / "board-Edge_Cuts.gbr"])
    near = _selection_thickness(stack, 2.0)
    far = _selection_thickness(stack, 8.0)
    assert far <= near + 1


def test_layer_shapes_are_built_once(qapp, fixture_dir: Path) -> None:
    del qapp
    doc = FilmDocument()
    stack = doc.add_files([fixture_dir / "board-F_Cu.gbr"])
    layer = stack.layers[0]
    bounds = stack.crop_bounds_mm()
    first = layer_shapes(layer, bounds)
    assert layer_shapes(layer, bounds) is first
    layer.invert = not layer.invert
    assert layer_shapes(layer, bounds) is first


def test_square_pad_inside_pour_stays_solid(qapp, tmp_path: Path) -> None:
    del qapp
    # A square pad and the pour are both dark. They must be painted separately;
    # one combined winding fill punches the pad out as a square hole.
    gerber = """\
G04 pour with a square pad*
%FSLAX46Y46*%
%MOMM*%
%LPD*%
G36*
X0Y0D02*
X10000000Y0D01*
X10000000Y10000000D01*
X0Y10000000D01*
X0Y0D01*
G37*
%ADD10R,2.000000X2.000000*%
D10*
X5000000Y5000000D03*
%ADD11C,1.600000*%
D11*
X2000000Y2000000D03*
M02*
"""
    path = tmp_path / "pad-F_Cu.gbr"
    path.write_text(gerber, encoding="ascii")
    doc = FilmDocument()
    stack = doc.add_files([path])
    ppm = 10.0
    width, height = stack.size_mm()
    image = rasterize_stack_artwork(stack, QRectF(0.0, 0.0, width, height), ppm)
    bounds = stack.crop_bounds_mm()
    assert _local_color(image, bounds, 5.0, 5.0, ppm).red() < 40
    assert _local_color(image, bounds, 5.0, 5.0, ppm).alpha() > 200
    assert _local_color(image, bounds, 1.0, 8.0, ppm).red() < 40
    assert _local_color(image, bounds, 2.0, 2.0, ppm).red() < 40


def test_raster_keeps_pour_clearance(qapp, fixture_dir: Path) -> None:
    del qapp
    doc = FilmDocument()
    stack = doc.add_files([fixture_dir / "pour-F_Cu.gbr"])
    ppm = 8.0
    width, height = stack.size_mm()
    image = rasterize_stack_artwork(stack, QRectF(0.0, 0.0, width, height), ppm)
    bounds = stack.crop_bounds_mm()
    hole = _local_color(image, bounds, 10.0, 10.0, ppm)
    assert hole.alpha() == 0
    ink = _local_color(image, bounds, 2.0, 2.0, ppm)
    assert ink.red() < 40
    assert ink.alpha() > 200


def test_raster_drill_punches_copper(qapp, fixture_dir: Path) -> None:
    del qapp
    doc = FilmDocument()
    stack = doc.add_files([fixture_dir / "board-F_Cu.gbr", fixture_dir / "board.drl"])
    ppm = 20.0
    width, height = stack.size_mm()
    image = rasterize_stack_artwork(stack, QRectF(0.0, 0.0, width, height), ppm)
    bounds = stack.crop_bounds_mm()
    hole = _local_color(image, bounds, 10.0, 10.0, ppm)
    assert hole.alpha() == 0
    copper = _local_color(image, bounds, 9.2, 10.0, ppm)
    assert copper.red() < 40
    assert copper.alpha() > 200


def test_inverted_copper_is_a_hole(qapp, fixture_dir: Path) -> None:
    del qapp
    doc = FilmDocument()
    stack = doc.add_files([fixture_dir / "pour-F_Cu.gbr"])
    stack.layers[0].invert = True
    ppm = 8.0
    width, height = stack.size_mm()
    image = rasterize_stack_artwork(stack, QRectF(0.0, 0.0, width, height), ppm)
    bounds = stack.crop_bounds_mm()
    # The pour was ink. Inverted, that region is bare film.
    assert _local_color(image, bounds, 2.0, 2.0, ppm).alpha() == 0
    # The opening was bare. Inverted, it is ink.
    ink = _local_color(image, bounds, 10.0, 10.0, ppm)
    assert ink.alpha() > 200
    assert ink.red() < 40


def test_copies_share_one_picture_and_a_drag_keeps_it(qapp, fixture_dir: Path, monkeypatch) -> None:
    del qapp
    doc = FilmDocument()
    stack = doc.add_files([fixture_dir / "pour-F_Cu.gbr"])
    clone = stack.clone()
    doc.stacks.append(clone)
    calls = {"n": 0}
    real = artwork_cache.rasterize_stack_artwork

    def wrapped(*args, **kwargs):  # noqa: ANN002, ANN003
        calls["n"] += 1
        return real(*args, **kwargs)

    monkeypatch.setattr(artwork_cache, "rasterize_stack_artwork", wrapped)
    held = {"on": True}
    rebuild = {"on": False}
    visible = QRectF(0.0, 0.0, 4.0, 4.0)
    cache = ArtworkCache(
        lambda: 400.0,
        lambda _stack: visible,
        lambda _ms: None,
        lambda: rebuild["on"],
        lambda: held["on"],
    )
    image = QImage(8, 8, QImage.Format.Format_ARGB32_Premultiplied)
    painter = QPainter(image)
    cache.paint(painter, stack)
    cache.paint(painter, clone)
    painter.end()
    assert calls["n"] == 1
    shared = cache.rasters[stack.id].image
    assert cache.rasters[clone.id].image is shared

    stack.x_mm += 30.0
    painter = QPainter(image)
    cache.paint(painter, stack)
    painter.end()
    assert cache.rasters[stack.id].image is shared
    assert calls["n"] == 1

    held["on"] = False
    rebuild["on"] = True
    painter = QPainter(image)
    cache.paint(painter, stack)
    painter.end()
    sharpened = cache.rasters[stack.id]
    assert sharpened.image is not shared
    assert sharpened.for_ppm > cache._shared[sharpened.signature].for_ppm


def test_preview_reuses_artwork_while_moving(qapp, fixture_dir: Path) -> None:
    window = MainWindow()
    window._new_sheet()
    window.show()
    window.canvas.resize(800, 600)
    qapp.processEvents()
    stack = window.document.add_files([fixture_dir / "pour-F_Cu.gbr"])
    qapp.processEvents()
    window.canvas.repaint()
    assert window.canvas.width() > 100
    first = window.canvas._rasters[stack.id].image

    window.canvas._pan += QPointF(40, 25)
    window.canvas.repaint()
    assert window.canvas._rasters[stack.id].image is first

    stack.x_mm += 3.0
    window.document.notify_changed()
    window.canvas.repaint()
    assert window.canvas._rasters[stack.id].image is first

    window.canvas._fitted = False
    window.canvas._zoom = 2.0
    window.canvas.repaint()
    assert window.canvas._rasters[stack.id].image is first

    window.canvas._refine_now = True
    window.canvas.repaint()
    zoomed = window.canvas._rasters[stack.id].image
    assert zoomed is not first

    stack.layers[0].invert = True
    window.document.notify_changed()
    window.canvas.repaint()
    inverted = window.canvas._rasters[stack.id].image
    assert inverted is not zoomed
    window.canvas.repaint()
    assert window.canvas._rasters[stack.id].image is inverted
    window.close()
