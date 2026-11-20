"""The Settings dialog: theme, the margin around the sheet, units, nudge, and hotkeys."""

from __future__ import annotations

from collections.abc import Callable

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
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QApplication,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from pcb_film.preferences import (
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

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)
        root.addWidget(self._appearance())
        root.addWidget(self._measurement())
        root.addWidget(self._hotkeys(), 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        restore = buttons.addButton("Restore defaults", QDialogButtonBox.ButtonRole.ResetRole)
        restore.clicked.connect(self._restore_defaults)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.resize(640, 720)

    def listening(self) -> bool:
        return self._listening is not None

    def _appearance(self) -> QGroupBox:
        box = QGroupBox("Appearance")
        layout = QVBoxLayout(box)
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
        return box

    def _measurement(self) -> QGroupBox:
        box = QGroupBox("Measurement")
        form = QFormLayout(box)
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
        return box

    def _nudge_spin(self, name: str, value: float) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setObjectName(name)
        spin.setRange(NUDGE_MIN_MM, NUDGE_MAX_MM)
        spin.setDecimals(2)
        spin.setSingleStep(0.1)
        spin.setSuffix(" mm")
        spin.setValue(value)
        return spin

    def _hotkeys(self) -> QGroupBox:
        box = QGroupBox("Hotkeys")
        layout = QVBoxLayout(box)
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
        return box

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
        self.draft.shortcuts = {key: (pair[0], pair[1]) for key, pair in self._shortcuts.items()}
        self.draft.nudge_coarse_mm = self._coarse.value()
        self.draft.nudge_fine_mm = self._fine.value()
        self.draft.unit = self._unit.currentText()
        super().accept()
