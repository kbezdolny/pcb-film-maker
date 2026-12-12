from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QMimeData, QPoint, QPointF, QTimer, Qt
from PySide6.QtGui import QColor, QContextMenuEvent, QDragMoveEvent, QDropEvent, QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionViewItem

from pcb_film.sheet.document import FilmDocument
from pcb_film.paint.render import paint_document
from pcb_film.ui.files.layer_list import (
    ROLE_FOLDED,
    ROLE_LAYER,
    ROLE_SHOWN,
    ROLE_STACK,
    ROLE_SUFFIX,
    shorten_file_name,
)
from pcb_film.ui.window.main_window import MainWindow


def _px_per_mm(canvas) -> float:
    origin = canvas.view_transform().map(QPointF(0, 0))
    unit = canvas.view_transform().map(QPointF(1, 0))
    return abs(unit.x() - origin.x())


def test_zoom_is_life_size_on_every_paper(qapp) -> None:
    window = MainWindow()
    window._new_sheet()
    window.resize(1100, 800)
    window.show()
    qapp.processEvents()
    canvas = window.canvas
    canvas._fitted = False
    canvas._zoom = 1.0
    life = canvas._life_pixels_per_mm()
    assert abs(_px_per_mm(canvas) - life) < 1e-4

    window.document.page.set_custom(80.0, 40.0)
    window.document.notify_changed()
    qapp.processEvents()
    assert abs(_px_per_mm(canvas) - life) < 1e-4

    canvas._zoom = 30.0
    assert abs(_px_per_mm(canvas) / life - 30.0) < 1e-4
    window.document.page.apply_preset("A3")
    window.document.notify_changed()
    qapp.processEvents()
    assert abs(_px_per_mm(canvas) / life - 30.0) < 1e-4

    canvas._set_zoom(100.0, QPointF(10, 10), QPointF(0, 0))
    assert canvas._zoom == 30.0
    window.close()


def test_main_window_selection_sync(qapp, fixture_dir: Path) -> None:
    del qapp
    window = MainWindow()
    window._new_sheet()
    doc = window.document
    doc.add_files(
        [
            fixture_dir / "board-F_Cu.gbr",
            fixture_dir / "board-Edge_Cuts.gbr",
        ]
    )
    copper = doc.stacks[0].layers[0]
    edge = doc.stacks[0].layers[1]
    doc.select(doc.stacks[0].id, edge.id)
    assert window.inspector.file_name.plainText() == edge.name
    assert window.canvas.document.selected_layer_id == edge.id

    copper.invert = True
    doc.notify_structure()
    suffixes = [
        window.explorer.list.item(row).data(ROLE_SUFFIX) or ""
        for row in range(window.explorer.list.count())
    ]
    assert any("inverted" in suffix and "[" not in suffix for suffix in suffixes)

    found_copper = False
    for row in range(window.explorer.list.count()):
        item = window.explorer.list.item(row)
        if item.data(ROLE_LAYER) == copper.id:
            found_copper = True
            assert item.data(ROLE_STACK) == doc.stacks[0].id
    assert found_copper
    window.close()


def test_long_path_does_not_widen_the_window(qapp, fixture_dir: Path, tmp_path: Path) -> None:
    window = MainWindow()
    window._new_sheet()
    window.show()
    qapp.processEvents()
    before = window.minimumSizeHint().width()

    folder = tmp_path / ("folder_" + "x" * 60)
    folder.mkdir()
    source = folder / ("board_" + "y" * 80 + ".gbr")
    source.write_bytes((fixture_dir / "board-F_Cu.gbr").read_bytes())
    window.document.add_files([source])
    qapp.processEvents()
    window.updateGeometry()

    assert window.minimumSizeHint().width() <= before + 8
    assert window.inspector.file_path.plainText() == str(source)
    assert window.inspector.file_path.toolTip() == str(source)
    listing = window.explorer.list
    assert listing.textElideMode() == Qt.TextElideMode.ElideMiddle
    row = next(listing.item(index) for index in range(listing.count()) if listing.item(index).data(ROLE_LAYER))
    assert row.toolTip() == source.name
    assert listing.horizontalScrollBar().maximum() == 0
    window.close()


def test_file_rows_pad_the_name_inside_the_row(qapp, fixture_dir: Path) -> None:
    window = MainWindow()
    window._new_sheet()
    window.resize(1100, 800)
    window.show()
    qapp.processEvents()
    window.document.add_files([fixture_dir / "board-F_Cu.gbr"])
    qapp.processEvents()
    listing = window.explorer.list
    first = listing.visualItemRect(listing.item(0))
    second = listing.visualItemRect(listing.item(1))
    # QRect.bottom is the last pixel, so adjacent rows differ by one.
    assert second.top() - first.bottom() <= 1
    option = QStyleOptionViewItem()
    listing.initViewItemOption(option)
    option.rect = first
    text = listing.style().subElementRect(QStyle.SubElement.SE_ItemViewItemText, option, listing)
    assert text.left() >= first.left() + 10
    assert text.top() >= first.top() + 6
    assert text.bottom() <= first.bottom() - 6
    # Selecting the imported file marks that row, not the stack above it.
    assert listing.item(0).background().style() == Qt.BrushStyle.NoBrush
    tint = listing.item(1).background().color()
    assert (tint.red(), tint.green(), tint.blue(), tint.alpha()) == (30, 120, 220, 26)
    # The wash stays inside the row. The corners keep the list colour.
    image = listing.viewport().grab().toImage()
    outside = image.pixelColor(second.left() + 1, second.top() + 1)
    inside = image.pixelColor(second.left() + 10, second.top() + 6)
    # A long name lays the row out past the viewport, so the right inset can sit off screen.
    below = image.pixelColor(second.left() + 10, second.bottom() - 1)
    assert inside.blue() > outside.blue() + 8
    assert abs(below.blue() - outside.blue()) <= 8
    window.close()


