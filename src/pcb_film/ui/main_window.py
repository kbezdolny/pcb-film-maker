from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QSplitter,
    QToolBar,
)

from pcb_film.document import FilmDocument
from pcb_film.export import FIT_TO_PAGE_REMINDER, export_pdf, print_document
from pcb_film.gerber_load import GerberLoadError
from pcb_film.page import PAPER_PRESETS
from pcb_film.ui.file_explorer import FileExplorer
from pcb_film.ui.inspector import Inspector
from pcb_film.ui.paper_canvas import PaperCanvas

GERBER_FILTER = (
    "CAM files (*.gbr *.gbl *.gtl *.gbs *.gts *.gbo *.gto *.gbp *.gtp "
    "*.gm1 *.gko *.drl *.xln *.exc *.ger);;All files (*.*)"
)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.document = FilmDocument()
        self.setWindowTitle("PCB Film")
        self.resize(1400, 860)

        self.explorer = FileExplorer(self.document)
        self.canvas = PaperCanvas(self.document)
        self.inspector = Inspector(self.document)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self.explorer)
        splitter.addWidget(self.canvas)
        splitter.addWidget(self.inspector)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)
        splitter.setSizes([280, 820, 300])
        self.setCentralWidget(splitter)

        self._build_toolbar()
        self.explorer.add_files_requested.connect(self._add_files)
        self.explorer.new_stack_requested.connect(self._new_stack)
        self.explorer.remove_requested.connect(self.document.remove_selected_layer)

        self._sync_paper_controls()

    def _build_toolbar(self) -> None:
        bar = QToolBar("Main")
        bar.setMovable(False)
        self.addToolBar(bar)

        bar.addWidget(QLabel(" Paper "))
        self.preset_combo = QComboBox()
        self.preset_combo.addItems([*PAPER_PRESETS.keys(), "Custom"])
        self.preset_combo.currentTextChanged.connect(self._on_preset_changed)
        bar.addWidget(self.preset_combo)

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
        add_action = QAction("Add files", self)
        add_action.triggered.connect(self._add_files)
        bar.addAction(add_action)

        pdf_action = QAction("Save PDF", self)
        pdf_action.triggered.connect(self._save_pdf)
        bar.addAction(pdf_action)

        print_action = QAction("Print", self)
        print_action.triggered.connect(self._print)
        bar.addAction(print_action)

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
        self.width_spin.setValue(page.width_mm)
        self.height_spin.setValue(page.height_mm)
        self.landscape_check.setChecked(page.landscape)
        custom = page.preset == "Custom"
        self.width_spin.setEnabled(custom)
        self.height_spin.setEnabled(custom)
        self.landscape_check.setEnabled(not custom)
        self.preset_combo.blockSignals(False)
        self.width_spin.blockSignals(False)
        self.height_spin.blockSignals(False)
        self.landscape_check.blockSignals(False)

    def _on_preset_changed(self, name: str) -> None:
        if name == "Custom":
            self.document.page.set_custom(self.width_spin.value(), self.height_spin.value())
        else:
            self.document.page.landscape = self.landscape_check.isChecked()
            self.document.page.apply_preset(name)
        self._sync_paper_controls()
        self.document.notify_changed()

    def _on_custom_size(self) -> None:
        if self.document.page.preset != "Custom":
            return
        self.document.page.set_custom(self.width_spin.value(), self.height_spin.value())
        self.document.notify_changed()

    def _on_landscape(self, checked: bool) -> None:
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

    def _save_pdf(self) -> None:
        path, _filter = QFileDialog.getSaveFileName(self, "Save film PDF", "film.pdf", "PDF (*.pdf)")
        if not path:
            return
        export_pdf(self.document, Path(path))

    def _print(self) -> None:
        if print_document(self.document, self):
            QMessageBox.information(self, "Print", FIT_TO_PAGE_REMINDER)
