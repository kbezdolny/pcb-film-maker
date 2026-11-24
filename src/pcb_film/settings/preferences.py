"""Remembered theme, units, nudge distances, and hotkeys."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field

from PySide6.QtCore import QSettings
from PySide6.QtGui import QColor, QKeySequence
from PySide6.QtWidgets import QApplication

from pcb_film.settings.chords import COMMANDS, _PORTABLE, factory_shortcuts, normalize_chord, slot_error
from pcb_film.settings.theme import FACTORY_BACKDROP, FACTORY_THEME, _THEME_IDS
from pcb_film.sheet.page import PaperPreset, paper_size_error, preset_name_error

_KEY = "preferences/v1"
FACTORY_UNIT = "mm"
NUDGE_MIN_MM = 0.01
NUDGE_MAX_MM = 100.0
FACTORY_NUDGE_COARSE_MM = 1.0
FACTORY_NUDGE_FINE_MM = 0.1


def _clamp_nudge(value: object, fallback: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return fallback

    try:
        number = float(value)
    except ValueError:
        return fallback
    if number != number:
        return fallback

    return min(NUDGE_MAX_MM, max(NUDGE_MIN_MM, number))


def _color_text(value: object, fallback: str) -> str:
    if not isinstance(value, str):
        return fallback

    color = QColor(value)
    if not color.isValid():
        return fallback
    return color.name()


def _read_shortcuts(raw: object) -> dict[str, tuple[str, str]]:
    incoming = raw if isinstance(raw, dict) else {}
    built: dict[str, tuple[str, str]] = {}
    # Nudge chords reserve Shift. Read those first so a later command cannot take the fine step.
    ordered = tuple(command for command in COMMANDS if command.nudge is not None) + tuple(
        command for command in COMMANDS if command.nudge is None
    )
    for command in ordered:
        texts = [command.primary, command.alternate]
        if command.id in incoming:
            value = incoming[command.id]
            texts = ["", ""]
            if isinstance(value, list):
                for index in range(min(2, len(value))):
                    piece = value[index]
                    if isinstance(piece, str):
                        texts[index] = piece

        pair = ["", ""]
        for index, slot in enumerate(("primary", "alternate")):
            proposed = normalize_chord(texts[index])
            trial = dict(built)
            trial[command.id] = (pair[0], pair[1])
            if proposed and slot_error(command.id, slot, proposed, trial) is None:
                pair[index] = proposed

        built[command.id] = (pair[0], pair[1])

    return built


def _read_paper_presets(value: object) -> tuple[PaperPreset, ...]:
    """Drop a row that is not a usable preset. The rest are kept in order."""
    if not isinstance(value, list):
        return ()

    kept: list[PaperPreset] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, dict):
            continue
        preset_id = item.get("id")
        name = item.get("name")
        width = item.get("width_mm")
        height = item.get("height_mm")
        if not isinstance(preset_id, str) or preset_id == "" or preset_id in seen:
            continue
        if not isinstance(name, str) or preset_name_error(name, [preset.name for preset in kept]) is not None:
            continue
        if isinstance(width, bool) or isinstance(height, bool):
            continue
        if not isinstance(width, (int, float)) or not isinstance(height, (int, float)):
            continue
        if paper_size_error(float(width), float(height)) is not None:
            continue

        seen.add(preset_id)
        kept.append(PaperPreset(preset_id, name.strip(), float(width), float(height)))

    return tuple(kept)


@dataclass
class Preferences:
    """The settings dialog and the window share one of these. It writes one JSON blob."""

    theme: str
    backdrop: str
    unit: str
    nudge_coarse_mm: float
    nudge_fine_mm: float
    shortcuts: dict[str, tuple[str, str]]
    paper_presets: tuple[PaperPreset, ...] = ()
    _store: QSettings | None = field(default=None, repr=False, compare=False)

    def snapshot(self) -> Preferences:
        return Preferences(
            self.theme,
            self.backdrop,
            self.unit,
            self.nudge_coarse_mm,
            self.nudge_fine_mm,
            {key: (pair[0], pair[1]) for key, pair in self.shortcuts.items()},
            tuple(self.paper_presets),
            self._store,
        )

    def sequences(self, command_id: str) -> list[QKeySequence]:
        pair = self.shortcuts.get(command_id, ("", ""))
        found: list[QKeySequence] = []
        for text in pair:
            chord = normalize_chord(text)
            if chord:
                found.append(QKeySequence(chord, _PORTABLE))

        return found

    def chords(self, command_id: str) -> set[str]:
        found: set[str] = set()
        for text in self.shortcuts.get(command_id, ("", "")):
            chord = normalize_chord(text)
            if chord:
                found.add(chord)

        return found

    def save(self) -> None:
        if self._store is None:
            return

        payload = {
            "theme": self.theme,
            "backdrop": self.backdrop,
            "unit": self.unit,
            "nudge_coarse_mm": self.nudge_coarse_mm,
            "nudge_fine_mm": self.nudge_fine_mm,
            "shortcuts": {key: [pair[0], pair[1]] for key, pair in self.shortcuts.items()},
            "paper_presets": [
                {
                    "id": preset.id,
                    "name": preset.name,
                    "width_mm": preset.width_mm,
                    "height_mm": preset.height_mm,
                }
                for preset in self.paper_presets
            ],
        }

        self._store.setValue(_KEY, json.dumps(payload))
        self._store.sync()

    @staticmethod
    def factory(store: QSettings | None = None) -> Preferences:
        return Preferences(
            FACTORY_THEME,
            FACTORY_BACKDROP,
            FACTORY_UNIT,
            FACTORY_NUDGE_COARSE_MM,
            FACTORY_NUDGE_FINE_MM,
            factory_shortcuts(),
            (),
            store,
        )

    @classmethod
    def read(cls, store: QSettings) -> Preferences:
        raw = store.value(_KEY, "")
        if not isinstance(raw, str) or not raw:
            return cls.factory(store)

        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            return cls.factory(store)
        if not isinstance(payload, dict):
            return cls.factory(store)

        theme = payload.get("theme")
        if not isinstance(theme, str) or theme not in _THEME_IDS:
            theme = FACTORY_THEME

        unit = payload.get("unit")
        if unit not in ("mm", "in"):
            unit = FACTORY_UNIT

        shortcuts = _read_shortcuts(payload.get("shortcuts"))
        return cls(
            theme,
            _color_text(payload.get("backdrop"), FACTORY_BACKDROP),
            unit,
            _clamp_nudge(payload.get("nudge_coarse_mm"), FACTORY_NUDGE_COARSE_MM),
            _clamp_nudge(payload.get("nudge_fine_mm"), FACTORY_NUDGE_FINE_MM),
            shortcuts,
            _read_paper_presets(payload.get("paper_presets")),
            store,
        )


def load_preferences() -> Preferences:
    """The real store, except each offscreen test window gets a fresh file."""
    app = QApplication.instance()
    if app is not None and app.platformName() == "offscreen":
        descriptor, name = tempfile.mkstemp(prefix="pcb-film-preferences-", suffix=".ini")
        os.close(descriptor)
        return Preferences.read(QSettings(name, QSettings.Format.IniFormat))
    return Preferences.read(QSettings("PCB Film", "PCB Film"))


