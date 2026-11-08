from __future__ import annotations

import re
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings, QSize
from PySide6.QtGui import QImage, QImageReader

from pcb_film.align import Span, snap_span
from pcb_film.document import FilmDocument
from pcb_film.export import ExportError, export_jpeg, export_png, export_svg, raster_pixel_size
from pcb_film.page import MM_PER_INCH
from pcb_film.recent import RecentProjects
from pcb_film.rulers import is_major, minor_step
from pcb_film.ui.main_window import MainWindow


def test_snap_meets_an_opposite_side_and_ignores_a_far_one() -> None:
    moving = Span(0.0, 10.0)
    near = Span(12.0, 20.0)
    far = Span(40.0, 50.0)
    pull = snap_span(moving, [far, near], 3.0)
    assert pull.delta == pytest.approx(2.0)
    assert pull.guide == pytest.approx(12.0)

    missed = snap_span(moving, [far], 3.0)
    assert missed.delta == 0.0
    assert missed.guide is None


def test_snap_prefers_the_nearer_target_and_meets_centers() -> None:
    moving = Span(0.0, 10.0)
    close = Span(10.4, 18.0)
    farther = Span(11.2, 20.0)
    pull = snap_span(moving, [farther, close], 2.0)
    assert pull.delta == pytest.approx(0.4)
    assert pull.guide == pytest.approx(10.4)

    aligned = snap_span(Span(0.0, 10.0), [Span(-44.5, 55.5)], 1.0)
    assert aligned.delta == pytest.approx(0.5)
    assert aligned.guide == pytest.approx(5.5)


def test_snap_can_sit_flush_with_either_sheet_edge() -> None:
    sheet = Span(0.0, 100.0)
    pull = snap_span(Span(1.0, 11.0), [sheet], 2.0)
    assert pull.delta == pytest.approx(-1.0)
    assert pull.guide == pytest.approx(0.0)

    right = snap_span(Span(88.0, 98.5), [sheet], 2.0)
    assert right.delta == pytest.approx(1.5)
    assert right.guide == pytest.approx(100.0)


def test_minor_step_grows_as_the_pixels_shrink() -> None:
    assert minor_step(100.0, inches=False) == pytest.approx(0.1)
    assert minor_step(10.0, inches=False) == pytest.approx(1.0)
    assert minor_step(0.05, inches=False) == pytest.approx(100.0)
    assert minor_step(80.0, inches=True) == pytest.approx(0.125)
    assert is_major(0.0, 1.0)
    assert is_major(10.0, 1.0)
    assert not is_major(9.0, 1.0)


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


def _settings(tmp_path: Path) -> QSettings:
    return QSettings(str(tmp_path / "recent.ini"), QSettings.Format.IniFormat)


def test_recent_list_keeps_ten_unique_paths_newest_first(tmp_path: Path) -> None:
    recent = RecentProjects(_settings(tmp_path))
    for index in range(12):
        recent.remember(tmp_path / f"board-{index}.pcbf")
    entries = recent.entries()
    assert len(entries) == 10
    assert entries[0].path.name == "board-11.pcbf"
    assert entries[-1].path.name == "board-2.pcbf"
    recent.remember(tmp_path / "board-5.pcbf")
    names = [entry.path.name for entry in recent.entries()]
    assert names[0] == "board-5.pcbf"
    assert names.count("board-5.pcbf") == 1
    recent.remove(tmp_path / "board-5.pcbf")
    assert "board-5.pcbf" not in [entry.path.name for entry in recent.entries()]
    recent.clear()
    assert recent.entries() == []


def test_launch_shows_the_start_page_and_closing_returns_there(qapp, tmp_path: Path) -> None:
    del qapp
    recent = RecentProjects(_settings(tmp_path))
    window = MainWindow(recent)
    assert window.tabs.count() == 0
    assert window.windowTitle() == "PCB Film"
    assert not window._save_action.isEnabled()
    assert not window._export_actions[0].isEnabled()
    assert window._pages.currentWidget() is window._home

    window._new_sheet()
    assert window.tabs.count() == 1
    assert window.windowTitle() == "Untitled — PCB Film"
    assert window._save_action.isEnabled()
    window._close_tab(0)
    assert window.tabs.count() == 0
    assert window.windowTitle() == "PCB Film"
    window.close()
