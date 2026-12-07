"""Export choices: which stacks, what the file contains, and the names it is given."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QImageReader, QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QFileDialog, QLabel

from pcb_film.sheet.document import FilmDocument
from pcb_film.export.export import ExportError, export_jpeg, export_png, export_svg, raster_pixel_size
from pcb_film.export.export_plan import (
    ExportSettings,
    content_bounds,
    export_file_names,
    export_scene,
    plan_export,
    sanitize_stack_name,
    settings_after_format,
    settings_after_per_stack,
)
from pcb_film.sheet.page import MM_PER_INCH
from pcb_film.geom.bounds import stack_drawing_bounds
from pcb_film.sheet.stack import BoardStack
from pcb_film.ui.export.action import write_export
from pcb_film.ui.export.export_dialog import ExportDialog, OutsideNameList
from pcb_film.ui.window.main_window import MainWindow


def _board(document: FilmDocument, fixture_dir: Path, name: str | None = None):
    stack = document.add_files(
        [fixture_dir / "board-F_Cu.gbr", fixture_dir / "board-Edge_Cuts.gbr"],
        new_stack=True,
    )
    if name is not None:
        stack.name = name
    return stack


def _view_box(text: str) -> tuple[float, float, float, float]:
    match = re.search(r'viewBox="([^"]+)"', text)
    assert match is not None
    return tuple(float(part) for part in match.group(1).split())  # type: ignore[return-value]


def test_names_keep_spaces_and_drop_illegal_characters() -> None:
    assert sanitize_stack_name("Stack 1") == "Stack 1"
    assert sanitize_stack_name("a/b:c") == "a-b-c"
    assert sanitize_stack_name("Power. ") == "Power"
    assert sanitize_stack_name("   ") == "stack"
    assert sanitize_stack_name("") == "stack"

    first, second, third = BoardStack(name="Power"), BoardStack(name="Power"), BoardStack(name="a/b")
    assert export_file_names("amp", [first, second, third], ".svg") == [
        "amp_Power.svg",
        "amp_Power-2.svg",
        "amp_a-b.svg",
    ]


def test_format_change_and_split_set_whole_paper() -> None:
    current = ExportSettings()
    svg = settings_after_format(current, "svg")
    assert svg.whole_paper is False
    assert settings_after_format(svg, "pdf").whole_paper is True
    split = settings_after_per_stack(ExportSettings("pdf", True, False, 1200), True)
    assert split.per_stack is True
    assert split.whole_paper is False
    assert split.dpi == 1200
    assert settings_after_format(split, "png").whole_paper is False
    restored = settings_after_per_stack(split, False)
    assert restored.whole_paper is True
    assert settings_after_per_stack(ExportSettings("svg", False, True, 600), False).whole_paper is False


def test_hidden_and_empty_stacks_are_left_out(qapp, fixture_dir: Path) -> None:
    del qapp
    document = FilmDocument()
    board = _board(document, fixture_dir, "Board")
    empty = document.create_stack()
    empty.name = "Empty"
    board.visible = False
    document.select(None)
    plan = plan_export(document)
    assert plan.written == ()
    assert plan.outside == ()

    board.visible = True
    document.select(empty.id)
    plan = plan_export(document)
    assert plan.written == ()
    assert plan.outside == ()


def test_a_board_past_the_edge_is_skipped_and_a_flush_board_is_kept(qapp, fixture_dir: Path) -> None:
    del qapp
    document = FilmDocument()
    board = _board(document, fixture_dir, "Board")
    width, height = board.size_mm()
    document.page.set_custom(width, height)
    board.x_mm = 0.0
    board.y_mm = 0.0
    document.select(None)
    assert plan_export(document).written == (board,)

    board.x_mm = -1e-6
    assert plan_export(document).written == (board,)

    board.x_mm = -0.2
    plan = plan_export(document)
    assert plan.written == ()
    assert plan.outside == (board,)

    board.x_mm = 1.0
    assert plan_export(document).outside == (board,)


def test_marks_outside_the_sheet_do_not_skip_the_board(qapp, fixture_dir: Path) -> None:
    del qapp
    document = FilmDocument()
    board = _board(document, fixture_dir, "Board")
    width, height = board.size_mm()
    document.page.set_custom(width, height)
    board.x_mm = 0.0
    board.y_mm = 0.0
    document.select(None)
    assert plan_export(document).written == (board,)
    bounds = stack_drawing_bounds(board)
    # The frame lifts the name 0.4 mm, then the 0.6 mm gap and a 3 mm band. Crop marks
    # reach 3.525 mm and do not move the title, so the name is the top of the drawing.
    assert bounds.top() == pytest.approx(board.y_mm - 4.0, abs=0.02)
    assert bounds.left() == pytest.approx(board.x_mm - 3.525, abs=0.02)


def test_selection_limits_the_file_and_gaps_stay(qapp, fixture_dir: Path) -> None:
    del qapp
    document = FilmDocument()
    first = _board(document, fixture_dir, "First")
    second = _board(document, fixture_dir, "Second")
    document.select(first.id)
    assert plan_export(document).written == (first,)

    document.select(None)
    second.x_mm = first.x_mm + 80.0
    before = content_bounds([first, second]).width()
    second.x_mm += 30.0
    after = content_bounds([first, second]).width()
    assert after == pytest.approx(before + 30.0)


def test_content_svg_is_the_drawing_and_skips_a_board_off_the_sheet(qapp, fixture_dir: Path, tmp_path: Path) -> None:
    del qapp
    document = FilmDocument()
    document.page.set_custom(120.0, 90.0)
    board = _board(document, fixture_dir, "Board")
    board.x_mm = 10.0
    board.y_mm = 12.0
    outside = _board(document, fixture_dir, "Outside")
    outside.x_mm = 200.0
    outside.y_mm = 12.0
    document.select(None)
    plan = plan_export(document)
    assert [stack.name for stack in plan.outside] == ["Outside"]

    dest = tmp_path / "film.svg"
    export_svg(document, dest, stacks=list(plan.written), whole_paper=False)
    left, top, width, height = _view_box(dest.read_text(encoding="utf-8"))
    bounds = content_bounds(plan.written)
    assert left == pytest.approx(0.0)
    assert top == pytest.approx(0.0)
    assert width == pytest.approx(bounds.width(), abs=0.05)
    assert height == pytest.approx(bounds.height(), abs=0.05)
    assert width < 120.0


def test_content_png_is_transparent_and_jpeg_is_white(qapp, fixture_dir: Path, tmp_path: Path) -> None:
    del qapp
    document = FilmDocument()
    document.page.set_custom(80.0, 60.0)
    board = _board(document, fixture_dir, "Board")
    board.x_mm = 5.0
    board.y_mm = 5.0
    document.select(None)
    stacks = list(plan_export(document).written)
    bounds = content_bounds(stacks)

    png = tmp_path / "film.png"
    export_png(document, png, stacks=stacks, whole_paper=False, dpi=300)
    loaded = QImage(str(png))
    assert loaded.size().toTuple() == raster_pixel_size(bounds.width(), bounds.height(), 300)
    assert loaded.pixelColor(0, 0).alpha() == 0
    dpm = round(300 / (MM_PER_INCH / 1000.0))
    assert loaded.dotsPerMeterX() == pytest.approx(dpm, abs=1)

    jpeg = tmp_path / "film.jpg"
    export_jpeg(document, jpeg, stacks=stacks, whole_paper=False, dpi=300)
    jpeg_loaded = QImage(str(jpeg))
    assert jpeg_loaded.pixelColor(0, 0).red() == 255
    assert QImageReader(str(jpeg)).size() == jpeg_loaded.size()


def _render_svg(path: Path, side: int = 80) -> QImage:
    renderer = QSvgRenderer(str(path))
    assert renderer.isValid()
    image = QImage(side, side, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    renderer.render(painter, QRectF(0, 0, side, side))
    painter.end()
    return image


def _color_at(image: QImage, left: float, top: float, width: float, height: float, x_mm: float, y_mm: float):
    px = int((x_mm - left) / width * image.width())
    py = int((y_mm - top) / height * image.height())
    px = min(max(px, 0), image.width() - 1)
    py = min(max(py, 0), image.height() - 1)
    return image.pixelColor(px, py)


def test_clearance_is_transparent_in_a_drawing_and_white_on_paper(qapp, fixture_dir: Path, tmp_path: Path) -> None:
    del qapp
    document = FilmDocument()
    stack = document.add_files([fixture_dir / "pour-F_Cu.gbr"])
    stack.show_name = False
    stack.show_frame = False
    stack.show_crop_marks = False
    stack.x_mm = 10.0
    stack.y_mm = 10.0
    document.select(None)
    stacks = list(plan_export(document).written)
    bounds = content_bounds(stacks)
    center = (stack.x_mm + 10.0, stack.y_mm + 10.0)
    corner = (stack.x_mm + 2.0, stack.y_mm + 2.0)

    png = tmp_path / "pour.png"
    export_png(document, png, stacks=stacks, whole_paper=False, dpi=100)
    loaded = QImage(str(png))
    assert _color_at(loaded, bounds.left(), bounds.top(), bounds.width(), bounds.height(), *center).alpha() == 0
    ink = _color_at(loaded, bounds.left(), bounds.top(), bounds.width(), bounds.height(), *corner)
    assert ink.alpha() > 200
    assert ink.red() < 40

    page = document.page.size_mm()
    paper = tmp_path / "page.png"
    export_png(document, paper, stacks=stacks, whole_paper=True, dpi=72)
    paged = QImage(str(paper))
    hole = _color_at(paged, 0.0, 0.0, page[0], page[1], *center)
    assert hole.red() > 200
    assert hole.alpha() == 255

    jpeg = tmp_path / "pour.jpg"
    export_jpeg(document, jpeg, stacks=stacks, whole_paper=False, dpi=100)
    flat = QImage(str(jpeg))
    assert _color_at(flat, bounds.left(), bounds.top(), bounds.width(), bounds.height(), *center).red() > 200

    svg = tmp_path / "pour.svg"
    export_svg(document, svg, stacks=stacks, whole_paper=False)
    drawn = _render_svg(svg)
    assert drawn.pixelColor(40, 40).alpha() == 0
    svg_ink = drawn.pixelColor(8, 8)
    assert svg_ink.alpha() > 200
    assert svg_ink.red() < 40

    stack.layers[0].invert = True
    inverted_svg = tmp_path / "inverted.svg"
    export_svg(document, inverted_svg, stacks=stacks, whole_paper=False)
    inverted = _render_svg(inverted_svg)
    assert inverted.pixelColor(8, 8).alpha() == 0
    opening = inverted.pixelColor(40, 40)
    assert opening.alpha() > 200
    assert opening.red() < 40


def test_oversized_raster_names_the_chosen_density(qapp, tmp_path: Path) -> None:
    del qapp
    document = FilmDocument()
    document.page.set_custom(400.0, 400.0)
    dest = tmp_path / "huge.png"
    with pytest.raises(ExportError, match="1200 DPI"):
        export_png(document, dest, dpi=1200)
    assert not dest.exists()


def test_dialog_follows_the_format_and_the_split(qapp, fixture_dir: Path) -> None:
    del qapp
    document = FilmDocument()
    board = _board(document, fixture_dir, "Power")
    document.page.set_custom(80.0, 60.0)
    board.x_mm = 5.0
    board.y_mm = 5.0
    document.select(None)
    dialog = ExportDialog(document, "amp", ExportSettings())
    assert dialog.settings() == ExportSettings()
    assert dialog._file.text() == "amp.pdf"

    dialog._format.setCurrentIndex(dialog._format.findData("svg"))
    assert dialog.settings().kind == "svg"
    assert dialog.settings().whole_paper is False
    assert dialog._file.text() == "amp.svg"

    dialog._per_stack.setChecked(True)
    assert dialog.settings().per_stack is True
    assert dialog.settings().whole_paper is False
    assert not dialog._whole.isEnabled()
    assert dialog._file.isHidden()
    assert dialog._file.text() == "amp_Power.svg"

    dialog._per_stack.setChecked(False)
    assert not dialog._file.isHidden()
    assert dialog._whole.isEnabled()
    assert dialog.settings().whole_paper is False
    dialog._format.setCurrentIndex(dialog._format.findData("pdf"))
    assert dialog.settings().whole_paper is True

    dialog._format.setCurrentIndex(dialog._format.findData("png"))
    dialog._dpi.setCurrentIndex(dialog._dpi.findData(1200))
    assert dialog.settings().dpi == 1200
    dialog._format.setCurrentIndex(dialog._format.findData("svg"))
    assert not dialog._dpi.isEnabled()
    assert dialog.settings().dpi == 1200
    dialog.close()


def test_the_export_dialog_does_not_list_stacks_outside_the_paper(qapp, fixture_dir: Path) -> None:
    del qapp
    document = FilmDocument()
    document.page.set_custom(80.0, 60.0)
    board = _board(document, fixture_dir, "Hung")
    board.x_mm = 70.0
    board.y_mm = 5.0
    document.select(None)
    dialog = ExportDialog(document, "amp", ExportSettings())
    assert [label.text() for label in dialog.findChildren(QLabel)].count("Outside the paper") == 0
    assert dialog.findChildren(OutsideNameList) == []
    dialog.close()


def test_a_finished_export_is_remembered_and_a_cancelled_one_is_not(
    monkeypatch, qapp, fixture_dir: Path, tmp_path: Path
) -> None:
    del qapp
    window = MainWindow()
    window._new_sheet()
    window._project_path = tmp_path / "amp.pcbf"
    window.document.page.set_custom(80.0, 60.0)
    board = _board(window.document, fixture_dir, "Power")
    board.x_mm = 5.0
    board.y_mm = 5.0
    window.document.select(None)

    class _Accepted:
        def exec(self) -> QDialog.DialogCode:
            return QDialog.DialogCode.Accepted

        def settings(self) -> ExportSettings:
            return ExportSettings("svg", False, False, 600)

        def plan(self):
            return plan_export(window.document)

    monkeypatch.setattr("pcb_film.ui.export.action.ExportDialog", lambda *args, **kwargs: _Accepted())
    dest = tmp_path / "out.svg"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kwargs: (str(dest), "SVG (*.svg)"))
    window._export()
    assert dest.is_file()
    assert window._export_settings == ExportSettings("svg", False, False, 600)

    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kwargs: ("", ""))
    window._export()
    assert window._export_settings.kind == "svg"
    window.close()


def _place_pair(document: FilmDocument, fixture_dir: Path):
    first = _board(document, fixture_dir, "First")
    second = _board(document, fixture_dir, "Second")
    width, height = first.size_mm()
    document.page.set_custom(width * 2.0 + 30.0, height + 20.0)
    first.x_mm = 10.0
    first.y_mm = 10.0
    second.x_mm = width + 20.0
    second.y_mm = 10.0
    document.select(None)
    return first, second


def test_preview_pages_drawings_and_hides_a_single_file(qapp, fixture_dir: Path) -> None:
    del qapp
    document = FilmDocument()
    first, second = _place_pair(document, fixture_dir)
    plan = plan_export(document)
    single = export_scene(document, plan, ExportSettings(), "amp", 0)
    assert single.show_pager is False
    assert single.include_paper is True
    assert single.red == ()
    assert single.stacks == (first, second)

    split = ExportSettings("pdf", False, True, 600)
    first_page = export_scene(document, plan, split, "amp", 0)
    second_page = export_scene(document, plan, split, "amp", 9)
    assert first_page.show_pager is True
    assert first_page.red == ()
    assert first_page.include_paper is False
    assert first_page.checkerboard is False
    assert first_page.index == 0
    assert first_page.count == 2
    assert first_page.stacks == (first,)
    assert first_page.file_name == "amp_First.pdf"
    assert second_page.index == 1
    assert second_page.stacks == (second,)
    assert second_page.file_name == "amp_Second.pdf"

    png = export_scene(document, plan, ExportSettings("png", False, False, 300), "amp", 0)
    jpeg = export_scene(document, plan, ExportSettings("jpeg", False, False, 1200), "amp", 0)
    assert png.checkerboard is True
    assert jpeg.checkerboard is False
    assert png.fit == jpeg.fit


def test_whole_paper_preview_outlines_a_board_off_the_sheet(qapp, fixture_dir: Path) -> None:
    del qapp
    document = FilmDocument()
    document.page.set_custom(120.0, 90.0)
    board = _board(document, fixture_dir, "Board")
    board.x_mm = 10.0
    board.y_mm = 12.0
    outside = _board(document, fixture_dir, "Outside")
    outside.x_mm = 200.0
    outside.y_mm = 12.0
    document.select(None)
    plan = plan_export(document)
    scene = export_scene(document, plan, ExportSettings(), "amp", 0)
    assert scene.stacks == (board,)
    assert scene.red == (outside,)
    assert scene.include_paper is True
    assert scene.show_pager is False
    assert scene.fit.right() > 120.0

    drawing = export_scene(document, plan, ExportSettings("svg", False, False, 600), "amp", 0)
    assert drawing.red == ()
    assert drawing.checkerboard is True
    assert drawing.stacks == (board,)

    document.select(board.id)
    selected = export_scene(document, plan_export(document), ExportSettings(), "amp", 0)
    assert selected.red == ()
    assert selected.stacks == (board,)

    document.select(outside.id)
    empty = export_scene(document, plan_export(document), ExportSettings(), "amp", 0)
    assert empty.stacks == ()
    assert empty.red == ()
    assert empty.show_pager is False


def test_dialog_pager_steps_through_stack_files(qapp, fixture_dir: Path) -> None:
    document = FilmDocument()
    _place_pair(document, fixture_dir)
    dialog = ExportDialog(document, "amp", ExportSettings())
    assert dialog._pager.isHidden()
    assert not dialog._prev.autoDefault()
    assert not dialog._next.autoDefault()
    assert dialog._prev.focusPolicy() == Qt.FocusPolicy.NoFocus
    dialog._per_stack.setChecked(True)
    assert not dialog._pager.isHidden()
    assert not dialog._slider.isHidden()
    assert dialog._page.value() == 1
    assert dialog._page_count.text() == "/ 2"
    assert dialog._slider.value() == 0
    assert dialog._page.keyboardTracking() is False
    assert dialog._page_file.text() == "amp_First.pdf"
    assert not dialog._prev.isEnabled()
    assert dialog._next.isEnabled()
    dialog._next.click()
    assert dialog._page.value() == 2
    assert dialog._slider.value() == 1
    assert dialog._page_file.text() == "amp_Second.pdf"
    assert not dialog._next.isEnabled()
    dialog._slider.setValue(0)
    assert dialog._page.value() == 1
    assert dialog._page_file.text() == "amp_First.pdf"
    dialog.show()
    qapp.processEvents()
    assert dialog._slider.y() < dialog._prev.y()
    edit = dialog._page.lineEdit()
    assert edit is not None
    edit.setFocus()
    edit.setText("2")
    qapp.processEvents()
    assert dialog._page.value() == 1
    QTest.keyClick(edit, Qt.Key.Key_Return)
    qapp.processEvents()
    assert dialog._page.value() == 2
    assert dialog._file.text() == "amp_First.pdf"
    dialog.close()


def test_outside_list_scrolls_past_six_names(qapp) -> None:
    listing = OutsideNameList([f"Board-{index}-with-a-very-long-stack-name" for index in range(7)])
    listing.resize(180, listing.height())
    listing.show()
    qapp.processEvents()
    assert listing.names()[0].startswith("Board-0")
    assert listing.count() == 7
    assert listing.verticalScrollBar().maximum() > 0
    assert listing.item(0).toolTip() == listing.names()[0]
    listing.close()


def test_a_split_that_fails_keeps_the_files_already_written(qapp, fixture_dir: Path, tmp_path: Path) -> None:
    del qapp
    window = MainWindow()
    window._new_sheet()
    window.document.page.set_custom(80.0, 60.0)
    first = _board(window.document, fixture_dir, "First")
    second = _board(window.document, fixture_dir, "Second")
    first.x_mm = 4.0
    first.y_mm = 4.0
    second.x_mm = 4.0
    second.y_mm = 30.0
    window.document.select(None)
    plan = plan_export(window.document)
    settings = ExportSettings("png", False, True, 300)
    written = tmp_path / "first.png"
    with pytest.raises(ExportError):
        write_export(window.document, settings, plan, [written, tmp_path])
    assert written.is_file()
    assert window._export_settings == ExportSettings()
    window.close()
