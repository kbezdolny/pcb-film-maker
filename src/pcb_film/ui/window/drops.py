"""Drop a project or Gerber files on the window."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPointF
from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import QDialog, QMessageBox, QWidget

from pcb_film.io.drops import GerberDrop, ProjectDrop, RejectedDrop, classify_paths
from pcb_film.io.gerber_load import GerberLoadError
from pcb_film.ui.files.layer_list import ROLE_STACK


def import_paths(
    window,
    paths: list[Path],
    *,
    stack_id: str | None = None,
    place: QPointF | None = None,
) -> None:
    """Open projects, or import Gerber files onto the active sheet."""
    kind = classify_paths(paths)
    if kind is None:
        return
    if isinstance(kind, RejectedDrop):
        QMessageBox.warning(window, "Could not import", kind.reason)
        return
    if isinstance(kind, ProjectDrop):
        for path in kind.paths:
            window.open_project(path)
        return

    assert isinstance(kind, GerberDrop)
    created = window._active is None
    if created:
        window._new_sheet()
        stack_id = None
        place = None
    try:
        if stack_id:
            window.document.add_files(list(kind.paths), stack_id=stack_id)
        else:
            stack = window.document.add_files(list(kind.paths), new_stack=True)
            if place is not None:
                stack.x_mm = place.x()
                stack.y_mm = place.y()
                window.document.notify_changed()
    except GerberLoadError as exc:
        QMessageBox.warning(window, "Could not import", str(exc))


def take_drop(window, event: QDropEvent, watched: QObject) -> None:
    paths = []
    for url in event.mimeData().urls():
        local = url.toLocalFile()
        if local:
            paths.append(Path(local))
    stack_id, place = drop_target(window, watched, event)
    import_paths(window, paths, stack_id=stack_id, place=place)


def drop_target(window, watched: QObject, event: QDropEvent) -> tuple[str | None, QPointF | None]:
    if window._active is None or not isinstance(watched, QWidget):
        return None, None

    global_pos = watched.mapToGlobal(event.position().toPoint())
    if window.canvas.isVisible():
        local = window.canvas.mapFromGlobal(global_pos)
        if window.canvas.rect().contains(local):
            return None, window.canvas.mm_from_widget(local)
    viewport = window.explorer.list.viewport()
    if window.explorer.isVisible():
        local = viewport.mapFromGlobal(global_pos)
        if viewport.rect().contains(local):
            item = window.explorer.list.itemAt(local)
            if item is not None:
                stack_id = item.data(ROLE_STACK)
                if isinstance(stack_id, str):
                    return stack_id, None
    return None, None


def drop_reaches_window(watched: QObject, window: QWidget) -> bool:
    widget = watched if isinstance(watched, QWidget) else None
    while widget is not None:
        if isinstance(widget, QDialog):
            return False
        if widget is window:
            return True
        widget = widget.parentWidget()
    return False
