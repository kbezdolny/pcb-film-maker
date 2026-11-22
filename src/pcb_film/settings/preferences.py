"""Remembered theme, units, nudge distances, and hotkeys."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from dataclasses import dataclass, field

from PySide6.QtCore import QEvent, QKeyCombination, QObject, QSettings, QTimer, Qt
from PySide6.QtGui import QColor, QKeyEvent, QKeySequence, QPalette
from PySide6.QtWidgets import QApplication, QWidget

from pcb_film.sheet.page import PaperPreset, paper_size_error, preset_name_error

_KEY = "preferences/v1"
# Qt stores Delete as Del, Escape as Esc, and Insert as Ins. The menu shows that same text.
_PORTABLE = QKeySequence.SequenceFormat.PortableText
_MODIFIER_KEYS = frozenset(
    {
        int(Qt.Key.Key_Shift),
        int(Qt.Key.Key_Control),
        int(Qt.Key.Key_Alt),
        int(Qt.Key.Key_Meta),
        int(Qt.Key.Key_AltGr),
        int(Qt.Key.Key_unknown),
    }
)


@dataclass(frozen=True)
class Theme:
    id: str
    label: str
    background: str


THEMES = (
    Theme("dark", "Dark", "#313131"),
    Theme("medium-dark", "Medium dark", "#525252"),
    Theme("medium-light", "Medium light", "#B1B1B1"),
    Theme("light", "Light", "#E7E7E7"),
)
FACTORY_THEME = "dark"
# The gray the paper view already paints behind the sheet.
FACTORY_BACKDROP = "#52565c"
FACTORY_UNIT = "mm"
NUDGE_MIN_MM = 0.01
NUDGE_MAX_MM = 100.0
FACTORY_NUDGE_COARSE_MM = 1.0
FACTORY_NUDGE_FINE_MM = 0.1
_THEME_IDS = {theme.id: theme for theme in THEMES}


@dataclass(frozen=True)
class Command:
    """One rebindable action. A nudge command reserves Shift for the fine distance."""

    id: str
    label: str
    primary: str
    alternate: str = ""
    nudge: tuple[float, float] | None = None


COMMANDS = (
    Command("new", "New", "Ctrl+N"),
    Command("open", "Open", "Ctrl+O"),
    Command("save", "Save", "Ctrl+S"),
    Command("save-as", "Save As", "Ctrl+Shift+S"),
    Command("export", "Export", "Ctrl+E"),
    Command("print", "Print", "Ctrl+P"),
    Command("array", "Array", "Ctrl+Shift+A"),
    Command("close", "Close", "Ctrl+W", "Ctrl+F4"),
    Command("next-sheet", "Next sheet", "Ctrl+Tab"),
    Command("previous-sheet", "Previous sheet", "Ctrl+Shift+Tab"),
    Command("undo", "Undo", "Ctrl+Z", "Alt+Backspace"),
    Command("redo", "Redo", "Ctrl+Y", "Ctrl+Shift+Z"),
    Command("select-all", "Select all", "Ctrl+A"),
    Command("copy", "Copy", "Ctrl+C", "Ctrl+Insert"),
    Command("paste", "Paste", "Ctrl+V", "Shift+Insert"),
    Command("delete", "Delete", "Delete"),
    Command("clear-selection", "Clear selection", "Escape"),
    Command("nudge-left", "Nudge left", "Left", nudge=(-1.0, 0.0)),
    Command("nudge-right", "Nudge right", "Right", nudge=(1.0, 0.0)),
    Command("nudge-up", "Nudge up", "Up", nudge=(0.0, -1.0)),
    Command("nudge-down", "Nudge down", "Down", nudge=(0.0, 1.0)),
)
_COMMANDS = {command.id: command for command in COMMANDS}


def normalize_chord(text: str) -> str:
    """One modifier-plus-key chord in Qt's portable form, or an empty string."""
    if not isinstance(text, str) or not text.strip():
        return ""
    sequence = QKeySequence(text)
    if sequence.isEmpty() or sequence.count() != 1:
        sequence = QKeySequence(text, _PORTABLE)
    if sequence.isEmpty() or sequence.count() != 1:
        return ""
    return sequence.toString(_PORTABLE)


def display_chord(text: str) -> str:
    chord = normalize_chord(text)
    if not chord:
        return ""
    return QKeySequence(chord, _PORTABLE).toString(QKeySequence.SequenceFormat.NativeText)


