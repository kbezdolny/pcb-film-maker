from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QMarginsF, QRectF, QSize, QSizeF, Qt
from PySide6.QtGui import QImage, QImageWriter, QPageLayout, QPageSize, QPainter, QPdfWriter
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtSvg import QSvgGenerator
from PySide6.QtWidgets import QWidget

from pcb_film.document import FilmDocument
from pcb_film.page import MM_PER_INCH
from pcb_film.render import paint_document

PDF_DPI = 600
JPEG_QUALITY = 95
# Ten painter pixels per millimetre. Qt then writes the page size in millimetres.
_SVG_PIXELS_PER_MM = 10
_SVG_RESOLUTION = round(MM_PER_INCH * _SVG_PIXELS_PER_MM)
_MAX_RASTER_BYTES = 1024**3
FIT_TO_PAGE_REMINDER = (
    "Print scale is locked at 1:1 millimetres. "
    "If the printer driver offers “Fit to page”, leave it off."
)


class ExportError(Exception):
    """The sheet could not be written. The film is unchanged."""


def raster_pixel_size(width_mm: float, height_mm: float, dpi: float = PDF_DPI) -> tuple[int, int]:
    """Pixel size of a sheet at ``dpi``, so a program that honors the density prints 1:1."""
    return (
        max(1, round(width_mm / MM_PER_INCH * dpi)),
        max(1, round(height_mm / MM_PER_INCH * dpi)),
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


def _device_span(device, width_mm: float) -> float:
    # QSvgGenerator's painter is already in view-box units, while width() is the
    # pixel size used only to turn that box into a millimetre page. A pixmap,
    # the PDF writer, and the printer start in pixels, so their width is the span.
    view_box = getattr(device, "viewBoxF", None)
    if callable(view_box):
        width = float(view_box().width())
        if width > 0.0:
            return width
    width = float(device.width())
    return width if width > 0.0 else width_mm


def _paint_to_device(painter: QPainter, device, document: FilmDocument) -> None:
    width_mm, height_mm = document.page.size_mm()
    # Map logical millimetres onto the paint device.
    pixels_per_mm = _device_span(device, width_mm) / width_mm if width_mm else 1.0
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


def _raster_image(document: FilmDocument) -> QImage:
    width_mm, height_mm = document.page.size_mm()
    width_px, height_px = raster_pixel_size(width_mm, height_mm)
    if width_px > 100_000 or height_px > 100_000 or width_px * height_px * 4 > _MAX_RASTER_BYTES:
        raise ExportError("This sheet is too large to export at 600 DPI.")
    image = QImage(width_px, height_px, QImage.Format.Format_ARGB32_Premultiplied)
    if image.isNull():
        raise ExportError("This sheet is too large to export at 600 DPI.")
    image.fill(Qt.GlobalColor.white)
    painter = QPainter(image)
    try:
        _paint_to_device(painter, image, document)
    finally:
        painter.end()
    return image


def _dots_per_metre() -> int:
    return round(PDF_DPI / (MM_PER_INCH / 1000.0))


def _write_raster(image: QImage, path: Path, fmt: bytes, *, quality: int | None = None) -> None:
    dpm = _dots_per_metre()
    image.setDotsPerMeterX(dpm)
    image.setDotsPerMeterY(dpm)
    writer = QImageWriter(str(path), fmt)
    if quality is not None:
        writer.setQuality(quality)
    if not writer.write(image):
        detail = writer.errorString() or "Could not write the file."
        raise ExportError(detail)


def export_png(document: FilmDocument, path: Path) -> None:
    _write_raster(_raster_image(document), Path(path), b"png")


def export_jpeg(document: FilmDocument, path: Path) -> None:
    image = _raster_image(document).convertToFormat(QImage.Format.Format_RGB32)
    _write_raster(image, Path(path), b"jpg", quality=JPEG_QUALITY)


def export_svg(document: FilmDocument, path: Path) -> None:
    path = Path(path)
    width_mm, height_mm = document.page.size_mm()
    generator = QSvgGenerator()
    generator.setFileName(str(path))
    generator.setTitle(document.page.display_name())
    generator.setSize(QSize(max(1, round(width_mm * _SVG_PIXELS_PER_MM)), max(1, round(height_mm * _SVG_PIXELS_PER_MM))))
    generator.setViewBox(QRectF(0.0, 0.0, width_mm, height_mm))
    generator.setResolution(_SVG_RESOLUTION)
    painter = QPainter(generator)
    try:
        _paint_to_device(painter, generator, document)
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
