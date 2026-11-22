"""The Settings dialog: one section at a time, each one able to scroll."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QKeyEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QMessageBox,
    QScrollArea,
    QApplication,
    QStackedWidget,
    QToolButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from pcb_film.sheet.page import (
    PAPER_MAX_MM,
    PAPER_MIN_MM,
    PAPER_PRESETS,
    PaperPreset,
    length_from_display,
    length_to_display,
    new_preset_id,
    next_preset_name,
    preset_name_error,
)
from pcb_film.settings.preferences import (
    COMMANDS,
    FACTORY_BACKDROP,
    FACTORY_NUDGE_COARSE_MM,
    FACTORY_NUDGE_FINE_MM,
    FACTORY_THEME,
    FACTORY_UNIT,
    NUDGE_MAX_MM,
    NUDGE_MIN_MM,
    THEMES,
    Command,
    Preferences,
    display_chord,
    factory_shortcuts,
    normalize_chord,
    portable_chord,
    slot_error,
)

_LISTENING = "Press a shortcut…"
Preview = Callable[[str, str, str], None]


@dataclass
class _PresetDraft:
    id: str
    name: str
    width_mm: float
    height_mm: float


class _ShortcutTable(QTableWidget):
    """Arrow keys move the cell, until a cell is listening and the next key is the chord."""

    def __init__(self, owner: SettingsDialog) -> None:
        super().__init__(len(COMMANDS), 3, owner)
        self._owner = owner

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if self._owner.listening():
            self._owner.take_chord(event)
            return
        # Escape closes the dialog. A listening slot stores Escape instead, above.
        if event.key() == Qt.Key.Key_Escape and not event.modifiers():
            self._owner.reject()
            return
        super().keyPressEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: ANN001, N802
        # Clicking a cell keeps focus inside this table. OK and the other groups do not.
        focused = QApplication.focusWidget()
        inside = focused is not None and (focused is self or self.isAncestorOf(focused))
        if not inside:
            self._owner.abandon_listen()
        super().focusOutEvent(event)


class SettingsDialog(QDialog):
    def __init__(self, preferences: Preferences, on_preview: Preview, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setObjectName("SettingsDialog")
        self.draft = preferences.snapshot()
        self._on_preview = on_preview
        self._listening: tuple[int, int] | None = None
        self._listen_text = ""
        self._shortcuts = {key: (pair[0], pair[1]) for key, pair in self.draft.shortcuts.items()}
        self._presets = [
            _PresetDraft(preset.id, preset.name, preset.width_mm, preset.height_mm)
            for preset in self.draft.paper_presets
        ]
        self._preset_fields: dict[str, tuple[QLineEdit, QDoubleSpinBox, QDoubleSpinBox]] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 12)
        root.setSpacing(0)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self._sections = QListWidget()
        self._sections.setObjectName("SettingsSections")
        self._sections.setFixedWidth(168)
        self._sections.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._sections.setFrameShape(QFrame.Shape.NoFrame)
        self._sections.setStyleSheet(
            "QListWidget { background: palette(window); border: none;"
            " border-right: 1px solid palette(mid); outline: none; padding: 6px 0; }"
            "QListWidget::item { padding: 8px 16px; }"
            "QListWidget::item:selected { background: palette(highlight); color: palette(highlighted-text); }"
        )
        self._stack = QStackedWidget()
        self._add_section("Appearance", self._appearance(), scroll=True)
        self._add_section("Sheet", self._sheet(), scroll=False)
        self._add_section("Hotkeys", self._hotkeys(), scroll=False)
        self._sections.currentRowChanged.connect(self._stack.setCurrentIndex)
        self._sections.setCurrentRow(0)
        body.addWidget(self._sections)
        body.addWidget(self._stack, 1)
        root.addLayout(body, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        restore = buttons.addButton("Restore defaults", QDialogButtonBox.ButtonRole.ResetRole)
        restore.clicked.connect(self._restore_defaults)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        button_row = QHBoxLayout()
        button_row.setContentsMargins(12, 10, 12, 0)
        button_row.addWidget(buttons)
        root.addLayout(button_row)
        self.resize(760, 540)
        self.setMinimumSize(640, 420)

    def show_section(self, title: str) -> None:
        """Bring one side entry forward. A failed OK uses this so the note is on screen."""
        for row in range(self._sections.count()):
            if self._sections.item(row).text() == title:
                self._sections.setCurrentRow(row)
                return

    def _add_section(self, title: str, page: QWidget, *, scroll: bool) -> None:
        self._sections.addItem(title)
        if not scroll:
            self._stack.addWidget(page)
            return
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setWidget(page)
        self._stack.addWidget(area)

    def _page(self, title: str) -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(10)
        heading = QLabel(title)
        font = heading.font()
        font.setBold(True)
        font.setPointSize(font.pointSize() + 1)
        heading.setFont(font)
        layout.addWidget(heading)
        return page, layout

    def listening(self) -> bool:
        return self._listening is not None

    def _appearance(self) -> QWidget:
        page, layout = self._page("Appearance")
        theme_row = QHBoxLayout()
        theme_row.setSpacing(8)
        theme_row.addWidget(QLabel("Theme"))
        group = QButtonGroup(self)
        group.setExclusive(True)
        for theme in THEMES:
            button = QPushButton()
            button.setObjectName(f"theme-{theme.id}")
            button.setCheckable(True)
            button.setAutoDefault(False)
            button.setFixedSize(28, 28)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setToolTip(theme.label)
            button.setAccessibleName(theme.label)
            button.setStyleSheet(
                "QPushButton {"
                f" background: {theme.background};"
                " border: 2px solid palette(mid);"
                " border-radius: 4px;"
                "}"
                "QPushButton:checked { border: 2px solid rgb(30, 120, 220); }"
            )
            group.addButton(button)
            button.setChecked(theme.id == self.draft.theme)
            button.toggled.connect(lambda checked, theme_id=theme.id: self._on_theme(theme_id, checked))
            theme_row.addWidget(button)
        theme_row.addStretch(1)
        layout.addLayout(theme_row)

        row = QHBoxLayout()
        row.addWidget(QLabel("Space around the sheet"))
        self._swatch = QPushButton()
        self._swatch.setObjectName("BackdropColor")
        self._swatch.setFixedSize(36, 22)
        self._swatch.setCursor(Qt.CursorShape.PointingHandCursor)
        self._swatch.setToolTip("Choose a colour")
        self._swatch.clicked.connect(self._pick_backdrop)
        self._paint_swatch()
        reset = QPushButton("Reset")
        reset.setObjectName("BackdropReset")
        reset.setCursor(Qt.CursorShape.PointingHandCursor)
        reset.clicked.connect(self._reset_backdrop)
        row.addWidget(self._swatch)
        row.addWidget(reset)
        row.addStretch(1)
        layout.addLayout(row)
        layout.addStretch(1)
        return page

    def _sheet(self) -> QWidget:
        page, layout = self._page("Sheet")
        measurement, measurement_layout = self._group("Measurement")
        form = QFormLayout()
        self._unit = QComboBox()
        self._unit.setObjectName("SettingsUnit")
        self._unit.addItems(["mm", "in"])
        self._unit.setCurrentText(self.draft.unit)
        self._unit.currentTextChanged.connect(self._on_unit)
        form.addRow("Unit", self._unit)
        self._coarse = self._nudge_spin("NudgeCoarse", self.draft.nudge_coarse_mm)
        self._fine = self._nudge_spin("NudgeFine", self.draft.nudge_fine_mm)
        form.addRow("Arrow", self._coarse)
        form.addRow("Shift+arrow", self._fine)
        measurement_layout.addLayout(form)
        layout.addWidget(measurement)

        paper, paper_layout = self._group("Paper presets")
        self._paper_rows = QVBoxLayout()
        host = QWidget()
        host.setLayout(self._paper_rows)
        scroll = QScrollArea()
        scroll.setObjectName("PaperList")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(host)
        scroll.setMinimumHeight(160)
        paper_layout.addWidget(scroll, 1)
        add = QPushButton("Add")
        add.setObjectName("PaperAdd")
        add.clicked.connect(self._add_preset)
        paper_layout.addWidget(add)
        self._paper_note = QLabel()
        self._paper_note.setWordWrap(True)
        paper_layout.addWidget(self._paper_note)
        layout.addWidget(paper, 1)
        self._rebuild_presets()
        return page

    def _group(self, title: str) -> tuple[QGroupBox, QVBoxLayout]:
        box = QGroupBox(title)
        layout = QVBoxLayout(box)
        layout.setSpacing(8)
        return box, layout

    def _rebuild_presets(self) -> None:
        while self._paper_rows.count():
            item = self._paper_rows.takeAt(0)
            widget = item.widget()
            if widget is None:
                continue
            widget.blockSignals(True)
            for child in widget.findChildren(QWidget):
                child.blockSignals(True)
            widget.deleteLater()
        self._preset_fields = {}
        for preset in self._presets:
            self._paper_rows.addWidget(self._preset_row(preset))
        self._paper_rows.addStretch(1)

    def _preset_row(self, preset: _PresetDraft) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        name = QLineEdit(preset.name)
        name.setObjectName(f"preset-name-{preset.id}")
        name.editingFinished.connect(lambda preset_id=preset.id: self._commit_preset_name(preset_id))
        width = self._paper_spin(preset.width_mm)
        height = self._paper_spin(preset.height_mm)
        width.valueChanged.connect(
            lambda value, preset_id=preset.id: self._commit_preset_side(preset_id, "width_mm", value)
        )
        height.valueChanged.connect(
            lambda value, preset_id=preset.id: self._commit_preset_side(preset_id, "height_mm", value)
        )
        delete = QToolButton()
        delete.setObjectName(f"preset-delete-{preset.id}")
        delete.setText("×")
        delete.setAutoRaise(True)
        delete.setToolTip("Remove")
        delete.setAccessibleName("Remove")
        delete.setCursor(Qt.CursorShape.PointingHandCursor)
        delete.setStyleSheet(
            "QToolButton { border: none; background: transparent; color: palette(placeholder-text);"
            " font-size: 16px; padding: 0 4px; }"
            "QToolButton:hover { color: palette(window-text); }"
        )
        delete.clicked.connect(lambda _checked=False, preset_id=preset.id: self._delete_preset(preset_id))
        layout.addWidget(name, 1)
        layout.addWidget(width)
        layout.addWidget(height)
        layout.addWidget(delete)
        self._preset_fields[preset.id] = (name, width, height)
        return row

    def _paper_spin(self, millimetres: float) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        self._configure_paper_spin(spin)
        spin.setValue(length_to_display(millimetres, self.draft.unit))
        return spin

    def _configure_paper_spin(self, spin: QDoubleSpinBox) -> None:
        if self.draft.unit == "in":
            low = length_to_display(PAPER_MIN_MM, "in")
            high = length_to_display(PAPER_MAX_MM, "in")
            spin.setRange(low, high)
            spin.setDecimals(3)
            spin.setSingleStep(0.1)
            spin.setSuffix(" in")
            return
        spin.setRange(PAPER_MIN_MM, PAPER_MAX_MM)
        spin.setDecimals(1)
        spin.setSingleStep(1.0)
        spin.setSuffix(" mm")

    def _preset_by_id(self, preset_id: str) -> _PresetDraft | None:
        for preset in self._presets:
            if preset.id == preset_id:
                return preset
        return None

    def _commit_preset_name(self, preset_id: str) -> None:
        preset = self._preset_by_id(preset_id)
        fields = self._preset_fields.get(preset_id)
        if preset is None or fields is None:
            return
        error = preset_name_error(fields[0].text(), [item.name for item in self._presets], ignore=preset.name)
        if error is not None:
            self._paper_note.setText(error)
            fields[0].setText(preset.name)
            return
        preset.name = fields[0].text().strip()
        fields[0].setText(preset.name)
        self._paper_note.clear()

    def _commit_preset_side(self, preset_id: str, side: str, value: float) -> None:
        preset = self._preset_by_id(preset_id)
        if preset is None:
            return
        setattr(preset, side, length_from_display(value, self.draft.unit))

    def _add_preset(self) -> None:
        name = next_preset_name([preset.name for preset in self._presets])
        width, height = PAPER_PRESETS["A4"]
        self._presets.append(_PresetDraft(new_preset_id(), name, width, height))
        self._paper_note.clear()
        self._rebuild_presets()

    def _delete_preset(self, preset_id: str) -> None:
        preset = self._preset_by_id(preset_id)
        if preset is None:
            return
        answer = QMessageBox.question(
            self,
            "Remove preset",
            f'Remove "{preset.name}"?',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._presets = [item for item in self._presets if item.id != preset_id]
        self._paper_note.clear()
        self._rebuild_presets()

    def _sync_preset_units(self) -> None:
        for preset in self._presets:
            fields = self._preset_fields.get(preset.id)
            if fields is None:
                continue
            for spin, millimetres in ((fields[1], preset.width_mm), (fields[2], preset.height_mm)):
                spin.blockSignals(True)
                self._configure_paper_spin(spin)
                spin.setValue(length_to_display(millimetres, self.draft.unit))
                spin.blockSignals(False)

    def _nudge_spin(self, name: str, value: float) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setObjectName(name)
        spin.setRange(NUDGE_MIN_MM, NUDGE_MAX_MM)
        spin.setDecimals(2)
        spin.setSingleStep(0.1)
        spin.setSuffix(" mm")
        spin.setValue(value)
        return spin

    def _hotkeys(self) -> QWidget:
        page, layout = self._page("Hotkeys")
        self._table = _ShortcutTable(self)
        self._table.setObjectName("ShortcutTable")
        self._table.setHorizontalHeaderLabels(["Command", "Shortcut", "Alternate"])
        self._table.verticalHeader().setVisible(False)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectItems)
        self._table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self._table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self._table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self._table.cellClicked.connect(self._cell_clicked)
        self._table.setMinimumHeight(240)
        self._fill_table()
        layout.addWidget(self._table, 1)
        reset_row = QHBoxLayout()
        reset_row.addStretch(1)
        reset = QPushButton("Reset")
        reset.setObjectName("ShortcutReset")
        reset.setCursor(Qt.CursorShape.PointingHandCursor)
        reset.clicked.connect(self._reset_shortcuts)
        reset_row.addWidget(reset)
        layout.addLayout(reset_row)
        return page

    def _fill_table(self) -> None:
        self.abandon_listen()
        flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        for row, command in enumerate(COMMANDS):
            label = QTableWidgetItem(command.label)
            label.setFlags(flags)
            self._table.setItem(row, 0, label)
            pair = self._shortcuts.get(command.id, ("", ""))
            for column, text in enumerate(pair, start=1):
                item = QTableWidgetItem(display_chord(text))
                item.setFlags(flags)
                self._table.setItem(row, column, item)
            self._table.resizeRowToContents(row)

    def _cell_clicked(self, row: int, column: int) -> None:
        if column == 0:
            self.abandon_listen()
            return
        self._begin_listen(row, column)

    def _begin_listen(self, row: int, column: int) -> None:
        if self._listening == (row, column):
            return
        self.abandon_listen()
        item = self._table.item(row, column)
        self._listen_text = item.text()
        self._listening = (row, column)
        item.setText(_LISTENING)

    def abandon_listen(self) -> None:
        if self._listening is None:
            return
        row, column = self._listening
        self._table.item(row, column).setText(self._listen_text)
        self._listening = None

    def take_chord(self, event: QKeyEvent) -> None:
        if self._listening is None or event.isAutoRepeat():
            return
        event.accept()
        chord = portable_chord(event)
        if not chord:
            return
        row, column = self._listening
        command = COMMANDS[row]
        slot = "primary" if column == 1 else "alternate"
        if chord == normalize_chord("Backspace"):
            self._store_slot(command, slot, "")
            self._listening = None
            self._set_note(row, "")
            return
        error = slot_error(command.id, slot, chord, self._shortcuts)
        if error is not None:
            self.abandon_listen()
            self._set_note(row, error)
            return
        self._store_slot(command, slot, chord)
        self._listening = None
        self._set_note(row, "")

    def _store_slot(self, command: Command, slot: str, chord: str) -> None:
        primary, alternate = self._shortcuts.get(command.id, ("", ""))
        if slot == "primary":
            primary = chord
        else:
            alternate = chord
        self._shortcuts[command.id] = (primary, alternate)
        column = 1 if slot == "primary" else 2
        row = COMMANDS.index(command)
        self._table.item(row, column).setText(display_chord(chord))

    def _set_note(self, row: int, note: str) -> None:
        label = COMMANDS[row].label
        self._table.item(row, 0).setText(f"{label}\n{note}" if note else label)
        self._table.resizeRowToContents(row)

    def _on_theme(self, theme_id: str, checked: bool) -> None:
        if not checked:
            return
        self.draft.theme = theme_id
        self._preview()

    def _on_unit(self, unit: str) -> None:
        self.draft.unit = unit
        self._sync_preset_units()
        self._preview()

    def _pick_backdrop(self) -> None:
        chosen = QColorDialog.getColor(QColor(self.draft.backdrop), self, "Space around the sheet")
        if not chosen.isValid():
            return
        self._set_backdrop(chosen.name())

    def _reset_backdrop(self) -> None:
        self._set_backdrop(FACTORY_BACKDROP)

    def _set_backdrop(self, color: str) -> None:
        self.draft.backdrop = QColor(color).name()
        self._paint_swatch()
        self._preview()

    def _paint_swatch(self) -> None:
        self._swatch.setStyleSheet(
            f"background: {self.draft.backdrop}; border: 1px solid palette(mid);"
        )

    def _reset_shortcuts(self) -> None:
        self._shortcuts = factory_shortcuts()
        self._fill_table()

    def _restore_defaults(self) -> None:
        self.draft.theme = FACTORY_THEME
        self.draft.unit = FACTORY_UNIT
        self.draft.nudge_coarse_mm = FACTORY_NUDGE_COARSE_MM
        self.draft.nudge_fine_mm = FACTORY_NUDGE_FINE_MM
        for theme in THEMES:
            button = self.findChild(QPushButton, f"theme-{theme.id}")
            if button is not None:
                button.setChecked(theme.id == FACTORY_THEME)
        self._unit.setCurrentText(FACTORY_UNIT)
        self._coarse.setValue(FACTORY_NUDGE_COARSE_MM)
        self._fine.setValue(FACTORY_NUDGE_FINE_MM)
        self._set_backdrop(FACTORY_BACKDROP)
        self._reset_shortcuts()

    def _preview(self) -> None:
        self._on_preview(self.draft.theme, self.draft.backdrop, self.draft.unit)

    def accept(self) -> None:  # noqa: N802
        # A slot that is still listening keeps the chord it had.
        self.abandon_listen()
        focused = QApplication.focusWidget()
        if isinstance(focused, QLineEdit):
            focused.clearFocus()
        for preset in self._presets:
            error = preset_name_error(preset.name, [item.name for item in self._presets], ignore=preset.name)
            if error is not None:
                self._paper_note.setText(error)
                self.show_section("Sheet")
                return
        self.draft.paper_presets = tuple(
            PaperPreset(preset.id, preset.name, preset.width_mm, preset.height_mm) for preset in self._presets
        )
        self.draft.shortcuts = {key: (pair[0], pair[1]) for key, pair in self._shortcuts.items()}
        self.draft.nudge_coarse_mm = self._coarse.value()
        self.draft.nudge_fine_mm = self._fine.value()
        self.draft.unit = self._unit.currentText()
        super().accept()
