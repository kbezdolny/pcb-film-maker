from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QApplication, QMessageBox, QToolBar, QWidget

from pcb_film.app import StartupError, project_argument
from pcb_film.sheet.document import FilmDocument
from pcb_film.export.export import export_pdf
from pcb_film.sheet.page import PAPER_PRESETS, PaperPreset, adopt_user_preset
from pcb_film.io.project_file import ProjectFileError, load_project, save_project
from pcb_film.io.roles import LayerRole
from pcb_film.sheet.stack import FRAME_OUTLINE, FRAME_RECTANGLE
from pcb_film.ui.window.main_window import MainWindow


def test_project_argument_takes_one_path() -> None:
    assert project_argument(["pcb-film"]) is None
    assert project_argument(["pcb-film", "sheet.pcbf"]) == Path("sheet.pcbf")
    with pytest.raises(StartupError, match="one project"):
        project_argument(["pcb-film", "a.pcbf", "b.pcbf"])


def test_round_trip_keeps_the_sheet_and_the_bytes(qapp, fixture_dir: Path, tmp_path: Path) -> None:
    del qapp
    copper = _stage(fixture_dir, tmp_path, "board-F_Cu.gbr")
    edge = _stage(fixture_dir, tmp_path, "board-Edge_Cuts.gbr")
    drill = _stage(fixture_dir, tmp_path, "board.drl")
    original = {
        "board-F_Cu.gbr": copper.read_bytes(),
        "board-Edge_Cuts.gbr": edge.read_bytes(),
        "board.drl": drill.read_bytes(),
    }

    doc = FilmDocument()
    doc.page.landscape = True
    doc.page.apply_preset("A4")
    doc.add_files([copper, edge, drill])
    doc.create_stack()
    board = doc.stacks[0]
    board.name = "Board A"
    board.x_mm = 12.5
    board.y_mm = 3.0
    board.rotation_deg = 90.0
    board.mirror = True
    board.show_name = False
    board.show_frame = False
    board.frame_width_mm = 1.25
    board.frame_shape = FRAME_RECTANGLE
    board.show_crop_marks = False
    board.visible = False
    board.layers[0].visible = False
    board.layers[0].invert = True
    board.layers[2].invert = False
    doc.stacks[1].name = "Stack 4"
    doc.stacks[1].x_mm = 40.0
    for staged in (copper, edge, drill):
        staged.unlink()

    path = tmp_path / "sheet.pcbf"
    save_project(path, doc)
    loaded = load_project(path)

    assert loaded.page.preset == "A4"
    assert loaded.page.landscape is True
    assert loaded.page.width_mm == PAPER_PRESETS["A4"][1]
    assert loaded.page.height_mm == PAPER_PRESETS["A4"][0]
    assert loaded.stack_serial == 5
    assert len(loaded.stacks) == 2
    restored = loaded.stacks[0]
    assert restored.id != board.id
    assert restored.name == "Board A"
    assert restored.x_mm == 12.5
    assert restored.y_mm == 3.0
    assert restored.rotation_deg == 90.0
    assert restored.mirror is True
    assert restored.show_name is False
    assert restored.show_frame is False
    assert restored.frame_width_mm == 1.25
    assert restored.frame_shape == FRAME_RECTANGLE
    assert loaded.stacks[1].frame_shape == FRAME_OUTLINE
    assert restored.show_crop_marks is False
    assert restored.visible is False
    names = [layer.path.name for layer in restored.layers]
    assert names == ["board-F_Cu.gbr", "board-Edge_Cuts.gbr", "board.drl"]
    assert [layer.role for layer in restored.layers] == [
        LayerRole.COPPER_FRONT,
        LayerRole.EDGE_CUTS,
        LayerRole.DRILL,
    ]
    assert restored.layers[0].visible is False
    assert restored.layers[0].invert is True
    assert restored.layers[2].invert is False
    assert restored.layers[0].id != board.layers[0].id
    for layer in restored.layers:
        assert layer.source_bytes == original[layer.path.name]
        assert str(layer.path) == layer.path.name
    assert loaded.stacks[1].name == "Stack 4"
    assert loaded.stacks[1].layers == []
    assert loaded.stacks[1].x_mm == 40.0

    fresh = FilmDocument()
    fresh.replace_sheet(loaded.page, loaded.stacks, loaded.stack_serial)
    fresh.create_stack()
    assert fresh.stacks[-1].name == "Stack 5"

    payload = _payload(path)
    assert "frame_shape" not in payload["stacks"][0]
    assert payload["stacks"][1]["frame_shape"] == FRAME_OUTLINE


