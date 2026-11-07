from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QMimeData, QPointF, Qt
from PySide6.QtGui import QDragMoveEvent, QDropEvent
from PySide6.QtTest import QTest

from pcb_film.ui.file_explorer import ROLE_LAYER, ROLE_STACK
from pcb_film.ui.main_window import MainWindow


def _px_per_mm(canvas) -> float:
    origin = canvas.view_transform().map(QPointF(0, 0))
    unit = canvas.view_transform().map(QPointF(1, 0))
    return abs(unit.x() - origin.x())


def test_zoom_is_life_size_on_every_paper(qapp) -> None:
    window = MainWindow()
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
    assert "inverted" in window.explorer.list.item(2).text() or "inverted" in window.explorer.list.item(1).text()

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
    window.close()


def test_down_button_reorders_the_selected_file(qapp, fixture_dir: Path) -> None:
    window = MainWindow()
    window.show()
    qapp.processEvents()
    stack = window.document.add_files(
        [fixture_dir / "board-F_Cu.gbr", fixture_dir / "board.drl"]
    )
    window.document.select(stack.id, stack.layers[0].id)
    qapp.processEvents()
    QTest.mouseClick(window.explorer.down_button, Qt.MouseButton.LeftButton)
    assert stack.layers[0].path.name == "board.drl"
    assert stack.layers[1].path.name == "board-F_Cu.gbr"
    window.close()


def test_drop_reorders_without_removing_the_row(qapp, fixture_dir: Path) -> None:
    window = MainWindow()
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
    window.show()
    qapp.processEvents()
    window.document.add_files([fixture_dir / "board-F_Cu.gbr"])
    window.document.copy_selected_stack()
    window.document.paste_stack()
    assert len(window.document.stacks) == 2
    assert window.document.undo()
    assert len(window.document.stacks) == 1
    window.close()


def test_copy_and_paste_duplicates_the_stack(qapp, fixture_dir: Path) -> None:
    window = MainWindow()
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

    window.explorer.copy_button.click()
    window.explorer.paste_button.click()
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
    window.explorer.paste_button.click()
    second = window.document.stacks[2]
    assert second.layers[0].visible is True
    assert second.name == f"{stack.name} copy 2"
    assert (second.x_mm, second.y_mm) == (28.0, 34.0)
    window.close()


def test_ctrl_c_v_and_delete_act_on_the_stack(qapp, fixture_dir: Path) -> None:
    window = MainWindow()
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
