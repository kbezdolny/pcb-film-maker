from __future__ import annotations

import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPointF, QSettings, Qt, QTimer
from PySide6.QtGui import (
    QAction,
    QCloseEvent,
    QColor,
    QDropEvent,
    QFontMetrics,
    QKeyEvent,
    QKeySequence,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QMainWindow,
    QMessageBox,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTabBar,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from pcb_film.array import eligible_stack
from pcb_film.document import FilmDocument
from pcb_film.drops import GerberDrop, ProjectDrop, RejectedDrop, classify_paths
from pcb_film.export import (
    FIT_TO_PAGE_REMINDER,
    ExportError,
    export_jpeg,
    export_pdf,
    export_png,
    export_svg,
    print_document,
)
from pcb_film.export_plan import (
    EXPORT_EXTENSIONS,
    ExportPlan,
    ExportSettings,
    export_file_names,
    one_file_name,
    sample_export_name,
)
from pcb_film.ui.array_dialog import ArrayDialog
from pcb_film.ui.export_dialog import ExportDialog, OutsideNameList
from pcb_film.gerber_load import GerberLoadError
from pcb_film.page import (
    PAPER_PRESETS,
    PaperPreset,
    adopt_user_preset,
    length_from_display,
    length_to_display,
    new_preset_id,
    paper_size_error,
    preset_name_error,
)
from pcb_film.preferences import COMMANDS, Preferences, apply_theme, load_preferences, portable_chord, with_shift
from pcb_film.project_file import ProjectFileError, load_project, save_project
from pcb_film.recent import RecentProjects
from pcb_film.ui.file_explorer import FILE_NAME_PX, ROLE_STACK, FileExplorer, shorten_file_name
from pcb_film.ui.inspector import Inspector
from pcb_film.ui.paper_canvas import PaperCanvas
from pcb_film.ui.pointing_hand import install_pointing_hand
from pcb_film.ui.settings_dialog import SettingsDialog
from pcb_film.ui.start_page import StartPage

PROJECT_FILTER = "PCB Film (*.pcbf)"
GERBER_FILTER = (
    "CAM files (*.gbr *.gbl *.gtl *.gbs *.gts *.gbo *.gto *.gbp *.gtp "
    "*.gm1 *.gko *.drl *.xln *.exc *.ger);;All files (*.*)"
)
# The inspector opens at this width. The user can still drag the edge.
_INSPECTOR_WIDTH = 300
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


def _inside_window(watched: QObject, window: QWidget) -> bool:
    widget = watched if isinstance(watched, QWidget) else None
    while widget is not None:
        if widget is window:
            return True
        widget = widget.parentWidget()
    return False


def _inside_spin_box(watched: QObject) -> bool:
    widget = watched if isinstance(watched, QWidget) else None
    while widget is not None:
        if isinstance(widget, QAbstractSpinBox):
            return True
        widget = widget.parentWidget()
    return False


class MainWindow(QMainWindow):
    def __init__(self, recent: RecentProjects | None = None, preferences: Preferences | None = None) -> None:
        super().__init__()
        install_pointing_hand()
        self._preferences = preferences if preferences is not None else load_preferences()
        self._unit = self._preferences.unit
        self._persist_unit = True
        self._token = 0
        self._guard = False
        self._sheets: list[_OpenSheet] = []
        self._active: _OpenSheet | None = None
        self._recent = recent if recent is not None else _recent_store()
        self._export_settings = ExportSettings()
        self._stack_shortcuts: tuple[QShortcut, ...] = ()
        self._watched: FilmDocument | None = None
        self.resize(1400, 860)
        app = QApplication.instance()
        if app is not None:
            apply_theme(app, self._preferences.theme)

        idle = FilmDocument()
        self.explorer = FileExplorer(idle)
        self.explorer.set_shortcut_lookup(lambda command: self._preferences.sequences(command))
        self.canvas = PaperCanvas(idle)
        self.canvas.set_backdrop(QColor(self._preferences.backdrop))
        self.canvas.set_display_unit(self._unit)
        self.inspector = Inspector(idle)
        self.inspector.set_display_unit(self._unit)

        self._home = StartPage()
        self._home.new_requested.connect(self._new_sheet)
        self._home.open_requested.connect(self._open_project)
        self._home.project_chosen.connect(self._open_recent_text)
        self._home.project_removed.connect(self._forget_recent)
        self._pages = QStackedWidget()
        self._pages.addWidget(self._home)

        self.tabs = QTabBar()
        self.tabs.setDocumentMode(True)
        self.tabs.setExpanding(False)
        self.tabs.setMovable(True)
        self.tabs.setTabsClosable(True)
        self.tabs.setElideMode(Qt.TextElideMode.ElideMiddle)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self.tabs.tabCloseRequested.connect(self._close_tab)
        self.tabs.tabMoved.connect(self._on_tab_moved)
        sheets = QToolBar("Sheets")
        sheets.setObjectName("Sheets")
        sheets.setMovable(False)
        sheets.setFloatable(False)
        sheets.addWidget(self.tabs)
        self._sheet_bar = sheets

        self._build_menus()
        self._build_toolbar()
        self._compose_workspace()
        self.setCentralWidget(self._pages)
        self._apply_command_shortcuts()
        # ShortcutOverride is offered to the focused widget, which inside a spin
        # box is its text field. That field does not claim Up or Down, so without
        # this the nudge shortcut would run instead of changing the number.
        # The same filter accepts file drops anywhere in this window.
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        self.explorer.add_files_requested.connect(self._add_files)
        self.explorer.new_stack_requested.connect(self._new_stack)
        self.explorer.array_requested.connect(self._open_array)
        self.canvas.stack_menu_requested.connect(self.explorer.show_stack_menu)
        self._show_home()

    def _apply_command_shortcuts(self) -> None:
        # Window shortcuts lose to a text field, so a name box still edits its own text.
        for command_id, action in self._command_actions.items():
            action.setShortcuts(self._preferences.sequences(command_id))
        for shortcut in self._stack_shortcuts:
            shortcut.setEnabled(False)
            shortcut.deleteLater()
        handlers = {
            "undo": self._undo,
            "redo": self._redo,
            "select-all": lambda: self.document.select_all_stacks(),
            "copy": lambda: self.document.copy_selected_stack(),
            "paste": lambda: self.document.paste_stack(),
            "delete": lambda: self.document.remove_selected_stack(),
            "clear-selection": lambda: self.document.select(None, None),
        }
        built: list[QShortcut] = []
        for command_id, handler in handlers.items():
            sequences = self._preferences.sequences(command_id)
            if not sequences:
                continue
            # One object owns both chords. A second shortcut on the same chord never fires.
            shortcut = QShortcut(self)
            shortcut.setKeys(sequences)
            shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
            shortcut.activated.connect(handler)
            built.append(shortcut)
        coarse = self._preferences.nudge_coarse_mm
        fine = self._preferences.nudge_fine_mm
        for command in COMMANDS:
            if command.nudge is None:
                continue
            step_x, step_y = command.nudge
            for text in self._preferences.shortcuts.get(command.id, ("", "")):
                shifted = with_shift(text)
                if not shifted:
                    continue
                built.append(self._nudge_shortcut(text, step_x * coarse, step_y * coarse))
                built.append(self._nudge_shortcut(shifted, step_x * fine, step_y * fine))
        self._stack_shortcuts = tuple(built)

    def _nudge_shortcut(self, sequence: str, dx_mm: float, dy_mm: float) -> QShortcut:
        shortcut = QShortcut(QKeySequence(sequence, QKeySequence.SequenceFormat.PortableText), self)
        shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        shortcut.setAutoRepeat(True)
        shortcut.activated.connect(lambda dx_mm=dx_mm, dy_mm=dy_mm: self.document.nudge_selected_stacks(dx_mm, dy_mm))
        return shortcut

    def _cycle_from_key(self, watched: QObject, event: QEvent) -> bool:
        # Tab is a focus key, so a window shortcut for the sheet chords never sees it.
        if event.type() != QEvent.Type.KeyPress or not isinstance(event, QKeyEvent):
            return False
        if QApplication.activeModalWidget() is not None:
            return False
        if not _inside_window(watched, self):
            return False
        chord = portable_chord(event)
        if chord in self._preferences.chords("next-sheet"):
            self._cycle_sheet(1)
            return True
        if chord in self._preferences.chords("previous-sheet"):
            self._cycle_sheet(-1)
            return True
        return False

    def _cycle_sheet(self, delta: int) -> None:
        count = self.tabs.count()
        if count < 2:
            return
        current = self.tabs.currentIndex()
        if current < 0:
            return
        self.tabs.setCurrentIndex((current + delta) % count)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        # Sheet chords that use Tab never reach a window shortcut. Catch them here,
        # including while a name or number box is focused.
        if self._cycle_from_key(watched, event):
            return True
        if (
            event.type() == QEvent.Type.ShortcutOverride
            and isinstance(event, QKeyEvent)
            and _is_arrow_key(event)
            and _inside_spin_box(watched)
        ):
            event.accept()
            return True
        if (
            event.type() in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop)
            and isinstance(event, QDropEvent)
            and event.mimeData().hasUrls()
            and self._drop_reaches_window(watched)
        ):
            if event.type() == QEvent.Type.Drop:
                self._take_drop(event, watched)
            event.acceptProposedAction()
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
        new_action.triggered.connect(self._new_sheet)
        open_action = QAction("Open", self)
        open_action.triggered.connect(self._open_project)
        save_action = QAction("Save", self)
        save_action.triggered.connect(self._save)
        save_as_action = QAction("Save As", self)
        save_as_action.triggered.connect(self._save_as)
        file_menu.addAction(new_action)
        file_menu.addAction(open_action)
        self._recent_menu = file_menu.addMenu("Open Recent")
        self._recent_menu.aboutToShow.connect(self._fill_recent_menu)
        file_menu.addSeparator()
        file_menu.addAction(save_action)
        file_menu.addAction(save_as_action)
        file_menu.addSeparator()
        export_action = QAction("Export", self)
        export_action.triggered.connect(self._export)
        print_action = QAction("Print", self)
        print_action.triggered.connect(self._print)
        file_menu.addAction(export_action)
        file_menu.addAction(print_action)
        file_menu.addSeparator()
        close_action = QAction("Close", self)
        close_action.triggered.connect(lambda: self._close_tab(self.tabs.currentIndex()))
        file_menu.addAction(close_action)
        tools_menu = self.menuBar().addMenu("Tools")
        array_action = QAction("Array", self)
        array_action.setEnabled(False)
        array_action.triggered.connect(self._open_array)
        tools_menu.addAction(array_action)
        self._array_action = array_action
        self._save_action = save_action
        self._save_as_action = save_as_action
        self._close_action = close_action
        self._export_actions = (export_action, print_action)
        self._command_actions = {
            "new": new_action,
            "open": open_action,
            "save": save_action,
            "save-as": save_as_action,
            "export": export_action,
            "print": print_action,
            "array": array_action,
            "close": close_action,
        }
        settings_action = QAction("Settings", self)
        settings_action.triggered.connect(self._open_settings)
        self.menuBar().addAction(settings_action)

    def _compose_workspace(self) -> None:
        """Open sheets, then the file list and paper. The inspector spans all of that."""
        panes = QSplitter(Qt.Orientation.Horizontal)
        panes.addWidget(self.explorer)
        panes.addWidget(self.canvas)
        panes.setStretchFactor(0, 0)
        panes.setStretchFactor(1, 1)
        panes.setSizes([280, 820])

        left = QWidget()
        column = QVBoxLayout(left)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(self._sheet_bar)
        column.addWidget(self._paper_bar)
        column.addWidget(panes, 1)

        workspace = QSplitter(Qt.Orientation.Horizontal)
        workspace.addWidget(left)
        workspace.addWidget(self.inspector)
        workspace.setStretchFactor(0, 1)
        workspace.setStretchFactor(1, 0)
        workspace.setSizes([1100, _INSPECTOR_WIDTH])
        self.inspector.setMinimumWidth(240)
        self._workspace = workspace
        self._pages.addWidget(workspace)

    def _build_toolbar(self) -> None:
        # Paper stays under the open sheets, and stops at the right sidebar.
        bar = QToolBar("Main")
        bar.setObjectName("Main")
        bar.setMovable(False)

        bar.addWidget(QLabel(" Paper "))
        self.preset_combo = QComboBox()
        self.preset_combo.addItems([*PAPER_PRESETS.keys(), "Custom"])
        self.preset_combo.currentTextChanged.connect(self._on_preset_changed)
        bar.addWidget(self.preset_combo)
        save_preset = QPushButton("Save preset…")
        save_preset.clicked.connect(self._save_paper_preset)
        bar.addWidget(save_preset)

        self.unit_combo = QComboBox()
        self.unit_combo.addItems(["mm", "in"])
        self.unit_combo.setCurrentText(self._unit)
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

        # The height field and the orientation checkbox otherwise sit one pixel apart.
        gap = QWidget()
        gap.setFixedWidth(10)
        bar.addWidget(gap)

        self.landscape_check = QCheckBox("Landscape")
        self.landscape_check.toggled.connect(self._on_landscape)
        bar.addWidget(self.landscape_check)

        bar.addSeparator()
        scale = QLabel("  Scale locked 1:1 mm")
        scale.setStyleSheet("color: palette(window-text); font-weight: 600;")
        bar.addWidget(scale)
        self._paper_bar = bar

    def _sync_paper_controls(self) -> None:
        page = self.document.page
        self.preset_combo.blockSignals(True)
        self.width_spin.blockSignals(True)
        self.height_spin.blockSignals(True)
        self.landscape_check.blockSignals(True)
        self._fill_preset_combo()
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

    def _fill_preset_combo(self) -> None:
        names = [*PAPER_PRESETS.keys(), *[preset.name for preset in self._preferences.paper_presets], "Custom"]
        current = [self.preset_combo.itemText(index) for index in range(self.preset_combo.count())]
        if current == names:
            return
        self.preset_combo.clear()
        self.preset_combo.addItems(names)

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
        self._show_unit(unit)
        if self._persist_unit:
            self._preferences.unit = unit
            self._preferences.save()

    def _show_unit(self, unit: str) -> None:
        self._unit = unit
        self.canvas.set_display_unit(unit)
        self.inspector.set_display_unit(unit)
        if self._active is not None:
            self._sync_paper_controls()

    def _preview_settings(self, theme: str, backdrop: str, unit: str) -> None:
        app = QApplication.instance()
        if app is not None:
            apply_theme(app, theme)
        self.canvas.set_backdrop(QColor(backdrop))
        self.unit_combo.blockSignals(True)
        self.unit_combo.setCurrentText(unit)
        self.unit_combo.blockSignals(False)
        self._show_unit(unit)

    def _open_settings(self) -> None:
        before = self._preferences.snapshot()
        # The toolbar box saves on its own. While this dialog is up, Cancel must be able to put it back.
        self._persist_unit = False
        dialog = SettingsDialog(before, self._preview_settings, self)
        try:
            accepted = dialog.exec() == QDialog.DialogCode.Accepted
        finally:
            self._persist_unit = True
        if not accepted:
            self._preview_settings(before.theme, before.backdrop, before.unit)
            return
        self._preferences = dialog.draft.snapshot()
        self._preferences.save()
        self._apply_paper_preset_edits(before.paper_presets, self._preferences.paper_presets)
        self._preview_settings(self._preferences.theme, self._preferences.backdrop, self._preferences.unit)
        self._apply_command_shortcuts()
        self._sync_sheet_actions(self._active is not None)
        if self._active is not None:
            self._sync_paper_controls()

    def _on_preset_changed(self, name: str) -> None:
        self.document.remember()
        if name == "Custom":
            self.document.page.set_custom(self._paper_mm(self.width_spin), self._paper_mm(self.height_spin))
        else:
            self.document.page.landscape = self.landscape_check.isChecked()
            self.document.page.apply_preset(name, self._preferences.paper_presets)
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
            self.document.page.apply_preset(self.document.page.preset, self._preferences.paper_presets)
        self._sync_paper_controls()
        self.document.notify_changed()

    def _save_paper_preset(self) -> None:
        if self._active is None:
            return
        page = self.document.page
        width, height = (page.height_mm, page.width_mm) if page.landscape else (page.width_mm, page.height_mm)
        dialog = QDialog(self)
        dialog.setWindowTitle("Save preset")
        form = QFormLayout(dialog)
        unit = self._unit
        shown = f"{length_to_display(width, unit):g} × {length_to_display(height, unit):g} {unit}"
        form.addRow(QLabel(f"Saves {shown}"))
        name = QLineEdit()
        form.addRow("Name", name)
        note = QLabel()
        note.setWordWrap(True)
        form.addRow(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.rejected.connect(dialog.reject)

        def accept() -> None:
            error = paper_size_error(width, height)
            if error is None:
                error = preset_name_error(name.text(), [preset.name for preset in self._preferences.paper_presets])
            if error is not None:
                note.setText(error)
                return
            preset = PaperPreset(new_preset_id(), name.text().strip(), width, height)
            self._preferences.paper_presets = (*self._preferences.paper_presets, preset)
            self._preferences.save()
            landscape = page.landscape
            self.document.remember()
            self.document.page.landscape = landscape
            self.document.page.apply_preset(preset.name, self._preferences.paper_presets)
            self._sync_paper_controls()
            self.document.notify_changed()
            dialog.accept()

        buttons.accepted.connect(accept)
        form.addRow(buttons)
        dialog.exec()

    def _apply_paper_preset_edits(self, before: tuple[PaperPreset, ...], after: tuple[PaperPreset, ...]) -> None:
        """Rename, resize, or drop presets on every open sheet. Size changes undo to Custom."""
        previous = {preset.id: preset for preset in before}
        current = {preset.id: preset for preset in after}
        for sheet in self._sheets:
            page = sheet.document.page
            match = next((preset for preset in before if preset.name == page.preset), None)
            if match is None:
                continue
            updated = current.get(match.id)
            if updated is None:
                page.preset = "Custom"
                page.landscape = False
                sheet.document.notify_changed()
                continue
            resized = (updated.width_mm, updated.height_mm) != (match.width_mm, match.height_mm)
            if resized:
                landscape = page.landscape
                undo = sheet.document.snapshot_as_custom_page()
                page.landscape = landscape
                page.apply_preset(updated.name, after)
                sheet.document.remember_snapshot(undo)
                sheet.document.notify_changed()
                continue
            if updated.name != match.name:
                page.preset = updated.name
                sheet.document.notify_changed()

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
        if self._active is None:
            raise RuntimeError("No sheet is open.")
        return self._active.document

    @property
    def _project_path(self) -> Path | None:
        if self._active is None:
            return None
        return self._active.path

    @_project_path.setter
    def _project_path(self, value: Path | None) -> None:
        self._active.path = self._resolved(value)

    def _refresh_title(self) -> None:
        if self._active is None:
            self.setWindowTitle("PCB Film")
            return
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
                    self._recent.remember(resolved)
                    return True
        try:
            loaded = load_project(path)
            adopt_user_preset(loaded.page, self._preferences.paper_presets)
        except (ProjectFileError, OSError) as exc:
            QMessageBox.warning(self, "Could not open", str(exc))
            return False
        if resolved is not None:
            self._recent.remember(resolved)
        if self._active is not None and self._active.path is None and not self.document.is_dirty():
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
        self._recent.remember(path)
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
            self._active = None
            self._show_home()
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
        if sheet is None:
            self._show_home()
            return
        self._pages.setCurrentWidget(self._workspace)
        self._sync_sheet_actions(True)
        self._watch_sheet(sheet.document)
        self.explorer.set_document(sheet.document, sheet.collapsed)
        self.canvas.set_document(sheet.document)
        self.canvas.set_display_unit(self._unit)
        self.canvas.apply_view(sheet.fitted, sheet.zoom, sheet.pan_x, sheet.pan_y)
        self.inspector.set_document(sheet.document)
        self.inspector.set_display_unit(self._unit)
        self._sync_paper_controls()
        self._refresh_title()

    def _show_home(self) -> None:
        self._home.set_entries(self._recent.entries())
        self._pages.setCurrentWidget(self._home)
        self._sync_sheet_actions(False)
        self._watch_sheet(None)
        self.setWindowTitle("PCB Film")

    def _sync_sheet_actions(self, enabled: bool) -> None:
        self._save_action.setEnabled(enabled)
        self._save_as_action.setEnabled(enabled)
        self._close_action.setEnabled(enabled)
        for action in self._export_actions:
            action.setEnabled(enabled)
        for shortcut in self._stack_shortcuts:
            shortcut.setEnabled(enabled)
        if not enabled:
            self._array_action.setEnabled(False)

    def _watch_sheet(self, document: FilmDocument | None) -> None:
        current = self._watched
        if current is not document:
            if current is not None:
                current.selection_changed.disconnect(self._sync_array_action)
                current.structure_changed.disconnect(self._sync_array_action)
            self._watched = document
            if document is not None:
                document.selection_changed.connect(self._sync_array_action)
                document.structure_changed.connect(self._sync_array_action)
        self._sync_array_action()

    def _sync_array_action(self) -> None:
        document = self._watched
        if self._active is None or document is None:
            self._array_action.setEnabled(False)
            return
        self._array_action.setEnabled(any(eligible_stack(stack) for stack in document.selected_stacks()))

    def _open_array(self) -> None:
        # The stack menu is still closing. Opening the dialog on the next turn
        # lets that menu release the pointer first.
        QTimer.singleShot(0, self._show_array)

    def _show_array(self) -> None:
        if self._active is None:
            return
        if not any(eligible_stack(stack) for stack in self.document.selected_stacks()):
            return
        ArrayDialog(self.document, self._unit, self).exec()

    def _store_view(self) -> None:
        sheet = self._active
        if sheet is None:
            return
        sheet.fitted, sheet.zoom, sheet.pan_x, sheet.pan_y = self.canvas.capture_view()
        sheet.collapsed = self.explorer.collapsed_ids()

    def _refresh_tabs(self) -> None:
        for index in range(self.tabs.count()):
            label = self._label(self._sheet_at(index))
            base = label[:-1] if label.endswith("*") else label
            shown = shorten_file_name(base)
            if label.endswith("*"):
                shown += "*"
            self.tabs.setTabText(index, shown)
            self.tabs.setTabToolTip(index, label)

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

    def _project_token(self) -> str:
        """The `.pcbf` stem, or the unsaved tab title, with no dirty mark."""
        sheet = self._active
        if sheet is None:
            return "Untitled"
        if sheet.path is not None:
            return sheet.path.stem or "Untitled"
        blanks = [item for item in self._sheets_in_tab_order() if item.path is None]
        if not any(item is sheet for item in blanks):
            blanks.append(sheet)
        if len(blanks) == 1:
            return "Untitled"
        return f"Untitled-{blanks.index(sheet) + 1}"

    def _export(self) -> None:
        if self._active is None:
            return
        token = self._project_token()
        dialog = ExportDialog(self.document, token, self._export_settings, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        settings = dialog.settings()
        plan = dialog.plan()
        if not plan.written and not plan.outside:
            QMessageBox.information(self, "Export", "Nothing to export.")
            return
        if plan.outside and not self._confirm_outside(plan):
            return
        paths = self._choose_export_paths(token, settings, plan)
        if not paths:
            return
        if not self._confirm_replace(paths):
            return
        try:
            self._write_export(settings, plan, paths)
        except (ExportError, OSError) as exc:
            QMessageBox.warning(self, "Could not export", str(exc))
            return
        self._export_settings = settings

    def _confirm_outside(self, plan: ExportPlan) -> bool:
        """Warn about stacks left off the sheet. False means write nothing."""
        box = QDialog(self)
        box.setWindowTitle("Export")
        layout = QVBoxLayout(box)
        layout.addWidget(QLabel("These stacks are outside the paper and will be skipped."))
        layout.addWidget(OutsideNameList([stack.name for stack in plan.outside]))
        if not plan.written:
            layout.addWidget(QLabel("Nothing will be exported."))
            buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
            buttons.accepted.connect(box.accept)
            layout.addWidget(buttons)
            box.exec()
            return False
        buttons = QDialogButtonBox()
        buttons.addButton("Continue", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(box.accept)
        buttons.rejected.connect(box.reject)
        layout.addWidget(buttons)
        return box.exec() == QDialog.DialogCode.Accepted

    def _choose_export_paths(self, token: str, settings: ExportSettings, plan: ExportPlan) -> list[Path]:
        extension = EXPORT_EXTENSIONS[settings.kind]
        if settings.per_stack and len(plan.written) >= 2:
            folder = QFileDialog.getExistingDirectory(self, "Export stacks")
            if not folder:
                return []
            return [Path(folder) / name for name in export_file_names(token, plan.written, extension)]
        suggested = sample_export_name(token, plan.written, kind=settings.kind, per_stack=settings.per_stack)
        if not suggested:
            suggested = one_file_name(token, extension)
        label = _KIND_LABELS[settings.kind]
        path, _selected = QFileDialog.getSaveFileName(
            self,
            "Export",
            suggested,
            f"{label} (*{extension})",
            options=QFileDialog.Option.DontConfirmOverwrite,
        )
        if not path:
            return []
        chosen = Path(path)
        if chosen.suffix.lower() != extension:
            chosen = chosen.with_suffix(extension)
        return [chosen]

    def _confirm_replace(self, paths: list[Path]) -> bool:
        existing = [path for path in paths if path.exists()]
        if not existing:
            return True
        if len(existing) == 1:
            text = f"{existing[0].name} already exists. Replace it?"
        else:
            text = "Some of these files already exist. Replace them?"
        answer = QMessageBox.question(
            self,
            "Export",
            text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _write_export(self, settings: ExportSettings, plan: ExportPlan, paths: list[Path]) -> None:
        if settings.per_stack:
            for stack, path in zip(plan.written, paths, strict=True):
                _write_one(self.document, settings, [stack], path, whole_paper=False)
            return
        _write_one(self.document, settings, list(plan.written), paths[0], whole_paper=settings.whole_paper)

    def _print(self) -> None:
        if self._active is None:
            return
        if print_document(self.document, self):
            QMessageBox.information(self, "Print", FIT_TO_PAGE_REMINDER)

    def _fill_recent_menu(self) -> None:
        self._recent_menu.clear()
        entries = self._recent.entries()
        if not entries:
            empty = self._recent_menu.addAction("No recent projects")
            empty.setEnabled(False)
        for entry in entries:
            label = entry.path.name
            if not entry.path.is_file():
                label += " (missing)"
            path = str(entry.path)
            action = QWidgetAction(self._recent_menu)
            row = _RecentMenuRow(label)
            row._remove.clicked.connect(lambda _checked=False, path=path: self._forget_recent(path))
            action.setDefaultWidget(row)
            action.triggered.connect(lambda _checked=False, path=path, row=row: self._open_recent_row(path, row))
            self._recent_menu.addAction(action)
        self._recent_menu.addSeparator()
        clear = self._recent_menu.addAction("Clear Recent")
        clear.setEnabled(bool(entries))
        clear.triggered.connect(self._clear_recent)

    def _clear_recent(self) -> None:
        answer = QMessageBox.question(
            self,
            "PCB Film",
            "Clear the recent list?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._recent.clear()
        self._show_recent()

    def _forget_recent(self, path: str) -> None:
        """Drop one project from the recent list. The click that asked is still on its button."""
        self._recent.remove(Path(path))
        QTimer.singleShot(0, self._show_recent)

    def _show_recent(self) -> None:
        self._home.set_entries(self._recent.entries())
        if self._recent_menu.isVisible():
            self._fill_recent_menu()

    def _open_recent_row(self, path: str, row: _RecentMenuRow) -> None:
        if row._suppress_open:
            return
        self._open_recent_text(path)

    def _open_recent_text(self, path: str) -> None:
        self._open_recent(Path(path))

    def _open_recent(self, path: Path) -> None:
        if not path.is_file():
            self._warn_missing(path)
            return
        self.open_project(path)

    def _warn_missing(self, path: Path) -> None:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("PCB Film")
        box.setText(f"Could not find {path.name}.")
        box.setInformativeText(str(path))
        remove = box.addButton("Remove", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Ok)
        box.exec()
        if box.clickedButton() is remove:
            self._recent.remove(path)
            self._home.set_entries(self._recent.entries())

    def _import_paths(
        self,
        paths: list[Path],
        *,
        stack_id: str | None = None,
        place: QPointF | None = None,
    ) -> None:
        """Open projects, or import Gerber files onto the active sheet."""
        kind = classify_paths(paths)
        if kind is None:
            return
        if isinstance(kind, RejectedDrop):
            QMessageBox.warning(self, "Could not import", kind.reason)
            return
        if isinstance(kind, ProjectDrop):
            for path in kind.paths:
                self.open_project(path)
            return
        assert isinstance(kind, GerberDrop)
        created = self._active is None
        if created:
            self._new_sheet()
            stack_id = None
            place = None
        try:
            if stack_id:
                self.document.add_files(list(kind.paths), stack_id=stack_id)
            else:
                stack = self.document.add_files(list(kind.paths), new_stack=True)
                if place is not None:
                    stack.x_mm = place.x()
                    stack.y_mm = place.y()
                    self.document.notify_changed()
        except GerberLoadError as exc:
            QMessageBox.warning(self, "Could not import", str(exc))

    def _take_drop(self, event: QDropEvent, watched: QObject) -> None:
        paths = []
        for url in event.mimeData().urls():
            local = url.toLocalFile()
            if local:
                paths.append(Path(local))
        stack_id, place = self._drop_target(watched, event)
        self._import_paths(paths, stack_id=stack_id, place=place)

    def _drop_target(self, watched: QObject, event: QDropEvent) -> tuple[str | None, QPointF | None]:
        if self._active is None or not isinstance(watched, QWidget):
            return None, None
        global_pos = watched.mapToGlobal(event.position().toPoint())
        if self.canvas.isVisible():
            local = self.canvas.mapFromGlobal(global_pos)
            if self.canvas.rect().contains(local):
                return None, self.canvas.mm_from_widget(local)
        viewport = self.explorer.list.viewport()
        if self.explorer.isVisible():
            local = viewport.mapFromGlobal(global_pos)
            if viewport.rect().contains(local):
                item = self.explorer.list.itemAt(local)
                if item is not None:
                    stack_id = item.data(ROLE_STACK)
                    if isinstance(stack_id, str):
                        return stack_id, None
        return None, None

    def _drop_reaches_window(self, watched: QObject) -> bool:
        widget = watched if isinstance(watched, QWidget) else None
        while widget is not None:
            if isinstance(widget, QDialog):
                return False
            if widget is self:
                return True
            widget = widget.parentWidget()
        return False


def _recent_store() -> RecentProjects:
    # The test suite runs offscreen. Keep that list out of the real settings.
    app = QApplication.instance()
    if app is not None and app.platformName() == "offscreen":
        path = Path(tempfile.gettempdir()) / "pcb-film-test-recent.ini"
        return RecentProjects(QSettings(str(path), QSettings.Format.IniFormat))
    return RecentProjects.standard()


_KIND_LABELS = {"pdf": "PDF", "png": "PNG", "jpeg": "JPEG", "svg": "SVG"}


def _write_one(document, settings: ExportSettings, stacks: list, path: Path, *, whole_paper: bool) -> None:
    if settings.kind == "pdf":
        export_pdf(document, path, stacks=stacks, whole_paper=whole_paper)
    elif settings.kind == "png":
        export_png(document, path, stacks=stacks, whole_paper=whole_paper, dpi=settings.dpi)
    elif settings.kind == "jpeg":
        export_jpeg(document, path, stacks=stacks, whole_paper=whole_paper, dpi=settings.dpi)
    elif settings.kind == "svg":
        export_svg(document, path, stacks=stacks, whole_paper=whole_paper)
    else:
        raise ExportError(f"Unknown export format {settings.kind}.")
