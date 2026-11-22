from __future__ import annotations

import re
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QSettings, QSize, Qt
from PySide6.QtGui import QImage, QImageReader, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton

from pcb_film.geom.align import Span, locked_delta, snap_gaps, snap_move, snap_span
from pcb_film.sheet.document import FilmDocument
from pcb_film.io.drops import GerberDrop, ProjectDrop, RejectedDrop, classify_paths
from pcb_film.export.export import ExportError, export_jpeg, export_png, export_svg, raster_pixel_size
from pcb_film.sheet.page import MM_PER_INCH
from pcb_film.io.recent import RecentEntry, RecentProjects
from pcb_film.geom.rulers import is_major, minor_step
from pcb_film.ui.window.main_window import MainWindow
from pcb_film.ui.window.start_page import StartPage


def _settings(tmp_path: Path) -> QSettings:
    return QSettings(str(tmp_path / "recent.ini"), QSettings.Format.IniFormat)


def test_snap_meets_an_opposite_side_and_ignores_a_far_one() -> None:
    moving = Span(0.0, 10.0)
    near = Span(12.0, 20.0)
    far = Span(40.0, 50.0)
    pull = snap_span(moving, [far, near], 3.0)
    assert pull.delta == pytest.approx(2.0)
    assert pull.guide == pytest.approx(12.0)

    missed = snap_span(moving, [far], 3.0)
    assert missed.delta == 0.0
    assert missed.guide is None


def test_snap_prefers_the_nearer_target_and_meets_centers() -> None:
    moving = Span(0.0, 10.0)
    close = Span(10.4, 18.0)
    farther = Span(11.2, 20.0)
    pull = snap_span(moving, [farther, close], 2.0)
    assert pull.delta == pytest.approx(0.4)
    assert pull.guide == pytest.approx(10.4)

    aligned = snap_span(Span(0.0, 10.0), [Span(-44.5, 55.5)], 1.0)
    assert aligned.delta == pytest.approx(0.5)
    assert aligned.guide == pytest.approx(5.5)


def test_snap_can_sit_flush_with_either_sheet_edge() -> None:
    sheet = Span(0.0, 100.0)
    pull = snap_span(Span(1.0, 11.0), [sheet], 2.0)
    assert pull.delta == pytest.approx(-1.0)
    assert pull.guide == pytest.approx(0.0)

    right = snap_span(Span(88.0, 98.5), [sheet], 2.0)
    assert right.delta == pytest.approx(1.5)
    assert right.guide == pytest.approx(100.0)


def test_gap_repeats_the_interval_on_the_same_row() -> None:
    row = [(Span(0.0, 10.0), Span(0.0, 8.0)), (Span(15.0, 25.0), Span(0.0, 8.0))]
    pull = snap_gaps(Span(29.6, 39.6), Span(0.0, 8.0), row, 1.0, horizontal=True)
    assert pull.delta == pytest.approx(0.4)
    assert pull.guide is None
    assert [(mark.start, mark.end, mark.cross) for mark in pull.gaps] == [
        (10.0, 15.0, 4.0),
        (25.0, 30.0, 4.0),
    ]

    ahead = [
        (Span(20.0, 30.0), Span(0.0, 8.0)),
        (Span(35.0, 45.0), Span(0.0, 8.0)),
    ]
    before = snap_gaps(Span(4.7, 14.7), Span(0.0, 8.0), ahead, 1.0, horizontal=True)
    assert before.delta == pytest.approx(0.3)
    assert [(mark.start, mark.end) for mark in before.gaps] == [(30.0, 35.0), (15.0, 20.0)]


def test_gap_ignores_a_far_interval_and_a_different_row() -> None:
    row = [(Span(0.0, 10.0), Span(0.0, 8.0)), (Span(15.0, 25.0), Span(0.0, 8.0))]
    far = snap_gaps(Span(40.0, 50.0), Span(0.0, 8.0), row, 1.0, horizontal=True)
    assert far.delta == 0.0
    assert far.gaps == ()
    other = snap_gaps(Span(29.6, 39.6), Span(20.0, 28.0), row, 1.0, horizontal=True)
    assert other.gaps == ()


