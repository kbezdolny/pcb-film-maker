"""The export dialog: a preview of the file, then format, sheet or drawing, and DPI."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from pcb_film.document import FilmDocument
from pcb_film.export_plan import (
    DPI_CHOICES,
    EXPORT_KINDS,
    ExportPlan,
    ExportSettings,
    export_scene,
    plan_export,
    sample_export_name,
    settings_after_format,
    settings_after_per_stack,
    stacks_label,
)
from pcb_film.ui.export_preview import ExportPreview, FilmHandle

_KIND_LABELS = {"pdf": "PDF", "png": "PNG", "jpeg": "JPEG", "svg": "SVG"}
# The skipped boards are the one row that changes what the file will contain.
_OUTSIDE_INK = "color: #8a4b08; font-weight: 600;"
_OUTSIDE_VALUE = (
    "color: #8a4b08; font-weight: 600; background: #fff3d6;"
    " border: 1px solid #e2c48a; border-radius: 3px; padding: 2px 6px;"
)
# A long outside list scrolls inside this many rows. Further names do not stretch the dialog.
_OUTSIDE_ROWS = 6


class OutsideNameList(QListWidget):
    """The stacks an export will skip. Six rows tall, one stack per row."""

    def __init__(self, names: list[str], parent=None) -> None:
        super().__init__(parent)
        self._names = list(names)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setStyleSheet(_OUTSIDE_VALUE)
        for name in self._names:
            item = QListWidgetItem(name)
            item.setToolTip(name)
            item.setData(Qt.ItemDataRole.UserRole, name)
            self.addItem(item)
        self.setFixedHeight(self._viewport_height())

    def names(self) -> list[str]:
        return list(self._names)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._elide()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._elide()

    def _viewport_height(self) -> int:
        rows = min(max(self.count(), 1), _OUTSIDE_ROWS)
        sample = self.sizeHintForRow(0)
        if sample <= 0:
            sample = self.fontMetrics().height() + 8
        return sample * rows + self.frameWidth() * 2

    def _elide(self) -> None:
        width = self.viewport().width() - 8
        if width <= 0:
            return
        metrics = QFontMetrics(self.font())
        for row, name in enumerate(self._names):
            item = self.item(row)
            if item is None:
                continue
            item.setText(metrics.elidedText(name, Qt.TextElideMode.ElideMiddle, max(width, 1)))
            item.setToolTip(name)


class ExportDialog(QDialog):
    """One modal sheet of export choices. The selection is the one the window already has."""

    def __init__(
        self,
        document: FilmDocument,
        project_token: str,
        settings: ExportSettings,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Export")
        self.setMinimumSize(760, 460)
        # The sheet is a QObject. Keeping it on a plain handle stops Qt from
        # freeing it with the dialog and then freeing it again at shutdown.
        self._film = FilmHandle(document)
        self._project = project_token
        self._plan = plan_export(document)
        self._had_selection = bool(document.selected_stack_ids)
        self._settings = settings
        self._page_index = 0
        self._paging = False

        self._preview = ExportPreview(self._film)
        self._prev = self._pager_button("‹", "Previous file")
        self._page = QSpinBox()
        self._page.setRange(1, 1)
        self._page.setKeyboardTracking(False)
        self._page.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._page_count = QLabel("/ 1")
        self._page_count.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._next = self._pager_button("›", "Next file")
        self._slider = QSlider(Qt.Orientation.Horizontal)
        self._slider.setRange(0, 0)
        self._slider.setSingleStep(1)
        self._slider.setPageStep(1)
        self._page_file = QLabel()
        self._page_file.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._page_file.setWordWrap(True)

        pager_row = QHBoxLayout()
        pager_row.setContentsMargins(0, 0, 0, 0)
        pager_row.addStretch(1)
        pager_row.addWidget(self._prev)
        pager_row.addWidget(self._page)
        pager_row.addWidget(self._page_count)
        pager_row.addWidget(self._next)
        pager_row.addStretch(1)
        self._pager = QWidget()
        pager_box = QVBoxLayout(self._pager)
        pager_box.setContentsMargins(0, 0, 0, 0)
        pager_box.addLayout(pager_row)
        pager_box.addWidget(self._slider)
        pager_box.addWidget(self._page_file)

        preview_col = QVBoxLayout()
        preview_col.addWidget(self._preview, 1)
        preview_col.addWidget(self._pager)

        self._format = QComboBox()
        for kind in EXPORT_KINDS:
            self._format.addItem(_KIND_LABELS[kind], kind)
        self._whole = QCheckBox("Whole paper")
        self._per_stack = QCheckBox("One file per stack")
        self._dpi = QComboBox()
        for dpi in DPI_CHOICES:
            self._dpi.addItem(str(dpi), dpi)
        self._stacks = QLabel(stacks_label(self._plan, had_selection=self._had_selection))
        self._outside = OutsideNameList([stack.name for stack in self._plan.outside])
        self._outside_caption = QLabel("Outside the paper")
        self._outside_caption.setStyleSheet(_OUTSIDE_INK)
        self._file = QLabel()

        form = QFormLayout()
        self._form = form
        form.addRow("Format", self._format)
        form.addRow("", self._whole)
        form.addRow("", self._per_stack)
        form.addRow("DPI", self._dpi)
        form.addRow("Stacks", self._stacks)
        if self._plan.outside:
            form.addRow(self._outside_caption, self._outside)
        form.addRow("File", self._file)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        export_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if export_button is not None:
            export_button.setText("Export")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        right = QVBoxLayout()
        right.addLayout(form)
        right.addStretch(1)
        right.addWidget(buttons)

        body = QHBoxLayout()
        body.addLayout(preview_col, 1)
        body.addLayout(right)
        layout = QVBoxLayout(self)
        layout.addLayout(body)

        self._apply_settings(settings)
        self._format.currentIndexChanged.connect(self._format_changed)
        self._per_stack.toggled.connect(self._per_stack_changed)
        self._whole.toggled.connect(self._whole_changed)
        self._dpi.currentIndexChanged.connect(self._dpi_changed)
        self._prev.clicked.connect(self._previous_page)
        self._next.clicked.connect(self._next_page)
        self._page.valueChanged.connect(self._page_edited)
        self._slider.valueChanged.connect(self._slider_moved)
        self._refresh_file()

    def _pager_button(self, label: str, tip: str) -> QPushButton:
        """A page step that does not become the dialog's default button.

        A push button in a dialog turns into the default when it is clicked, so
        the heavy border jumps from Export onto the arrow and back.
        """
        button = QPushButton(label)
        button.setToolTip(tip)
        button.setAutoDefault(False)
        button.setDefault(False)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        return button

    def plan(self) -> ExportPlan:
        return self._plan

    def settings(self) -> ExportSettings:
        kind = self._format.currentData()
        dpi = self._dpi.currentData()
        return ExportSettings(
            kind if isinstance(kind, str) else self._settings.kind,
            self._whole.isChecked(),
            self._per_stack.isChecked(),
            dpi if isinstance(dpi, int) else self._settings.dpi,
        )

    def _apply_settings(self, settings: ExportSettings) -> None:
        self._settings = settings
        self._format.blockSignals(True)
        self._per_stack.blockSignals(True)
        self._dpi.blockSignals(True)
        self._whole.blockSignals(True)
        kind_index = self._format.findData(settings.kind)
        if kind_index >= 0:
            self._format.setCurrentIndex(kind_index)
        dpi_index = self._dpi.findData(settings.dpi)
        if dpi_index >= 0:
            self._dpi.setCurrentIndex(dpi_index)
        self._per_stack.setChecked(settings.per_stack)
        # A split is always the drawing. Whole paper cannot be turned on beside it.
        self._whole.setChecked(False if settings.per_stack else settings.whole_paper)
        self._whole.setEnabled(not settings.per_stack)
        # Each file's name is under the preview, so the sample File row is redundant.
        self._form.setRowVisible(self._file, not settings.per_stack)
        self._dpi.setEnabled(settings.kind in ("png", "jpeg"))
        self._format.blockSignals(False)
        self._per_stack.blockSignals(False)
        self._dpi.blockSignals(False)
        self._whole.blockSignals(False)

    def _format_changed(self) -> None:
        kind = self._format.currentData()
        if not isinstance(kind, str):
            return
        self._apply_settings(settings_after_format(self._settings, kind))
        self._refresh_file()

    def _per_stack_changed(self, checked: bool) -> None:
        self._apply_settings(settings_after_per_stack(self._settings, checked))
        self._refresh_file()

    def _whole_changed(self, checked: bool) -> None:
        self._settings = ExportSettings(self._settings.kind, checked, self._settings.per_stack, self._settings.dpi)
        self._refresh_preview()

    def _dpi_changed(self) -> None:
        dpi = self._dpi.currentData()
        if not isinstance(dpi, int):
            return
        self._settings = ExportSettings(self._settings.kind, self._settings.whole_paper, self._settings.per_stack, dpi)

    def _previous_page(self) -> None:
        self._step_page(-1)

    def _next_page(self) -> None:
        self._step_page(1)

    def _step_page(self, delta: int) -> None:
        self._page_index += delta
        self._refresh_preview()

    def _page_edited(self, number: int) -> None:
        if self._paging:
            return
        self._page_index = number - 1
        self._refresh_preview()

    def _slider_moved(self, index: int) -> None:
        if self._paging:
            return
        self._page_index = index
        self._refresh_preview()

    def _refresh_file(self) -> None:
        self._file.setText(
            sample_export_name(
                self._project,
                self._plan.written,
                kind=self._settings.kind,
                per_stack=self._settings.per_stack,
            )
        )
        self._refresh_preview()

    def _refresh_preview(self) -> None:
        scene = export_scene(self._film.document, self._plan, self._settings, self._project, self._page_index)
        self._page_index = scene.index
        self._preview.set_scene(scene)
        self._pager.setVisible(scene.show_pager)
        if not scene.show_pager:
            return
        count = max(scene.count, 1)
        self._paging = True
        self._page.setRange(1, count)
        self._page.setValue(scene.index + 1)
        self._page_count.setText(f"/ {count}")
        self._slider.setRange(0, count - 1)
        self._slider.setValue(scene.index)
        self._paging = False
        self._page_file.setText(scene.file_name)
        self._prev.setEnabled(scene.index > 0)
        self._next.setEnabled(scene.index + 1 < scene.count)
