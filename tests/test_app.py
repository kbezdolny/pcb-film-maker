from __future__ import annotations

import sys

from pcb_film.app import main


def test_self_check_loads_qt_and_returns(qapp, monkeypatch) -> None:
    del qapp
    monkeypatch.setattr(sys, "argv", ["pcb-film", "--self-check"])
    main()
