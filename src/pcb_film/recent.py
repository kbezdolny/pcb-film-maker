"""The ten projects this app last opened or saved."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import QSettings

MAX_RECENT = 10
_KEY = "recent/projects"


@dataclass(frozen=True)
class RecentEntry:
    path: Path
    used_at: str


class RecentProjects:
    """A small list in QSettings. The same path is stored once, newest first."""

    def __init__(self, settings: QSettings) -> None:
        self._settings = settings

    @staticmethod
    def standard() -> RecentProjects:
        return RecentProjects(QSettings("PCB Film", "PCB Film"))

    def entries(self) -> list[RecentEntry]:
        raw = self._settings.value(_KEY, "")
        if not isinstance(raw, str) or not raw:
            return []
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            return []
        if not isinstance(payload, list):
            return []
        found: list[RecentEntry] = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            path = item.get("path")
            used = item.get("used")
            if not isinstance(path, str) or not path or not isinstance(used, str):
                continue
            found.append(RecentEntry(Path(path), used))
            if len(found) == MAX_RECENT:
                break
        return found

    def remember(self, path: Path) -> None:
        resolved = _stable_path(path)
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        kept = [entry for entry in self.entries() if _stable_path(entry.path) != resolved]
        kept.insert(0, RecentEntry(resolved, now))
        self._write(kept[:MAX_RECENT])

    def remove(self, path: Path) -> None:
        resolved = _stable_path(path)
        self._write([entry for entry in self.entries() if _stable_path(entry.path) != resolved])

    def clear(self) -> None:
        self._settings.remove(_KEY)
        self._settings.sync()

    def _write(self, entries: list[RecentEntry]) -> None:
        payload = [{"path": str(entry.path), "used": entry.used_at} for entry in entries]
        self._settings.setValue(_KEY, json.dumps(payload))
        self._settings.sync()


def _stable_path(path: Path) -> Path:
    try:
        return Path(path).resolve()
    except OSError:
        return Path(path)
