from __future__ import annotations

from pathlib import Path

from pcb_film.ui.file_explorer import ROLE_LAYER, ROLE_STACK
from pcb_film.ui.main_window import MainWindow


def test_main_window_selection_sync(qapp, fixture_dir: Path) -> None:
    del qapp
    window = MainWindow()
    doc = window.document
    doc.add_files(
        [
            fixture_dir / "board-F_Cu.gbr",
            fixture_dir / "board-Edge_Cuts.gbr",
        ]
    )
    copper = doc.stacks[0].layers[0]
    edge = doc.stacks[0].layers[1]
    doc.select(doc.stacks[0].id, edge.id)
    assert window.inspector.file_name.text() == edge.name
    assert window.canvas.document.selected_layer_id == edge.id

    copper.invert = True
    doc.notify_structure()
    assert "inverted" in window.explorer.list.item(2).text() or "inverted" in window.explorer.list.item(1).text()

    found_copper = False
    for row in range(window.explorer.list.count()):
        item = window.explorer.list.item(row)
        if item.data(ROLE_LAYER) == copper.id:
            found_copper = True
            assert item.data(ROLE_STACK) == doc.stacks[0].id
    assert found_copper
    window.close()