def _menu_action(window: MainWindow, item, label: str):
    menu = window.explorer.menu_for(item)
    return next(action for action in menu.actions() if action.text() == label)


def _stack_header(window: MainWindow, stack_id: str):
    listing = window.explorer.list
    for row in range(listing.count()):
        item = listing.item(row)
        if item.data(ROLE_STACK) == stack_id and not item.data(ROLE_LAYER):
            return item
    raise AssertionError(f"no header for {stack_id}")


def _file_row(window: MainWindow, layer_id: str):
    listing = window.explorer.list
    for row in range(listing.count()):
        item = listing.item(row)
        if item.data(ROLE_LAYER) == layer_id:
            return item
    raise AssertionError(f"no row for {layer_id}")


def _right_click_labels(listing, item) -> list[str]:
    labels: list[str] = []

    def close_popup() -> None:
        popup = QApplication.activePopupWidget()
        if popup is not None:
            labels.extend(action.text() for action in popup.actions())
            popup.close()

    pos = listing.visualItemRect(item).center()
    QTimer.singleShot(0, close_popup)
    QApplication.sendEvent(
        listing.viewport(),
        QContextMenuEvent(
            QContextMenuEvent.Reason.Mouse,
            pos,
            listing.viewport().mapToGlobal(pos),
        ),
    )
    return labels


def test_right_click_opens_stack_and_file_menus(qapp, fixture_dir: Path) -> None:
    window = MainWindow()
    window._new_sheet()
    window.resize(1400, 860)
    window.show()
    qapp.processEvents()
    stack = window.document.add_files([fixture_dir / "board-F_Cu.gbr", fixture_dir / "board.drl"])
    qapp.processEvents()
    listing = window.explorer.list
    assert "Add file" in _right_click_labels(listing, _stack_header(window, stack.id))
    assert "Remove file" in _right_click_labels(listing, _file_row(window, stack.layers[0].id))
    window.close()


def test_visible_hides_a_file_and_a_stack(qapp, fixture_dir: Path) -> None:
    window = MainWindow()
    window._new_sheet()
    window.show()
    qapp.processEvents()
    stack = window.document.add_files([fixture_dir / "board-F_Cu.gbr"])
    qapp.processEvents()
    file_visible = _menu_action(window, _file_row(window, stack.layers[0].id), "Visible")
    assert file_visible.isChecked()
    file_visible.trigger()
    assert stack.layers[0].visible is False
    assert window.document.undo()
    assert stack.layers[0].visible is True

    stack_visible = _menu_action(window, _stack_header(window, stack.id), "Visible")
    assert stack_visible.isChecked()
    stack_visible.trigger()
    assert stack.visible is False
    assert window.inspector.stack_visible_check.isChecked() is False
    window.close()


def test_hidden_stack_is_left_off_the_sheet(qapp, fixture_dir: Path) -> None:
    del qapp
    document = FilmDocument()
    stack = document.add_files([fixture_dir / "pour-F_Cu.gbr"])
    stack.show_name = False
    stack.show_frame = False
    stack.show_crop_marks = False

    def ink() -> int:
        image = QImage(400, 400, QImage.Format.Format_ARGB32)
        image.fill(QColor("white"))
        painter = QPainter(image)
        painter.scale(8, 8)
        paint_document(painter, document, highlight_id=None)
        painter.end()
        return image.pixelColor(int((stack.x_mm + 2) * 8), int((stack.y_mm + 2) * 8)).red()

    assert ink() < 40
    stack.visible = False
    assert ink() > 200


def test_file_menu_moves_the_selected_file_down(qapp, fixture_dir: Path) -> None:
    window = MainWindow()
    window._new_sheet()
    window.show()
    qapp.processEvents()
    stack = window.document.add_files(
        [fixture_dir / "board-F_Cu.gbr", fixture_dir / "board.drl"]
    )
    qapp.processEvents()
    _menu_action(window, _file_row(window, stack.layers[0].id), "Move down").trigger()
    assert stack.layers[0].path.name == "board.drl"
    assert stack.layers[1].path.name == "board-F_Cu.gbr"
    window.close()


