"""The window before a sheet is open: New, Open, and the recent projects."""

from __future__ import annotations

from PySide6.QtCore import QDateTime, QSize, QTimeZone, Qt, Signal
from PySide6.QtGui import QFontMetrics, QKeyEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from pcb_film.io.recent import RecentEntry
from pcb_film.ui.files.file_explorer import FILE_NAME_PX

# The start column stays a narrow centered strip, not a full-width bar.
_PANEL_RATIO = 0.30
_MISSING = "#8a8a8a"
_MUTED = "palette(placeholder-text)"


def _format_used(used_at: str) -> str:
    moment = QDateTime.fromString(used_at, "yyyy-MM-ddTHH:mm:ss")
    if not moment.isValid():
        return ""
    moment.setTimeZone(QTimeZone.utc())
    return moment.toLocalTime().toString("yyyy-MM-dd HH:mm")


class _ElidingLabel(QLabel):
    """One line of text that shortens itself to the width it is given."""

    def __init__(self, text: str, mode: Qt.TextElideMode, max_px: int | None = None) -> None:
        super().__init__()
        self._full = text
        self._mode = mode
        self._max_px = max_px
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setText(text)

    def resizeEvent(self, event) -> None:  # noqa: ANN001, N802
        width = self.contentsRect().width()
        if self._max_px is not None:
            width = min(width, self._max_px)
        self.setText(self.fontMetrics().elidedText(self._full, self._mode, max(0, width)))
        super().resizeEvent(event)


def _glyph_drop(button: QToolButton) -> int:
    """How far the drawn mark sits below the middle of its font box, in pixels."""
    metrics = QFontMetrics(button.font())
    glyph = metrics.tightBoundingRect(button.text())
    font_middle = (-metrics.ascent() + metrics.descent()) / 2
    glyph_middle = glyph.y() + glyph.height() / 2
    return max(0, round(glyph_middle - font_middle))


class _RecentRow(QWidget):
    """The name and folder stack on the left. The time and the cross sit in the middle of that pair."""

    remove_requested = Signal()

    def __init__(self, name: str, when: str, folder: str, *, missing: bool) -> None:
        super().__init__()
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        ink = _MISSING if missing else "palette(window-text)"
        muted = _MISSING if missing else _MUTED
        outer = QHBoxLayout(self)
        outer.setContentsMargins(10, 8, 4, 8)
        outer.setSpacing(8)

        text = QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(2)
        self._name = _ElidingLabel(name, Qt.TextElideMode.ElideMiddle, FILE_NAME_PX)
        self._name.setStyleSheet(f"font-weight: 600; color: {ink}; background: transparent;")
        self._path = _ElidingLabel(folder, Qt.TextElideMode.ElideMiddle)
        self._path.setStyleSheet(f"color: {muted}; background: transparent;")
        text.addWidget(self._name)
        text.addWidget(self._path)
        outer.addLayout(text, 1)

        self._when = QLabel(when)
        self._when.setStyleSheet(f"color: {muted}; background: transparent;")
        self._when.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        outer.addWidget(self._when, 0, Qt.AlignmentFlag.AlignVCenter)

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
        self._remove.clicked.connect(self.remove_requested.emit)
        # The cross sits low in the font box. The seat lifts that mark up to the date.
        self._remove.ensurePolished()
        lift = _glyph_drop(self._remove)
        seat = QWidget()
        seat_layout = QVBoxLayout(seat)
        seat_layout.setContentsMargins(0, 0, 0, lift * 2)
        seat_layout.setSpacing(0)
        seat_layout.addWidget(self._remove)
        outer.addWidget(seat, 0, Qt.AlignmentFlag.AlignVCenter)
        # The words pass the click to this row, and the list opens the project.
        # The cross keeps its own click.
        for label in (self._name, self._when, self._path):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setStyleSheet("background: transparent;")


