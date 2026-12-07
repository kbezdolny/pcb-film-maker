"""The left side of the export dialog. The fit is for looking; the file stays in millimetres."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from pcb_film.sheet.document import FilmDocument
from pcb_film.export.export_plan import ExportScene
from pcb_film.geom.bounds import stack_page_polygon
from pcb_film.paint.render import PAPER_FILL, paint_document
from pcb_film.sheet.stack import BoardStack

# The sheet reads against the same ground the workspace uses around the paper.
_GROUND = QColor(82, 86, 92)
_CHECKER_DARK = QColor(210, 210, 210)
_RED = QColor(196, 40, 40)
_MARGIN_PX = 16.0
_CHECKER_PX = 8

# Plain numbers, not a QRectF. A Qt value kept on the widget is freed twice when
# the dialog is destroyed at the end of a test run.
_Box = tuple[float, float, float, float]


class FilmHandle:
    """Holds the sheet without being a QObject attribute of the dialog."""

    def __init__(self, document: FilmDocument) -> None:
        self.document = document


def _box(rect: QRectF) -> _Box | None:
    if rect.isEmpty() or rect.width() <= 0.0 or rect.height() <= 0.0:
        return None
    return (rect.left(), rect.top(), rect.width(), rect.height())


def _rect(box: _Box) -> QRectF:
    return QRectF(box[0], box[1], box[2], box[3])


class ExportPreview(QWidget):
    """One fitted picture of the file the dialog would write."""

    def __init__(self, film: FilmHandle, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._film = film
        self._stacks: tuple[BoardStack, ...] = ()
        self._bounds: _Box | None = None
        self._fit: _Box | None = None
        self._include_paper = False
        self._checkerboard = False
        self._red: tuple[tuple[tuple[float, float], ...], ...] = ()
        self.setMinimumSize(300, 300)

    def set_scene(self, scene: ExportScene) -> None:
        self._stacks = scene.stacks
        self._bounds = _box(scene.bounds)
        self._fit = _box(scene.fit)
        self._include_paper = scene.include_paper
        self._checkerboard = scene.checkerboard
        outlines: list[tuple[tuple[float, float], ...]] = []
        for stack in scene.red:
            polygon = stack_page_polygon(stack)
            outlines.append(tuple((polygon.at(index).x(), polygon.at(index).y()) for index in range(polygon.size())))
        self._red = tuple(outlines)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: ANN001
        del event
        painter = QPainter(self)
        try:
            painter.fillRect(self.rect(), _GROUND)
            if not self._stacks or self._fit is None or self._bounds is None:
                return
            fit = _rect(self._fit)
            bounds = _rect(self._bounds)
            scale, origin_x, origin_y = self._placement(fit)
            if self._checkerboard:
                self._paint_checker(painter, self._map_rect(bounds, fit, scale, origin_x, origin_y))
                # Holes are erased in a transparent picture, then laid over the checkerboard.
                # Erasing on the widget itself would punch through the checkerboard.
                painter.drawImage(
                    QPointF(0.0, 0.0),
                    self._transparent_film(bounds, fit, scale, origin_x, origin_y),
                )
            elif not self._include_paper:
                painter.fillRect(self._map_rect(bounds, fit, scale, origin_x, origin_y), PAPER_FILL)

            # The scale fits the pane. paint_document still walks the film in millimetres,
            # which is the same painter the file uses. The red outline is not part of that call.
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            self._apply_fit(painter, fit, scale, origin_x, origin_y)
            if not self._checkerboard:
                paint_document(
                    painter,
                    self._film.document,
                    highlight_id=None,
                    include_backdrop=False,
                    stacks=list(self._stacks),
                    include_paper=self._include_paper,
                    clip=bounds,
                )
            if self._red:
                pen = QPen(_RED)
                pen.setCosmetic(True)
                pen.setWidthF(1.6)
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                for outline in self._red:
                    painter.drawPolygon(QPolygonF([QPointF(x, y) for x, y in outline]))
            painter.restore()
        finally:
            painter.end()

    def _placement(self, fit: QRectF) -> tuple[float, float, float]:
        avail_w = max(1.0, self.width() - 2.0 * _MARGIN_PX)
        avail_h = max(1.0, self.height() - 2.0 * _MARGIN_PX)
        scale = min(avail_w / fit.width(), avail_h / fit.height())
        drawn_w = fit.width() * scale
        drawn_h = fit.height() * scale
        origin_x = _MARGIN_PX + (avail_w - drawn_w) / 2.0
        origin_y = _MARGIN_PX + (avail_h - drawn_h) / 2.0
        return scale, origin_x, origin_y

    def _apply_fit(self, painter: QPainter, fit: QRectF, scale: float, origin_x: float, origin_y: float) -> None:
        painter.translate(origin_x, origin_y)
        painter.scale(scale, scale)
        painter.translate(-fit.left(), -fit.top())

    def _transparent_film(
        self,
        bounds: QRectF,
        fit: QRectF,
        scale: float,
        origin_x: float,
        origin_y: float,
    ) -> QImage:
        ratio = max(1.0, self.devicePixelRatioF())
        image = QImage(
            max(1, int(round(self.width() * ratio))),
            max(1, int(round(self.height() * ratio))),
            QImage.Format.Format_ARGB32_Premultiplied,
        )
        image.setDevicePixelRatio(ratio)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            self._apply_fit(painter, fit, scale, origin_x, origin_y)
            paint_document(
                painter,
                self._film.document,
                highlight_id=None,
                include_backdrop=False,
                stacks=list(self._stacks),
                include_paper=False,
                erase_clear=True,
                clip=bounds,
            )
        finally:
            painter.end()
        return image

    def _map_rect(
        self,
        rect: QRectF,
        fit: QRectF,
        scale: float,
        origin_x: float,
        origin_y: float,
    ) -> QRectF:
        return QRectF(
            origin_x + (rect.left() - fit.left()) * scale,
            origin_y + (rect.top() - fit.top()) * scale,
            rect.width() * scale,
            rect.height() * scale,
        )

    def _paint_checker(self, painter: QPainter, rect: QRectF) -> None:
        painter.save()
        painter.setClipRect(rect)
        painter.setPen(Qt.PenStyle.NoPen)
        left = int(math.floor(rect.left()))
        top = int(math.floor(rect.top()))
        right = int(math.ceil(rect.right()))
        bottom = int(math.ceil(rect.bottom()))
        row = 0
        y = top
        while y < bottom:
            col = 0
            x = left
            while x < right:
                painter.setBrush(PAPER_FILL if (row + col) % 2 == 0 else _CHECKER_DARK)
                painter.drawRect(x, y, _CHECKER_PX, _CHECKER_PX)
                x += _CHECKER_PX
                col += 1
            y += _CHECKER_PX
            row += 1
        painter.restore()