def portable_chord(event: QKeyEvent) -> str:
    """The chord this key press is. Shift+Tab arrives as Backtab, so fold that back."""
    # event.key() is an int. QKeyCombination refuses that and would throw inside the event filter.
    key = int(event.key())
    modifiers = event.modifiers()
    if key == int(Qt.Key.Key_Backtab):
        key = int(Qt.Key.Key_Tab)
        modifiers |= Qt.KeyboardModifier.ShiftModifier
    # The numpad arrows are the same chords as the main arrows.
    modifiers &= ~Qt.KeyboardModifier.KeypadModifier
    if key in _MODIFIER_KEYS:
        return ""
    try:
        combination = QKeyCombination(modifiers, Qt.Key(key))
    except (TypeError, ValueError):
        return ""
    return QKeySequence(combination).toString(_PORTABLE)


def _combination(text: str) -> QKeyCombination | None:
    chord = normalize_chord(text)
    if not chord:
        return None
    sequence = QKeySequence(chord, _PORTABLE)
    if sequence.isEmpty():
        return None
    return sequence[0]


def has_shift(text: str) -> bool:
    combination = _combination(text)
    if combination is None:
        return False
    return bool(combination.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier)


def with_shift(text: str) -> str:
    """The same chord with Shift held. Empty when `text` is not one chord."""
    combination = _combination(text)
    if combination is None:
        return ""
    modifiers = combination.keyboardModifiers() | Qt.KeyboardModifier.ShiftModifier
    return QKeySequence(QKeyCombination(modifiers, combination.key())).toString(_PORTABLE)


def factory_shortcuts() -> dict[str, tuple[str, str]]:
    return {
        command.id: (normalize_chord(command.primary), normalize_chord(command.alternate))
        for command in COMMANDS
    }


def slot_error(
    command_id: str,
    slot: str,
    proposed: str,
    shortcuts: dict[str, tuple[str, str]],
) -> str | None:
    """Why this chord cannot land in this slot. None means it can, including a cleared slot."""
    proposed_norm = normalize_chord(proposed)
    if not proposed_norm:
        return None
    command = _COMMANDS[command_id]
    if proposed_norm == normalize_chord("Backspace"):
        return "Backspace clears a slot"
    if command.nudge is not None and has_shift(proposed_norm):
        return "Shift is the fine step"
    occupied = _occupied(shortcuts, skip=(command_id, slot))
    owner = occupied.get(proposed_norm)
    if owner is not None:
        return f"Used by {owner}"
    if command.nudge is not None:
        owner = occupied.get(with_shift(proposed_norm))
        if owner is not None:
            return f"Used by {owner}"
    return None


def _occupied(shortcuts: dict[str, tuple[str, str]], *, skip: tuple[str, str]) -> dict[str, str]:
    found: dict[str, str] = {}
    for command in COMMANDS:
        pair = shortcuts.get(command.id, ("", ""))
        for index, slot in enumerate(("primary", "alternate")):
            if (command.id, slot) == skip:
                continue
            chord = normalize_chord(pair[index] if index < len(pair) else "")
            if not chord:
                continue
            found.setdefault(chord, command.label)
            if command.nudge is not None and not has_shift(chord):
                fine = with_shift(chord)
                if fine:
                    found.setdefault(fine, command.label)
    return found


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


def _shift_value(color: QColor, delta: int) -> QColor:
    value = max(0, min(255, color.value() + delta))
    return QColor.fromHsv(0, 0, value)


# Fields and rulers sit just behind the panels. A small step keeps the native
# frame visible; a deep one swallows the border.
_RECESS = 8


def theme_palette(theme_id: str) -> QPalette:
    """Window is the theme colour. Recessed surfaces are a step darker."""
    theme = _THEME_IDS.get(theme_id, _THEME_IDS[FACTORY_THEME])
    window = QColor(theme.background)
    dark = window.value() < 140
    text = QColor("#f2f2f2") if dark else QColor("#1c1c1c")
    muted = QColor("#a8a8a8") if dark else QColor("#4e4e4e")
    direction = 1 if dark else -1
    button = _shift_value(window, 12 * direction)
    base = _shift_value(window, -_RECESS)
    alternate = _shift_value(window, -4)
    shadow = _shift_value(window, -48)
    palette = QPalette()
    roles = {
        QPalette.ColorRole.Window: window,
        QPalette.ColorRole.WindowText: text,
        QPalette.ColorRole.Base: base,
        QPalette.ColorRole.AlternateBase: alternate,
        QPalette.ColorRole.Text: text,
        QPalette.ColorRole.Button: button,
        QPalette.ColorRole.ButtonText: text,
        QPalette.ColorRole.ToolTipBase: window,
        QPalette.ColorRole.ToolTipText: text,
        QPalette.ColorRole.PlaceholderText: muted,
        QPalette.ColorRole.Mid: muted,
        QPalette.ColorRole.Shadow: shadow,
        QPalette.ColorRole.Highlight: QColor(30, 120, 220),
        QPalette.ColorRole.HighlightedText: QColor("#ffffff"),
        QPalette.ColorRole.Link: QColor(30, 120, 220),
    }
    for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive):
        for role, color in roles.items():
            palette.setColor(group, role, color)
    for role, color in roles.items():
        palette.setColor(QPalette.ColorGroup.Disabled, role, color)
    for role in (
        QPalette.ColorRole.WindowText,
        QPalette.ColorRole.Text,
        QPalette.ColorRole.ButtonText,
    ):
        palette.setColor(QPalette.ColorGroup.Disabled, role, muted)
    return palette


