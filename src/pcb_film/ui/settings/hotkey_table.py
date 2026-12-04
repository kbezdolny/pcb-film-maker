"""The listening shortcut table in Settings."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from pcb_film.settings.chords import (
    COMMANDS,
    Command,
    display_chord,
    factory_shortcuts,
    normalize_chord,
    portable_chord,
    slot_error,
)

_LISTENING = "Press a shortcut…"


class _ShortcutTable(QTableWidget):
    """Arrow keys move the cell, until a cell is listening and the next key is the chord."""

    def __init__(self, editor: HotkeyTable) -> None:
        super().__init__(len(COMMANDS), 3, editor)
        self._editor = editor

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if self._editor.listening():
            self._editor.take_chord(event)
            return
        # Escape closes the dialog. A listening slot stores Escape instead, above.
        if event.key() == Qt.Key.Key_Escape and not event.modifiers():
            window = self.window()
            if isinstance(window, QDialog):
                window.reject()
            return
        super().keyPressEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: ANN001, N802
        # Clicking a cell keeps focus inside this table. OK and the other groups do not.
        focused = QApplication.focusWidget()
        inside = focused is not None and (focused is self or self.isAncestorOf(focused))
        if not inside:
            self._editor.abandon_listen()
        super().focusOutEvent(event)


class HotkeyTable(QWidget):
    """The chord grid and its reset button. OK reads `shortcuts` after listening stops."""

    def __init__(
        self,
        shortcuts: dict[str, tuple[str, str]],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.shortcuts = {key: (pair[0], pair[1]) for key, pair in shortcuts.items()}
        self._listening: tuple[int, int] | None = None
        self._listen_text = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.table = _ShortcutTable(self)
        self.table.setObjectName("ShortcutTable")
        self.table.setHorizontalHeaderLabels(["Command", "Shortcut", "Alternate"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectItems)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.cellClicked.connect(self._cell_clicked)
        self.table.setMinimumHeight(240)
        self._fill()
        layout.addWidget(self.table, 1)
        reset_row = QHBoxLayout()
        reset_row.addStretch(1)
        reset = QPushButton("Reset")
        reset.setObjectName("ShortcutReset")
        reset.setCursor(Qt.CursorShape.PointingHandCursor)
        reset.clicked.connect(self.reset)
        reset_row.addWidget(reset)
        layout.addLayout(reset_row)

    def listening(self) -> bool:
        return self._listening is not None

    def reset(self) -> None:
        self.shortcuts = factory_shortcuts()
        self._fill()

    def _fill(self) -> None:
        self.abandon_listen()
        flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        for row, command in enumerate(COMMANDS):
            label = QTableWidgetItem(command.label)
            label.setFlags(flags)
            self.table.setItem(row, 0, label)
            pair = self.shortcuts.get(command.id, ("", ""))
            for column, text in enumerate(pair, start=1):
                item = QTableWidgetItem(display_chord(text))
                item.setFlags(flags)
                self.table.setItem(row, column, item)
            self.table.resizeRowToContents(row)

    def _cell_clicked(self, row: int, column: int) -> None:
        if column == 0:
            self.abandon_listen()
            return
        self._begin_listen(row, column)

    def _begin_listen(self, row: int, column: int) -> None:
        if self._listening == (row, column):
            return
        self.abandon_listen()
        item = self.table.item(row, column)
        self._listen_text = item.text()
        self._listening = (row, column)
        item.setText(_LISTENING)

    def abandon_listen(self) -> None:
        if self._listening is None:
            return
        row, column = self._listening
        self.table.item(row, column).setText(self._listen_text)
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

        error = slot_error(command.id, slot, chord, self.shortcuts)
        if error is not None:
            self.abandon_listen()
            self._set_note(row, error)
            return

        self._store_slot(command, slot, chord)
        self._listening = None
        self._set_note(row, "")

    def _store_slot(self, command: Command, slot: str, chord: str) -> None:
        primary, alternate = self.shortcuts.get(command.id, ("", ""))
        if slot == "primary":
            primary = chord
        else:
            alternate = chord
        self.shortcuts[command.id] = (primary, alternate)
        column = 1 if slot == "primary" else 2
        row = COMMANDS.index(command)
        self.table.item(row, column).setText(display_chord(chord))

    def _set_note(self, row: int, note: str) -> None:
        label = COMMANDS[row].label
        self.table.item(row, 0).setText(f"{label}\n{note}" if note else label)
        self.table.resizeRowToContents(row)