def test_gap_splits_the_space_between_two_stacks_and_a_column() -> None:
    pair = [(Span(0.0, 10.0), Span(0.0, 8.0)), (Span(30.0, 40.0), Span(0.0, 8.0))]
    between = snap_gaps(Span(12.0, 18.0), Span(0.0, 8.0), pair, 6.0, horizontal=True)
    assert between.delta == pytest.approx(5.0)
    assert [(mark.start, mark.end) for mark in between.gaps] == [(10.0, 17.0), (23.0, 30.0)]

    column = [(Span(0.0, 10.0), Span(0.0, 8.0)), (Span(15.0, 25.0), Span(0.0, 8.0))]
    down = snap_gaps(Span(29.5, 39.5), Span(0.0, 8.0), column, 1.0, horizontal=False)
    assert down.delta == pytest.approx(0.5)
    assert down.gaps[0].horizontal is False
    assert [(mark.start, mark.end) for mark in down.gaps] == [(10.0, 15.0), (25.0, 30.0)]


def test_the_nearer_interval_wins_and_a_closer_side_beats_it() -> None:
    row = [
        (Span(0.0, 10.0), Span(0.0, 8.0)),
        (Span(15.0, 25.0), Span(0.0, 8.0)),
        (Span(40.0, 50.0), Span(0.0, 8.0)),
    ]
    nearer = snap_gaps(Span(54.7, 64.7), Span(0.0, 8.0), row, 1.0, horizontal=True)
    assert nearer.delta == pytest.approx(0.3)
    assert (10.0, 15.0) in [(mark.start, mark.end) for mark in nearer.gaps]
    assert (25.0, 40.0) not in [(mark.start, mark.end) for mark in nearer.gaps]

    same_row = row[:2]
    side = snap_move(
        Span(14.8, 24.8),
        Span(0.0, 8.0),
        [Span(14.85, 20.0)],
        same_row,
        1.0,
        horizontal=True,
    )
    assert side.delta == pytest.approx(0.05)
    assert side.guide == pytest.approx(14.85)
    assert side.gaps == ()

    gap = snap_move(
        Span(14.8, 24.8),
        Span(0.0, 8.0),
        [Span(15.5, 30.0)],
        same_row,
        1.0,
        horizontal=True,
    )
    assert gap.delta == pytest.approx(0.2)
    assert gap.guide is None
    assert gap.gaps


def test_shift_keeps_the_drag_on_the_farther_axis() -> None:
    assert locked_delta(3.0, 1.0, shift=False) == (3.0, 1.0)
    assert locked_delta(3.0, 1.0, shift=True) == (3.0, 0.0)
    assert locked_delta(1.0, 4.0, shift=True) == (0.0, 4.0)
    assert locked_delta(-3.0, 2.0, shift=True) == (-3.0, 0.0)
    assert locked_delta(2.0, -2.0, shift=True) == (2.0, 0.0)


def test_minor_step_grows_as_the_pixels_shrink() -> None:
    assert minor_step(100.0, inches=False) == pytest.approx(0.1)
    assert minor_step(10.0, inches=False) == pytest.approx(1.0)
    assert minor_step(0.05, inches=False) == pytest.approx(100.0)
    assert minor_step(80.0, inches=True) == pytest.approx(0.125)
    assert is_major(0.0, 1.0)
    assert is_major(10.0, 1.0)
    assert not is_major(9.0, 1.0)