def apply_theme(app: QApplication, theme_id: str) -> None:
    # The Windows style ignores most palette roles. Fusion paints the colours we set.
    if app.style().objectName().lower() != "fusion":
        app.setStyle("Fusion")
    palette = theme_palette(theme_id)
    _remember_caption(palette)
    app.setPalette(palette)
    # A stylesheet that names palette() copies those colours onto the widget once.
    # Without this, the file list and the recent names keep the first theme.
    _refresh_palette_styles(app)
    _install_caption_filter(app)
    dark = palette.color(QPalette.ColorRole.Window).value() < 140
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark if dark else Qt.ColorScheme.Light)
    for widget in app.topLevelWidgets():
        _paint_title_bar(widget)
        # Qt applies the system caption after setColorScheme returns. Paint again once that settles.
        if widget.isVisible():
            QTimer.singleShot(0, widget, lambda widget=widget: _paint_title_bar(widget))


def _remember_caption(palette: QPalette) -> None:
    global _caption_fill, _caption_text
    _caption_fill = palette.color(QPalette.ColorRole.Window)
    _caption_text = palette.color(QPalette.ColorRole.WindowText)


def _refresh_palette_styles(app: QApplication) -> None:
    for widget in list(app.allWidgets()):
        sheet = widget.styleSheet()
        if "palette(" not in sheet:
            continue
        widget.setAttribute(Qt.WidgetAttribute.WA_SetPalette, False)
        widget.setStyleSheet(sheet)


class _CaptionFilter(QObject):
    """The native title bar is not the Qt palette. Paint it again when a window opens."""

    def eventFilter(self, watched, event) -> bool:  # noqa: ANN001
        if (
            event.type() in (QEvent.Type.Show, QEvent.Type.WindowActivate)
            and isinstance(watched, QWidget)
            and watched.isWindow()
        ):
            QTimer.singleShot(0, watched, lambda widget=watched: _paint_title_bar(widget))
        return False


def _install_caption_filter(app: QApplication) -> None:
    global _caption_filter
    if _caption_filter is not None:
        return
    _caption_filter = _CaptionFilter(app)
    app.installEventFilter(_caption_filter)


def _paint_title_bar(widget: QWidget) -> None:
    """Match the Windows caption to the theme. The system theme would otherwise win."""
    if sys.platform != "win32" or not widget.isWindow():
        return
    app = QApplication.instance()
    if not isinstance(app, QApplication) or app.platformName() == "offscreen":
        return
    if widget.metaObject().className() in {"QFileDialog", "QColorDialog"}:
        return
    fill = _colorref(_caption_fill)
    ink = _colorref(_caption_text)
    dark = 1 if _caption_fill.value() < 140 else 0
    hwnd = int(widget.winId())
    # 20 selects the light or dark caption buttons. 34–36 are the fill, edge, and title.
    _dwm(hwnd, 20, dark)
    _dwm(hwnd, 35, fill)
    _dwm(hwnd, 34, fill)
    _dwm(hwnd, 36, ink)


def _colorref(color: QColor) -> int:
    return (int(color.blue()) << 16) | (int(color.green()) << 8) | int(color.red())


def _dwm(hwnd: int, attribute: int, value: int) -> None:
    lib = _dwmapi()
    if lib is None:
        return
    import ctypes

    data = ctypes.c_uint(value)
    lib.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(data), ctypes.sizeof(data))


def _dwmapi():
    global _dwm_lib
    if _dwm_lib is not None:
        return _dwm_lib
    try:
        import ctypes
        from ctypes import wintypes
    except ImportError:
        return None
    lib = ctypes.WinDLL("dwmapi")
    lib.DwmSetWindowAttribute.argtypes = [
        wintypes.HWND,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    lib.DwmSetWindowAttribute.restype = ctypes.c_long
    _dwm_lib = lib
    return lib


_dwm_lib = None


_caption_fill = QColor("#313131")
_caption_text = QColor("#f2f2f2")
_caption_filter: QObject | None = None
