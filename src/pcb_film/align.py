"""Snap a dragged group to other stacks and to the sheet.

Each axis is chosen on its own. A side may meet any side that runs the same
way, and a center may meet a center. The nearest target inside the magnet wins.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Span:
    """One axis of an axis-aligned box, in millimetres."""

    low: float
    high: float

    @property
    def center(self) -> float:
        return (self.low + self.high) / 2.0


@dataclass(frozen=True)
class SnapPull:
    """How far to move, and where the guide sits. ``guide`` is none when nothing is close."""

    delta: float
    guide: float | None


def snap_span(moving: Span, targets: list[Span], threshold: float) -> SnapPull:
    """Pull ``moving`` onto the nearest side or center within ``threshold`` millimetres."""
    best_delta = 0.0
    best_guide: float | None = None
    best_distance = threshold
    found = False
    for target in targets:
        candidates = (
            (target.low - moving.low, target.low),
            (target.high - moving.low, target.high),
            (target.low - moving.high, target.low),
            (target.high - moving.high, target.high),
            (target.center - moving.center, target.center),
        )
        for delta, guide in candidates:
            distance = abs(delta)
            if distance <= threshold and (not found or distance < best_distance):
                found = True
                best_distance = distance
                best_delta = delta
                best_guide = guide
    if not found:
        return SnapPull(0.0, None)
    return SnapPull(best_delta, best_guide)
