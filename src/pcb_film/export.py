from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QMarginsF, QSizeF
from PySide6.QtGui import QPageLayout, QPageSize, QPainter, QPdfWriter
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import QWidget

from pcb_film.document import FilmDocument
from pcb_film.render import paint_document

PDF_DPI = 600
FIT_TO_PAGE_REMINDER = (
    "Print scale is locked at 1:1 millimetres. "
    "If the printer driver offers “Fit to page”, leave it off."
)


def _page_size(document: FilmDocument) -> QPageSize:
    width, height = document.page.size_mm()
    return QPageSize(QSizeF(width, height), QPageSize.Unit.Millimeter, document.page.display_name())


def _configure_printer(printer: QPrinter, document: FilmDocument) -> None:
    page_size = _page_size(document)
    layout = QPageLayout(
        page_size,
        QPageLayout.Orientation.Portrait,
        QMarginsF(0, 0, 0, 0),
        QPageLayout.Unit.Millimeter,
    )
    printer.setPageLayout(layout)
    printer.setFullPage(True)
    printer.setResolution(PDF_DPI)


def _paint_to_device(painter: QPainter, device, document: FilmDocument) -> None:
    width_mm, height_mm = document.page.size_mm()
    # Map logical millimetres onto the paint device.
    device_width = device.width()
    pixels_per_mm = device_width / width_mm if width_mm else 1.0
    painter.scale(pixels_per_mm, pixels_per_mm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setClipRect(0.0, 0.0, width_mm, height_mm)
    paint_document(painter, document, highlight_id=None, include_backdrop=False)


def export_pdf(document: FilmDocument, path: Path) -> None:
    path = Path(path)
    writer = QPdfWriter(str(path))
    writer.setPageSize(_page_size(document))
    writer.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Unit.Millimeter)
    writer.setResolution(PDF_DPI)
    writer.setTitle(document.page.display_name())
    painter = QPainter(writer)
    try:
        _paint_to_device(painter, writer, document)
    finally:
        painter.end()


def print_document(document: FilmDocument, parent: QWidget | None = None) -> bool:
    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    _configure_printer(printer, document)
    dialog = QPrintDialog(printer, parent)
    if dialog.exec() != QPrintDialog.DialogCode.Accepted:
        return False
    painter = QPainter(printer)
    try:
        _paint_to_device(painter, printer, document)
    finally:
        painter.end()
    return True
