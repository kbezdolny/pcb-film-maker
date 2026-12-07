"""Columns, rows, and the two gaps. The sheet shows the grid while this is open."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QSpinBox,
    QVBoxLayout,
)

from pcb_film.sheet.array import DEFAULT_GAP_MM, MAX_CELLS, ArrayEdit
from pcb_film.sheet.document import FilmDocument
from pcb_film.sheet.page import length_from_display, length_to_display


class ArrayDialog(QDialog):
    def __init__(self, document: FilmDocument, unit: str, parent=None) -> None:  # noqa: ANN001
        super().__init__(parent)
        self.setWindowTitle("Array")
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self._unit = "in" if unit == "in" else "mm"
        self._edit = ArrayEdit(document)
        self._guard = False

        self._columns = QSpinBox()
        self._columns.setRange(1, MAX_CELLS)
        self._columns.setValue(1)
        self._rows = QSpinBox()
        self._rows.setRange(1, MAX_CELLS)
        self._rows.setValue(1)
        self._gap_x = self._gap_spin()
        self._gap_y = self._gap_spin()

        form = QFormLayout()
        form.addRow("Columns", self._columns)
        form.addRow("Rows", self._rows)
        form.addRow("Horizontal gap", self._gap_x)
        form.addRow("Vertical gap", self._gap_y)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)

        self._columns.valueChanged.connect(self._on_columns)
        self._rows.valueChanged.connect(self._on_rows)
        self._gap_x.valueChanged.connect(self._preview)
        self._gap_y.valueChanged.connect(self._preview)
        self.finished.connect(self._on_finished)
        self._preview()

    def _gap_spin(self) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        if self._unit == "in":
            spin.setRange(length_to_display(-1000.0, "in"), length_to_display(4000.0, "in"))
            spin.setDecimals(3)
            spin.setSingleStep(0.01)
            spin.setSuffix(" in")
        else:
            spin.setRange(-1000.0, 4000.0)
            spin.setDecimals(2)
            spin.setSingleStep(0.5)
            spin.setSuffix(" mm")
        spin.setValue(length_to_display(DEFAULT_GAP_MM, self._unit))
        return spin

    def _on_columns(self, value: int) -> None:
        if self._guard:
            return
        self._guard = True
        self._rows.setMaximum(max(1, MAX_CELLS // max(1, value)))
        self._guard = False
        self._preview()

    def _on_rows(self, value: int) -> None:
        if self._guard:
            return
        self._guard = True
        self._columns.setMaximum(max(1, MAX_CELLS // max(1, value)))
        self._guard = False
        self._preview()

    def _gaps_mm(self) -> tuple[float, float]:
        return (
            length_from_display(self._gap_x.value(), self._unit),
            length_from_display(self._gap_y.value(), self._unit),
        )

    def _sheet_canvas(self):  # noqa: ANN201
        parent = self.parent()
        return getattr(parent, "canvas", None)

    def _preview(self) -> None:
        if self._guard:
            return
        canvas = self._sheet_canvas()
        if canvas is not None:
            canvas.hold_array_preview()
        gap_x, gap_y = self._gaps_mm()
        self._edit.update(self._columns.value(), self._rows.value(), gap_x, gap_y)

    def _on_finished(self, result: int) -> None:
        if result == QDialog.DialogCode.Accepted:
            self._edit.commit()
        else:
            self._edit.cancel()
        canvas = self._sheet_canvas()
        if canvas is not None:
            canvas.release_array_preview()
