from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

_BREAK_AFTER = frozenset("\\/_-.")


def _with_wrap_points(text: str) -> str:
    """Let a path wrap. Qt only breaks on whitespace, so a path is one long word."""
    pieces: list[str] = []
    run = 0
    for char in text:
        pieces.append(char)
        run += 1
        if char in _BREAK_AFTER or run >= 24:
            pieces.append("\u200b")
            run = 0
    return "".join(pieces)


class WrappingLabel(QLabel):
    """Shows a long path wrapped, without widening the window to fit it."""

    def __init__(self, text: str = "—") -> None:
        super().__init__(text)
        self._plain = text
        self.setWordWrap(True)
        self.setMinimumWidth(0)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def setPlainText(self, text: str) -> None:
        self._plain = text
        self.setToolTip(text)
        self.setText(_with_wrap_points(text))

    def plainText(self) -> str:
        return self._plain

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(0, self.fontMetrics().lineSpacing())

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(160, self.fontMetrics().lineSpacing())

from pcb_film.sheet.document import FilmDocument
from pcb_film.paint.outline import outline_loops_local
from pcb_film.sheet.page import length_from_display, length_to_display
from pcb_film.sheet.stack import FRAME_MAX_MM, FRAME_MIN_MM, FRAME_OUTLINE, FRAME_RECTANGLE, BoardStack


