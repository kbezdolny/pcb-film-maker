from __future__ import annotations

import os
from pathlib import Path

# Override a shell that already chose the windows platform. Otherwise each test
# opens a real window, and closing a dirty sheet asks to save.
os.environ["QT_QPA_PLATFORM"] = "offscreen"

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
    if app.platformName() != "offscreen":
        raise RuntimeError(f"Tests must stay off screen, not on {app.platformName()}.")
    return app


@pytest.fixture
def fixture_dir() -> Path:
    return FIXTURES
