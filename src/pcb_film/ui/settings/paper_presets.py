"""The paper-preset rows in Settings."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDoubleSpinBox,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from pcb_film.sheet.page import (
    PAPER_PRESETS,
    PaperPreset,
    length_from_display,
    length_to_display,
    new_preset_id,
    next_preset_name,
    paper_spin_limits,
    preset_name_error,
)


@dataclass
class PresetDraft:
    id: str
    name: str
    width_mm: float
    height_mm: float


class PaperPresetList(QGroupBox):
    """Saved portrait sizes. Restore defaults does not touch these rows."""

    def __init__(
        self,
        presets: tuple[PaperPreset, ...],
        unit: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__("Paper presets", parent)
        self._unit = unit
        self.presets = [
            PresetDraft(preset.id, preset.name, preset.width_mm, preset.height_mm)
            for preset in presets
        ]
        self._fields: dict[str, tuple[QLineEdit, QDoubleSpinBox, QDoubleSpinBox]] = {}

        layout = QVBoxLayout(self)
        layout.setSpacing(8)
        self._rows = QVBoxLayout()
        host = QWidget()
        host.setLayout(self._rows)
        scroll = QScrollArea()
        scroll.setObjectName("PaperList")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(host)
        scroll.setMinimumHeight(160)
        layout.addWidget(scroll, 1)
        add = QPushButton("Add")
        add.setObjectName("PaperAdd")
        add.clicked.connect(self.add_preset)
        layout.addWidget(add)
        self.note = QLabel()
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self._rebuild()

    def set_unit(self, unit: str) -> None:
        self._unit = unit
        self._sync_units()

    def add_preset(self) -> None:
        name = next_preset_name([preset.name for preset in self.presets])
        width, height = PAPER_PRESETS["A4"]
        self.presets.append(PresetDraft(new_preset_id(), name, width, height))
        self.note.clear()
        self._rebuild()

    def _rebuild(self) -> None:
        while self._rows.count():
            item = self._rows.takeAt(0)
            widget = item.widget()
            if widget is None:
                continue
            widget.blockSignals(True)
            for child in widget.findChildren(QWidget):
                child.blockSignals(True)
            widget.deleteLater()
        self._fields = {}
        for preset in self.presets:
            self._rows.addWidget(self._row(preset))
        self._rows.addStretch(1)

    def _row(self, preset: PresetDraft) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        name = QLineEdit(preset.name)
        name.setObjectName(f"preset-name-{preset.id}")
        name.editingFinished.connect(lambda preset_id=preset.id: self._commit_name(preset_id))
        width = self._spin(preset.width_mm)
        height = self._spin(preset.height_mm)
        width.valueChanged.connect(
            lambda value, preset_id=preset.id: self._commit_side(preset_id, "width_mm", value)
        )
        height.valueChanged.connect(
            lambda value, preset_id=preset.id: self._commit_side(preset_id, "height_mm", value)
        )
        delete = QToolButton()
        delete.setObjectName(f"preset-delete-{preset.id}")
        delete.setText("×")
        delete.setAutoRaise(True)
        delete.setToolTip("Remove")
        delete.setAccessibleName("Remove")
        delete.setCursor(Qt.CursorShape.PointingHandCursor)
        delete.setStyleSheet(
            "QToolButton { border: none; background: transparent; color: palette(placeholder-text);"
            " font-size: 16px; padding: 0 4px; }"
            "QToolButton:hover { color: palette(window-text); }"
        )
        delete.clicked.connect(lambda _checked=False, preset_id=preset.id: self._delete(preset_id))
        layout.addWidget(name, 1)
        layout.addWidget(width)
        layout.addWidget(height)
        layout.addWidget(delete)
        self._fields[preset.id] = (name, width, height)
        return row

    def _spin(self, millimetres: float) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        self._configure_spin(spin)
        spin.setValue(length_to_display(millimetres, self._unit))
        return spin

    def _configure_spin(self, spin: QDoubleSpinBox) -> None:
        low, high, decimals, step, suffix = paper_spin_limits(self._unit)
        spin.setRange(low, high)
        spin.setDecimals(decimals)
        spin.setSingleStep(step)
        spin.setSuffix(suffix)

    def _by_id(self, preset_id: str) -> PresetDraft | None:
        for preset in self.presets:
            if preset.id == preset_id:
                return preset
        return None

    def _commit_name(self, preset_id: str) -> None:
        preset = self._by_id(preset_id)
        fields = self._fields.get(preset_id)
        if preset is None or fields is None:
            return

        error = preset_name_error(fields[0].text(), [item.name for item in self.presets], ignore=preset.name)
        if error is not None:
            self.note.setText(error)
            fields[0].setText(preset.name)
            return

        preset.name = fields[0].text().strip()
        fields[0].setText(preset.name)
        self.note.clear()

    def _commit_side(self, preset_id: str, side: str, value: float) -> None:
        preset = self._by_id(preset_id)
        if preset is None:
            return
        setattr(preset, side, length_from_display(value, self._unit))

    def _delete(self, preset_id: str) -> None:
        preset = self._by_id(preset_id)
        if preset is None:
            return

        answer = QMessageBox.question(
            self,
            "Remove preset",
            f'Remove "{preset.name}"?',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        self.presets = [item for item in self.presets if item.id != preset_id]
        self.note.clear()
        self._rebuild()

    def _sync_units(self) -> None:
        for preset in self.presets:
            fields = self._fields.get(preset.id)
            if fields is None:
                continue
            for spin, millimetres in ((fields[1], preset.width_mm), (fields[2], preset.height_mm)):
                spin.blockSignals(True)
                self._configure_spin(spin)
                spin.setValue(length_to_display(millimetres, self._unit))
                spin.blockSignals(False)
