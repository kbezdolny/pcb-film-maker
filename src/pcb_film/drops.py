"""Decide what a file drop is, before the window opens or imports anything."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ProjectDrop:
    paths: tuple[Path, ...]


@dataclass(frozen=True)
class GerberDrop:
    paths: tuple[Path, ...]


@dataclass(frozen=True)
class RejectedDrop:
    reason: str


def classify_paths(paths: list[Path]) -> ProjectDrop | GerberDrop | RejectedDrop | None:
    """Projects open. Gerber and drill files import. A mix, or nothing usable, is refused.

    Folders and zip archives are skipped. An empty list is ignored, so a drag that
    never carried a file does not pop a warning.
    """
    if not paths:
        return None
    files = [path for path in paths if not path.is_dir() and path.suffix.lower() != ".zip"]
    if not files:
        return RejectedDrop("Nothing in that drop can be opened.")
    projects = [path for path in files if path.suffix.lower() == ".pcbf"]
    gerbers = [path for path in files if path.suffix.lower() != ".pcbf"]
    if projects and gerbers:
        return RejectedDrop("Drop a project or Gerber files, not both.")
    if projects:
        return ProjectDrop(tuple(projects))
    return GerberDrop(tuple(gerbers))
