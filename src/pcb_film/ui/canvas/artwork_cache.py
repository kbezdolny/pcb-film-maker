"""A screen picture of each stack, reused while the view moves."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QRectF
from PySide6.QtGui import QImage, QPainter

from pcb_film.geom.bounds import stack_page_transform
from pcb_film.paint.render import (
    paint_stack_artwork,
    rasterize_stack_artwork,
    stack_artwork_signature,
)
from pcb_film.sheet.stack import BoardStack

# Keep each cached image inside a size the raster engine can blit comfortably.
_MAX_SIDE = 4096
_REFINE_MS = 90
_SHARP = 0.98


class Raster:
    """Screen copy of one stack's artwork, in local millimetres."""

    __slots__ = (
        "signature",
        "for_ppm",
        "ppm",
        "origin_x",
        "origin_y",
        "width_mm",
        "height_mm",
        "image",
    )

    def __init__(
        self,
        signature: tuple,
        for_ppm: float,
        ppm: float,
        origin_x: float,
        origin_y: float,
        width_mm: float,
        height_mm: float,
        image: QImage,
    ) -> None:
        self.signature = signature
        self.for_ppm = for_ppm
        self.ppm = ppm
        self.origin_x = origin_x
        self.origin_y = origin_y
        self.width_mm = width_mm
        self.height_mm = height_mm
        self.image = image

    def covers(self, visible: QRectF) -> bool:
        rect = QRectF(self.origin_x, self.origin_y, self.width_mm, self.height_mm)
        rect.adjust(-0.05, -0.05, 0.05, 0.05)
        return rect.contains(visible)

    def sharp_enough(self, desired_ppm: float) -> bool:
        return self.for_ppm >= desired_ppm * _SHARP


class ArtworkCache:
    """Pictures of the stacks on one sheet. Zoom may show the previous picture, then a sharper one."""

    def __init__(
        self,
        pixels_per_mm: Callable[[], float],
        visible_local: Callable[[BoardStack], QRectF],
        schedule_refine: Callable[[int], None],
        rebuilding: Callable[[], bool],
    ) -> None:
        self.rasters: dict[str, Raster] = {}
        self._pixels_per_mm = pixels_per_mm
        self._visible_local = visible_local
        self._schedule_refine = schedule_refine
        self._rebuilding = rebuilding

    def forget_removed(self, stacks: list[BoardStack]) -> None:
        live = {stack.id for stack in stacks}
        for stack_id in list(self.rasters):
            if stack_id not in live:
                del self.rasters[stack_id]

    def paint(self, painter: QPainter, stack: BoardStack) -> None:
        width, height = stack.size_mm()
        if width <= 0.0 or height <= 0.0:
            return
        visible = self._visible_local(stack)
        if visible.isEmpty():
            return
        raster = self._ensure(stack, visible)
        if raster is None or raster.image.isNull():
            paint_stack_artwork(painter, stack)
            return
        painter.save()
        painter.setTransform(stack_page_transform(stack), True)
        desired = self._pixels_per_mm()
        turned = abs(stack.rotation_deg % 90.0) > 0.05
        soft = turned or abs(raster.ppm - desired) / desired > 0.08
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, soft)
        target = QRectF(raster.origin_x, raster.origin_y, raster.width_mm, raster.height_mm)
        painter.drawImage(target, raster.image)
        painter.restore()

    def _plan_region(self, stack: BoardStack, visible: QRectF, desired: float) -> tuple[QRectF, float]:
        width, height = stack.size_mm()
        board = QRectF(0.0, 0.0, width, height)
        if width * desired <= _MAX_SIDE and height * desired <= _MAX_SIDE:
            return board, desired
        max_w = _MAX_SIDE / desired
        max_h = _MAX_SIDE / desired
        if visible.width() > max_w or visible.height() > max_h:
            ppm = min(
                desired,
                _MAX_SIDE / max(visible.width(), 1e-6),
                _MAX_SIDE / max(visible.height(), 1e-6),
            )
            return visible.intersected(board), ppm
        margin_x = min(max(0.0, (max_w - visible.width()) / 2.0), max(visible.width() * 0.85, 1.0))
        margin_y = min(max(0.0, (max_h - visible.height()) / 2.0), max(visible.height() * 0.85, 1.0))
        region = visible.adjusted(-margin_x, -margin_y, margin_x, margin_y).intersected(board)
        if region.width() < 1e-4 or region.height() < 1e-4:
            region = visible
        return region, desired

    def _ensure(self, stack: BoardStack, visible: QRectF) -> Raster | None:
        if visible.isEmpty():
            return None
        signature = stack_artwork_signature(stack)
        desired = self._pixels_per_mm()
        entry = self.rasters.get(stack.id)
        if (
            entry is not None
            and entry.signature == signature
            and entry.covers(visible)
            and entry.sharp_enough(desired)
        ):
            return entry
        # Zoom can scale the previous image for a moment. Panning off it, or
        # editing the film, has to draw again immediately or a strip goes blank.
        if (
            entry is not None
            and entry.signature == signature
            and entry.covers(visible)
            and not self._rebuilding()
        ):
            self._schedule_refine(_REFINE_MS)
            return entry
        region, ppm = self._plan_region(stack, visible, desired)
        if region.width() <= 0.0 or region.height() <= 0.0 or ppm <= 0.0:
            return None
        image = rasterize_stack_artwork(stack, region, ppm)
        raster = Raster(
            signature,
            desired,
            image.width() / region.width(),
            region.left(),
            region.top(),
            region.width(),
            region.height(),
            image,
        )
        self.rasters[stack.id] = raster
        return raster