def test_recent_list_keeps_ten_unique_paths_newest_first(tmp_path: Path) -> None:
    recent = RecentProjects(_settings(tmp_path))
    for index in range(12):
        recent.remember(tmp_path / f"board-{index}.pcbf")
    entries = recent.entries()
    assert len(entries) == 10
    assert entries[0].path.name == "board-11.pcbf"
    assert entries[-1].path.name == "board-2.pcbf"
    recent.remember(tmp_path / "board-5.pcbf")
    names = [entry.path.name for entry in recent.entries()]
    assert names[0] == "board-5.pcbf"
    assert names.count("board-5.pcbf") == 1
    recent.remove(tmp_path / "board-5.pcbf")
    assert "board-5.pcbf" not in [entry.path.name for entry in recent.entries()]
    recent.clear()
    assert recent.entries() == []


def test_drop_kinds() -> None:
    assert classify_paths([]) is None
    projects = classify_paths([Path("a.pcbf"), Path("b.PCBF")])
    assert isinstance(projects, ProjectDrop)
    assert len(projects.paths) == 2
    gerbers = classify_paths([Path("notes.zip"), Path("a.gbr"), Path("b.drl")])
    assert isinstance(gerbers, GerberDrop)
    assert [path.name for path in gerbers.paths] == ["a.gbr", "b.drl"]
    mixed = classify_paths([Path("a.pcbf"), Path("a.gbr")])
    assert isinstance(mixed, RejectedDrop)


