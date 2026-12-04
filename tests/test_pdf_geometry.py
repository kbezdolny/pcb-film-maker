from __future__ import annotations

import zlib
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtPdf import QPdfDocument

from pcb_film.sheet.document import FilmDocument
from pcb_film.export.export import export_pdf
from pcb_film.paint.render import paint_stack_artwork


def _pdf_stream(path: Path) -> str:
    data = path.read_bytes()
    for part in data.split(b"stream\n")[1:]:
        body = part.split(b"\nendstream")[0]
        try:
            return zlib.decompress(body).decode("latin1")
        except zlib.error:
            continue
    raise AssertionError("PDF has no deflated content stream")


def _render_pdf(path: Path, size: QSize) -> QImage:
    document = QPdfDocument()
    assert document.load(str(path)) == QPdfDocument.Error.None_
    return document.render(0, size)


def test_clearance_survives_in_pdf(qapp, fixture_dir: Path, tmp_path: Path) -> None:
    del qapp
    doc = FilmDocument()
    stack = doc.add_files([fixture_dir / "pour-F_Cu.gbr"])
    stack.show_name = False
    stack.show_frame = False
    stack.show_crop_marks = False
    pdf_path = tmp_path / "pour.pdf"
    export_pdf(doc, pdf_path)

    stream = _pdf_stream(pdf_path)
    assert stream.count("1 1 1 scn") >= 2  # page fill plus the clearance

    image = _render_pdf(pdf_path, QSize(700, 990))
    # Board sits at the stack origin (10 mm, 10 mm) on A4 and is 20 mm square.
    # Sample the clearance (center) and the pour (near a corner) in page pixels.
    page_w, page_h = doc.page.size_mm()
    def page_px(x_mm: float, y_mm: float) -> tuple[int, int]:
        return int(x_mm / page_w * image.width()), int(y_mm / page_h * image.height())

    center = page_px(stack.x_mm + 10.0, stack.y_mm + 10.0)
    corner = page_px(stack.x_mm + 2.0, stack.y_mm + 2.0)
    assert image.pixelColor(*center).red() > 200
    assert image.pixelColor(*corner).red() < 40


def test_preview_matches_clearance(qapp, fixture_dir: Path) -> None:
    del qapp
    doc = FilmDocument()
    stack = doc.add_files([fixture_dir / "pour-F_Cu.gbr"])
    image = QImage(200, 200, QImage.Format.Format_ARGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    painter.scale(8, 8)
    paint_stack_artwork(painter, stack)
    painter.end()
    # Local center of the 20 mm pour, placed at stack.x/y.
    cx = int((stack.x_mm + 10) * 8)
    cy = int((stack.y_mm + 10) * 8)
    assert image.pixelColor(cx, cy).red() > 200
