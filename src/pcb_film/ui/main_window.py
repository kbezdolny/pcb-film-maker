from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QAction, QCloseEvent, QKeyEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QSizePolicy,
    QSplitter,
    QTabBar,
    QToolBar,
    QWidget,
)

from pcb_film.document import FilmDocument
from pcb_film.export import FIT_TO_PAGE_REMINDER, export_pdf, print_document
from pcb_film.gerber_load import GerberLoadError
from pcb_film.page import PAPER_PRESETS, length_from_display, length_to_display
from pcb_film.project_file import ProjectFileError, load_project, save_project
from pcb_film.ui.file_explorer import FileExplorer
from pcb_film.ui.inspector import Inspector
from pcb_film.ui.paper_canvas import PaperCanvas

PROJECT_FILTER = "PCB Film (*.pcbf)"
GERBER_FILTER = (
    "CAM files (*.gbr *.gbl *.gtl *.gbs *.gts *.gbo *.gto *.gbp *.gtp "
    "*.gm1 *.gko *.drl *.xln *.exc *.ger);;All files (*.*)"
)
# Arrow keys slide the selection. Shift is for lining a board up, not for crossing the sheet.
_NUDGE_STEP_MM = 1.0
_NUDGE_FINE_STEP_MM = 0.1
_NUDGE_ARROWS = (
    ("Left", -1.0, 0.0),
    ("Right", 1.0, 0.0),
    ("Up", 0.0, -1.0),
    ("Down", 0.0, 1.0),
)
_ARROW_KEYS = frozenset(
    {
        Qt.Key.Key_Left,
        Qt.Key.Key_Right,
        Qt.Key.Key_Up,
        Qt.Key.Key_Down,
    }
)


def _is_arrow_key(event: QKeyEvent) -> bool:
    return event.key() in _ARROW_KEYS


@dataclass
class _OpenSheet:
    """One tab: the sheet, where it is saved, and how this window was looking at it."""

    token: int
    document: FilmDocument
    path: Path | None = None
    fitted: bool = True
    zoom: float = 1.0
    pan_x: float = 24.0
    pan_y: float = 24.0
    collapsed: set[str] = field(default_factory=set)


