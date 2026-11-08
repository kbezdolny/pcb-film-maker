from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from pcb_film.ui.main_window import MainWindow


def main() -> None:
    # Frozen builds pass this to prove Qt and the bundled libraries load, then exit.
    if "--self-check" in sys.argv[1:]:
        if QApplication.instance() is None:
            QApplication([])
        return

    app = QApplication(sys.argv)
    app.setApplicationName("PCB Film")
    window = MainWindow()
    window.show()
    raise SystemExit(app.exec())


if __name__ == "__main__":
    main()