def test_drop_reorders_without_removing_the_row(qapp, fixture_dir: Path) -> None:
    window = MainWindow()
    window._new_sheet()
    window.show()
    qapp.processEvents()
    stack = window.document.add_files(
        [fixture_dir / "board-F_Cu.gbr", fixture_dir / "board.drl"]
    )
    qapp.processEvents()
    listing = window.explorer.list
    listing.setCurrentRow(1)
    target = listing.visualItemRect(listing.item(2)).center()
    move = QDragMoveEvent(
        target,
        Qt.DropAction.MoveAction,
        QMimeData(),
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    listing.dragMoveEvent(move)
    assert listing._drop_line_y is not None
    event = QDropEvent(
        QPointF(target),
        Qt.DropAction.MoveAction,
        QMimeData(),
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    listing.dropEvent(event)
    qapp.processEvents()

    shown = [
        listing.item(row).data(ROLE_LAYER)
        for row in range(listing.count())
        if listing.item(row).data(ROLE_LAYER)
    ]
    assert shown == [layer.id for layer in stack.layers]
    assert [layer.path.name for layer in stack.layers] == ["board.drl", "board-F_Cu.gbr"]
    window.close()


def test_ctrl_z_restores_a_deleted_stack(qapp, fixture_dir: Path) -> None:
    window = MainWindow()
    window._new_sheet()
    window.show()
    qapp.processEvents()
    stack = window.document.add_files([fixture_dir / "board-F_Cu.gbr"])
    stack_id = stack.id

    name = window.inspector.stack_name
    name.setFocus()
    name.insert("x")
    qapp.processEvents()
    QTest.keyClick(name, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    qapp.processEvents()
    assert name.text() == stack.name
    assert [item.id for item in window.document.stacks] == [stack_id]

    window.explorer.list.setFocus()
    qapp.processEvents()
    QTest.keyClick(window.explorer.list, Qt.Key.Key_Delete)
    qapp.processEvents()
    assert window.document.stacks == []
    QTest.keyClick(window.explorer.list, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    qapp.processEvents()
    assert [item.id for item in window.document.stacks] == [stack_id]
    window.close()


def test_ctrl_y_and_ctrl_shift_z_redo(qapp, fixture_dir: Path) -> None:
    window = MainWindow()
    window._new_sheet()
    window.show()
    qapp.processEvents()
    stack = window.document.add_files([fixture_dir / "board-F_Cu.gbr"])
    stack_id = stack.id
    window.explorer.list.setFocus()
    qapp.processEvents()
    QTest.keyClick(window.explorer.list, Qt.Key.Key_Delete)
    qapp.processEvents()
    assert window.document.undo()
    assert [item.id for item in window.document.stacks] == [stack_id]

    QTest.keyClick(window.explorer.list, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
    qapp.processEvents()
    assert window.document.stacks == []

    assert window.document.undo()
    QTest.keyClick(
        window.explorer.list,
        Qt.Key.Key_Z,
        Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier,
    )
    qapp.processEvents()
    assert window.document.stacks == []

    assert window.document.undo()
    window.document.remember()
    window.document.stacks[0].x_mm += 1.0
    assert window.document.redo() is False
    window.close()


def test_ctrl_z_undoes_a_paste(qapp, fixture_dir: Path) -> None:
    window = MainWindow()
    window._new_sheet()
    window.show()
    qapp.processEvents()
    window.document.add_files([fixture_dir / "board-F_Cu.gbr"])
    window.document.copy_selected_stack()
    window.document.paste_stack()
    assert len(window.document.stacks) == 2
    assert window.document.undo()
    assert len(window.document.stacks) == 1
    window.close()


def test_file_menu_copies_and_duplicates_a_file(qapp, fixture_dir: Path) -> None:
    window = MainWindow()
    window._new_sheet()
    window.show()
    qapp.processEvents()
    stack = window.document.add_files(
        [fixture_dir / "board-F_Cu.gbr", fixture_dir / "board.drl"]
    )
    qapp.processEvents()
    copper = stack.layers[0]
    _menu_action(window, _file_row(window, copper.id), "Copy and paste").trigger()
    assert [layer.path.name for layer in stack.layers] == [
        "board-F_Cu.gbr",
        "board-F_Cu.gbr",
        "board.drl",
    ]
    assert stack.layers[1].id != copper.id
    assert stack.layers[1].invert is copper.invert

    _menu_action(window, _file_row(window, copper.id), "Copy").trigger()
    drill = stack.layers[2]
    _menu_action(window, _file_row(window, drill.id), "Paste").trigger()
    assert [layer.path.name for layer in stack.layers] == [
        "board-F_Cu.gbr",
        "board-F_Cu.gbr",
        "board.drl",
        "board-F_Cu.gbr",
    ]
    window.close()


def test_copy_and_paste_duplicates_the_stack(qapp, fixture_dir: Path) -> None:
    window = MainWindow()
    window._new_sheet()
    window.show()
    qapp.processEvents()
    stack = window.document.add_files(
        [fixture_dir / "board-F_Cu.gbr", fixture_dir / "board.drl"]
    )
    stack.x_mm = 12.0
    stack.y_mm = 18.0
    stack.rotation_deg = 90.0
    stack.mirror = True
    stack.layers[1].invert = False
    qapp.processEvents()

    header = _stack_header(window, stack.id)
    _menu_action(window, header, "Copy").trigger()
    _menu_action(window, _stack_header(window, stack.id), "Paste").trigger()
    assert len(window.document.stacks) == 2
    pasted = window.document.selected_stack()
    assert pasted is not None
    assert pasted.id != stack.id
    assert pasted.name == f"{stack.name} copy"
    assert pasted.x_mm == 20.0
    assert pasted.y_mm == 26.0
    assert pasted.rotation_deg == 90.0
    assert pasted.mirror is True
    assert [layer.path for layer in pasted.layers] == [layer.path for layer in stack.layers]
    assert [layer.id for layer in pasted.layers] != [layer.id for layer in stack.layers]
    assert pasted.layers[1].invert is False

    stack.layers[0].visible = False
    _menu_action(window, _stack_header(window, stack.id), "Paste").trigger()
    second = window.document.stacks[2]
    assert second.layers[0].visible is True
    assert second.name == f"{stack.name} copy 2"
    assert (second.x_mm, second.y_mm) == (28.0, 34.0)
    window.close()


def test_ctrl_c_v_and_delete_act_on_the_stack(qapp, fixture_dir: Path) -> None:
    window = MainWindow()
    window._new_sheet()
    window.show()
    qapp.processEvents()
    window.document.add_files(
        [fixture_dir / "board-F_Cu.gbr", fixture_dir / "board-Edge_Cuts.gbr"]
    )
    window.explorer.list.setFocus()
    qapp.processEvents()
    QTest.keyClick(window.explorer.list, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    QTest.keyClick(window.explorer.list, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
    qapp.processEvents()
    assert len(window.document.stacks) == 2

    name = window.inspector.stack_name
    name.setFocus()
    name.setCursorPosition(0)
    qapp.processEvents()
    QTest.keyClick(name, Qt.Key.Key_Delete)
    assert len(window.document.stacks) == 2

    window.explorer.list.setFocus()
    qapp.processEvents()
    QTest.keyClick(window.explorer.list, Qt.Key.Key_Delete)
    qapp.processEvents()
    assert len(window.document.stacks) == 1
    QTest.keyClick(window.explorer.list, Qt.Key.Key_Delete)
    qapp.processEvents()
    assert window.document.stacks == []
    window.close()


def _three_boards(window: MainWindow, fixture_dir: Path):
    path = fixture_dir / "board-F_Cu.gbr"
    first = window.document.add_files([path])
    second = window.document.add_files([path], new_stack=True)
    third = window.document.add_files([path], new_stack=True)
    return first, second, third


def _page_point(canvas, x: float, y: float) -> QPoint:
    return canvas.view_transform().map(QPointF(x, y)).toPoint()


def _click_row(window: MainWindow, item, modifiers=Qt.KeyboardModifier.NoModifier) -> None:
    listing = window.explorer.list
    QTest.mouseClick(listing.viewport(), Qt.MouseButton.LeftButton, modifiers, listing.visualItemRect(item).center())


def test_group_copy_paste_delete_and_undo(qapp, fixture_dir: Path) -> None:
    del qapp
    window = MainWindow()
    window._new_sheet()
    first, second, third = _three_boards(window, fixture_dir)
    first.x_mm, first.y_mm = 12.0, 18.0
    second.x_mm, second.y_mm = 40.0, 22.0
    third.x_mm, third.y_mm = 70.0, 30.0
    window.document.select_stacks([first.id, second.id], primary_id=second.id)

    window.document.copy_selected_stack()
    copies = window.document.paste_stack()
    assert [(stack.x_mm, stack.y_mm) for stack in copies] == [(20.0, 26.0), (48.0, 30.0)]
    assert copies[0].name == f"{first.name} copy"
    assert set(window.document.selected_stack_ids) == {copies[0].id, copies[1].id}
    assert window.document.selected_stack_id == copies[1].id

    again = window.document.paste_stack()
    assert [(stack.x_mm, stack.y_mm) for stack in again] == [(28.0, 34.0), (56.0, 38.0)]

    window.document.select_stacks([copies[0].id, copies[1].id], primary_id=copies[1].id)
    window.document.remove_selected_stack()
    assert [stack.id for stack in window.document.stacks] == [first.id, second.id, third.id, again[0].id, again[1].id]
    assert window.document.selected_stack_id == again[0].id
    assert window.document.undo()
    assert set(window.document.selected_stack_ids) == {copies[0].id, copies[1].id}
    assert (copies[0].x_mm, copies[1].x_mm) == (20.0, 48.0)
    window.close()


def test_inspector_shifts_every_selected_stack(qapp, fixture_dir: Path) -> None:
    window = MainWindow()
    window._new_sheet()
    window.show()
    qapp.processEvents()
    first, second, _third = _three_boards(window, fixture_dir)
    first.x_mm, second.x_mm = 10.0, 30.0
    first.y_mm, second.y_mm = 10.0, 12.0
    first.rotation_deg, second.rotation_deg = 0.0, 90.0
    first.mirror, second.mirror = False, True
    window.document.select_stacks([first.id, second.id], primary_id=first.id)
    qapp.processEvents()

    assert window.inspector.place_box.title() == "Stack placement (2)"
    assert window.inspector.group_hint.isVisible()
    assert window.inspector.mirror_check.checkState() == Qt.CheckState.PartiallyChecked

    window.inspector.x_spin.setValue(15.0)
    assert (first.x_mm, second.x_mm) == (15.0, 35.0)
    assert (first.y_mm, second.y_mm) == (10.0, 12.0)
    window.inspector.rot_spin.setValue(10.0)
    assert first.rotation_deg == 10.0
    assert second.rotation_deg == 100.0

    window.inspector.stack_name.setText("Front")
    window.inspector.stack_name.editingFinished.emit()
    assert first.name == "Front"
    assert second.name != "Front"

    window.inspector.mirror_check.click()
    assert first.mirror is True
    assert second.mirror is True
    window.close()


def test_paper_selects_boxes_and_moves_stacks(qapp, fixture_dir: Path) -> None:
    window = MainWindow()
    window._new_sheet()
    window.resize(1200, 800)
    window.show()
    qapp.processEvents()
    first, second, third = _three_boards(window, fixture_dir)
    width, height = first.size_mm()
    first.x_mm, first.y_mm = 30.0, 40.0
    second.x_mm, second.y_mm = 30.0 + width + 15.0, 40.0
    third.x_mm, third.y_mm = 30.0, 40.0 + height + 30.0
    window.document.select(None, None)
    qapp.processEvents()
    canvas = window.canvas

    inside = _page_point(canvas, first.x_mm + 2.0, first.y_mm + 2.0)
    assert canvas.rect().contains(inside)
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, inside)
    assert window.document.selected_stack_ids == [first.id]

    other = _page_point(canvas, second.x_mm + 2.0, second.y_mm + 2.0)
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier, other)
    assert set(window.document.selected_stack_ids) == {first.id, second.id}
    assert window.document.selected_stack_id == second.id

    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, inside)
    assert window.document.selected_stack_ids == [first.id]

    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, other)
    assert set(window.document.selected_stack_ids) == {first.id, second.id}
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, other)
    assert set(window.document.selected_stack_ids) == {first.id, second.id}

    start = _page_point(canvas, first.x_mm + 2.0, first.y_mm + 2.0)
    end = start + QPoint(70, 24)
    before = [(stack.x_mm, stack.y_mm) for stack in (first, second, third)]
    QTest.mousePress(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    QTest.mouseMove(canvas, end)
    QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, end)
    qapp.processEvents()
    moved_x = first.x_mm - before[0][0]
    moved_y = first.y_mm - before[0][1]
    assert abs(moved_x) > 0.5 or abs(moved_y) > 0.5
    assert second.x_mm - before[1][0] == pytest.approx(moved_x)
    assert second.y_mm - before[1][1] == pytest.approx(moved_y)
    assert (third.x_mm, third.y_mm) == before[2]
    assert set(window.document.selected_stack_ids) == {first.id, second.id}
    assert window.document.undo()
    assert (first.x_mm, first.y_mm) == before[0]
    assert (second.x_mm, second.y_mm) == before[1]

    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, _page_point(canvas, 5.0, 5.0))
    assert window.document.selected_stack_ids == []

    box_start = _page_point(canvas, 5.0, 5.0)
    box_end = _page_point(canvas, second.x_mm + width + 5.0, first.y_mm + height + 5.0)
    QTest.mousePress(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, box_start)
    QTest.mouseMove(canvas, box_end)
    QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, box_end)
    qapp.processEvents()
    assert set(window.document.selected_stack_ids) == {first.id, second.id}

    second.visible = False
    window.document.notify_changed()
    QTest.mousePress(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, box_start)
    QTest.mouseMove(canvas, box_end)
    QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, box_end)
    qapp.processEvents()
    assert window.document.selected_stack_ids == [first.id]
    window.close()


