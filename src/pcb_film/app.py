from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication, QMessageBox

from pcb_film.ui.window.main_window import MainWindow
from pcb_film.ui.window.pointing_hand import install_pointing_hand


class StartupError(Exception):
    """The process was started with arguments this app does not open."""


def project_argument(argv: list[str]) -> Path | None:
    """One optional project path. ``--self-check`` is handled before this is called."""
    args = argv[1:]
    if not args:
        return None
    if len(args) != 1:
        raise StartupError("Open one project file.")
    return Path(args[0])


def main() -> None:
    # Frozen builds pass this to prove Qt and the bundled libraries load, then exit.
    if "--self-check" in sys.argv[1:]:
        if QApplication.instance() is None:
            QApplication([])
        return

    try:
        project = project_argument(sys.argv)
    except StartupError as exc:
        app = QApplication(sys.argv)
        install_pointing_hand(app)
        QMessageBox.warning(None, "PCB Film", str(exc))
        raise SystemExit(1) from exc

    app = QApplication(sys.argv)
    install_pointing_hand(app)
    app.setApplicationName("PCB Film")
    window = MainWindow()
    window.show()
    if project is not None:
        window.open_project(project)
    raise SystemExit(app.exec())


if __name__ == "__main__":
    main()
