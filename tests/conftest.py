from __future__ import annotations

import atexit
import os
import sys
from pathlib import Path

# Override a shell that already chose the windows platform. Otherwise each test
# opens a real window, and closing a dirty sheet asks to save.
os.environ["QT_QPA_PLATFORM"] = "offscreen"

import pytest
from PySide6.QtWidgets import QApplication

from pcb_film.ui.window.pointing_hand import install_pointing_hand

FIXTURES = Path(__file__).parent / "fixtures"
_exit_status = 0


def pytest_sessionfinish(session, exitstatus: int) -> None:  # noqa: ANN001
    del session
    global _exit_status
    _exit_status = int(exitstatus)


def _leave_before_qt_shutdown() -> None:
    """Qt 6 segfaults while unloading after a finished run on Linux.

    The summary is already printed. Leaving here keeps that result, instead of
    turning a green run into exit code 139.
    """
    if sys.platform != "linux":
        return
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(_exit_status)


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    # Register after QApplication so this runs before Qt's own shutdown handler.
    atexit.register(_leave_before_qt_shutdown)
    install_pointing_hand(app)
    if app.platformName() != "offscreen":
        raise RuntimeError(f"Tests must stay off screen, not on {app.platformName()}.")
    return app


@pytest.fixture
def fixture_dir() -> Path:
    return FIXTURES
