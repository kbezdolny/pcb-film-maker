from __future__ import annotations

from dataclasses import dataclass

MM_PER_INCH = 25.4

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


def length_to_display(mm: float, unit: str) -> float:
    """Show a stored millimetre length in the chosen unit. The film stays in millimetres."""
    if unit == "in":
        return mm / MM_PER_INCH
    return mm


def length_from_display(value: float, unit: str) -> float:
    if unit == "in":
        return value * MM_PER_INCH
    return value


@dataclass
class FilmPage:
    preset: str = DEFAULT_PRESET
    width_mm: float = PAPER_PRESETS[DEFAULT_PRESET][0]
    height_mm: float = PAPER_PRESETS[DEFAULT_PRESET][1]
    landscape: bool = False

    def apply_preset(self, name: str) -> None:
        if name not in PAPER_PRESETS:
            raise KeyError(name)
        self.preset = name
        width, height = PAPER_PRESETS[name]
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
