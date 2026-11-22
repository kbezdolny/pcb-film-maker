from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QMarginsF, QRectF, QSize, QSizeF, Qt
from PySide6.QtGui import QImage, QImageWriter, QPageLayout, QPageSize, QPainter, QPdfWriter
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtSvg import QSvgGenerator
from PySide6.QtWidgets import QWidget

from pcb_film.sheet.document import FilmDocument
from pcb_film.export.export_plan import DEFAULT_DPI, content_bounds, plan_export
from pcb_film.sheet.page import MM_PER_INCH
from pcb_film.paint.render import paint_document
from pcb_film.sheet.stack import BoardStack

PDF_DPI = DEFAULT_DPI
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


def _paint_to_device(
    painter: QPainter,
    device,
    document: FilmDocument,
    *,
    bounds: QRectF | None = None,
    stacks: list[BoardStack] | None = None,
    include_paper: bool = True,
) -> None:
    if bounds is None:
        width_mm, height_mm = document.page.size_mm()
        bounds = QRectF(0.0, 0.0, width_mm, height_mm)
    width_mm = bounds.width()
    # Map logical millimetres onto the paint device. One unit stays one millimetre.
    pixels_per_mm = _device_span(device, width_mm) / width_mm if width_mm else 1.0
    painter.scale(pixels_per_mm, pixels_per_mm)
    # A content file's origin is the drawing's top-left. Page coordinates still address the sheet.
    if bounds.left() != 0.0 or bounds.top() != 0.0:
        painter.translate(-bounds.left(), -bounds.top())
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    paint_document(
        painter,
        document,
        highlight_id=None,
        include_backdrop=False,
        stacks=stacks,
        include_paper=include_paper,
        clip=bounds,
    )


def _export_targets(
    document: FilmDocument,
    stacks: list[BoardStack] | None,
    *,
    whole_paper: bool,
) -> tuple[QRectF, list[BoardStack] | None, bool]:
    """The rectangle to paint, the stacks to paint, and whether the paper fill is included."""
    if stacks is None:
        stacks = list(plan_export(document, use_selection=False).written)
    if whole_paper:
        width_mm, height_mm = document.page.size_mm()
        return QRectF(0.0, 0.0, width_mm, height_mm), stacks, True
    chosen = stacks
    bounds = content_bounds(chosen)
    if bounds.isEmpty():
        raise ExportError("Nothing to export.")
    return bounds, chosen, False


def export_pdf(
    document: FilmDocument,
    path: Path,
    *,
    stacks: list[BoardStack] | None = None,
    whole_paper: bool = True,
) -> None:
    path = Path(path)
    bounds, chosen, include_paper = _export_targets(document, stacks, whole_paper=whole_paper)
    writer = QPdfWriter(str(path))
    page = QPageSize(QSizeF(bounds.width(), bounds.height()), QPageSize.Unit.Millimeter, document.page.display_name())
    writer.setPageSize(page)
    writer.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Unit.Millimeter)
    # The writer resolution is the fallback for anything Qt rasterises. The page is still millimetres.
    writer.setResolution(PDF_DPI)
    writer.setTitle(document.page.display_name())
    painter = QPainter(writer)
    try:
        _paint_to_device(painter, writer, document, bounds=bounds, stacks=chosen, include_paper=include_paper)
    finally:
        painter.end()


def _raster_image(
    document: FilmDocument,
    bounds: QRectF,
    stacks: list[BoardStack] | None,
    *,
    include_paper: bool,
    dpi: float,
    fill_white: bool,
) -> QImage:
    width_px, height_px = raster_pixel_size(bounds.width(), bounds.height(), dpi)
    if width_px > 100_000 or height_px > 100_000 or width_px * height_px * 4 > _MAX_RASTER_BYTES:
        raise ExportError(f"This sheet is too large to export at {dpi:g} DPI.")
    image = QImage(width_px, height_px, QImage.Format.Format_ARGB32_Premultiplied)
    if image.isNull():
        raise ExportError(f"This sheet is too large to export at {dpi:g} DPI.")
    image.fill(Qt.GlobalColor.white if fill_white else Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        _paint_to_device(painter, image, document, bounds=bounds, stacks=stacks, include_paper=include_paper)
    finally:
        painter.end()
    return image


def _dots_per_metre(dpi: float) -> int:
    return round(dpi / (MM_PER_INCH / 1000.0))


def _write_raster(image: QImage, path: Path, fmt: bytes, *, dpi: float, quality: int | None = None) -> None:
    dpm = _dots_per_metre(dpi)
    image.setDotsPerMeterX(dpm)
    image.setDotsPerMeterY(dpm)
    writer = QImageWriter(str(path), fmt)
    if quality is not None:
        writer.setQuality(quality)
    if not writer.write(image):
        detail = writer.errorString() or "Could not write the file."
        raise ExportError(detail)


def export_png(
    document: FilmDocument,
    path: Path,
    *,
    stacks: list[BoardStack] | None = None,
    whole_paper: bool = True,
    dpi: float = PDF_DPI,
) -> None:
    bounds, chosen, include_paper = _export_targets(document, stacks, whole_paper=whole_paper)
    image = _raster_image(document, bounds, chosen, include_paper=include_paper, dpi=dpi, fill_white=include_paper)
    _write_raster(image, Path(path), b"png", dpi=dpi)


def export_jpeg(
    document: FilmDocument,
    path: Path,
    *,
    stacks: list[BoardStack] | None = None,
    whole_paper: bool = True,
    dpi: float = PDF_DPI,
) -> None:
    bounds, chosen, include_paper = _export_targets(document, stacks, whole_paper=whole_paper)
    # JPEG has no transparency, so a content file is flattened onto white.
    image = _raster_image(
        document, bounds, chosen, include_paper=include_paper, dpi=dpi, fill_white=True
    ).convertToFormat(QImage.Format.Format_RGB32)
    _write_raster(image, Path(path), b"jpg", dpi=dpi, quality=JPEG_QUALITY)


def export_svg(
    document: FilmDocument,
    path: Path,
    *,
    stacks: list[BoardStack] | None = None,
    whole_paper: bool = True,
) -> None:
    path = Path(path)
    bounds, chosen, include_paper = _export_targets(document, stacks, whole_paper=whole_paper)
    width_mm, height_mm = bounds.width(), bounds.height()
    generator = QSvgGenerator()
    generator.setFileName(str(path))
    generator.setTitle(document.page.display_name())
    generator.setSize(QSize(max(1, round(width_mm * _SVG_PIXELS_PER_MM)), max(1, round(height_mm * _SVG_PIXELS_PER_MM))))
    # The view box is the file in millimetres, with the drawing's top-left at the origin.
    generator.setViewBox(QRectF(0.0, 0.0, width_mm, height_mm))
    generator.setResolution(_SVG_RESOLUTION)
    painter = QPainter(generator)
    try:
        _paint_to_device(painter, generator, document, bounds=bounds, stacks=chosen, include_paper=include_paper)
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
