from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter

from pcb_film.sheet.document import FilmDocument
from pcb_film.paint.render import name_band_mm, paint_stack_overlays
from pcb_film.sheet.stack import BoardStack


def _ink_bounds_mm(stack: BoardStack, scale: float) -> QRectF | None:
    image = QImage(1200, 800, QImage.Format.Format_ARGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    painter.scale(scale, scale)
    paint_stack_overlays(painter, stack)
    painter.end()
    xs: list[int] = []
    ys: list[int] = []
    for y in range(image.height()):
        for x in range(image.width()):
            # A thin stroke is only a pixel or two tall at a coarse scale, and
            # antialiasing keeps it gray. Count any mark, not only near-black.
            if image.pixelColor(x, y).red() < 200:
                xs.append(x)
                ys.append(y)
    if not xs:
        return None
    return QRectF(min(xs) / scale, min(ys) / scale, (max(xs) - min(xs) + 1) / scale, (max(ys) - min(ys) + 1) / scale)


def _named_stack(fixture_dir: Path) -> BoardStack:
    doc = FilmDocument()
    stack = doc.add_files([fixture_dir / "board-Edge_Cuts.gbr"])
    stack.x_mm = 15.0
    stack.y_mm = 30.0
    stack.show_frame = False
    stack.show_crop_marks = False
    stack.show_name = True
    stack.name = "A very long board title that must stay inside the label band"
    return stack


def test_name_is_zoom_stable_and_outside_the_board(qapp, fixture_dir: Path) -> None:
    del qapp
    stack = _named_stack(fixture_dir)
    width, _height = stack.size_mm()
    band = name_band_mm(width)
    assert band is not None
    # The band is about 2 mm tall. These scales keep that stroke several
    # pixels high, so the measured size is the outline and not a gray fringe.
    near = _ink_bounds_mm(stack, 10.0)
    far = _ink_bounds_mm(stack, 18.0)
    assert near is not None and far is not None
    assert abs(near.height() - far.height()) < 0.45
    assert abs(near.width() - far.width()) < 1.2
    assert band.left() >= 1.0
    assert band.right() <= width - 1.0
    for ink in (near, far):
        assert ink.left() >= stack.x_mm + 0.6
        assert ink.right() <= stack.x_mm + width - 0.6
        # Band sits above the board, so the title cannot cover copper.
        assert ink.bottom() <= stack.y_mm + 0.3
        assert ink.top() >= stack.y_mm + band.top() - 0.4


def _title_top_mm(stack: BoardStack, scale: float = 8.0) -> float | None:
    """Top of the title ink, in page millimetres. The side inset leaves the crop ticks out."""
    width, _height = stack.size_mm()
    image = QImage(1400, 900, QImage.Format.Format_ARGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    painter.scale(scale, scale)
    paint_stack_overlays(painter, stack)
    painter.end()
    left = int((stack.x_mm + 2.0) * scale)
    right = int((stack.x_mm + max(width - 2.0, 2.0)) * scale)
    tops = [
        y
        for y in range(image.height())
        if y / scale < stack.y_mm - 0.2
        and any(
            image.pixelColor(x, y).red() < 200
            for x in range(max(left, 0), min(right, image.width()))
        )
    ]
    if not tops:
        return None
    return min(tops) / scale


def test_name_ignores_crop_marks_and_still_clears_the_frame(qapp, fixture_dir: Path) -> None:
    del qapp
    stack = _named_stack(fixture_dir)
    plain = _title_top_mm(stack)
    stack.show_crop_marks = True
    marked = _title_top_mm(stack)
    assert plain is not None and marked is not None
    assert abs(plain - marked) < 0.45

    stack.show_frame = True
    stack.frame_width_mm = 2.0
    stack.show_crop_marks = False
    framed = _title_top_mm(stack)
    stack.show_crop_marks = True
    framed_marks = _title_top_mm(stack)
    assert framed is not None and framed_marks is not None
    assert abs(framed - framed_marks) < 0.45
    assert framed < plain - 1.0


def test_name_stays_on_the_left_when_mirrored(qapp, fixture_dir: Path) -> None:
    del qapp
    stack = _named_stack(fixture_dir)
    plain = _ink_bounds_mm(stack, 4.0)
    stack.mirror = True
    mirrored = _ink_bounds_mm(stack, 4.0)
    assert plain is not None and mirrored is not None
    assert abs(plain.left() - mirrored.left()) < 0.6
    assert abs(plain.right() - mirrored.right()) < 0.6
    assert abs(plain.top() - mirrored.top()) < 0.6


def test_name_can_be_hidden(qapp, fixture_dir: Path) -> None:
    del qapp
    stack = _named_stack(fixture_dir)
    stack.show_name = False
    assert _ink_bounds_mm(stack, 4.0) is None
