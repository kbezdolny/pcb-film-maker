"""Array copies the visible selection into a grid of ordinary stacks."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QDialog

from pcb_film.sheet.array import ArrayEdit, tile_size
from pcb_film.sheet.document import FilmDocument
from pcb_film.geom.bounds import stack_page_polygon
from pcb_film.sheet.stack import BoardStack
from pcb_film.ui.array_dialog import ArrayDialog
from pcb_film.ui.window.main_window import MainWindow


def _board(document: FilmDocument, fixture_dir: Path, *, x_mm: float, y_mm: float, name: str) -> BoardStack:
    stack = document.add_files([fixture_dir / "board-Edge_Cuts.gbr"], new_stack=True)
    stack.name = name
    stack.x_mm = x_mm
    stack.y_mm = y_mm
    return stack


def test_grid_steps_by_the_upright_board_and_keeps_the_name(qapp, fixture_dir: Path) -> None:
    del qapp
    document = FilmDocument()
    board = _board(document, fixture_dir, x_mm=10.0, y_mm=20.0, name="Power")
    board.rotation_deg = 90.0
    board.mirror = True
    document.select_ids([board.id])
    width = stack_page_polygon(board).boundingRect().width()
    assert width == pytest.approx(board.size_mm()[1])

    edit = ArrayEdit(document)
    edit.update(3, 2, 2.0, 4.0)
    edit.commit()

    assert len(document.stacks) == 6
    clones = document.stacks[1:]
    expect = [(1, 0), (2, 0), (0, 1), (1, 1), (2, 1)]
    step_x = width + 2.0
    step_y = stack_page_polygon(board).boundingRect().height() + 4.0
    for clone, (column, row) in zip(clones, expect, strict=True):
        assert clone.name == "Power"
        assert clone.mirror is True
        assert clone.rotation_deg == 90.0
        assert clone.x_mm == pytest.approx(10.0 + column * step_x)
        assert clone.y_mm == pytest.approx(20.0 + row * step_y)
        assert clone.id != board.id
    assert set(document.selected_stack_ids) == {stack.id for stack in document.stacks}
    assert document.undo()
    assert document.stacks == [board]


def test_two_boards_keep_the_inner_gap(qapp, fixture_dir: Path) -> None:
    del qapp
    document = FilmDocument()
    front = _board(document, fixture_dir, x_mm=0.0, y_mm=5.0, name="Front")
    back = _board(document, fixture_dir, x_mm=front.size_mm()[0] + 9.0, y_mm=5.0, name="Back")
    document.select_ids([front.id, back.id])
    width, _height = tile_size([front, back])

    edit = ArrayEdit(document)
    edit.update(2, 1, 2.0, 2.0)
    edit.commit()

    clone_front, clone_back = document.stacks[2:]
    assert clone_front.name == "Front"
    assert clone_back.name == "Back"
    assert clone_front.x_mm == pytest.approx(front.x_mm + width + 2.0)
    assert clone_back.x_mm == pytest.approx(back.x_mm + width + 2.0)
    assert clone_back.x_mm - clone_front.x_mm == pytest.approx(back.x_mm - front.x_mm)


def test_hidden_and_empty_stacks_are_left_out(qapp, fixture_dir: Path) -> None:
    del qapp
    document = FilmDocument()
    board = _board(document, fixture_dir, x_mm=0.0, y_mm=0.0, name="Power")
    hidden = _board(document, fixture_dir, x_mm=80.0, y_mm=0.0, name="Hidden")
    hidden.visible = False
    empty = document.create_stack()
    document.select_ids([board.id, hidden.id, empty.id])

    edit = ArrayEdit(document)
    edit.update(2, 1, 2.0, 2.0)
    edit.commit()

    assert [stack.name for stack in document.stacks] == ["Power", "Hidden", empty.name, "Power"]
    assert document.stacks[-1].x_mm == pytest.approx(board.size_mm()[0] + 2.0)
    assert hidden.x_mm == pytest.approx(80.0)


def test_cancel_puts_the_sheet_back_and_keeps_redo(qapp, fixture_dir: Path) -> None:
    del qapp
    document = FilmDocument()
    board = _board(document, fixture_dir, x_mm=10.0, y_mm=10.0, name="Power")
    document.mark_clean()
    assert document.nudge_selected_stacks(1.0, 0.0)
    assert document.undo()
    assert board.x_mm == pytest.approx(10.0)

    edit = ArrayEdit(document)
    edit.update(3, 2, 2.0, 2.0)
    assert len(document.stacks) == 6
    assert not document.is_dirty()
    edit.cancel()

    assert document.stacks == [board]
    assert document.selected_stack_ids == [board.id]
    assert not document.is_dirty()
    assert document.redo()
    assert board.x_mm == pytest.approx(11.0)


def test_a_gap_change_moves_the_same_copies(qapp, fixture_dir: Path) -> None:
    del qapp
    document = FilmDocument()
    board = _board(document, fixture_dir, x_mm=0.0, y_mm=0.0, name="Power")
    edit = ArrayEdit(document)
    edit.update(2, 1, 2.0, 2.0)
    clone_id = document.stacks[-1].id
    edit.update(2, 1, 5.0, 2.0)
    assert document.stacks[-1].id == clone_id
    assert document.stacks[-1].x_mm == pytest.approx(board.size_mm()[0] + 5.0)
    edit.cancel()


def test_dialog_commits_one_undo_and_cancel_restores(qapp, fixture_dir: Path) -> None:
    del qapp
    document = FilmDocument()
    _board(document, fixture_dir, x_mm=0.0, y_mm=0.0, name="Power")
    document.mark_clean()

    dialog = ArrayDialog(document, "mm")
    dialog._columns.setValue(2)
    assert len(document.stacks) == 2
    assert not document.is_dirty()
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert document.is_dirty()
    assert len(document.stacks) == 2
    assert document.undo()
    assert len(document.stacks) == 1
    assert not document.is_dirty()

    again = ArrayDialog(document, "mm")
    again._columns.setValue(4)
    again._rows.setValue(2)
    assert len(document.stacks) == 8
    again.reject()
    assert len(document.stacks) == 1
    assert not document.is_dirty()


def test_array_dialog_shares_the_screen_picture(qapp, fixture_dir: Path) -> None:
    window = MainWindow()
    window._new_sheet()
    window.resize(900, 700)
    window.show()
    qapp.processEvents()
    stack = window.document.add_files([fixture_dir / "pour-F_Cu.gbr"])
    window.document.select(stack.id)
    window.canvas.repaint()

    dialog = ArrayDialog(window.document, "mm", window)
    assert window.canvas._array_hold is True
    dialog._columns.setValue(3)
    qapp.processEvents()
    window.canvas.repaint()
    images = [window.canvas._rasters[item.id].image for item in window.document.stacks]
    assert len(images) == 3
    assert images[0] is images[1] is images[2]

    dialog.reject()
    assert len(window.document.stacks) == 1
    assert window.canvas._array_hold is False
    dialog.deleteLater()
    window.close()
    window.deleteLater()
    qapp.processEvents()


def test_dialog_stops_at_one_hundred_cells_and_shows_inches(qapp, fixture_dir: Path) -> None:
    del qapp
    document = FilmDocument()
    _board(document, fixture_dir, x_mm=0.0, y_mm=0.0, name="Power")
    dialog = ArrayDialog(document, "mm")
    dialog._columns.setValue(10)
    dialog._rows.setValue(10)
    assert dialog._columns.maximum() == 10
    assert dialog._rows.maximum() == 10
    assert dialog._rows.value() == 10
    assert len(document.stacks) == 100
    dialog.reject()

    inches = ArrayDialog(document, "in")
    assert inches._gap_x.value() == pytest.approx(round(2.0 / 25.4, 3))
    assert inches._gap_x.suffix() == " in"
    inches.reject()


def test_array_command_follows_the_selection(qapp, fixture_dir: Path) -> None:
    del qapp
    window = MainWindow()
    assert [action.text() for action in window.menuBar().actions()] == [
        "File",
        "Tools",
        "Settings",
    ]
    assert not window._array_action.isEnabled()
    window._new_sheet()
    assert not window._array_action.isEnabled()

    window.document.add_files([fixture_dir / "board-Edge_Cuts.gbr"])
    assert window._array_action.isEnabled()
    item = window.explorer.list.item(0)
    menu = window.explorer.menu_for(item)
    labels = [action.text() for action in menu.actions() if not action.isSeparator()]
    assert labels[labels.index("Copy and paste") + 1] == "Array"
    assert window._array_action.shortcut() == QKeySequence("Ctrl+Shift+A")
    array_item = next(action for action in menu.actions() if action.text() == "Array")
    assert array_item.shortcut() == QKeySequence("Ctrl+Shift+A")

    window.document.stacks[0].visible = False
    window.document.notify_structure()
    assert not window._array_action.isEnabled()
    window.close()
