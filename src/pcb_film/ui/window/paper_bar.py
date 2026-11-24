"""The paper toolbar: preset, unit, width, height, and landscape."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QDoubleSpinBox, QLabel, QToolBar, QWidget

from pcb_film.settings.preferences import Preferences
from pcb_film.sheet.document import FilmDocument
from pcb_film.sheet.page import (
    PAPER_PRESETS,
    length_from_display,
    length_to_display,
    paper_spin_limits,
)


class PaperBar(QToolBar):
    """Sizes under the sheet tabs. The window decides whether a unit change is saved."""

    unit_changed = Signal(str)

    def __init__(
        self,
        unit: str,
        document: Callable[[], FilmDocument],
        preferences: Callable[[], Preferences],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__("Main", parent)
        self.setObjectName("Main")
        self.setMovable(False)
        self._unit = unit
        self._document = document
        self._preferences = preferences

        self.addWidget(QLabel(" Paper "))
        self.preset_combo = QComboBox()
        self.preset_combo.addItems([*PAPER_PRESETS.keys(), "Custom"])
        self.preset_combo.currentTextChanged.connect(self._on_preset)
        self.addWidget(self.preset_combo)

        self.unit_combo = QComboBox()
        self.unit_combo.addItems(["mm", "in"])
        self.unit_combo.blockSignals(True)
        self.unit_combo.setCurrentText(unit)
        self.unit_combo.blockSignals(False)
        self.unit_combo.currentTextChanged.connect(self.unit_changed.emit)
        self.addWidget(self.unit_combo)

        self.width_spin = QDoubleSpinBox()
        self.height_spin = QDoubleSpinBox()
        self._configure_spins()
        self.width_spin.valueChanged.connect(self._on_custom_size)
        self.height_spin.valueChanged.connect(self._on_custom_size)
        self.addWidget(QLabel(" W "))
        self.addWidget(self.width_spin)
        self.addWidget(QLabel(" H "))
        self.addWidget(self.height_spin)

        # The height field and the orientation checkbox otherwise sit one pixel apart.
        gap = QWidget()
        gap.setFixedWidth(10)
        self.addWidget(gap)

        self.landscape_check = QCheckBox("Landscape")
        self.landscape_check.toggled.connect(self._on_landscape)
        self.addWidget(self.landscape_check)

        self.addSeparator()
        scale = QLabel("  Scale locked 1:1 mm")
        scale.setStyleSheet("color: palette(window-text); font-weight: 600;")
        self.addWidget(scale)

    def set_unit(self, unit: str) -> None:
        self._unit = unit
        self.unit_combo.blockSignals(True)
        self.unit_combo.setCurrentText(unit)
        self.unit_combo.blockSignals(False)

    def sync(self) -> None:
        page = self._document().page
        self.preset_combo.blockSignals(True)
        self.width_spin.blockSignals(True)
        self.height_spin.blockSignals(True)
        self.landscape_check.blockSignals(True)
        self._fill_presets()
        self.preset_combo.setCurrentText(page.preset)
        self._configure_spins()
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

    def _fill_presets(self) -> None:
        names = [*PAPER_PRESETS.keys(), *[preset.name for preset in self._preferences().paper_presets], "Custom"]
        current = [self.preset_combo.itemText(index) for index in range(self.preset_combo.count())]
        if current == names:
            return
        self.preset_combo.clear()
        self.preset_combo.addItems(names)

    def _configure_spins(self) -> None:
        low, high, decimals, step, suffix = paper_spin_limits(self._unit)
        for spin in (self.width_spin, self.height_spin):
            spin.setRange(low, high)
            spin.setDecimals(decimals)
            spin.setSingleStep(step)
            spin.setSuffix(suffix)

    def _paper_mm(self, spin: QDoubleSpinBox) -> float:
        return length_from_display(spin.value(), self._unit)

    def _on_preset(self, name: str) -> None:
        document = self._document()
        document.remember()
        if name == "Custom":
            document.page.set_custom(self._paper_mm(self.width_spin), self._paper_mm(self.height_spin))
        else:
            document.page.landscape = self.landscape_check.isChecked()
            document.page.apply_preset(name, self._preferences().paper_presets)
        self.sync()
        document.notify_changed()

    def _on_custom_size(self) -> None:
        document = self._document()
        if document.page.preset != "Custom":
            return
        document.remember(coalesce_placement=True)
        document.page.set_custom(self._paper_mm(self.width_spin), self._paper_mm(self.height_spin))
        document.notify_changed()

    def _on_landscape(self, checked: bool) -> None:
        document = self._document()
        document.remember()
        document.page.landscape = checked
        if document.page.preset != "Custom":
            document.page.apply_preset(document.page.preset, self._preferences().paper_presets)
        self.sync()
        document.notify_changed()