def test_arrow_keys_move_selected_stacks(qapp, fixture_dir: Path) -> None:
    window = MainWindow()
    window._new_sheet()
    window.show()
    qapp.processEvents()
    first, second, third = _three_boards(window, fixture_dir)
    first.x_mm, first.y_mm = 12.0, 18.0
    second.x_mm, second.y_mm = 40.0, 22.0
    third.x_mm, third.y_mm = 70.0, 30.0
    window.document.select_stacks([first.id, second.id], primary_id=first.id)
    qapp.processEvents()
    origin = [(first.x_mm, first.y_mm), (second.x_mm, second.y_mm), (third.x_mm, third.y_mm)]

    listing = window.explorer.list
    listing.setFocus()
    qapp.processEvents()
    QTest.keyClick(listing, Qt.Key.Key_Right)
    qapp.processEvents()
    assert (first.x_mm, first.y_mm) == (origin[0][0] + 1.0, origin[0][1])
    assert (second.x_mm, second.y_mm) == (origin[1][0] + 1.0, origin[1][1])
    assert (third.x_mm, third.y_mm) == origin[2]
    assert window.document.selected_stack_ids == [first.id, second.id]

    window.canvas.setFocus()
    qapp.processEvents()
    QTest.keyClick(window.canvas, Qt.Key.Key_Down)
    qapp.processEvents()
    assert first.y_mm == origin[0][1] + 1.0
    assert second.y_mm == origin[1][1] + 1.0
    assert third.y_mm == origin[2][1]
    assert window.document.selected_stack_ids == [first.id, second.id]

    QTest.keyClick(window.canvas, Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier)
    qapp.processEvents()
    assert abs(first.x_mm - (origin[0][0] + 1.0 - 0.1)) < 1e-9
    assert abs(second.x_mm - (origin[1][0] + 1.0 - 0.1)) < 1e-9
    assert third.x_mm == origin[2][0]

    listing.setFocus()
    qapp.processEvents()
    QTest.keyClick(listing, Qt.Key.Key_Up, Qt.KeyboardModifier.ShiftModifier)
    qapp.processEvents()
    assert abs(first.y_mm - (origin[0][1] + 1.0 - 0.1)) < 1e-9
    assert abs(second.y_mm - (origin[1][1] + 1.0 - 0.1)) < 1e-9
    assert third.y_mm == origin[2][1]
    assert window.document.selected_stack_ids == [first.id, second.id]

    assert window.document.undo()
    assert (first.x_mm, first.y_mm) == origin[0]
    assert (second.x_mm, second.y_mm) == origin[1]
    assert (third.x_mm, third.y_mm) == origin[2]

    window.document.select(None, None)
    qapp.processEvents()
    QTest.keyClick(window.canvas, Qt.Key.Key_Right)
    qapp.processEvents()
    assert (first.x_mm, first.y_mm) == origin[0]

    window.document.select_stacks([first.id, second.id], primary_id=first.id)
    qapp.processEvents()
    name = window.inspector.stack_name
    name.setFocus()
    name.setCursorPosition(len(name.text()))
    cursor = name.cursorPosition()
    placed = (first.x_mm, second.x_mm)
    QTest.keyClick(name, Qt.Key.Key_Left)
    qapp.processEvents()
    assert name.cursorPosition() == cursor - 1
    assert (first.x_mm, second.x_mm) == placed

    spin = window.inspector.x_spin
    spin.setFocus()
    qapp.processEvents()
    before = (first.x_mm, first.y_mm, second.x_mm, third.x_mm)
    QTest.keyClick(spin.lineEdit(), Qt.Key.Key_Up)
    qapp.processEvents()
    assert abs(first.x_mm - (before[0] + spin.singleStep())) < 1e-9
    assert first.y_mm == before[1]
    assert abs(second.x_mm - (before[2] + spin.singleStep())) < 1e-9
    assert third.x_mm == before[3]
    window.close()


