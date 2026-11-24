from __future__ import annotations

from dataclasses import dataclass
from uuid import uuid4

MM_PER_INCH = 25.4
# The paper boxes refuse anything outside this. A preset uses the same limits.
PAPER_MIN_MM = 10.0
PAPER_MAX_MM = 2000.0
PRESET_NAME_LIMIT = 40

# Portrait millimetres. Landscape swaps the two sides.
# Tabloid turned on its side is Ledger: the same 11 × 17 in sheet.
PAPER_PRESETS: dict[str, tuple[float, float]] = {
    "A6": (105.0, 148.0),
    "A5": (148.0, 210.0),
    "A4": (210.0, 297.0),
    "A3": (297.0, 420.0),
    "Letter": (215.9, 279.4),
    "Legal": (215.9, 355.6),
    "Tabloid": (279.4, 431.8),
}

DEFAULT_PRESET = "A4"


@dataclass(frozen=True)
class PaperPreset:
    """A named portrait size remembered with the other preferences."""

    id: str
    name: str
    width_mm: float
    height_mm: float


def new_preset_id() -> str:
    return uuid4().hex[:10]


def paper_size_error(width_mm: float, height_mm: float) -> str | None:
    if (
        width_mm < PAPER_MIN_MM
        or height_mm < PAPER_MIN_MM
        or width_mm > PAPER_MAX_MM
        or height_mm > PAPER_MAX_MM
    ):
        return "Paper size must be from 10 mm to 2000 mm."
    return None


def preset_name_error(name: str, existing: list[str], *, ignore: str | None = None) -> str | None:
    """Why this name cannot be stored. None means it can."""
    cleaned = name.strip()
    if cleaned == "":
        return "Enter a name."
    if len(cleaned) > PRESET_NAME_LIMIT:
        return "Use at most 40 characters."

    reserved = {preset.casefold() for preset in (*PAPER_PRESETS, "Custom")}
    taken = {item.casefold() for item in existing}
    if ignore is not None:
        taken.discard(ignore.casefold())
    if cleaned.casefold() in reserved or cleaned.casefold() in taken:
        return "That name is already used."
    return None


def next_preset_name(existing: list[str]) -> str:
    """The first Preset N that the name rules accept."""
    number = 1
    while preset_name_error(f"Preset {number}", existing) is not None:
        number += 1

    return f"Preset {number}"


def match_user_preset(width_mm: float, height_mm: float, presets: tuple[PaperPreset, ...]) -> tuple[str, bool] | None:
    """The preset this rectangle is, and whether Landscape is on.

    A portrait reading wins over a swapped one. The first preset in the list wins a tie.
    """
    portrait: PaperPreset | None = None
    landscape: PaperPreset | None = None
    for preset in presets:
        if preset.width_mm == width_mm and preset.height_mm == height_mm:
            if portrait is None:
                portrait = preset
        elif preset.height_mm == width_mm and preset.width_mm == height_mm:
            if landscape is None:
                landscape = preset

    if portrait is not None:
        return portrait.name, False
    if landscape is not None:
        return landscape.name, True
    return None


def adopt_user_preset(page: FilmPage, presets: tuple[PaperPreset, ...]) -> None:
    """Point a Custom sheet at a user preset when the rectangle matches. Sides stay as stored."""
    if page.preset != "Custom":
        return

    match = match_user_preset(page.width_mm, page.height_mm, presets)
    if match is None:
        return
    page.preset, page.landscape = match


def length_to_display(mm: float, unit: str) -> float:
    """Show a stored millimetre length in the chosen unit. The film stays in millimetres."""
    if unit == "in":
        return mm / MM_PER_INCH
    return mm


def length_from_display(value: float, unit: str) -> float:
    if unit == "in":
        return value * MM_PER_INCH
    return value


def paper_spin_limits(unit: str) -> tuple[float, float, int, float, str]:
    """Range, decimals, step, and suffix for a paper box. The stored size stays in millimetres."""
    if unit == "in":
        return (
            length_to_display(PAPER_MIN_MM, "in"),
            length_to_display(PAPER_MAX_MM, "in"),
            3,
            0.1,
            " in",
        )
    return (PAPER_MIN_MM, PAPER_MAX_MM, 1, 1.0, " mm")


@dataclass
class FilmPage:
    preset: str = DEFAULT_PRESET
    width_mm: float = PAPER_PRESETS[DEFAULT_PRESET][0]
    height_mm: float = PAPER_PRESETS[DEFAULT_PRESET][1]
    landscape: bool = False

    def apply_preset(self, name: str, presets: tuple[PaperPreset, ...] = ()) -> None:
        if name in PAPER_PRESETS:
            width, height = PAPER_PRESETS[name]
        else:
            found = next((preset for preset in presets if preset.name == name), None)
            if found is None:
                raise KeyError(name)
            width, height = found.width_mm, found.height_mm

        self.preset = name
        self.width_mm, self.height_mm = width, height
        if self.landscape:
            self.width_mm, self.height_mm = self.height_mm, self.width_mm

    def set_custom(self, width_mm: float, height_mm: float) -> None:
        if width_mm <= 0 or height_mm <= 0:
            raise ValueError("Paper size must be positive millimetres.")

        self.preset = "Custom"
        self.width_mm = float(width_mm)
        self.height_mm = float(height_mm)

    def size_mm(self) -> tuple[float, float]:
        return (self.width_mm, self.height_mm)

    def display_name(self) -> str:
        if self.preset == "Custom":
            return f"Custom {self.width_mm:g}×{self.height_mm:g} mm"
        suffix = " landscape" if self.landscape and self.preset != "Custom" else ""
        return f"{self.preset}{suffix}"
