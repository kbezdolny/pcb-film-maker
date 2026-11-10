from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from pcb_film.ui.pointing_hand import install_pointing_hand

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    install_pointing_hand(app)
    return app


@pytest.fixture
def fixture_dir() -> Path:
    return FIXTURES
