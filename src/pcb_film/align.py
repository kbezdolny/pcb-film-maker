"""Snap a dragged group to other stacks and to the sheet.

Each axis is chosen on its own. A side may meet any side that runs the same
way, and a center may meet a center. A gap may also repeat a gap already used
by two stacks on the same row or column. The nearest target inside the magnet
wins, and a side or center wins a tie with a gap.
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
class GapGuide:
    """A mark along one repeated gap.

    ``horizontal`` means the gap runs left to right, so ``start`` and ``end``
    are page X and ``cross`` is the page Y of the mark. A vertical gap swaps that.
    """

    horizontal: bool
    start: float
    end: float
    cross: float


@dataclass(frozen=True)
class SnapPull:
    """How far to move, and which guide to draw.

    ``guide`` is a page coordinate for a line across the view, or none when the
    match is a gap or nothing was close. ``gaps`` marks each repeated interval.
    """

    delta: float
    guide: float | None
    gaps: tuple[GapGuide, ...] = ()


def locked_delta(dx: float, dy: float, *, shift: bool) -> tuple[float, float]:
    """Keep a Shift-drag on the axis it has moved farther along."""
    if not shift:
        return dx, dy
    if abs(dx) >= abs(dy):
        return dx, 0.0
    return 0.0, dy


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


def snap_move(
    moving: Span,
    moving_cross: Span,
    side_targets: list[Span],
    stationary: list[tuple[Span, Span]],
    threshold: float,
    *,
    horizontal: bool,
) -> SnapPull:
    """Snap one axis to a side, a center, or a repeated gap. The nearer pull wins."""
    sides = snap_span(moving, side_targets, threshold)
    gaps = snap_gaps(moving, moving_cross, stationary, threshold, horizontal=horizontal)
    if not gaps.gaps:
        return sides
    if sides.guide is None:
        return gaps
    if abs(gaps.delta) < abs(sides.delta):
        return gaps
    return sides


def snap_gaps(
    moving: Span,
    moving_cross: Span,
    stationary: list[tuple[Span, Span]],
    threshold: float,
    *,
    horizontal: bool,
) -> SnapPull:
    """Pull ``moving`` so its gap matches a gap on the same row or column.

    ``stationary`` entries are ``(along, cross)`` spans of the other boxes.
    Only boxes that overlap ``moving`` on the cross axis belong to the row.
    The gap beside the nearest neighbour is the one that can match, and a box
    sitting between two others can also split that space in half.
    """
    row = [item for item in stationary if _overlaps(item[1], moving_cross)]
    row.sort(key=lambda item: (item[0].low, item[0].high))
    known = _known_gaps(row)
    left = _neighbour(moving, row, on_left=True)
    right = _neighbour(moving, row, on_left=False)

    best_delta = 0.0
    best_distance = threshold
    best_gaps: tuple[GapGuide, ...] = ()
    found = False

    def consider(delta: float, chosen: float, segments: list[tuple[float, float, float]]) -> None:
        nonlocal best_delta, best_distance, best_gaps, found
        distance = abs(delta)
        if distance > threshold or (found and distance >= best_distance):
            return
        found = True
        best_distance = distance
        best_delta = delta
        best_gaps = _gap_marks(chosen, known, segments, horizontal)

    if left is not None:
        along, cross = left
        mark = _cross_at(cross, moving_cross)
        for size, _start, _end, _at in known:
            landed = along.high + size
            consider(landed - moving.low, size, [(along.high, landed, mark)])
    if right is not None:
        along, cross = right
        mark = _cross_at(cross, moving_cross)
        for size, _start, _end, _at in known:
            landed = along.low - size
            consider(landed - moving.high, size, [(landed, along.low, mark)])
    if left is not None and right is not None:
        width = moving.high - moving.low
        space = right[0].low - left[0].high - width
        if space > 0.0:
            size = space / 2.0
            delta = left[0].high + size - moving.low
            landed = moving.low + delta
            consider(
                delta,
                size,
                [
                    (left[0].high, landed, _cross_at(left[1], moving_cross)),
                    (landed + width, right[0].low, _cross_at(right[1], moving_cross)),
                ],
            )
    if not found:
        return SnapPull(0.0, None)
    return SnapPull(best_delta, None, best_gaps)


def _overlaps(a: Span, b: Span) -> bool:
    return a.low < b.high and b.low < a.high


def _cross_at(a: Span, b: Span) -> float:
    low = max(a.low, b.low)
    high = min(a.high, b.high)
    if low < high:
        return (low + high) / 2.0
    return b.center


def _known_gaps(
    row: list[tuple[Span, Span]],
) -> list[tuple[float, float, float, float]]:
    """Clear gaps between neighbours that share the cross axis."""
    found: list[tuple[float, float, float, float]] = []
    for (left, left_cross), (right, right_cross) in zip(row, row[1:], strict=False):
        if left.high >= right.low or not _overlaps(left_cross, right_cross):
            continue
        found.append((right.low - left.high, left.high, right.low, _cross_at(left_cross, right_cross)))
    return found


def _neighbour(
    moving: Span,
    row: list[tuple[Span, Span]],
    *,
    on_left: bool,
) -> tuple[Span, Span] | None:
    best: tuple[Span, Span] | None = None
    best_distance = 0.0
    found = False
    for along, cross in row:
        if on_left:
            if along.center >= moving.center:
                continue
            distance = moving.low - along.high
        else:
            if along.center <= moving.center:
                continue
            distance = along.low - moving.high
        if not found or distance < best_distance:
            found = True
            best = (along, cross)
            best_distance = distance
    return best


def _gap_marks(
    chosen: float,
    known: list[tuple[float, float, float, float]],
    segments: list[tuple[float, float, float]],
    horizontal: bool,
) -> tuple[GapGuide, ...]:
    seen: set[tuple[float, float, float]] = set()
    marks: list[GapGuide] = []

    def add(start: float, end: float, cross: float) -> None:
        if end < start:
            start, end = end, start
        if end - start <= 1e-6:
            return
        key = (round(start, 4), round(end, 4), round(cross, 4))
        if key in seen:
            return
        seen.add(key)
        marks.append(GapGuide(horizontal, start, end, cross))

    for size, start, end, cross in known:
        if abs(size - chosen) <= 1e-4:
            add(start, end, cross)
    for start, end, cross in segments:
        add(start, end, cross)
    return tuple(marks)