def test_list_ctrl_and_shift_select_stacks(qapp, fixture_dir: Path) -> None:
    window = MainWindow()
    window._new_sheet()
    window.show()
    qapp.processEvents()
    first, second, third = _three_boards(window, fixture_dir)
    qapp.processEvents()

    _click_row(window, _stack_header(window, first.id), Qt.KeyboardModifier.ControlModifier)
    qapp.processEvents()
    assert set(window.document.selected_stack_ids) == {first.id, third.id}
    assert window.document.selected_stack_id == first.id
    tint = _stack_header(window, third.id).background().color()
    assert (tint.red(), tint.green(), tint.blue(), tint.alpha()) == (30, 120, 220, 26)

    _click_row(window, _stack_header(window, first.id), Qt.KeyboardModifier.ControlModifier)
    qapp.processEvents()
    assert window.document.selected_stack_ids == [third.id]

    _click_row(window, _stack_header(window, first.id))
    _click_row(window, _stack_header(window, third.id), Qt.KeyboardModifier.ShiftModifier)
    qapp.processEvents()
    assert window.document.selected_stack_ids == [first.id, second.id, third.id]
    assert window.document.selected_stack_id == third.id

    window.explorer.list.setFocus()
    QTest.keyClick(window.explorer.list, Qt.Key.Key_Escape)
    qapp.processEvents()
    assert window.document.selected_stack_ids == []
    QTest.keyClick(window.explorer.list, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    qapp.processEvents()
    assert window.document.selected_stack_ids == [first.id, second.id, third.id]

    name = window.inspector.stack_name
    name.setFocus()
    name.setText("abcd")
    qapp.processEvents()
    QTest.keyClick(name, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    qapp.processEvents()
    assert name.selectedText() == "abcd"
    assert window.document.selected_stack_ids == [first.id, second.id, third.id]
    window.close()


def _has_file_row(window: MainWindow, layer_id: str) -> bool:
    listing = window.explorer.list
    return any(listing.item(row).data(ROLE_LAYER) == layer_id for row in range(listing.count()))


def _click_stack_arrow(window: MainWindow, stack_id: str) -> None:
    listing = window.explorer.list
    rect = listing.visualItemRect(_stack_header(window, stack_id))
    QTest.mouseClick(
        listing.viewport(),
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
        QPoint(rect.left() + 4, rect.center().y()),
    )


def test_stack_arrow_hides_and_shows_its_files(qapp, fixture_dir: Path) -> None:
    window = MainWindow()
    window._new_sheet()
    window.show()
    qapp.processEvents()
    stack = window.document.add_files(
        [fixture_dir / "board-F_Cu.gbr", fixture_dir / "board.drl"]
    )
    other = window.document.add_files([fixture_dir / "board-Edge_Cuts.gbr"], new_stack=True)
    qapp.processEvents()
    copper = stack.layers[0].id
    assert _has_file_row(window, copper)
    assert _has_file_row(window, other.layers[0].id)

    _click_stack_arrow(window, stack.id)
    qapp.processEvents()
    assert _stack_header(window, stack.id).data(ROLE_FOLDED) is True
    assert not _has_file_row(window, copper)
    assert _has_file_row(window, other.layers[0].id)
    assert window.document.selected_stack_id == other.id

    header = _stack_header(window, stack.id)
    QTest.mouseClick(
        window.explorer.list.viewport(),
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
        window.explorer.list.visualItemRect(header).center(),
    )
    qapp.processEvents()
    assert not _has_file_row(window, copper)
    assert window.document.selected_stack_id == stack.id

    window.document.notify_structure()
    assert not _has_file_row(window, copper)

    _menu_action(window, _stack_header(window, stack.id), "Expand").trigger()
    qapp.processEvents()
    assert _stack_header(window, stack.id).data(ROLE_FOLDED) is False
    assert _has_file_row(window, copper)
    window.close()


def test_file_rows_name_the_file_and_an_eye_shows_a_hidden_one(qapp, fixture_dir: Path) -> None:
    window = MainWindow()
    window._new_sheet()
    window.show()
    qapp.processEvents()
    stack = window.document.add_files([fixture_dir / "board-F_Cu.gbr"])
    qapp.processEvents()
    header = _stack_header(window, stack.id)
    file_row = _file_row(window, stack.layers[0].id)
    assert header.text() == shorten_file_name(stack.name)
    assert "●" not in header.text() and "▸" not in header.text()
    assert file_row.text() == shorten_file_name(stack.layers[0].name)
    assert file_row.data(ROLE_SUFFIX) == "F.Cu"
    assert file_row.data(ROLE_SHOWN) is True
    listing = window.explorer.list
    rect = listing.visualItemRect(file_row)
    # The eye is the column just left of the name, after the chevron gutter.
    eye = QPoint(rect.left() + 40, rect.center().y())
    QTest.mouseClick(listing.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, eye)
    qapp.processEvents()
    assert stack.layers[0].visible is False

    file_row = _file_row(window, stack.layers[0].id)
    rect = listing.visualItemRect(file_row)
    QTest.mouseClick(
        listing.viewport(),
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
        QPoint(rect.left() + 40, rect.center().y()),
    )
    qapp.processEvents()
    assert stack.layers[0].visible is True
    window.close()


def test_unit_box_shows_inches_and_stores_millimetres(qapp, fixture_dir: Path) -> None:
    window = MainWindow()
    window._new_sheet()
    window.show()
    qapp.processEvents()
    stack = window.document.add_files([fixture_dir / "board-F_Cu.gbr"])
    stack.x_mm = 25.4
    window.document.notify_changed()
    qapp.processEvents()

    window.unit_combo.setCurrentText("in")
    qapp.processEvents()
    assert window.width_spin.suffix() == " in"
    assert abs(window.width_spin.value() - (210.0 / 25.4)) < 0.001
    assert window.inspector.x_spin.suffix() == " in"
    assert abs(window.inspector.x_spin.value() - 1.0) < 0.001

    window.inspector.x_spin.setValue(2.0)
    assert abs(stack.x_mm - 50.8) < 0.02

    window.preset_combo.setCurrentText("Custom")
    window.width_spin.setValue(4.0)
    qapp.processEvents()
    assert abs(window.document.page.width_mm - 101.6) < 0.05

    window.unit_combo.setCurrentText("mm")
    qapp.processEvents()
    assert window.inspector.x_spin.suffix() == " mm"
    assert abs(window.inspector.x_spin.value() - 50.8) < 0.05
    assert abs(window.document.page.width_mm - 101.6) < 0.05
    window.close()


def test_ctrl_w_closes_the_current_sheet(qapp) -> None:
    window = MainWindow()
    window._new_sheet()
    window._new_sheet()
    window.resize(900, 600)
    window.show()
    window.activateWindow()
    qapp.processEvents()
    assert window.tabs.count() == 2
    QTest.keyClick(window.canvas, Qt.Key.Key_W, Qt.KeyboardModifier.ControlModifier)
    qapp.processEvents()
    assert window.tabs.count() == 1
    QTest.keyClick(window.canvas, Qt.Key.Key_W, Qt.KeyboardModifier.ControlModifier)
    qapp.processEvents()
    assert window.tabs.count() == 0
    assert window.windowTitle() == "PCB Film"
    window.close()


def test_ctrl_tab_cycles_sheets_from_the_paper_and_the_boxes(qapp, fixture_dir: Path) -> None:
    window = MainWindow()
    window._new_sheet()
    window.resize(900, 600)
    window.show()
    window.activateWindow()
    qapp.processEvents()
    QTest.keyClick(window.canvas, Qt.Key.Key_Tab, Qt.KeyboardModifier.ControlModifier)
    assert window.tabs.currentIndex() == 0

    window._new_sheet()
    window._new_sheet()
    qapp.processEvents()
    assert window.tabs.currentIndex() == 2
    QTest.keyClick(window.canvas, Qt.Key.Key_Tab, Qt.KeyboardModifier.ControlModifier)
    assert window.tabs.currentIndex() == 0
    QTest.keyClick(window.canvas, Qt.Key.Key_Backtab, Qt.KeyboardModifier.ControlModifier)
    assert window.tabs.currentIndex() == 2

    window.document.add_files([fixture_dir / "board-F_Cu.gbr"])
    qapp.processEvents()
    name = window.inspector.stack_name
    name.setFocus()
    qapp.processEvents()
    QTest.keyClick(name, Qt.Key.Key_Tab, Qt.KeyboardModifier.ControlModifier)
    assert window.tabs.currentIndex() == 0

    window.tabs.setCurrentIndex(2)
    qapp.processEvents()
    edit = window.inspector.x_spin.lineEdit()
    assert edit is not None
    edit.setFocus()
    qapp.processEvents()
    QTest.keyClick(edit, Qt.Key.Key_Tab, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
    assert window.tabs.currentIndex() == 1
    window.close()


def _canvas_menu_labels(canvas, pos: QPoint) -> list[str]:
    labels: list[str] = []

    def close_popup() -> None:
        popup = QApplication.activePopupWidget()
        if popup is not None:
            labels.extend(action.text() for action in popup.actions())
            popup.close()

    QTimer.singleShot(0, close_popup)
    QApplication.sendEvent(
        canvas,
        QContextMenuEvent(
            QContextMenuEvent.Reason.Mouse,
            pos,
            canvas.mapToGlobal(pos),
        ),
    )
    # A click that opens nothing still leaves the timer queued. Run it before the next menu.
    QApplication.processEvents()
    return labels


def test_right_click_on_the_board_opens_the_stack_menu(qapp, fixture_dir: Path) -> None:
    window = MainWindow()
    window._new_sheet()
    window.resize(1200, 800)
    window.show()
    qapp.processEvents()
    first, second, third = _three_boards(window, fixture_dir)
    width, height = first.size_mm()
    first.x_mm, first.y_mm = 30.0, 40.0
    second.x_mm, second.y_mm = 30.0 + width + 15.0, 40.0
    third.x_mm, third.y_mm = 30.0, 40.0 + height + 20.0
    window.document.select_stacks([first.id, second.id], primary_id=first.id)
    qapp.processEvents()
    canvas = window.canvas

    on_second = _page_point(canvas, second.x_mm + 2.0, second.y_mm + 2.0)
    labels = _canvas_menu_labels(canvas, on_second)
    assert "Add file" in labels
    assert "Remove stacks" in labels
    assert "Collapse" not in labels
    assert "Expand" not in labels
    assert window.document.selected_stack_id == second.id
    assert set(window.document.selected_stack_ids) == {first.id, second.id}

    on_third = _page_point(canvas, third.x_mm + 2.0, third.y_mm + 2.0)
    labels = _canvas_menu_labels(canvas, on_third)
    assert "Remove stack" in labels
    assert window.document.selected_stack_ids == [third.id]

    above_name = _page_point(canvas, third.x_mm + width / 2.0, third.y_mm - 1.5)
    assert _canvas_menu_labels(canvas, above_name) == []
    assert _canvas_menu_labels(canvas, _page_point(canvas, 5.0, 5.0)) == []
    assert _canvas_menu_labels(canvas, QPoint(4, 4)) == []

    third.visible = False
    hidden = _page_point(canvas, third.x_mm + 2.0, third.y_mm + 2.0)
    assert "Add file" in _canvas_menu_labels(canvas, hidden)
    assert "Invert files" in _canvas_menu_labels(canvas, hidden)
    window.close()


def test_invert_files_flips_every_file_in_the_selection(qapp, fixture_dir: Path) -> None:
    del qapp
    window = MainWindow()
    window._new_sheet()
    document = window.document
    document.add_files(
        [
            fixture_dir / "board-F_Cu.gbr",
            fixture_dir / "board.drl",
        ]
    )
    empty = document.create_stack()
    other = document.add_files([fixture_dir / "board-F_Mask.gbr"], new_stack=True)
    copper, drill = document.stacks[0].layers
    mask = other.layers[0]
    copper.invert = False
    drill.invert = True
    drill.visible = False
    mask.invert = True
    document.select_stacks([document.stacks[0].id, other.id, empty.id], primary_id=document.stacks[0].id)
    assert window.inspector.invert_files_button.isEnabled()

    header = _stack_header(window, document.stacks[0].id)
    stack_menu = window.explorer.menu_for(header)
    labels = [action.text() for action in stack_menu.actions()]
    assert labels[labels.index("Visible") + 1] == "Pin"
    assert labels[labels.index("Pin") + 1] == "Invert files"
    file_menu = window.explorer.menu_for(_file_row(window, copper.id))
    assert all(action.text() != "Invert files" for action in file_menu.actions())

    assert document.invert_selected_files()
    assert copper.invert is True
    assert drill.invert is False
    assert drill.visible is False
    assert mask.invert is False
    assert document.undo()
    assert copper.invert is False
    assert drill.invert is True
    assert mask.invert is True

    document.select(empty.id, None)
    assert window.inspector.invert_files_button.isEnabled() is False
    assert document.invert_selected_files() is False
    window.close()