def test_clean_point_follows_undo(qapp) -> None:
    del qapp
    doc = FilmDocument()
    doc.remember()
    doc.page.set_custom(120, 80)
    doc.mark_clean()
    assert not doc.is_dirty()

    doc.remember()
    doc.page.set_custom(130, 90)
    assert doc.is_dirty()
    assert doc.undo()
    assert doc.page.width_mm == 120
    assert not doc.is_dirty()
    assert doc.redo()
    assert doc.is_dirty()
    assert doc.page.width_mm == 130
    assert doc.undo()
    assert doc.undo()
    assert doc.is_dirty()
    assert doc.page.preset == "A4"
    assert doc.page.width_mm == PAPER_PRESETS["A4"][0]


def test_discarded_edit_leaves_a_clean_sheet(qapp) -> None:
    del qapp
    doc = FilmDocument()
    assert doc.remember()
    assert doc.is_dirty()
    doc.discard_checkpoint()
    assert not doc.is_dirty()
    assert not doc.undo()


def test_failed_replace_keeps_the_previous_file(qapp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    del qapp
    doc = FilmDocument()
    path = tmp_path / "sheet.pcbf"
    save_project(path, doc)
    original = path.read_bytes()
    doc.remember()
    doc.page.set_custom(50, 60)

    def boom(_source: str, _dest: str) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("pcb_film.io.project_file.os.replace", boom)
    with pytest.raises(OSError, match="disk full"):
        save_project(path, doc)
    assert path.read_bytes() == original
    assert list(tmp_path.glob(".pcbf-*.tmp")) == []


def test_refuses_a_file_that_is_not_this_format(tmp_path: Path) -> None:
    cases = {
        "version": (
            struct.pack("<4sHI", b"PCBF", 2, 2) + b"{}",
            "format version 2",
        ),
        "magic": (b"ZIP!" + b"\x00" * 8, "not a PCB Film project"),
        "short": (b"PCBF", "incomplete"),
        "cut json": (struct.pack("<4sHI", b"PCBF", 1, 40) + b"{}", "incomplete"),
        "trailing": (_pack(_empty_sheet()) + b"\x00", "damaged"),
        "unknown key": (_pack({**_empty_sheet(), "zoom": 1}), "damaged"),
        "bad role": (
            _pack(_sheet_with_layer("x.gbr", "Nope", 0)),
            "unknown role",
        ),
        "bad paper": (
            _pack(
                {
                    "page": {"preset": "A4", "width_mm": -1, "height_mm": 10, "landscape": False},
                    "stacks": [],
                }
            ),
            "not usable",
        ),
        "bad blob": (
            _pack(_sheet_with_layer("x.gbr", "F.Cu", len(_BROKEN_GERBER)), _BROKEN_GERBER),
            "x.gbr",
        ),
        "short blob": (
            _pack(_sheet_with_layer("x.gbr", "F.Cu", 4), b"no"),
            "incomplete",
        ),
    }
    for name, (payload, message) in cases.items():
        path = tmp_path / f"{name}.pcbf"
        path.write_bytes(payload)
        with pytest.raises(ProjectFileError, match=message):
            load_project(path)


def test_export_pdf_leaves_the_unsaved_mark(qapp, tmp_path: Path) -> None:
    del qapp
    doc = FilmDocument()
    doc.remember()
    doc.page.set_custom(100, 120)
    export_pdf(doc, tmp_path / "film.pdf")
    assert doc.is_dirty()
    assert (tmp_path / "film.pdf").is_file()


def test_window_title_tracks_the_clean_point(qapp) -> None:
    del qapp
    window = MainWindow()
    window._new_sheet()
    assert window.windowTitle() == "Untitled — PCB Film"
    window.document.remember()
    window.document.page.set_custom(80, 90)
    assert window.windowTitle() == "Untitled* — PCB Film"
    assert window.document.undo()
    assert window.windowTitle() == "Untitled — PCB Film"
    window.close()


def test_open_adds_a_tab_beside_a_dirty_sheet(qapp, fixture_dir: Path, tmp_path: Path) -> None:
    del qapp
    source = _stage(fixture_dir, tmp_path, "board-F_Cu.gbr")
    doc = FilmDocument()
    doc.add_files([source])
    saved = tmp_path / "sheet.pcbf"
    save_project(saved, doc)

    window = MainWindow()
    window._new_sheet()
    window.document.add_files([fixture_dir / "board-Edge_Cuts.gbr"])
    window.document.copy_selected_stack()
    first = window.document
    window.unit_combo.setCurrentText("in")
    window.canvas._fitted = False
    window.canvas._zoom = 5.0
    assert window.open_project(saved)
    assert window.tabs.count() == 2
    assert window.tabs.tabText(0).endswith("*")
    assert window.tabs.tabText(1) == "sheet.pcbf"
    assert window.document is not first
    assert window.windowTitle() == "sheet.pcbf — PCB Film"
    assert not window.document.is_dirty()
    assert window.document.selected_stack_id is None
    assert window.unit_combo.currentText() == "in"
    assert window.canvas._fitted is True
    layer = window.document.stacks[0].layers[0]
    window.document.select(window.document.stacks[0].id, layer.id)
    assert window.inspector.file_path.plainText() == "board-F_Cu.gbr"

    window.tabs.setCurrentIndex(0)
    assert window.document is first
    assert window.document.is_dirty()
    assert window.document.has_stack_clipboard()
    assert window.canvas._fitted is False
    assert window.canvas._zoom == 5.0
    assert window.tabs.tabText(0).startswith("Untitled")
    window.close()


def test_open_uses_the_blank_tab_and_focuses_an_open_file(qapp, fixture_dir: Path, tmp_path: Path) -> None:
    del qapp
    source = _stage(fixture_dir, tmp_path, "board-F_Cu.gbr")
    doc = FilmDocument()
    doc.add_files([source])
    saved = tmp_path / "sheet.pcbf"
    save_project(saved, doc)

    window = MainWindow()
    window._new_sheet()
    assert window.open_project(saved)
    assert window.tabs.count() == 1
    assert window.windowTitle() == "sheet.pcbf — PCB Film"
    window._new_sheet()
    assert window.tabs.count() == 2
    assert window.tabs.currentIndex() == 1
    assert window.open_project(saved)
    assert window.tabs.count() == 2
    assert window.tabs.currentIndex() == 0
    assert window.document.stacks[0].layers[0].path.name == "board-F_Cu.gbr"
    window.close()


def test_failed_open_keeps_the_current_sheet(qapp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    del qapp
    window = MainWindow()
    window._new_sheet()
    window.document.remember()
    window.document.page.set_custom(100, 150)
    messages: list[tuple] = []
    monkeypatch.setattr(
        "pcb_film.ui.window.main_window.QMessageBox.warning",
        lambda *args, **_kwargs: messages.append(args),
    )
    bad = tmp_path / "bad.pcbf"
    bad.write_bytes(b"PCBF")
    assert window.open_project(bad) is False
    assert window.document.page.width_mm == 100
    assert window.document.is_dirty()
    assert messages
    window.close()


def test_new_opens_another_tab(qapp) -> None:
    del qapp
    window = MainWindow()
    window._new_sheet()
    window.document.remember()
    window.document.page.set_custom(40, 50)
    first = window.document
    window._new_sheet()
    assert window.tabs.count() == 2
    assert window.tabs.tabText(0) == "Untitled-1*"
    assert window.tabs.tabText(1) == "Untitled-2"
    assert window.document is not first
    assert window.document.page.preset == "A4"
    window.tabs.setCurrentIndex(0)
    assert window.document is first
    assert window.document.page.width_mm == 40
    window.close()


def test_close_discards_a_sheet_and_keeps_the_other(qapp, monkeypatch: pytest.MonkeyPatch) -> None:
    del qapp
    window = MainWindow()
    window._new_sheet()
    window.document.remember()
    window.document.page.set_custom(40, 50)
    window._new_sheet()
    kept = window.document
    _patch_question(monkeypatch, QMessageBox.StandardButton.Discard)
    window._close_tab(0)
    assert window.tabs.count() == 1
    assert window.document is kept
    assert window.document.page.preset == "A4"
    assert window.windowTitle() == "Untitled — PCB Film"
    window.close()


def test_cancel_leaves_the_dirty_sheet(qapp, monkeypatch: pytest.MonkeyPatch) -> None:
    del qapp
    window = MainWindow()
    window._new_sheet()
    window.document.remember()
    window.document.page.set_custom(40, 50)
    _patch_question(monkeypatch, QMessageBox.StandardButton.Cancel)
    window._close_tab(0)
    assert window.tabs.count() == 1
    assert window.document.page.width_mm == 40
    assert window.document.is_dirty()
    window.close()


def test_closing_the_last_sheet_returns_to_the_start_page(qapp, monkeypatch: pytest.MonkeyPatch) -> None:
    del qapp
    window = MainWindow()
    window._new_sheet()
    window.document.remember()
    window.document.page.set_custom(40, 50)
    _patch_question(monkeypatch, QMessageBox.StandardButton.Discard)
    window._close_tab(0)
    assert window.tabs.count() == 0
    assert window.windowTitle() == "PCB Film"
    window.close()


def test_export_and_print_live_in_the_file_menu(qapp) -> None:
    del qapp
    window = MainWindow()
    window._new_sheet()
    bar = [action.text() for action in window.menuBar().actions()]
    assert bar == ["File", "Tools", "Settings"]
    menus = {action.text(): action.menu() for action in window.menuBar().actions()}
    assert menus["Settings"] is None
    file_menu = menus["File"]
    file_labels = [action.text() for action in file_menu.actions() if not action.isSeparator()]
    assert file_labels == ["New", "Open", "Open Recent", "Save", "Save As", "Export", "Print", "Close"]
    export = next(action for action in file_menu.actions() if action.text() == "Export")
    assert export.shortcut() == QKeySequence("Ctrl+E")
    print_action = next(action for action in file_menu.actions() if action.text() == "Print")
    assert print_action.shortcut() == QKeySequence(QKeySequence.StandardKey.Print)
    close_action = next(action for action in file_menu.actions() if action.text() == "Close")
    assert close_action.shortcut() == QKeySequence("Ctrl+W")
    bound = {item.toString() for item in close_action.shortcuts()}
    assert bound == {"Ctrl+W", "Ctrl+F4"}
    toolbar = window.findChild(QToolBar, "Main")
    assert toolbar is not None
    labels = [action.text() for action in toolbar.actions()]
    assert "PDF" not in labels
    assert "Print" not in labels
    sheets = window.findChild(QToolBar, "Sheets")
    assert sheets is not None
    window.close()


def test_workspace_keeps_the_right_sidebar_full_height(qapp) -> None:
    """Open sheets stay left of a sidebar that runs the full workspace height."""
    del qapp
    window = MainWindow()
    window.resize(1400, 860)
    window.show()
    assert not window.inspector.isVisible()
    window._new_sheet()
    app = QApplication.instance()
    assert app is not None
    app.processEvents()

    def _top_left(widget: QWidget):
        return widget.mapTo(window, widget.rect().topLeft())

    def _bottom_right(widget: QWidget):
        return widget.mapTo(window, widget.rect().bottomRight())

    paper = window.findChild(QToolBar, "Main")
    sheets = window.findChild(QToolBar, "Sheets")
    assert paper is not None and sheets is not None
    assert abs(_top_left(window.inspector).y() - _top_left(sheets).y()) <= 4
    assert _bottom_right(window.inspector).y() >= _bottom_right(window.canvas).y() - 4
    assert window.width() - _bottom_right(window.inspector).x() <= 8
    assert _bottom_right(sheets).x() <= _top_left(window.inspector).x() + 8
    assert _top_left(paper).y() >= _bottom_right(window.tabs).y() - 2
    assert _top_left(window.explorer).y() >= _bottom_right(paper).y() - 2
    assert _bottom_right(paper).x() <= _top_left(window.inspector).x() + 8
    assert _top_left(window.explorer).x() < _top_left(window.canvas).x()
    assert _bottom_right(window.canvas).x() <= _top_left(window.inspector).x() + 8
    window._close_tab(0)
    app.processEvents()
    assert not window.inspector.isVisible()
    window.close()


def _stage(fixture_dir: Path, tmp_path: Path, name: str) -> Path:
    dest = tmp_path / "cam" / name
    dest.parent.mkdir(exist_ok=True)
    dest.write_bytes((fixture_dir / name).read_bytes())
    return dest


def _empty_sheet() -> dict:
    return {
        "page": {"preset": "A4", "width_mm": 210.0, "height_mm": 297.0, "landscape": False},
        "stacks": [],
    }


def _sheet_with_layer(name: str, role: str, size: int) -> dict:
    return {
        "page": {"preset": "A4", "width_mm": 210.0, "height_mm": 297.0, "landscape": False},
        "stacks": [
            {
                "name": "Stack 1",
                "x_mm": 0,
                "y_mm": 0,
                "rotation_deg": 0,
                "mirror": False,
                "show_name": True,
                "show_frame": True,
                "frame_width_mm": 0.4,
                "show_crop_marks": True,
                "visible": True,
                "layers": [
                    {"name": name, "role": role, "visible": True, "invert": False, "bytes": size},
                ],
            }
        ],
    }


# A draw with no unit makes both parsers give up, so the project refuses the file.
_BROKEN_GERBER = b"%FSLAX24Y24*%\nG01*\nX0Y0D02*\nX100Y100D01*\nM02*\n"


def test_a_sheet_saved_before_frame_shape_opens_as_a_rectangle(fixture_dir: Path, tmp_path: Path) -> None:
    blob = (fixture_dir / "board-Edge_Cuts.gbr").read_bytes()
    path = tmp_path / "old.pcbf"
    path.write_bytes(_pack(_sheet_with_layer("board-Edge_Cuts.gbr", "Edge.Cuts", len(blob)), blob))
    loaded = load_project(path)
    assert loaded.stacks[0].frame_shape == FRAME_RECTANGLE


def test_a_frame_shape_other_than_outline_is_refused(fixture_dir: Path, tmp_path: Path) -> None:
    blob = (fixture_dir / "board-Edge_Cuts.gbr").read_bytes()
    sheet = _sheet_with_layer("board-Edge_Cuts.gbr", "Edge.Cuts", len(blob))
    sheet["stacks"][0]["frame_shape"] = "rectangle"
    path = tmp_path / "bad.pcbf"
    path.write_bytes(_pack(sheet, blob))
    with pytest.raises(ProjectFileError, match="damaged"):
        load_project(path)


def _payload(path: Path) -> dict:
    raw = path.read_bytes()
    _magic, _version, length = struct.unpack_from("<4sHI", raw)
    return json.loads(raw[10 : 10 + length])


def _pack(payload: dict, blobs: bytes = b"") -> bytes:
    encoded = json.dumps(payload).encode("utf-8")
    return struct.pack("<4sHI", b"PCBF", 1, len(encoded)) + encoded + blobs


class _Question:
    def __init__(self, choice: QMessageBox.StandardButton) -> None:
        self._choice = choice

    def setIcon(self, _icon: object) -> None:
        return None

    def setWindowTitle(self, _title: str) -> None:
        return None

    def setStandardButtons(self, _buttons: object) -> None:
        return None

    def setDefaultButton(self, _button: object) -> None:
        return None

    def button(self, _button: object) -> _Question:
        return self

    def setText(self, _text: str) -> None:
        return None

    def exec(self) -> QMessageBox.StandardButton:
        return self._choice


def test_a_user_preset_is_stored_as_custom(qapp, tmp_path: Path) -> None:
    del qapp
    document = FilmDocument()
    document.page.preset = "Film"
    document.page.landscape = True
    document.page.width_mm = 250.0
    document.page.height_mm = 180.0
    path = tmp_path / "film.pcbf"
    save_project(path, document)
    loaded = load_project(path)
    assert loaded.page.preset == "Custom"
    assert loaded.page.landscape is False
    assert loaded.page.size_mm() == (250.0, 180.0)
    adopt_user_preset(loaded.page, (PaperPreset("id", "Film", 180.0, 250.0),))
    assert loaded.page.preset == "Film"
    assert loaded.page.landscape is True
    assert loaded.page.size_mm() == (250.0, 180.0)


def _patch_question(monkeypatch: pytest.MonkeyPatch, choice: QMessageBox.StandardButton) -> None:
    def factory(*_args: object, **_kwargs: object) -> _Question:
        return _Question(choice)

    factory.Icon = QMessageBox.Icon
    factory.StandardButton = QMessageBox.StandardButton
    monkeypatch.setattr("pcb_film.ui.window.main_window.QMessageBox", factory)