class StartPage(QWidget):
    new_requested = Signal()
    open_requested = Signal()
    project_chosen = Signal(str)
    project_removed = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.addStretch(1)

        band = QHBoxLayout()
        band.addStretch(1)
        self._panel = QWidget()
        column = QVBoxLayout(self._panel)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(16)

        title = QLabel("Welcome to PCB Film Maker")
        title.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        # A stylesheet here paints the words black and ignores the theme.
        heading = title.font()
        heading.setBold(True)
        heading.setPixelSize(26)
        title.setFont(heading)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        new_button = QPushButton("New")
        open_button = QPushButton("Open")
        new_button.clicked.connect(self.new_requested.emit)
        open_button.clicked.connect(self.open_requested.emit)
        new_button.setMinimumWidth(88)
        open_button.setMinimumWidth(88)
        buttons.addStretch(1)
        buttons.addWidget(new_button)
        buttons.addWidget(open_button)
        buttons.addStretch(1)
        column.addLayout(buttons)

        self._empty = QLabel("No recent projects")
        self._empty.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self._empty.setStyleSheet(f"color: {_MUTED};")
        column.addWidget(self._empty)

        self._list = QListWidget()
        self._list.setFrameShape(QFrame.Shape.NoFrame)
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list.setSpacing(2)
        self._list.setStyleSheet(
            "QListWidget { background: transparent; outline: none; }"
            "QListWidget::item { border-radius: 6px; }"
            "QListWidget::item:hover { background: palette(alternate-base); }"
            "QListWidget::item:selected, QListWidget::item:selected:!active {"
            " background: rgba(30, 120, 220, 0.10);"
            " color: palette(text);"
            "}"
        )
        self._list.itemClicked.connect(self._activate)
        self._list.itemActivated.connect(self._activate)
        column.addWidget(self._list)
        # The title sits above the narrow column, so a larger heading is not cut off by it.
        stack = QVBoxLayout()
        stack.setContentsMargins(0, 0, 0, 0)
        stack.setSpacing(16)
        stack.addWidget(title)
        stack.addWidget(self._panel, 0, Qt.AlignmentFlag.AlignHCenter)
        band.addLayout(stack)
        band.addStretch(1)
        root.addLayout(band)
        root.addStretch(1)

    def resizeEvent(self, event) -> None:  # noqa: ANN001, N802
        super().resizeEvent(event)
        self._fit_panel()
        self._fit_list()

    def set_entries(self, entries: list[RecentEntry]) -> None:
        self._list.clear()
        self._empty.setVisible(not entries)
        self._list.setVisible(bool(entries))
        for entry in entries:
            missing = not entry.path.is_file()
            name = entry.path.name + (" (missing)" if missing else "")
            row = _RecentRow(name, _format_used(entry.used_at), str(entry.path.parent), missing=missing)
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, str(entry.path))
            item.setToolTip(str(entry.path))
            item.setSizeHint(QSize(10, max(row.sizeHint().height(), 48)))
            self._list.addItem(item)
            self._list.setItemWidget(item, row)
            row.remove_requested.connect(lambda item=item: self._remove(item))
        self._fit_list()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            item = self._list.currentItem()
            if item is not None:
                self._activate(item)
                return
        super().keyPressEvent(event)

    def _fit_panel(self) -> None:
        if self.width() < 100:
            return
        available = max(160, self.width() - 48)
        width = min(available, max(160, int(self.width() * _PANEL_RATIO)))
        self._panel.setFixedWidth(width)

    def _fit_list(self) -> None:
        count = self._list.count()
        if count == 0:
            return
        height = 0
        for index in range(count):
            item = self._list.item(index)
            widget = self._list.itemWidget(item)
            row_height = item.sizeHint().height()
            if widget is not None:
                row_height = max(row_height, widget.sizeHint().height())
            height += row_height
        height += self._list.spacing() * max(0, count - 1)
        height += 2 * self._list.frameWidth()
        margins = self._list.contentsMargins()
        height += margins.top() + margins.bottom() + 8
        cap = max(140, self.height() - 200)
        self._list.setFixedHeight(min(height, cap))

    def _activate(self, item: QListWidgetItem) -> None:
        path = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(path, str) and path:
            self.project_chosen.emit(path)

    def _remove(self, item: QListWidgetItem) -> None:
        path = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(path, str) and path:
            self.project_removed.emit(path)
