"""Corner rotation: the sweep, the 15° grid, and the outside-only hotspot."""

from __future__ import annotations

import math

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QPolygonF, QTransform

from pcb_film.geom.rotate import (
    arrow_turn,
    corner_outward,
    group_center,
    orbit_point,
    outside_corner,
    pointer_sweep,
    rotation_delta,
    snap_degrees,
)


def test_a_free_sweep_is_added_and_a_shift_lands_on_15(qapp) -> None:
    del qapp
    assert rotation_delta(0.0, 90.0, snap=False) == 90.0
    assert rotation_delta(40.0, 270.0, snap=False) == 270.0
    assert snap_degrees(7.5) == 15.0
    assert snap_degrees(-7.5) == -15.0
    assert snap_degrees(0.0) == 0.0
    assert rotation_delta(0.0, 10.0, snap=True) == 15.0
    # 10° plus a short sweep is nearer 15° than 30°. The other stack takes that
    # same delta, so it does not have to land on the grid.
    delta = rotation_delta(10.0, 2.0, snap=True)
    assert delta == pytest.approx(5.0)
    assert 7.0 + delta == pytest.approx(12.0)


def test_pointer_sweep_follows_page_y_down(qapp) -> None:
    del qapp
    center = QPointF(0.0, 0.0)
    start = QPointF(10.0, 0.0)
    quarter = QPointF(0.0, 10.0)
    assert pointer_sweep(center, start, quarter) == pytest.approx(90.0)
    assert pointer_sweep(center, start, start) == pytest.approx(0.0)
    assert pointer_sweep(center, start, center) == pytest.approx(0.0)
    rad = math.radians(-20.0)
    current = QPointF(10.0 * math.cos(rad), 10.0 * math.sin(rad))
    assert pointer_sweep(center, start, current) == pytest.approx(-20.0, abs=1e-6)


def test_a_group_turns_about_the_middle_of_the_boards(qapp) -> None:
    del qapp
    left = QPolygonF([QPointF(0, 0), QPointF(10, 0), QPointF(10, 10), QPointF(0, 10)])
    right = QPolygonF([QPointF(20, 0), QPointF(30, 0), QPointF(30, 10), QPointF(20, 10)])
    center = group_center((left, right))
    assert center.x() == pytest.approx(15.0)
    assert center.y() == pytest.approx(5.0)
    # Clockwise on the page: a board to the right of the middle moves downward.
    turned = orbit_point(QPointF(25.0, 5.0), center, 90.0)
    assert turned.x() == pytest.approx(15.0)
    assert turned.y() == pytest.approx(15.0)
    stayed = orbit_point(center, center, 90.0)
    assert stayed.x() == pytest.approx(center.x())
    assert stayed.y() == pytest.approx(center.y())


def test_the_arrow_aims_out_of_each_corner(qapp) -> None:
    del qapp
    polygon = QPolygonF(
        [
            QPointF(0.0, 0.0),
            QPointF(40.0, 0.0),
            QPointF(40.0, 10.0),
            QPointF(0.0, 10.0),
        ]
    )
    # A wide board still opens on the 45° bisector, not along its diagonal.
    expect = (
        (-math.sqrt(0.5), -math.sqrt(0.5)),
        (math.sqrt(0.5), -math.sqrt(0.5)),
        (math.sqrt(0.5), math.sqrt(0.5)),
        (-math.sqrt(0.5), math.sqrt(0.5)),
    )
    for index, (out_x, out_y) in enumerate(expect):
        found_x, found_y = corner_outward(polygon, index)
        assert found_x == pytest.approx(out_x)
        assert found_y == pytest.approx(out_y)
        # A mark that already points down needs this clockwise turn to follow.
        assert arrow_turn(found_x, found_y, 90.0) == pytest.approx(math.degrees(math.atan2(found_y, found_x)) - 90.0)
    assert arrow_turn(0.0, 1.0, 90.0) == pytest.approx(0.0)
    assert arrow_turn(0.0, 0.0, 90.0) == 0.0
    turned = QTransform().rotate(35.0).map(polygon)
    for index in range(turned.size()):
        out_x, out_y = corner_outward(turned, index)
        corner = turned.at(index)
        step = QPointF(corner.x() + out_x, corner.y() + out_y)
        assert not turned.containsPoint(step, Qt.FillRule.OddEvenFill)


def test_outside_corner_is_the_near_corner_and_the_inside_is_a_miss(qapp) -> None:
    del qapp
    polygon = QPolygonF(
        [
            QPointF(0.0, 0.0),
            QPointF(10.0, 0.0),
            QPointF(10.0, 10.0),
            QPointF(0.0, 10.0),
        ]
    )
    assert outside_corner(polygon, QPointF(5.0, 5.0), 3.0) is None
    assert outside_corner(polygon, QPointF(0.4, 0.4), 3.0) is None
    found = outside_corner(polygon, QPointF(-1.0, 0.2), 2.0)
    assert found is not None
    assert found[0] == 0
    assert outside_corner(polygon, QPointF(14.0, 0.0), 2.0) is None
