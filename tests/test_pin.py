from __future__ import annotations

import json
import struct
from pathlib import Path

from pcb_film.io.project_file import load_project, save_project
from pcb_film.sheet.document import FilmDocument
from pcb_film.ui.inspector import Inspector


def test_a_pinned_stack_stays_put_and_a_free_one_moves(qapp) -> None:
    del qapp
    document = FilmDocument()
    pinned = document.create_stack()
    free = document.create_stack()
    pinned.x_mm = 10.0
    free.x_mm = 40.0
    document.select_stacks([pinned.id, free.id], primary_id=free.id)
    document.set_stacks_pinned([pinned], True)

    assert document.nudge_selected_stacks(2.0, 0.0)
    assert pinned.x_mm == 10.0
    assert free.x_mm == 42.0

    document.select_stacks([pinned.id], primary_id=pinned.id)
    assert not document.nudge_selected_stacks(1.0, 0.0)
    assert pinned.x_mm == 10.0


def test_copies_start_unpinned(qapp) -> None:
    del qapp
    document = FilmDocument()
    source = document.create_stack()
    document.select(source.id, None)
    document.set_selected_pinned(True)
    clones = document.duplicate_selected_stack()
    assert source.pinned is True
    assert clones[0].pinned is False
    assert source.clone().pinned is False


def test_pin_is_one_undo_and_round_trips(qapp, tmp_path: Path) -> None:
    del qapp
    document = FilmDocument()
    stack = document.create_stack()
    other = document.create_stack()
    document.select(stack.id, None)
    assert document.set_selected_pinned(True)
    assert document.undo()
    assert stack.pinned is False

    document.set_stacks_pinned([stack], True)
    path = tmp_path / "pinned.pcbf"
    save_project(path, document)
    loaded = load_project(path)
    assert loaded.stacks[0].pinned is True
    assert loaded.stacks[1].pinned is False

    raw = path.read_bytes()
    _magic, _version, length = struct.unpack_from("<4sHI", raw)
    payload = json.loads(raw[10 : 10 + length])
    assert payload["stacks"][0]["pinned"] is True
    assert "pinned" not in payload["stacks"][1]
    assert other.name == loaded.stacks[1].name


def test_a_pinned_primary_locks_placement_boxes(qapp) -> None:
    document = FilmDocument()
    stack = document.create_stack()
    document.select(stack.id, None)
    inspector = Inspector(document)
    assert inspector.x_spin.isEnabled()
    document.set_selected_pinned(True)
    assert not inspector.x_spin.isEnabled()
    assert not inspector.y_spin.isEnabled()
    assert not inspector.rot_spin.isEnabled()
    assert inspector.mirror_check.isEnabled()
