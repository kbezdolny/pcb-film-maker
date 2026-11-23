"""Theme colours, remembered choices, and hotkey conflicts."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings, QTimer, Qt
from PySide6.QtGui import QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QComboBox,
    QGroupBox,
    QLabel,
    QListWidget,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QToolButton,
)

from pcb_film.io.recent import RecentEntry
from pcb_film.ui.files.layer_list import ROLE_LAYER
from pcb_film.ui.settings.settings_dialog import SettingsDialog

from pcb_film.sheet.page import PaperPreset
from pcb_film.settings.chords import factory_shortcuts, normalize_chord, slot_error
from pcb_film.settings.preferences import Preferences
from pcb_film.settings.theme import FACTORY_BACKDROP, THEMES, apply_theme
from pcb_film.ui.window.main_window import MainWindow


def test_each_theme_uses_its_background_and_readable_text(qapp) -> None:
    cases = (
        ("dark", "#313131", True),
        ("medium-dark", "#525252", True),
        ("medium-light", "#b1b1b1", False),
        ("light", "#e7e7e7", False),
    )
    try:
        for theme_id, background, light_text in cases:
            apply_theme(qapp, theme_id)
            palette = qapp.palette()
            window = palette.color(QPalette.ColorRole.Window)
            ink = palette.color(QPalette.ColorRole.WindowText)
            assert window.name() == background
            assert (ink.value() > window.value()) is light_text
    finally:
        apply_theme(qapp, "dark")


def test_theme_choices_are_colour_squares(qapp) -> None:
    dialog = SettingsDialog(Preferences.factory().snapshot(), lambda *_args: None)
    checked = []
    for theme in THEMES:
        button = dialog.findChild(QPushButton, f"theme-{theme.id}")
        assert button.text() == ""
        assert button.isCheckable()
        assert button.width() == button.height()
        assert theme.background.lower() in button.styleSheet().lower()
        if button.isChecked():
            checked.append(theme.id)
    assert checked == ["dark"]
    dialog.close()
    del qapp


def _text_pixel(label: QLabel):
    """The glyph colour, which is the pixel furthest from the window fill."""
    image = label.grab().toImage()
    background = label.palette().color(QPalette.ColorRole.Window)
    best = None
    best_gap = -1
    for y in range(image.height()):
        for x in range(image.width()):
            color = image.pixelColor(x, y)
            gap = abs(color.value() - background.value())
            if gap > best_gap:
                best = color
                best_gap = gap
    assert best is not None and best_gap > 40
    return best


def test_switching_theme_recolors_the_file_list_and_recent_names(qapp, fixture_dir: Path) -> None:
    window = MainWindow()
    window._new_sheet()
    window.resize(1100, 800)
    window.show()
    qapp.processEvents()
    window.document.add_files([fixture_dir / "board-F_Cu.gbr"])
    window._home.set_entries([RecentEntry(path=fixture_dir / "board-F_Cu.gbr", used_at="2026-01-01T00:00:00")])
    qapp.processEvents()
    try:
        heading = next(
            label for label in window.explorer.findChildren(QLabel) if label.text() == "Uploaded files"
        )
        assert _text_pixel(heading).value() > 200
        apply_theme(qapp, "light")
        qapp.processEvents()
        listing = window.explorer.list
        assert listing.palette().color(QPalette.ColorRole.Window).name() == "#e7e7e7"
        assert listing.viewport().grab().toImage().pixelColor(2, 2).name() == "#e7e7e7"
        name = window._home._list.itemWidget(window._home._list.item(0))._name
        assert name.palette().color(QPalette.ColorRole.WindowText).name() == "#1c1c1c"
        assert _text_pixel(heading).value() < 80
    finally:
        window.close()
        apply_theme(qapp, "dark")


def test_recessed_surfaces_are_darker_than_the_theme(qapp) -> None:
    window = MainWindow()
    window._new_sheet()
    window._new_sheet()
    window.resize(900, 600)
    window.show()
    qapp.processEvents()
    try:
        for theme_id in ("dark", "medium-dark", "medium-light", "light"):
            apply_theme(qapp, theme_id)
            qapp.processEvents()
            palette = qapp.palette()
            surface = palette.color(QPalette.ColorRole.Window)
            recess = palette.color(QPalette.ColorRole.Base)
            assert surface.value() - recess.value() == 8
            assert window.canvas._ruler_fill().name() == recess.name()
            # Native frames and arrows. A combo stylesheet replaced the arrow with a block.
            assert window.unit_combo.styleSheet() == ""
            assert window.tabs.styleSheet() == ""
            spin = window.width_spin.grab().toImage()
            assert spin.pixelColor(2, 2).value() != spin.pixelColor(spin.width() // 2, 4).value()
    finally:
        window.close()
        apply_theme(qapp, "dark")


def test_factory_chords_reject_duplicates_and_shift_on_a_nudge(qapp) -> None:
    del qapp
    shortcuts = factory_shortcuts()
    assert slot_error("export", "primary", "Ctrl+S", shortcuts) == "Used by Save"
    assert slot_error("nudge-left", "primary", "Shift+Left", shortcuts) == "Shift is the fine step"
    assert slot_error("export", "alternate", "Shift+Left", shortcuts) == "Used by Nudge left"
    assert slot_error("nudge-left", "alternate", "Ctrl+Tab", shortcuts) == "Used by Next sheet"
    without_next = dict(shortcuts)
    without_next["next-sheet"] = ("", "")
    assert slot_error("nudge-left", "alternate", "Ctrl+Tab", without_next) == "Used by Previous sheet"
    assert slot_error("copy", "alternate", "Ctrl+C", shortcuts) == "Used by Copy"
    assert slot_error("new", "primary", "Ctrl+N", shortcuts) is None
    assert slot_error("copy", "alternate", "", shortcuts) is None
    assert slot_error("delete", "primary", "Backspace", shortcuts) == "Backspace clears a slot"


def test_a_broken_settings_file_falls_back_per_value(tmp_path: Path) -> None:
    store = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
    store.setValue(
        "preferences/v1",
        json.dumps(
            {
                "theme": "nope",
                "backdrop": "not-a-color",
                "unit": "cm",
                "nudge_coarse_mm": 0,
                "nudge_fine_mm": 500,
                "shortcuts": {"delete": ["Shift+Left", "Ctrl+S"], "new": ["Ctrl+N", ""]},
            }
        ),
    )
    store.sync()
    loaded = Preferences.read(QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat))
    assert loaded.theme == "dark"
    assert loaded.backdrop == FACTORY_BACKDROP
    assert loaded.unit == "mm"
    assert loaded.nudge_coarse_mm == 0.01
    assert loaded.nudge_fine_mm == 100.0
    assert loaded.shortcuts["delete"] == ("", "")
    assert loaded.shortcuts["new"] == (normalize_chord("Ctrl+N"), "")
    assert loaded.shortcuts["save"][0] == normalize_chord("Ctrl+S")


def test_the_toolbar_unit_is_remembered_by_the_next_window(qapp, tmp_path: Path) -> None:
    del qapp
    path = tmp_path / "prefs.ini"
    store = QSettings(str(path), QSettings.Format.IniFormat)
    first = MainWindow(preferences=Preferences.read(store))
    first.unit_combo.setCurrentText("in")
    first.close()
    second = MainWindow(preferences=Preferences.read(QSettings(str(path), QSettings.Format.IniFormat)))
    assert second.unit_combo.currentText() == "in"
    second.close()


def test_cancel_puts_the_live_preview_back(qapp) -> None:
    window = MainWindow()
    window._new_sheet()
    before = qapp.palette().color(QPalette.ColorRole.Window).name()

    def edit_and_cancel() -> None:
        dialog = qapp.activeModalWidget()
        assert dialog is not None
        dialog.findChild(QPushButton, "theme-light").click()
        dialog.findChild(QComboBox, "SettingsUnit").setCurrentText("in")
        dialog._set_backdrop("#112233")
        dialog.reject()

    QTimer.singleShot(0, edit_and_cancel)
    window._open_settings()
    assert qapp.palette().color(QPalette.ColorRole.Window).name() == before
    assert window.unit_combo.currentText() == "mm"
    assert window.canvas._backdrop.name() == FACTORY_BACKDROP
    window.close()
    apply_theme(qapp, "dark")


def test_ok_keeps_theme_unit_nudge_and_the_margin(qapp, tmp_path: Path) -> None:
    path = tmp_path / "prefs.ini"
    window = MainWindow(preferences=Preferences.read(QSettings(str(path), QSettings.Format.IniFormat)))
    window._new_sheet()

    def edit_and_ok() -> None:
        dialog = qapp.activeModalWidget()
        assert dialog is not None
        dialog.findChild(QPushButton, "theme-medium-dark").click()
        dialog.findChild(QComboBox, "SettingsUnit").setCurrentText("in")
        dialog._coarse.setValue(3)
        dialog._fine.setValue(0.25)
        dialog._set_backdrop("#224466")
        dialog.accept()

    QTimer.singleShot(0, edit_and_ok)
    window._open_settings()
    assert qapp.palette().color(QPalette.ColorRole.Window).name() == "#525252"
    assert window.unit_combo.currentText() == "in"
    assert window.canvas._backdrop.name() == "#224466"
    assert window._preferences.nudge_coarse_mm == 3
    assert window._preferences.nudge_fine_mm == 0.25
    window.close()

    again = MainWindow(preferences=Preferences.read(QSettings(str(path), QSettings.Format.IniFormat)))
    assert again._preferences.theme == "medium-dark"
    assert again.unit_combo.currentText() == "in"
    assert again.canvas._backdrop.name() == "#224466"
    assert again._preferences.nudge_coarse_mm == 3
    again.close()
    apply_theme(qapp, "dark")


def test_nudge_distances_follow_the_settings(qapp, fixture_dir: Path) -> None:
    window = MainWindow()
    window._new_sheet()
    window.show()
    stack = window.document.add_files([fixture_dir / "board-F_Cu.gbr"])
    window.document.select(stack.id, None)
    window._preferences.nudge_coarse_mm = 3
    window._preferences.nudge_fine_mm = 2
    window._apply_command_shortcuts()
    window.canvas.setFocus()
    qapp.processEvents()
    start = stack.x_mm
    QTest.keyClick(window.canvas, Qt.Key.Key_Right)
    qapp.processEvents()
    assert stack.x_mm == pytest.approx(start + 3)
    QTest.keyClick(window.canvas, Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier)
    qapp.processEvents()
    assert stack.x_mm == pytest.approx(start + 1)
    window.close()


def test_a_taken_chord_is_refused_and_the_row_names_the_owner(qapp) -> None:
    window = MainWindow()
    dialog = SettingsDialog(window._preferences.snapshot(), lambda *_args: None, window)
    dialog.show()
    dialog.show_section("Hotkeys")
    qapp.processEvents()
    table = dialog._table
    rect = table.visualItemRect(table.item(0, 1))
    QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, rect.center())
    qapp.processEvents()
    assert table.item(0, 1).text() == "Press a shortcut…"
    QTest.keyClick(table, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
    qapp.processEvents()
    assert "Used by Save" in table.item(0, 0).text()
    assert table.item(0, 1).text() == "Ctrl+N"
    dialog.reject()
    window.close()


def test_backspace_clears_one_slot(qapp) -> None:
    window = MainWindow()
    dialog = SettingsDialog(window._preferences.snapshot(), lambda *_args: None, window)
    dialog.show()
    dialog.show_section("Hotkeys")
    qapp.processEvents()
    table = dialog._table
    row = next(index for index in range(table.rowCount()) if table.item(index, 0).text() == "Delete")
    rect = table.visualItemRect(table.item(row, 1))
    QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, rect.center())
    qapp.processEvents()
    QTest.keyClick(table, Qt.Key.Key_Backspace)
    qapp.processEvents()
    assert table.item(row, 1).text() == ""
    assert dialog._shortcuts["delete"][0] == ""
    dialog.reject()
    window.close()


def test_stack_menu_shows_the_stack_chords_and_the_file_menu_does_not(qapp, fixture_dir: Path) -> None:
    window = MainWindow()
    window._new_sheet()
    window.document.add_files([fixture_dir / "board-F_Cu.gbr"])
    listing = window.explorer.list
    header = listing.item(0)
    stack_menu = window.explorer.menu_for(header)
    remove = next(action for action in stack_menu.actions() if action.text().startswith("Remove"))
    copy = next(action for action in stack_menu.actions() if action.text() == "Copy")
    assert {item.toString() for item in remove.shortcuts()} == {"Del"}
    assert {item.toString() for item in copy.shortcuts()} == {"Ctrl+C", "Ctrl+Ins"}
    file_item = next(listing.item(row) for row in range(listing.count()) if listing.item(row).data(ROLE_LAYER))
    file_menu = window.explorer.menu_for(file_item)
    file_remove = next(action for action in file_menu.actions() if action.text() == "Remove file")
    file_copy = next(action for action in file_menu.actions() if action.text() == "Copy")
    assert file_remove.shortcuts() == []
    assert file_copy.shortcuts() == []
    window.close()


def test_settings_sections_keep_their_lists_open(qapp) -> None:
    dialog = SettingsDialog(Preferences.factory().snapshot(), lambda *_args: None)
    dialog.show()
    qapp.processEvents()
    sections = dialog.findChild(QListWidget, "SettingsSections")
    assert [sections.item(row).text() for row in range(sections.count())] == [
        "Appearance",
        "Sheet",
        "Hotkeys",
    ]
    assert dialog.findChild(QPushButton, "theme-dark").isVisible()
    assert not dialog._table.isVisible()

    dialog.show_section("Sheet")
    qapp.processEvents()
    assert [box.title() for box in dialog.findChildren(QGroupBox)] == ["Measurement", "Paper presets"]
    assert dialog.findChild(QComboBox, "SettingsUnit").isVisible()
    paper = dialog.findChild(QScrollArea, "PaperList")
    assert paper.isVisible()
    assert paper.height() > 160
    assert paper.maximumHeight() > paper.minimumHeight()

    dialog.show_section("Hotkeys")
    qapp.processEvents()
    assert dialog._table.isVisible()
    assert dialog._table.viewport().height() > dialog._table.rowHeight(0) * 6
    dialog.close()


def test_removing_a_paper_preset_asks_first(qapp, monkeypatch: pytest.MonkeyPatch) -> None:
    dialog = SettingsDialog(Preferences.factory().snapshot(), lambda *_args: None)
    dialog._add_preset()
    preset_id = dialog._presets[0].id
    button = dialog.findChild(QToolButton, f"preset-delete-{preset_id}")
    assert button.text() == "×"
    assert button.toolTip() == "Remove"

    monkeypatch.setattr(
        "pcb_film.ui.settings.settings_dialog.QMessageBox.question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.No,
    )
    button.click()
    assert [preset.id for preset in dialog._presets] == [preset_id]

    monkeypatch.setattr(
        "pcb_film.ui.settings.settings_dialog.QMessageBox.question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )
    button.click()
    assert dialog._presets == []
    dialog.close()


def test_paper_presets_reload_and_a_reserved_name_is_dropped(tmp_path: Path) -> None:
    store = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
    preferences = Preferences.factory(store)
    preferences.paper_presets = (PaperPreset("one", "Film", 180.0, 250.0),)
    preferences.save()
    loaded = Preferences.read(store)
    assert loaded.paper_presets == (PaperPreset("one", "Film", 180.0, 250.0),)

    raw = json.loads(store.value("preferences/v1"))
    raw["paper_presets"].append({"id": "two", "name": "A4", "width_mm": 210.0, "height_mm": 297.0})
    raw["paper_presets"].append({"id": "one", "name": "Other", "width_mm": 20.0, "height_mm": 20.0})
    store.setValue("preferences/v1", json.dumps(raw))
    again = Preferences.read(store)
    assert [preset.name for preset in again.paper_presets] == ["Film"]


def test_settings_paper_add_resize_and_restore(qapp) -> None:
    window = MainWindow()
    window._new_sheet()
    before = window._preferences.paper_presets
    dialog = SettingsDialog(window._preferences.snapshot(), lambda *_args: None, window)
    dialog._add_preset()
    assert dialog._presets[0].name == "Preset 1"
    assert (dialog._presets[0].width_mm, dialog._presets[0].height_mm) == (210.0, 297.0)
    dialog._restore_defaults()
    assert dialog._presets[0].name == "Preset 1"
    dialog._presets[0].name = "A4"
    dialog.accept()
    assert dialog.result() == 0
    assert dialog._paper_note.text() == "That name is already used."
    dialog._presets[0].name = "Preset 1"
    dialog.accept()
    window._preferences = dialog.draft.snapshot()
    window._apply_paper_preset_edits(before, window._preferences.paper_presets)
    window._sync_paper_controls()
    names = [window.preset_combo.itemText(index) for index in range(window.preset_combo.count())]
    assert names[-2] == "Preset 1"

    window.preset_combo.setCurrentText("Preset 1")
    window.landscape_check.setChecked(True)
    assert window.document.page.size_mm() == (297.0, 210.0)
    previous = window._preferences.paper_presets
    editor = SettingsDialog(window._preferences.snapshot(), lambda *_args: None, window)
    editor._presets[0].width_mm = 180.0
    editor._presets[0].height_mm = 250.0
    editor.accept()
    window._apply_paper_preset_edits(previous, editor.draft.paper_presets)
    window._preferences = editor.draft.snapshot()
    assert window.document.page.preset == "Preset 1"
    assert window.document.page.landscape is True
    assert window.document.page.size_mm() == (250.0, 180.0)
    assert window.document.undo()
    assert window.document.page.preset == "Custom"
    assert window.document.page.landscape is False
    assert window.document.page.size_mm() == (297.0, 210.0)
    window.close()
