"""The window before a sheet is open: New, Open, and the recent projects."""

from __future__ import annotations

from PySide6.QtCore import QDateTime, QTimeZone, Qt, Signal
from PySide6.QtGui import QColor, QKeyEvent
from PySide6.QtWidgets import QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout, QWidget

from pcb_film.recent import RecentEntry


def _format_used(used_at: str) -> str:
    moment = QDateTime.fromString(used_at, "yyyy-MM-ddTHH:mm:ss")
    if not moment.isValid():
        return ""
    moment.setTimeZone(QTimeZone.utc())
    return moment.toLocalTime().toString("yyyy-MM-dd HH:mm")


class StartPage(QWidget):
    new_requested = Signal()
    open_requested = Signal()
    project_chosen = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.addStretch(1)

        column = QVBoxLayout()
        column.setSpacing(12)
        title = QLabel("PCB Film")
        title.setStyleSheet("font-size: 22px; font-weight: 600;")
        column.addWidget(title)

        buttons = QHBoxLayout()
        new_button = QPushButton("New")
        open_button = QPushButton("Open")
        new_button.clicked.connect(self.new_requested.emit)
        open_button.clicked.connect(self.open_requested.emit)
        buttons.addWidget(new_button)
        buttons.addWidget(open_button)
        buttons.addStretch(1)
        column.addLayout(buttons)

        self._empty = QLabel("No recent projects")
        self._empty.setStyleSheet("color: #555;")
        column.addWidget(self._empty)

        self._list = QListWidget()
        self._list.setMinimumWidth(460)
        self._list.setMinimumHeight(280)
        self._list.itemClicked.connect(self._activate)
        self._list.itemActivated.connect(self._activate)
        column.addWidget(self._list)
        root.addLayout(column)
        root.addStretch(1)

    def set_entries(self, entries: list[RecentEntry]) -> None:
        self._list.clear()
        self._empty.setVisible(not entries)
        self._list.setVisible(bool(entries))
        for entry in entries:
            missing = not entry.path.is_file()
            when = _format_used(entry.used_at)
            name = entry.path.name + (" (missing)" if missing else "")
            folder = self._list.fontMetrics().elidedText(str(entry.path.parent), Qt.TextElideMode.ElideMiddle, 440)
            lines = [name, folder]
            if when:
                lines.append(when)
            item = QListWidgetItem("\n".join(lines))
            item.setData(Qt.ItemDataRole.UserRole, str(entry.path))
            item.setToolTip(str(entry.path))
            if missing:
                item.setForeground(QColor(140, 140, 140))
            self._list.addItem(item)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            item = self._list.currentItem()
            if item is not None:
                self._activate(item)
                return
        super().keyPressEvent(event)

    def _activate(self, item: QListWidgetItem) -> None:
        path = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(path, str) and path:
            self.project_chosen.emit(path)