class Inspector(QWidget):
    def __init__(self, document: FilmDocument, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.document = document
        self._updating = False
        self._unit = "mm"

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)

        file_box = QGroupBox("File post-processing")
        file_form = QFormLayout(file_box)
        self.file_name = WrappingLabel("—")
        self.file_role = QLabel("—")
        self.file_path = WrappingLabel("Select an imported file.")
        self.visible_check = QCheckBox("Visible")
        self.invert_check = QCheckBox("Invert black / white")
        self.visible_check.toggled.connect(self._apply_file)
        self.invert_check.toggled.connect(self._apply_file)
        file_form.addRow("Name", self.file_name)
        file_form.addRow("Role", self.file_role)
        file_form.addRow("Path", self.file_path)
        file_form.addRow(self.visible_check)
        file_form.addRow(self.invert_check)
        layout.addWidget(file_box)

        self.place_box = QGroupBox("Stack placement")
        place_form = QFormLayout(self.place_box)
        # "Rotation" sets the label column. Left-aligned "X" and "Y" then sit far from their fields.
        place_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.group_hint = QLabel(
            "X, Y, and rotation shift every selected stack by the same amount. "
            "Switches, frame width, and shape apply to all of them. The name is this stack."
        )
        self.group_hint.setWordWrap(True)
        self.group_hint.hide()
        place_form.addRow(self.group_hint)
        self.stack_name = QLineEdit()
        self.stack_name.editingFinished.connect(self._apply_stack)
        self.show_name_check = QCheckBox("Show name on film")
        self.show_name_check.stateChanged.connect(self._apply_stack)
        self.stack_visible_check = QCheckBox("Visible")
        self.stack_visible_check.stateChanged.connect(self._apply_stack)
        self.x_spin = self._mm_spin()
        self.y_spin = self._mm_spin()
        self.rot_spin = QDoubleSpinBox()
        self.rot_spin.setRange(-360.0, 360.0)
        self.rot_spin.setSuffix(" °")
        self.rot_spin.setDecimals(1)
        self.x_spin.valueChanged.connect(self._apply_stack)
        self.y_spin.valueChanged.connect(self._apply_stack)
        self.rot_spin.valueChanged.connect(self._apply_stack)
        self.mirror_check = QCheckBox("Mirror")
        self.frame_check = QCheckBox("Frame")
        self.frame_width_spin = QDoubleSpinBox()
        self.frame_width_spin.setRange(FRAME_MIN_MM, FRAME_MAX_MM)
        self.frame_width_spin.setDecimals(2)
        self.frame_width_spin.setSingleStep(0.05)
        self.frame_width_spin.setSuffix(" mm")
        self.marks_check = QCheckBox("Crop marks")
        self.mirror_check.stateChanged.connect(self._apply_stack)
        self.frame_check.stateChanged.connect(self._apply_stack)
        self.frame_width_spin.valueChanged.connect(self._apply_stack)
        self.frame_shape = QComboBox()
        self.frame_shape.addItem("Rectangle", FRAME_RECTANGLE)
        self.frame_shape.addItem("Outline", FRAME_OUTLINE)
        self.frame_shape.currentIndexChanged.connect(self._apply_stack)
        self.frame_note = QLabel("No closed outline. The frame is a rectangle.")
        self.frame_note.setWordWrap(True)
        self.frame_note.setStyleSheet("color: #c42828;")
        self.frame_note.hide()
        self.marks_check.stateChanged.connect(self._apply_stack)
        frame_row = QHBoxLayout()
        frame_row.addWidget(self.frame_check)
        frame_row.addWidget(self.frame_width_spin, 1)
        place_form.addRow("Name", self.stack_name)
        place_form.addRow(self.stack_visible_check)
        place_form.addRow(self.show_name_check)
        place_form.addRow(self.mirror_check)
        place_form.addRow("Rotation", self.rot_spin)
        place_form.addRow("X", self.x_spin)
        place_form.addRow("Y", self.y_spin)
        place_form.addRow(frame_row)
        place_form.addRow("Shape", self.frame_shape)
        place_form.addRow(self.frame_note)
        place_form.addRow(self.marks_check)
        self.invert_files_button = QPushButton("Invert files")
        self.invert_files_button.clicked.connect(self._invert_files)
        place_form.addRow(self.invert_files_button)
        layout.addWidget(self.place_box)
        layout.addStretch(1)

        self.document.changed.connect(self.refresh)
        self.document.selection_changed.connect(self.refresh)
        self.refresh()

    def set_document(self, document: FilmDocument) -> None:
        if document is self.document:
            self.refresh()
            return
        self.document.changed.disconnect(self.refresh)
        self.document.selection_changed.disconnect(self.refresh)
        self.document = document
        self.document.changed.connect(self.refresh)
        self.document.selection_changed.connect(self.refresh)
        self.refresh()

    def set_display_unit(self, unit: str) -> None:
        self._unit = unit
        self.refresh()

    def _configure_length_spins(self) -> None:
        inches = self._unit == "in"
        if inches:
            place = (length_to_display(-1000.0, "in"), length_to_display(4000.0, "in"), 3, 0.01, " in")
            frame = (length_to_display(FRAME_MIN_MM, "in"), length_to_display(FRAME_MAX_MM, "in"), 4, 0.001, " in")
        else:
            place = (-1000.0, 4000.0, 2, 0.5, " mm")
            frame = (FRAME_MIN_MM, FRAME_MAX_MM, 2, 0.05, " mm")
        for spin, limits in ((self.x_spin, place), (self.y_spin, place), (self.frame_width_spin, frame)):
            low, high, decimals, step, suffix = limits
            spin.setRange(low, high)
            spin.setDecimals(decimals)
            spin.setSingleStep(step)
            spin.setSuffix(suffix)

    def _length_mm(self, value: float) -> float:
        return length_from_display(value, self._unit)

    def _mm_spin(self) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setRange(-1000.0, 4000.0)
        spin.setSuffix(" mm")
        spin.setDecimals(2)
        spin.setSingleStep(0.5)
        return spin

    def refresh(self) -> None:
        self._updating = True
        self._configure_length_spins()
        layer = self.document.selected_layer()
        stack = self.document.selected_stack()
        if layer is None:
            self.file_name.setPlainText("—")
            self.file_role.setText("—")
            self.file_path.setPlainText("Select an imported file.")
            self.visible_check.setChecked(False)
            self.invert_check.setChecked(False)
            self.visible_check.setEnabled(False)
            self.invert_check.setEnabled(False)
        else:
            self.file_name.setPlainText(layer.name)
            self.file_role.setText(layer.role.value)
            self.file_path.setPlainText(str(layer.path))
            self.visible_check.setChecked(layer.visible)
            self.invert_check.setChecked(layer.invert)
            self.visible_check.setEnabled(True)
            self.invert_check.setEnabled(True)

        stacks = self.document.selected_stacks()
        enabled = stack is not None
        self.invert_files_button.setEnabled(any(item.layers for item in stacks))
        for widget in (
            self.stack_name,
            self.x_spin,
            self.y_spin,
            self.rot_spin,
            self.mirror_check,
            self.frame_check,
            self.show_name_check,
            self.stack_visible_check,
            self.marks_check,
        ):
            widget.setEnabled(enabled)
        locked = stack is not None and stack.pinned
        self.x_spin.setEnabled(enabled and not locked)
        self.y_spin.setEnabled(enabled and not locked)
        self.rot_spin.setEnabled(enabled and not locked)
        several = len(stacks) > 1
        self.place_box.setTitle(f"Stack placement ({len(stacks)})" if several else "Stack placement")
        self.group_hint.setVisible(several)
        if stack is None:
            self.stack_name.clear()
            self._show_flag(self.stack_visible_check, [])
            self._show_flag(self.show_name_check, [])
            self._show_flag(self.mirror_check, [])
            self._show_flag(self.frame_check, [])
            self._show_flag(self.marks_check, [])
            self.frame_width_spin.setEnabled(False)
            self.frame_shape.setEnabled(False)
            self.frame_note.hide()
        else:
            self.stack_name.setText(stack.name)
            self._show_flag(self.stack_visible_check, [item.visible for item in stacks])
            self._show_flag(self.show_name_check, [item.show_name for item in stacks])
            self.x_spin.setValue(length_to_display(stack.x_mm, self._unit))
            self.y_spin.setValue(length_to_display(stack.y_mm, self._unit))
            self.rot_spin.setValue(stack.rotation_deg)
            self._show_flag(self.mirror_check, [item.mirror for item in stacks])
            self._show_flag(self.frame_check, [item.show_frame for item in stacks])
            self.frame_width_spin.setValue(length_to_display(stack.frame_width_mm, self._unit))
            self.frame_width_spin.setEnabled(stack.show_frame)
            shape = self.frame_shape.findData(stack.frame_shape)
            self.frame_shape.setCurrentIndex(shape if shape >= 0 else 0)
            self.frame_shape.setEnabled(stack.show_frame)
            self.frame_note.setVisible(self._outline_fallback(stack))
            self._show_flag(self.marks_check, [item.show_crop_marks for item in stacks])
        self._updating = False

    def _show_flag(self, box: QCheckBox, flags: list[bool]) -> None:
        mixed = len(flags) > 1 and any(flags) and not all(flags)
        if mixed:
            box.setTristate(True)
            box.setCheckState(Qt.CheckState.PartiallyChecked)
            return
        box.setTristate(False)
        box.setChecked(bool(flags) and all(flags))

    def _invert_files(self) -> None:
        self.document.invert_selected_files()

    def _apply_file(self) -> None:
        if self._updating:
            return
        layer = self.document.selected_layer()
        if layer is None:
            return
        self.document.remember()
        layer.visible = self.visible_check.isChecked()
        layer.invert = self.invert_check.isChecked()
        self.document.notify_structure()

    def _apply_stack(self) -> None:
        if self._updating:
            return
        stacks = self.document.selected_stacks()
        primary = self.document.selected_stack()
        if primary is None or not stacks:
            return
        sender = self.sender()
        self.document.remember(coalesce_placement=isinstance(sender, QAbstractSpinBox))
        if sender is self.stack_name:
            primary.name = self.stack_name.text().strip() or primary.name
            self.document.notify_structure()
            return
        if sender is self.x_spin:
            self._shift_stacks(stacks, "x_mm", self._length_mm(self.x_spin.value()) - primary.x_mm)
        elif sender is self.y_spin:
            self._shift_stacks(stacks, "y_mm", self._length_mm(self.y_spin.value()) - primary.y_mm)
        elif sender is self.rot_spin:
            self._shift_stacks(stacks, "rotation_deg", self.rot_spin.value() - primary.rotation_deg)
        elif sender is self.stack_visible_check:
            for stack in stacks:
                stack.visible = self._box_on(self.stack_visible_check)
            self.document.notify_structure()
            return
        elif sender is self.show_name_check:
            for stack in stacks:
                stack.show_name = self._box_on(self.show_name_check)
        elif sender is self.mirror_check:
            for stack in stacks:
                stack.mirror = self._box_on(self.mirror_check)
        elif sender is self.frame_check:
            checked = self._box_on(self.frame_check)
            for stack in stacks:
                stack.show_frame = checked
        elif sender is self.frame_width_spin:
            for stack in stacks:
                stack.frame_width_mm = self._length_mm(self.frame_width_spin.value())
        elif sender is self.frame_shape:
            shape = self.frame_shape.currentData()
            if shape in (FRAME_RECTANGLE, FRAME_OUTLINE):
                for stack in stacks:
                    stack.frame_shape = shape
        elif sender is self.marks_check:
            for stack in stacks:
                stack.show_crop_marks = self._box_on(self.marks_check)
        self.document.notify_changed()

    def _outline_fallback(self, stack: BoardStack) -> bool:
        """Outline was asked for, and this stack is drawing the rectangle instead."""
        if not stack.show_frame or stack.frame_shape != FRAME_OUTLINE:
            return False
        width, height = stack.size_mm()
        if width <= 0.0 or height <= 0.0:
            return False
        return not outline_loops_local(stack)

    def _box_on(self, box: QCheckBox) -> bool:
        # A half-checked box reports itself checked, so the state is what a click changed.
        return box.checkState() != Qt.CheckState.Unchecked

    def _shift_stacks(self, stacks: list[BoardStack], attr: str, delta: float) -> None:
        if delta == 0.0:
            return
        placement = attr in ("x_mm", "y_mm", "rotation_deg")
        for stack in stacks:
            if placement and stack.pinned:
                continue
            setattr(stack, attr, getattr(stack, attr) + delta)
