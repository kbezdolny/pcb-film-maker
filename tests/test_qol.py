from __future__ import annotations

import re
from pathlib import Path

import pytest
from PySide6.QtCore import QSize
from PySide6.QtGui import QImage, QImageReader

from pcb_film.document import FilmDocument
from pcb_film.export import ExportError, export_jpeg, export_png, export_svg, raster_pixel_size
from pcb_film.page import MM_PER_INCH


def test_png_and_jpeg_are_600_dpi_and_svg_is_millimetres(qapp, tmp_path: Path) -> None:
    del qapp
    doc = FilmDocument()
    doc.remember()
    doc.page.set_custom(20.0, 10.0)
    png = tmp_path / "film.png"
    jpeg = tmp_path / "film.jpg"
    svg = tmp_path / "film.svg"
    export_png(doc, png)
    export_jpeg(doc, jpeg)
    doc.page.set_custom(100.0, 80.0)
    export_svg(doc, svg)
    assert doc.is_dirty()

    expected = raster_pixel_size(20.0, 10.0)
    reader = QImageReader(str(png))
    assert reader.size() == QSize(*expected)
    loaded = QImage(str(png))
    assert loaded.pixelColor(loaded.width() // 2, loaded.height() // 2).red() == 255
    dpm = round(600 / (MM_PER_INCH / 1000.0))
    assert loaded.dotsPerMeterX() == pytest.approx(dpm, abs=1)
    assert loaded.dotsPerMeterY() == pytest.approx(dpm, abs=1)

    jpeg_loaded = QImage(str(jpeg))
    assert jpeg_loaded.size() == QSize(*expected)
    assert jpeg_loaded.dotsPerMeterX() == pytest.approx(dpm, abs=1)

    text = svg.read_text(encoding="utf-8")
    assert re.search(r'viewBox="0 0 100(?:\.0+)? 80(?:\.0+)?"', text)
    assert re.search(r'width="100(?:\.0+)?mm"', text)


def test_oversized_raster_writes_nothing(qapp, tmp_path: Path) -> None:
    del qapp
    doc = FilmDocument()
    doc.page.set_custom(800.0, 800.0)
    dest = tmp_path / "huge.png"
    with pytest.raises(ExportError):
        export_png(doc, dest)
    assert not dest.exists()
