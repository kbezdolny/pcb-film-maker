"""Tick spacing for the screen rulers. The film itself is not measured here."""

from __future__ import annotations

# A minor tick is the finest step that still leaves this many pixels between marks.
MIN_TICK_PX = 8.0
# 75% of the original 24px bar, on a whole pixel so the sheet stays sharp.
RULER_PX = 18.0

_MM_STEPS = (0.1, 0.5, 1.0, 5.0, 10.0, 50.0, 100.0)
_INCH_STEPS = (1.0 / 16.0, 1.0 / 8.0, 1.0 / 4.0, 1.0 / 2.0, 1.0)


def minor_step(pixels_per_unit: float, *, inches: bool) -> float:
    """Minor tick step in the display unit. ``pixels_per_unit`` is px per mm, or px per inch."""
    steps = _INCH_STEPS if inches else _MM_STEPS
    if pixels_per_unit <= 0.0:
        return steps[-1]
    for step in steps:
        if step * pixels_per_unit >= MIN_TICK_PX:
            return step
    return steps[-1]


def is_major(page_mm: float, step_mm: float) -> bool:
    """Labels sit on every tenth minor tick, including zero."""
    if step_mm <= 0.0:
        return False
    return round(page_mm / step_mm) % 10 == 0


def format_tick(value: float, step: float) -> str:
    """Enough digits to tell neighbouring labels apart, without trailing noise."""
    if step >= 1.0:
        return f"{value:.0f}"
    decimals = 0
    probe = step
    while probe < 1.0 and decimals < 4:
        probe *= 10.0
        decimals += 1
    return f"{value:.{decimals}f}"
