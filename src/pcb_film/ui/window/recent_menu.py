"""File → Open Recent. The start page uses the same list of ten paths."""

from __future__ import annotations

import tempfile
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QToolButton,
    QWidget,
    QWidgetAction,
)

from pcb_film.io.recent import RecentProjects
from pcb_film.ui.files.layer_list import FILE_NAME_PX


class _RecentMenuRow(QWidget):
    """One Open Recent line: the file name opens it, the cross forgets it."""

    def __init__(self, label: str) -> None:
        super().__init__()
        self._suppress_open = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 2, 4, 2)
        layout.setSpacing(8)
        # A long name keeps its start and its end, so the menu does not grow to the whole string.
        shown = QFontMetrics(self.font()).elidedText(label, Qt.TextElideMode.ElideMiddle, FILE_NAME_PX)
        self._name = QLabel(shown)
        self._name.setToolTip(label)
        self._name.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._remove = QToolButton()
        self._remove.setText("×")
        self._remove.setAutoRaise(True)
        self._remove.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._remove.setToolTip("Remove from recent")
        self._remove.setCursor(Qt.CursorShape.PointingHandCursor)
        self._remove.setStyleSheet(
            "QToolButton { border: none; background: transparent; color: palette(placeholder-text);"
            " font-size: 16px; padding: 0 4px; }"
            "QToolButton:hover { color: palette(window-text); }"
        )
        # Press happens before the menu would treat the click as opening the file.
        self._remove.pressed.connect(self._mark_remove)
        layout.addWidget(self._name, 1)
        layout.addWidget(self._remove, 0)
        self.setStyleSheet("background: transparent;")

    def _mark_remove(self) -> None:
        self._suppress_open = True


class RecentMenu(QMenu):
    """The Open Recent menu. Choosing a missing path still offers to remove it."""

    def __init__(
        self,
        recent: RecentProjects,
        open_project: Callable[[Path], bool],
        show_entries: Callable[[list], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__("Open Recent", parent)
        self._recent = recent
        self._open_project = open_project
        self._show_entries = show_entries
        self.aboutToShow.connect(self.fill)

    def fill(self) -> None:
        self.clear()
        entries = self._recent.entries()
        if not entries:
            empty = self.addAction("No recent projects")
            empty.setEnabled(False)
        for entry in entries:
            label = entry.path.name
            if not entry.path.is_file():
                label += " (missing)"
            path = str(entry.path)
            action = QWidgetAction(self)
            row = _RecentMenuRow(label)
            row._remove.clicked.connect(lambda _checked=False, path=path: self.forget(path))
            action.setDefaultWidget(row)
            action.triggered.connect(lambda _checked=False, path=path, row=row: self._open_row(path, row))
            self.addAction(action)
        self.addSeparator()
        clear = self.addAction("Clear Recent")
        clear.setEnabled(bool(entries))
        clear.triggered.connect(self.clear_list)

    def clear_list(self) -> None:
        answer = QMessageBox.question(
            self._host(),
            "PCB Film",
            "Clear the recent list?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._recent.clear()
        self.refresh()

    def forget(self, path: str) -> None:
        """Drop one project from the recent list. The click that asked is still on its button."""
        self._recent.remove(Path(path))
        QTimer.singleShot(0, self.refresh)

    def refresh(self) -> None:
        self._show_entries(self._recent.entries())
        if self.isVisible():
            self.fill()

    def open_text(self, path: str) -> None:
        self.open_path(Path(path))

    def open_path(self, path: Path) -> None:
        if not path.is_file():
            self._warn_missing(path)
            return
        self._open_project(path)

    def _open_row(self, path: str, row: _RecentMenuRow) -> None:
        if row._suppress_open:
            return
        self.open_text(path)

    def _warn_missing(self, path: Path) -> None:
        box = QMessageBox(self._host())
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("PCB Film")
        box.setText(f"Could not find {path.name}.")
        box.setInformativeText(str(path))
        remove = box.addButton("Remove", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Ok)
        box.exec()
        if box.clickedButton() is remove:
            self._recent.remove(path)
            self._show_entries(self._recent.entries())

    def _host(self) -> QWidget:
        parent = self.parentWidget()
        return parent if parent is not None else self


def recent_store() -> RecentProjects:
    # The test suite runs offscreen. Keep that list out of the real settings.
    app = QApplication.instance()
    if app is not None and app.platformName() == "offscreen":
        path = Path(tempfile.gettempdir()) / "pcb-film-test-recent.ini"
        return RecentProjects(QSettings(str(path), QSettings.Format.IniFormat))
    return RecentProjects.standard()
