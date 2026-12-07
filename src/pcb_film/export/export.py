from __future__ import annotations

import copy
import xml.etree.ElementTree as ET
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
    erase_clear: bool = False,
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
        erase_clear=erase_clear,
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
    erase_clear: bool = False,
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
        _paint_to_device(
            painter,
            image,
            document,
            bounds=bounds,
            stacks=stacks,
            include_paper=include_paper,
            erase_clear=erase_clear,
        )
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
    # A drawing has no paper, so a hole stays transparent. The whole page paints
    # those holes white and the sheet underneath stays white.
    image = _raster_image(
        document,
        bounds,
        chosen,
        include_paper=include_paper,
        dpi=dpi,
        fill_white=include_paper,
        erase_clear=not include_paper,
    )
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


# The same colour paint_layer uses when the SVG writer cannot erase a hole.
_CLEAR_MARKS = frozenset({"#ff00ff", "#f0f", "rgb(255,0,255)"})
_SVG_NS = "http://www.w3.org/2000/svg"


def _svg_tag(name: str) -> str:
    return f"{{{_SVG_NS}}}{name}"


def _is_clear_mark(element: ET.Element) -> bool:
    fill = element.get("fill", "").lower().replace(" ", "")
    return fill in _CLEAR_MARKS


def _fill_black(element: ET.Element) -> None:
    if _is_clear_mark(element):
        element.set("fill", "#000000")
    for child in element:
        _fill_black(child)


def _svg_number(value: float) -> str:
    if value == int(value):
        return str(int(value))
    return format(value, "g")


def _view_box(root: ET.Element) -> tuple[float, float, float, float]:
    parts = [float(part) for part in (root.get("viewBox") or "").replace(",", " ").split()]
    if len(parts) == 4:
        return parts[0], parts[1], parts[2], parts[3]
    return 0.0, 0.0, 0.0, 0.0


def _wrap_cleared(
    nodes: list[ET.Element],
    mark: ET.Element,
    defs: ET.Element,
    box: tuple[float, float, float, float],
    serial: list[int],
) -> ET.Element:
    """Hide `mark` in the ink painted before it. Later ink is drawn after this group."""
    serial[0] += 1
    mask_id = f"pcb-clear-{serial[0]}"
    left, top, width, height = box
    mask = ET.Element(_svg_tag("mask"))
    mask.set("id", mask_id)
    mask.set("maskUnits", "userSpaceOnUse")
    mask.set("maskContentUnits", "userSpaceOnUse")
    mask.set("x", _svg_number(left))
    mask.set("y", _svg_number(top))
    mask.set("width", _svg_number(width))
    mask.set("height", _svg_number(height))
    rect = ET.Element(_svg_tag("rect"))
    rect.set("x", _svg_number(left))
    rect.set("y", _svg_number(top))
    rect.set("width", _svg_number(width))
    rect.set("height", _svg_number(height))
    rect.set("fill", "#ffffff")
    mask.append(rect)
    hole = copy.deepcopy(mark)
    _fill_black(hole)
    mask.append(hole)
    defs.append(mask)

    group = ET.Element(_svg_tag("g"))
    group.set("mask", f"url(#{mask_id})")
    for node in nodes:
        group.append(node)
    return group


def _rewrite_clears(
    parent: ET.Element,
    defs: ET.Element,
    box: tuple[float, float, float, float],
    serial: list[int],
) -> None:
    for child in list(parent):
        if not _is_clear_mark(child):
            _rewrite_clears(child, defs, box, serial)
    built: list[ET.Element] = []
    for child in list(parent):
        parent.remove(child)
        if _is_clear_mark(child) and built:
            built = [_wrap_cleared(built, child, defs, box, serial)]
        elif not _is_clear_mark(child):
            built.append(child)
    for child in built:
        parent.append(child)


def _punch_svg_clears(path: Path) -> None:
    """Turn the marked clear shapes into holes. The writer cannot erase on its own."""
    ET.register_namespace("", _SVG_NS)
    ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
    tree = ET.parse(path)
    root = tree.getroot()
    if not any(_is_clear_mark(element) for element in root.iter()):
        return

    defs = root.find(_svg_tag("defs"))
    if defs is None:
        defs = ET.Element(_svg_tag("defs"))
        root.insert(0, defs)
    _rewrite_clears(root, defs, _view_box(root), [0])
    root.set("version", "1.1")
    root.attrib.pop("baseProfile", None)
    tree.write(path, encoding="utf-8", xml_declaration=True)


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
        _paint_to_device(
            painter,
            generator,
            document,
            bounds=bounds,
            stacks=chosen,
            include_paper=include_paper,
            erase_clear=not include_paper,
        )
    finally:
        painter.end()
    # The generator keeps the file open on Windows until it is dropped.
    del painter
    del generator
    if not include_paper:
        _punch_svg_clears(path)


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
