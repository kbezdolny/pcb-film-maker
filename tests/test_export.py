from __future__ import annotations

import re
from pathlib import Path

import pytest
from PySide6.QtCore import QPointF, Qt

from pcb_film.sheet.document import FilmDocument
from pcb_film.export.export import export_pdf
from pcb_film.sheet.page import PAPER_PRESETS
from pcb_film.paint.render import stack_page_polygon


def _media_box_points(pdf: bytes) -> tuple[float, float]:
    match = re.search(
        rb"/MediaBox\s*\[\s*([0-9.]+)\s+([0-9.]+)\s+([0-9.]+)\s+([0-9.]+)\s*\]",
        pdf,
    )
    assert match is not None, "PDF has no MediaBox"
    width = float(match.group(3)) - float(match.group(1))
    height = float(match.group(4)) - float(match.group(2))
    return width, height


def test_stack_placement_transform(qapp, fixture_dir: Path) -> None:
    del qapp
    doc = FilmDocument()
    stack = doc.add_files(
        [fixture_dir / "board-F_Cu.gbr", fixture_dir / "board-Edge_Cuts.gbr"]
    )
    stack.x_mm = 12.0
    stack.y_mm = 18.0
    stack.rotation_deg = 0.0
    polygon = stack_page_polygon(stack)
    assert polygon.containsPoint(QPointF(12.0 + 1.0, 18.0 + 1.0), Qt.FillRule.OddEvenFill)
    top_left = polygon[0]
    assert abs(top_left.x() - 12.0) < 1e-6
    assert abs(top_left.y() - 18.0) < 1e-6
    width, height = stack.size_mm()
    assert width == pytest.approx(40.1)
    assert height == pytest.approx(20.1)


def test_a4_pdf_page_size(qapp, fixture_dir: Path, tmp_path: Path) -> None:
    del qapp
    doc = FilmDocument()
    doc.add_files([fixture_dir / "board-F_Cu.gbr", fixture_dir / "board-Edge_Cuts.gbr"])
    pdf_path = tmp_path / "film.pdf"
    export_pdf(doc, pdf_path)
    data = pdf_path.read_bytes()
    width_pt, height_pt = _media_box_points(data)
    expected_w, expected_h = PAPER_PRESETS["A4"]
    # 1 mm = 72/25.4 points
    mm_to_pt = 72.0 / 25.4
    assert abs(width_pt / mm_to_pt - expected_w) < 0.5
    assert abs(height_pt / mm_to_pt - expected_h) < 0.5


def test_custom_pdf_page_size(qapp, fixture_dir: Path, tmp_path: Path) -> None:
    del qapp
    doc = FilmDocument()
    doc.page.set_custom(100.0, 80.0)
    doc.add_files([fixture_dir / "board-F_Cu.gbr"])
    pdf_path = tmp_path / "custom.pdf"
    export_pdf(doc, pdf_path)
    width_pt, height_pt = _media_box_points(pdf_path.read_bytes())
    mm_to_pt = 72.0 / 25.4
    assert abs(width_pt / mm_to_pt - 100.0) < 0.5
    assert abs(height_pt / mm_to_pt - 80.0) < 0.5