def _inside_spin_box(watched: QObject) -> bool:
    widget = watched if isinstance(watched, QWidget) else None
    while widget is not None:
        if isinstance(widget, QAbstractSpinBox):
            return True
        widget = widget.parentWidget()
    return False


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self._unit = "mm"
        self._token = 0
        self._guard = False
        self._sheets: list[_OpenSheet] = []
        first = self._new_open_sheet(FilmDocument(), None)
        self._active = first
        self.resize(1400, 860)

        self.explorer = FileExplorer(first.document)
        self.canvas = PaperCanvas(first.document)
        self.inspector = Inspector(first.document)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self.explorer)
        splitter.addWidget(self.canvas)
        splitter.addWidget(self.inspector)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)
        splitter.setSizes([280, 820, 300])

        self.tabs = QTabBar()
        self.tabs.setDocumentMode(True)
        self.tabs.setExpanding(False)
        self.tabs.setMovable(True)
        self.tabs.setTabsClosable(True)
        self.tabs.setElideMode(Qt.TextElideMode.ElideRight)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.tabs.addTab(self._label(first))
        self.tabs.setTabData(0, first.token)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self.tabs.tabCloseRequested.connect(self._close_tab)
        self.tabs.tabMoved.connect(self._on_tab_moved)
        sheets = QToolBar("Sheets")
        sheets.setObjectName("Sheets")
        sheets.setMovable(False)
        sheets.setFloatable(False)
        sheets.addWidget(self.tabs)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, sheets)
        self.setCentralWidget(splitter)

        self._build_menus()
        self._build_toolbar()
        self._build_stack_shortcuts()
        self._refresh_title()
        # ShortcutOverride is offered to the focused widget, which inside a spin
        # box is its text field. That field does not claim Up or Down, so without
        # this the nudge shortcut would run instead of changing the number.
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        self.explorer.add_files_requested.connect(self._add_files)
        self.explorer.new_stack_requested.connect(self._new_stack)

        self._sync_paper_controls()

    def _build_stack_shortcuts(self) -> None:
        # Window shortcuts lose to a text field, so a name box still copies its own text.
        copy_keys = QShortcut(QKeySequence.StandardKey.Copy, self)
        paste_keys = QShortcut(QKeySequence.StandardKey.Paste, self)
        delete_keys = QShortcut(QKeySequence(Qt.Key.Key_Delete), self)
        select_all_keys = QShortcut(QKeySequence.StandardKey.SelectAll, self)
        clear_keys = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        undo_keys = QShortcut(QKeySequence.StandardKey.Undo, self)
        # Redo is Ctrl+Y and Ctrl+Shift+Z. A second shortcut for the same chord never fires.
        redo_keys = QShortcut(QKeySequence.StandardKey.Redo, self)
        shortcuts = (copy_keys, paste_keys, delete_keys, select_all_keys, clear_keys, undo_keys, redo_keys)
        for shortcut in shortcuts:
            shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        copy_keys.activated.connect(lambda: self.document.copy_selected_stack())
        paste_keys.activated.connect(lambda: self.document.paste_stack())
        delete_keys.activated.connect(lambda: self.document.remove_selected_stack())
        select_all_keys.activated.connect(lambda: self.document.select_all_stacks())
        clear_keys.activated.connect(lambda: self.document.select(None, None))
        undo_keys.activated.connect(self._undo)
        redo_keys.activated.connect(self._redo)
        nudge_keys = [
            shortcut
            for name, dx, dy in _NUDGE_ARROWS
            for shortcut in (
                self._nudge_shortcut(name, dx * _NUDGE_STEP_MM, dy * _NUDGE_STEP_MM),
                self._nudge_shortcut(f"Shift+{name}", dx * _NUDGE_FINE_STEP_MM, dy * _NUDGE_FINE_STEP_MM),
            )
        ]
        self._stack_shortcuts = (*shortcuts, *nudge_keys)

    def _nudge_shortcut(self, sequence: str, dx_mm: float, dy_mm: float) -> QShortcut:
        shortcut = QShortcut(QKeySequence(sequence), self)
        shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        shortcut.setAutoRepeat(True)
        shortcut.activated.connect(lambda dx_mm=dx_mm, dy_mm=dy_mm: self.document.nudge_selected_stacks(dx_mm, dy_mm))
        return shortcut

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if (
            event.type() == QEvent.Type.ShortcutOverride
            and isinstance(event, QKeyEvent)
            and _is_arrow_key(event)
            and _inside_spin_box(watched)
        ):
            event.accept()
            return True
        return super().eventFilter(watched, event)

    def _undo(self) -> None:
        if self.document.undo():
            self._sync_paper_controls()

    def _redo(self) -> None:
        if self.document.redo():
            self._sync_paper_controls()

    def _build_menus(self) -> None:
        file_menu = self.menuBar().addMenu("File")
        new_action = QAction("New", self)
        new_action.setShortcut(QKeySequence.StandardKey.New)
        new_action.triggered.connect(self._new_sheet)
        open_action = QAction("Open", self)
        open_action.setShortcut(QKeySequence.StandardKey.Open)
        open_action.triggered.connect(self._open_project)
        save_action = QAction("Save", self)
        save_action.setShortcut(QKeySequence.StandardKey.Save)
        save_action.triggered.connect(self._save)
        save_as_action = QAction("Save As", self)
        save_as_action.setShortcut(QKeySequence.StandardKey.SaveAs)
        save_as_action.triggered.connect(self._save_as)
        file_menu.addAction(new_action)
        file_menu.addAction(open_action)
        file_menu.addSeparator()
        file_menu.addAction(save_action)
        file_menu.addAction(save_as_action)
        close_action = QAction("Close", self)
        close_action.setShortcut(QKeySequence.StandardKey.Close)
        close_action.triggered.connect(lambda: self._close_tab(self.tabs.currentIndex()))
        file_menu.addSeparator()
        file_menu.addAction(close_action)

        export_menu = self.menuBar().addMenu("Export")
        pdf_action = QAction("Save PDF", self)
        pdf_action.triggered.connect(self._save_pdf)
        print_action = QAction("Print", self)
        print_action.triggered.connect(self._print)
        export_menu.addAction(pdf_action)
        export_menu.addAction(print_action)

    def _build_toolbar(self) -> None:
        # The sheet tabs stay on the row under the menus. Paper starts the next row.
        self.addToolBarBreak(Qt.ToolBarArea.TopToolBarArea)
        bar = QToolBar("Main")
        bar.setObjectName("Main")
        bar.setMovable(False)
        self.addToolBar(bar)

        bar.addWidget(QLabel(" Paper "))
        self.preset_combo = QComboBox()
        self.preset_combo.addItems([*PAPER_PRESETS.keys(), "Custom"])
        self.preset_combo.currentTextChanged.connect(self._on_preset_changed)
        bar.addWidget(self.preset_combo)

        self.unit_combo = QComboBox()
        self.unit_combo.addItems(["mm", "in"])
        self.unit_combo.currentTextChanged.connect(self._on_unit_changed)
        bar.addWidget(self.unit_combo)

        self.width_spin = QDoubleSpinBox()
        self.height_spin = QDoubleSpinBox()
        for spin in (self.width_spin, self.height_spin):
            spin.setRange(10.0, 2000.0)
            spin.setSuffix(" mm")
            spin.setDecimals(1)
            spin.setSingleStep(1.0)
        self.width_spin.valueChanged.connect(self._on_custom_size)
        self.height_spin.valueChanged.connect(self._on_custom_size)
        bar.addWidget(QLabel(" W "))
        bar.addWidget(self.width_spin)
        bar.addWidget(QLabel(" H "))
        bar.addWidget(self.height_spin)

        self.landscape_check = QCheckBox("Landscape")
        self.landscape_check.toggled.connect(self._on_landscape)
        bar.addWidget(self.landscape_check)

        bar.addSeparator()
        scale = QLabel("  Scale locked 1:1 mm")
        scale.setStyleSheet("color: #333; font-weight: 600;")
        bar.addWidget(scale)

    def _sync_paper_controls(self) -> None:
        page = self.document.page
        self.preset_combo.blockSignals(True)
        self.width_spin.blockSignals(True)
        self.height_spin.blockSignals(True)
        self.landscape_check.blockSignals(True)
        self.preset_combo.setCurrentText(page.preset)
        self._configure_paper_spins()
        self.width_spin.setValue(length_to_display(page.width_mm, self._unit))
        self.height_spin.setValue(length_to_display(page.height_mm, self._unit))
        self.landscape_check.setChecked(page.landscape)
        custom = page.preset == "Custom"
        self.width_spin.setEnabled(custom)
        self.height_spin.setEnabled(custom)
        self.landscape_check.setEnabled(not custom)
        self.preset_combo.blockSignals(False)
        self.width_spin.blockSignals(False)
        self.height_spin.blockSignals(False)
        self.landscape_check.blockSignals(False)

    def _configure_paper_spins(self) -> None:
        if self._unit == "in":
            limits = (length_to_display(10.0, "in"), length_to_display(2000.0, "in"), 3, 0.1, " in")
        else:
            limits = (10.0, 2000.0, 1, 1.0, " mm")
        low, high, decimals, step, suffix = limits
        for spin in (self.width_spin, self.height_spin):
            spin.setRange(low, high)
            spin.setDecimals(decimals)
            spin.setSingleStep(step)
            spin.setSuffix(suffix)

    def _paper_mm(self, spin: QDoubleSpinBox) -> float:
        return length_from_display(spin.value(), self._unit)

    def _on_unit_changed(self, unit: str) -> None:
        self._unit = unit
        self._sync_paper_controls()
        self.inspector.set_display_unit(unit)

    def _on_preset_changed(self, name: str) -> None:
        self.document.remember()
        if name == "Custom":
            self.document.page.set_custom(self._paper_mm(self.width_spin), self._paper_mm(self.height_spin))
        else:
            self.document.page.landscape = self.landscape_check.isChecked()
            self.document.page.apply_preset(name)
        self._sync_paper_controls()
        self.document.notify_changed()

    def _on_custom_size(self) -> None:
        if self.document.page.preset != "Custom":
            return
        self.document.remember(coalesce_placement=True)
        self.document.page.set_custom(self._paper_mm(self.width_spin), self._paper_mm(self.height_spin))
        self.document.notify_changed()

    def _on_landscape(self, checked: bool) -> None:
        self.document.remember()
        self.document.page.landscape = checked
        if self.document.page.preset != "Custom":
            self.document.page.apply_preset(self.document.page.preset)
        self._sync_paper_controls()
        self.document.notify_changed()

    def _add_files(self) -> None:
        paths, _filter = QFileDialog.getOpenFileNames(self, "Import Gerber / drill files", "", GERBER_FILTER)
        if not paths:
            return
        try:
            self.document.add_files([Path(path) for path in paths], new_stack=False)
        except GerberLoadError as exc:
            QMessageBox.warning(self, "Could not import", str(exc))

    def _new_stack(self) -> None:
        self.document.create_stack()
        self._add_files()

    @property
    def document(self) -> FilmDocument:
        return self._active.document

    @property
    def _project_path(self) -> Path | None:
        return self._active.path

    @_project_path.setter
    def _project_path(self, value: Path | None) -> None:
        self._active.path = self._resolved(value)

    def _refresh_title(self) -> None:
        self.setWindowTitle(f"{self._label(self._active)} — PCB Film")

    def _new_sheet(self) -> None:
        self._add_sheet(FilmDocument(), None)
        self.canvas.fit_sheet()
        self._store_view()

    def _open_project(self) -> None:
        path, _selected = QFileDialog.getOpenFileName(self, "Open", "", PROJECT_FILTER)
        if not path:
            return
        self.open_project(Path(path))

    def open_project(self, path: Path) -> bool:
        """Open a project in a tab. A file that cannot be read leaves the current sheet in place."""
        resolved = self._resolved(path)
        if resolved is not None:
            for index in range(self.tabs.count()):
                sheet = self._sheet_at(index)
                if sheet.path == resolved:
                    self.tabs.setCurrentIndex(index)
                    return True
        try:
            loaded = load_project(path)
        except (ProjectFileError, OSError) as exc:
            QMessageBox.warning(self, "Could not open", str(exc))
            return False
        if self._active.path is None and not self.document.is_dirty():
            self.document.replace_sheet(loaded.page, loaded.stacks, loaded.stack_serial)
            self._active.path = resolved
            self._sync_paper_controls()
            self.canvas.fit_sheet()
            self._store_view()
            self._refresh_tabs()
            self._refresh_title()
            return True
        document = FilmDocument()
        document.replace_sheet(loaded.page, loaded.stacks, loaded.stack_serial)
        self._add_sheet(document, resolved)
        self.canvas.fit_sheet()
        self._store_view()
        return True

    def _save(self) -> bool:
        if self._project_path is None:
            return self._save_as()
        if not self.document.is_dirty():
            return True
        return self._write_project(self._project_path)

    def _save_as(self) -> bool:
        suggested = "Untitled.pcbf" if self._project_path is None else str(self._project_path)
        path = self._pick_save_path("Save As" if self._project_path is not None else "Save", suggested)
        if path is None:
            return False
        return self._write_project(path)

    def _pick_save_path(self, title: str, suggested: str) -> Path | None:
        dialog = QFileDialog(self, title)
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setNameFilter(PROJECT_FILTER)
        dialog.setDefaultSuffix("pcbf")
        dialog.selectFile(suggested)
        if not dialog.exec():
            return None
        chosen = dialog.selectedFiles()
        if not chosen:
            return None
        path = Path(chosen[0])
        if path.suffix.lower() != ".pcbf":
            path = Path(f"{path}.pcbf")
        return path

    def _write_project(self, path: Path) -> bool:
        try:
            save_project(path, self.document)
        except (OSError, ProjectFileError) as exc:
            QMessageBox.warning(self, "Could not save", str(exc))
            return False
        self._project_path = path
        self.document.mark_clean()
        self._refresh_tabs()
        self._refresh_title()
        return True

    def _confirm_discard(self) -> bool:
        """True when the window may replace the sheet. Cancel and a failed save stay put."""
        if not self.document.is_dirty():
            return True
        name = "Untitled" if self._project_path is None else self._project_path.name
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("PCB Film")
        box.setText(f"Save changes to {name}?")
        box.setStandardButtons(
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel
        )
        box.setDefaultButton(QMessageBox.StandardButton.Save)
        discard = box.button(QMessageBox.StandardButton.Discard)
        if discard is not None:
            discard.setText("Don't Save")
        choice = box.exec()
        if choice == QMessageBox.StandardButton.Discard:
            return True
        if choice == QMessageBox.StandardButton.Save:
            return self._save()
        return False

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        # The test suite closes dirty windows on the offscreen platform, where a
        # dialog would wait forever. An interactive session still asks.
        app = QApplication.instance()
        if app is not None and app.platformName() == "offscreen":
            event.accept()
            return
        for index in range(self.tabs.count()):
            if not self._sheet_at(index).document.is_dirty():
                continue
            self.tabs.setCurrentIndex(index)
            if not self._confirm_discard():
                event.ignore()
                return
        super().closeEvent(event)

    def _new_open_sheet(self, document: FilmDocument, path: Path | None) -> _OpenSheet:
        self._token += 1
        sheet = _OpenSheet(token=self._token, document=document, path=self._resolved(path))
        document.dirty_changed.connect(self._on_sheet_dirty)
        self._sheets.append(sheet)
        return sheet

    def _add_sheet(self, document: FilmDocument, path: Path | None) -> _OpenSheet:
        sheet = self._new_open_sheet(document, path)
        self._guard = True
        try:
            index = self.tabs.addTab("")
            self.tabs.setTabData(index, sheet.token)
            self.tabs.setCurrentIndex(index)
        finally:
            self._guard = False
        if any(item is self._active for item in self._sheets if item is not sheet):
            self._store_view()
        self._active = sheet
        self._show_active()
        self._refresh_tabs()
        return sheet

    def _close_tab(self, index: int) -> None:
        if index < 0 or index >= self.tabs.count():
            return
        if self.tabs.currentIndex() != index:
            self.tabs.setCurrentIndex(index)
        if not self._confirm_discard():
            return
        sheet = self._sheet_at(index)
        sheet.document.dirty_changed.disconnect(self._on_sheet_dirty)
        self._guard = True
        try:
            self.tabs.removeTab(index)
        finally:
            self._guard = False
        self._sheets.remove(sheet)
        if self.tabs.count() == 0:
            self._add_sheet(FilmDocument(), None)
            return
        if sheet is self._active:
            self._active = self._sheet_at(self.tabs.currentIndex())
            self._show_active()
        self._refresh_tabs()

    def _on_tab_changed(self, index: int) -> None:
        if self._guard or index < 0:
            return
        sheet = self._sheet_at(index)
        if sheet is self._active:
            return
        self._store_view()
        self._active = sheet
        self._show_active()

    def _on_tab_moved(self, from_index: int, to_index: int) -> None:
        del from_index, to_index
        self._refresh_tabs()

    def _on_sheet_dirty(self, _dirty: bool) -> None:
        self._refresh_tabs()
        self._refresh_title()

    def _show_active(self) -> None:
        sheet = self._active
        self.explorer.set_document(sheet.document, sheet.collapsed)
        self.canvas.set_document(sheet.document)
        self.canvas.apply_view(sheet.fitted, sheet.zoom, sheet.pan_x, sheet.pan_y)
        self.inspector.set_document(sheet.document)
        self._sync_paper_controls()
        self._refresh_title()

    def _store_view(self) -> None:
        sheet = self._active
        sheet.fitted, sheet.zoom, sheet.pan_x, sheet.pan_y = self.canvas.capture_view()
        sheet.collapsed = self.explorer.collapsed_ids()

    def _refresh_tabs(self) -> None:
        for index in range(self.tabs.count()):
            self.tabs.setTabText(index, self._label(self._sheet_at(index)))

    def _label(self, sheet: _OpenSheet) -> str:
        if sheet.path is not None:
            name = sheet.path.name
        else:
            blanks = [item for item in self._sheets_in_tab_order() if item.path is None]
            if not any(item is sheet for item in blanks):
                blanks.append(sheet)
            name = "Untitled" if len(blanks) == 1 else f"Untitled-{blanks.index(sheet) + 1}"
        if sheet.document.is_dirty():
            name += "*"
        return name

    def _sheets_in_tab_order(self) -> list[_OpenSheet]:
        return [self._sheet_at(index) for index in range(self.tabs.count())]

    def _sheet_at(self, index: int) -> _OpenSheet:
        token = self.tabs.tabData(index)
        for sheet in self._sheets:
            if sheet.token == token:
                return sheet
        raise RuntimeError(f"Tab {index} is not a sheet.")

    @staticmethod
    def _resolved(path: Path | None) -> Path | None:
        if path is None:
            return None
        try:
            return Path(path).resolve()
        except OSError:
            return Path(path)

    def _save_pdf(self) -> None:
        path, _filter = QFileDialog.getSaveFileName(self, "Save film PDF", "film.pdf", "PDF (*.pdf)")
        if not path:
            return
        export_pdf(self.document, Path(path))

    def _print(self) -> None:
        if print_document(self.document, self):
            QMessageBox.information(self, "Print", FIT_TO_PAGE_REMINDER)
