"""The Settings dialog: one section at a time, each one able to scroll."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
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
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QScrollArea,
    QApplication,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from pcb_film.sheet.page import PaperPreset, preset_name_error
from pcb_film.settings.preferences import (
    FACTORY_NUDGE_COARSE_MM,
    FACTORY_NUDGE_FINE_MM,
    FACTORY_UNIT,
    NUDGE_MAX_MM,
    NUDGE_MIN_MM,
    Preferences,
)
from pcb_film.settings.theme import FACTORY_BACKDROP, FACTORY_THEME, THEMES
from pcb_film.ui.settings.hotkey_table import HotkeyTable
from pcb_film.ui.settings.paper_presets import PaperPresetList

Preview = Callable[[str, str, str], None]


class SettingsDialog(QDialog):
    def __init__(self, preferences: Preferences, on_preview: Preview, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setObjectName("SettingsDialog")
        self.draft = preferences.snapshot()
        self._on_preview = on_preview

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

        self._paper_list = PaperPresetList(self.draft.paper_presets, self.draft.unit)
        self._paper_note = self._paper_list.note
        layout.addWidget(self._paper_list, 1)
        return page

    def _group(self, title: str) -> tuple[QGroupBox, QVBoxLayout]:
        box = QGroupBox(title)
        layout = QVBoxLayout(box)
        layout.setSpacing(8)
        return box, layout

    @property
    def _presets(self):
        return self._paper_list.presets

    def _add_preset(self) -> None:
        self._paper_list.add_preset()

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
        self._hotkey_table = HotkeyTable(self.draft.shortcuts)
        self._table = self._hotkey_table.table
        layout.addWidget(self._hotkey_table, 1)
        return page

    @property
    def _shortcuts(self):
        return self._hotkey_table.shortcuts

    def listening(self) -> bool:
        return self._hotkey_table.listening()

    def abandon_listen(self) -> None:
        self._hotkey_table.abandon_listen()

    def _on_theme(self, theme_id: str, checked: bool) -> None:
        if not checked:
            return

        self.draft.theme = theme_id
        self._preview()

    def _on_unit(self, unit: str) -> None:
        self.draft.unit = unit
        self._paper_list.set_unit(unit)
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
        self._hotkey_table.reset()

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
