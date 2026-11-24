"""Shortcut catalog and the rules that accept or refuse a chord."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QKeyCombination, Qt
from PySide6.QtGui import QKeyEvent, QKeySequence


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


