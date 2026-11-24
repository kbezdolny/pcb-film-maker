"""The open sheets and the tab bar that shows them."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QSizePolicy, QTabBar

from pcb_film.sheet.document import FilmDocument
from pcb_film.ui.files.layer_list import shorten_file_name


@dataclass
class OpenSheet:
    """One tab: the sheet, where it is saved, and how this window was looking at it."""

    token: int
    document: FilmDocument
    path: Path | None = None
    fitted: bool = True
    zoom: float = 1.0
    pan_x: float = 24.0
    pan_y: float = 24.0
    collapsed: set[str] = field(default_factory=set)


def resolved_path(path: Path | None) -> Path | None:
    if path is None:
        return None
    try:
        return Path(path).resolve()
    except OSError:
        return Path(path)


class SheetTabs:
    """The tab bar and the sheets behind it. The window still shows and saves them."""

    def __init__(self) -> None:
        self.sheets: list[OpenSheet] = []
        self.active: OpenSheet | None = None
        self.token = 0
        self.guard = False
        self.bar = QTabBar()
        self.bar.setDocumentMode(True)
        self.bar.setExpanding(False)
        self.bar.setMovable(True)
        self.bar.setTabsClosable(True)
        self.bar.setElideMode(Qt.TextElideMode.ElideMiddle)
        self.bar.setUsesScrollButtons(True)
        self.bar.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

    def sheet_at(self, index: int) -> OpenSheet:
        token = self.bar.tabData(index)
        for sheet in self.sheets:
            if sheet.token == token:
                return sheet
        raise RuntimeError(f"Tab {index} is not a sheet.")

    def in_tab_order(self) -> list[OpenSheet]:
        return [self.sheet_at(index) for index in range(self.bar.count())]

    def label(self, sheet: OpenSheet) -> str:
        if sheet.path is not None:
            name = sheet.path.name
        else:
            blanks = [item for item in self.in_tab_order() if item.path is None]
            if not any(item is sheet for item in blanks):
                blanks.append(sheet)
            name = "Untitled" if len(blanks) == 1 else f"Untitled-{blanks.index(sheet) + 1}"
        if sheet.document.is_dirty():
            name += "*"
        return name

    def refresh(self) -> None:
        for index in range(self.bar.count()):
            label = self.label(self.sheet_at(index))
            base = label[:-1] if label.endswith("*") else label
            shown = shorten_file_name(base)
            if label.endswith("*"):
                shown += "*"
            self.bar.setTabText(index, shown)
            self.bar.setTabToolTip(index, label)

    def project_token(self) -> str:
        """The `.pcbf` stem, or the unsaved tab title, with no dirty mark."""
        sheet = self.active
        if sheet is None:
            return "Untitled"
        if sheet.path is not None:
            return sheet.path.stem or "Untitled"
        blanks = [item for item in self.in_tab_order() if item.path is None]
        if not any(item is sheet for item in blanks):
            blanks.append(sheet)
        if len(blanks) == 1:
            return "Untitled"
        return f"Untitled-{blanks.index(sheet) + 1}"