def test_png_and_jpeg_are_600_dpi_and_svg_is_millimetres(qapp, tmp_path: Path) -> None:
    del qapp
    doc = FilmDocument()
    doc.remember()
    doc.page.set_custom(20.0, 10.0)
    png = tmp_path / "film.png"
    jpeg = tmp_path / "film.jpg"
    svg = tmp_path / "film.svg"
    export_png(doc, png)
    export_jpeg(doc, jpeg)
    doc.page.set_custom(100.0, 80.0)
    export_svg(doc, svg)
    assert doc.is_dirty()

    expected = raster_pixel_size(20.0, 10.0)
    reader = QImageReader(str(png))
    assert reader.size() == QSize(*expected)
    loaded = QImage(str(png))
    assert loaded.pixelColor(loaded.width() // 2, loaded.height() // 2).red() == 255
    dpm = round(600 / (MM_PER_INCH / 1000.0))
    assert loaded.dotsPerMeterX() == pytest.approx(dpm, abs=1)
    assert loaded.dotsPerMeterY() == pytest.approx(dpm, abs=1)

    jpeg_loaded = QImage(str(jpeg))
    assert jpeg_loaded.size() == QSize(*expected)
    assert jpeg_loaded.dotsPerMeterX() == pytest.approx(dpm, abs=1)

    text = svg.read_text(encoding="utf-8")
    assert re.search(r'viewBox="0 0 100(?:\.0+)? 80(?:\.0+)?"', text)
    assert re.search(r'width="100(?:\.0+)?mm"', text)


def test_oversized_raster_writes_nothing(qapp, tmp_path: Path) -> None:
    del qapp
    doc = FilmDocument()
    doc.page.set_custom(800.0, 800.0)
    dest = tmp_path / "huge.png"
    with pytest.raises(ExportError):
        export_png(doc, dest)
    assert not dest.exists()


def test_launch_shows_the_start_page_and_closing_returns_there(qapp, tmp_path: Path) -> None:
    del qapp
    recent = RecentProjects(_settings(tmp_path))
    window = MainWindow(recent)
    assert window.tabs.count() == 0
    assert window.windowTitle() == "PCB Film"
    assert not window._save_action.isEnabled()
    assert not window._export_actions[0].isEnabled()
    assert window._pages.currentWidget() is window._home

    window._new_sheet()
    assert window.tabs.count() == 1
    assert window.windowTitle() == "Untitled — PCB Film"
    assert window._save_action.isEnabled()
    window._close_tab(0)
    assert window.tabs.count() == 0
    assert window.windowTitle() == "PCB Film"
    window.close()


def _pointer(widget, pos: QPoint, kind: QEvent.Type, button: Qt.MouseButton) -> None:
    buttons = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else button
    QApplication.sendEvent(
        widget,
        QMouseEvent(
            kind,
            QPointF(pos),
            QPointF(widget.mapToGlobal(pos)),
            button,
            buttons,
            Qt.KeyboardModifier.NoModifier,
        ),
    )


def _move(widget, pos: QPoint) -> None:
    _pointer(widget, pos, QEvent.Type.MouseMove, Qt.MouseButton.NoButton)


def test_pointing_hand_follows_clickable_controls(qapp, fixture_dir: Path, tmp_path: Path) -> None:
    hand = Qt.CursorShape.PointingHandCursor
    arrow = Qt.CursorShape.ArrowCursor
    window = MainWindow(RecentProjects(_settings(tmp_path)))
    window.resize(1200, 800)
    window.show()
    qapp.processEvents()

    buttons = {button.text(): button for button in window._home.findChildren(QPushButton)}
    buttons["New"].ensurePolished()
    buttons["Open"].ensurePolished()
    assert buttons["New"].cursor().shape() == hand
    assert buttons["Open"].cursor().shape() == hand

    path = tmp_path / "front.pcbf"
    path.write_bytes(b"")
    window._home.set_entries([RecentEntry(path, "2026-11-08T18:40:00")])
    qapp.processEvents()
    recent = window._home._list
    _move(recent.viewport(), recent.visualItemRect(recent.item(0)).center())
    assert recent.viewport().cursor().shape() == hand

    bar = window.menuBar()
    _move(bar, QPoint(bar.width() - 4, max(0, bar.height() // 2)))
    assert bar.cursor().shape() == arrow
    file_menu = bar.actions()[0].menu()
    assert file_menu is not None
    _move(bar, bar.actionGeometry(bar.actions()[0]).center())
    assert bar.cursor().shape() == hand
    file_menu.show()
    qapp.processEvents()
    save = next(action for action in file_menu.actions() if action.text() == "Save")
    new = next(action for action in file_menu.actions() if action.text() == "New")
    _move(file_menu, file_menu.actionGeometry(save).center())
    assert file_menu.cursor().shape() == arrow
    _move(file_menu, file_menu.actionGeometry(new).center())
    assert file_menu.cursor().shape() == hand
    file_menu.close()

    window._new_sheet()
    qapp.processEvents()
    window.explorer.new_stack_button.ensurePolished()
    assert window.explorer.new_stack_button.cursor().shape() == hand
    window.preset_combo.ensurePolished()
    assert window.preset_combo.cursor().shape() == hand
    assert window.preset_combo.view().viewport().cursor().shape() == hand
    window.landscape_check.ensurePolished()
    assert window.landscape_check.cursor().shape() == hand
    window.width_spin.ensurePolished()
    assert window.width_spin.cursor().shape() == arrow
    assert window.width_spin.lineEdit() is not None
    assert window.width_spin.lineEdit().cursor().shape() == Qt.CursorShape.IBeamCursor

    window.preset_combo.setCurrentText("Custom")
    assert window.width_spin.cursor().shape() == hand
    assert window.width_spin.lineEdit().cursor().shape() == Qt.CursorShape.IBeamCursor
    assert window.landscape_check.cursor().shape() == arrow

    tabs = window.tabs
    _move(tabs, tabs.tabRect(0).center())
    assert tabs.cursor().shape() == hand
    idle = QPoint(tabs.width() - 2, tabs.tabRect(0).center().y())
    assert tabs.tabAt(idle) < 0
    _move(tabs, idle)
    assert tabs.cursor().shape() == arrow

    window.document.create_stack()
    qapp.processEvents()
    listing = window.explorer.list
    _move(listing.viewport(), listing.visualItemRect(listing.item(0)).center())
    assert listing.viewport().cursor().shape() == hand
    _move(listing.viewport(), listing.visualItemRect(listing.item(1)).center())
    assert listing.viewport().cursor().shape() == arrow

    window.inspector.visible_check.ensurePolished()
    assert window.inspector.visible_check.cursor().shape() == arrow
    window.document.add_files([fixture_dir / "board-F_Cu.gbr"])
    qapp.processEvents()
    assert window.inspector.visible_check.cursor().shape() == hand

    canvas = window.canvas
    stack = window.document.stacks[-1]
    inside = canvas.view_transform().map(QPointF(stack.x_mm + 2.0, stack.y_mm + 2.0)).toPoint()
    assert canvas.rect().contains(inside)
    _move(canvas, inside)
    assert canvas.cursor().shape() == hand
    _move(canvas, QPoint(2, 2))
    assert canvas.cursor().shape() == arrow
    _move(canvas, inside)
    _pointer(canvas, inside, QEvent.Type.MouseButtonPress, Qt.MouseButton.MiddleButton)
    assert canvas.cursor().shape() == Qt.CursorShape.ClosedHandCursor
    shifted = inside + QPoint(12, 4)
    _move(canvas, shifted)
    assert canvas.cursor().shape() == Qt.CursorShape.ClosedHandCursor
    _pointer(canvas, shifted, QEvent.Type.MouseButtonRelease, Qt.MouseButton.MiddleButton)
    on_stack = canvas._hit_stack(canvas.mm_from_widget(shifted)) is not None
    assert canvas.cursor().shape() == (hand if on_stack else arrow)

    box = QMessageBox(window)
    box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
    yes = box.button(QMessageBox.StandardButton.Yes)
    assert yes is not None
    yes.setEnabled(False)
    yes.ensurePolished()
    assert yes.cursor().shape() == arrow
    yes.setEnabled(True)
    assert yes.cursor().shape() == hand
    box.close()
    window.close()


def test_cross_removes_one_recent_project(qapp, tmp_path: Path, monkeypatch) -> None:
    older = tmp_path / "older.pcbf"
    newer = tmp_path / "newer.pcbf"
    older.write_bytes(b"")
    newer.write_bytes(b"")
    recent = RecentProjects(_settings(tmp_path))
    recent.remember(older)
    recent.remember(newer)
    window = MainWindow(recent)
    window.resize(900, 700)
    window.show()
    qapp.processEvents()
    opened: list[Path] = []
    monkeypatch.setattr(window, "open_project", lambda path: opened.append(Path(path)))

    row = window._home._list.itemWidget(window._home._list.item(0))
    assert row._name._full == "newer.pcbf"
    QTest.mouseClick(row, Qt.MouseButton.LeftButton)
    assert opened == [newer]
    opened.clear()
    QTest.mouseClick(row._remove, Qt.MouseButton.LeftButton)
    qapp.processEvents()
    assert [entry.path.name for entry in recent.entries()] == ["older.pcbf"]
    assert window._home._list.count() == 1
    assert opened == []

    def menu_row(name: str):
        window._fill_recent_menu()
        window._recent_menu.show()
        qapp.processEvents()
        return next(
            action.defaultWidget()
            for action in window._recent_menu.actions()
            if action.defaultWidget() is not None and action.defaultWidget()._name.text() == name
        )

    QTest.mouseClick(menu_row("older.pcbf"), Qt.MouseButton.LeftButton)
    qapp.processEvents()
    assert opened == [older]

    QTest.mouseClick(menu_row("older.pcbf")._remove, Qt.MouseButton.LeftButton)
    qapp.processEvents()
    assert recent.entries() == []
    assert window._home._list.count() == 0
    assert opened == [older]
    window.close()


def test_long_recent_name_keeps_both_ends(qapp, tmp_path: Path) -> None:
    name = "board_" + "y" * 40 + ".pcbf"
    path = tmp_path / name
    path.write_bytes(b"")
    recent = RecentProjects(_settings(tmp_path))
    recent.remember(path)
    window = MainWindow(recent)
    window._fill_recent_menu()
    row = next(
        action.defaultWidget()
        for action in window._recent_menu.actions()
        if action.defaultWidget() is not None
    )
    shown = row._name.text()
    assert shown.startswith("board_")
    assert shown.endswith(".pcbf")
    assert shown != name
    assert "\u2026" in shown
    assert row._name.toolTip() == name
    window.close()


def test_start_page_centers_a_narrow_recent_list(qapp, tmp_path: Path) -> None:
    path = tmp_path / "front.pcbf"
    path.write_bytes(b"")
    missing = tmp_path / "gone.pcbf"
    page = StartPage()
    page.resize(1200, 800)
    page.show()
    qapp.processEvents()
    page.set_entries(
        [
            RecentEntry(path, "2026-11-08T18:40:00"),
            RecentEntry(missing, "2026-11-08T18:00:00"),
        ]
    )
    qapp.processEvents()
    assert page._panel.width() == pytest.approx(page.width() * 0.30, abs=4)
    midpoint = page._panel.x() + page._panel.width() / 2
    assert midpoint == pytest.approx(page.width() / 2, abs=16)

    row = page._list.itemWidget(page._list.item(0))
    assert row._name._full == "front.pcbf"
    assert row._name._mode == Qt.TextElideMode.ElideMiddle
    assert row._path._full == str(path.parent)
    assert row._when.text()
    when_y = row._when.mapTo(row, row._when.rect().center()).y()
    cross_y = row._remove.mapTo(row, row._remove.rect().center()).y()
    assert when_y == pytest.approx(cross_y, abs=1)
    gone = page._list.itemWidget(page._list.item(1))
    assert gone._name._full == "gone.pcbf (missing)"

    chosen: list[str] = []
    page.project_chosen.connect(chosen.append)
    rect = page._list.visualItemRect(page._list.item(0))
    QTest.mouseClick(
        page._list.viewport(),
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
        rect.center(),
    )
    assert chosen == [str(path)]
    page.close()


def test_gerber_drop_adds_to_a_stack_or_places_a_new_one(qapp, fixture_dir: Path, tmp_path: Path) -> None:
    del qapp
    window = MainWindow(RecentProjects(_settings(tmp_path)))
    copper = fixture_dir / "board-F_Cu.gbr"
    edge = fixture_dir / "board-Edge_Cuts.gbr"
    window._import_paths([copper, edge], place=QPointF(4.0, 6.0))
    assert window.tabs.count() == 1
    assert len(window.document.stacks) == 1
    assert len(window.document.stacks[0].layers) == 2
    # The start page has no paper yet, so the new stack uses the usual stagger.
    assert window.document.stacks[0].x_mm == pytest.approx(10.0)
    assert window.document.stacks[0].y_mm == pytest.approx(10.0)

    window._import_paths([copper], place=QPointF(40.0, 55.0))
    assert len(window.document.stacks) == 2
    assert window.document.stacks[1].x_mm == pytest.approx(40.0)
    assert window.document.stacks[1].y_mm == pytest.approx(55.0)

    stack_id = window.document.stacks[0].id
    window._import_paths([fixture_dir / "board.drl"], stack_id=stack_id)
    assert len(window.document.stacks) == 2
    assert len(window.document.stacks[0].layers) == 3
    window.close()


def test_mixed_drop_imports_nothing(qapp, fixture_dir: Path, tmp_path: Path, monkeypatch) -> None:
    del qapp
    window = MainWindow(RecentProjects(_settings(tmp_path)))
    window._new_sheet()
    messages: list[tuple] = []
    monkeypatch.setattr(
        "pcb_film.ui.window.main_window.QMessageBox.warning",
        lambda *args, **kwargs: messages.append(args),
    )
    window._import_paths([tmp_path / "sheet.pcbf", fixture_dir / "board-F_Cu.gbr"])
    assert window.document.stacks == []
    assert messages
    window.close()
