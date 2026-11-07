from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

from gerbonara import ExcellonFile, GerberFile

from pcb_film.roles import LayerRole, guess_role, looks_like_excellon

Bounds = tuple[float, float, float, float]


class GerberLoadError(Exception):
    pass


def _new_id() -> str:
    return uuid4().hex[:10]


def bounding_box_mm(document) -> Bounds:
    box = document.bounding_box(default=((0.0, 0.0), (0.0, 0.0)))
    (x0, y0), (x1, y1) = box
    return (float(x0), float(y0), float(x1), float(y1))


def union_bounds(boxes: list[Bounds]) -> Bounds:
    if not boxes:
        return (0.0, 0.0, 0.0, 0.0)
    x0 = min(b[0] for b in boxes)
    y0 = min(b[1] for b in boxes)
    x1 = max(b[2] for b in boxes)
    y1 = max(b[3] for b in boxes)
    return (x0, y0, x1, y1)


def bounds_size(bounds: Bounds) -> tuple[float, float]:
    return (bounds[2] - bounds[0], bounds[3] - bounds[1])


def open_cam_file(path: Path):
    path = Path(path)
    if not path.is_file():
        raise GerberLoadError(f"File not found: {path}")
    role = guess_role(path)
    errors: list[str] = []
    if looks_like_excellon(path, role):
        try:
            return ExcellonFile.open(path)
        except Exception as exc:  # noqa: BLE001 — gerbonara raises mixed types
            errors.append(f"Excellon: {exc}")
        try:
            return GerberFile.open(path)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"Gerber: {exc}")
    else:
        try:
            return GerberFile.open(path)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"Gerber: {exc}")
        try:
            return ExcellonFile.open(path)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"Excellon: {exc}")
    raise GerberLoadError(f"Could not open {path.name}: {'; '.join(errors)}")


@dataclass
class FilmLayer:
    path: Path
    role: LayerRole
    document: object
    id: str = field(default_factory=_new_id)
    visible: bool = True
    invert: bool = False

    @property
    def name(self) -> str:
        return self.path.name

    def bounds_mm(self) -> Bounds:
        return bounding_box_mm(self.document)


def load_layer(path: Path) -> FilmLayer:
    path = Path(path)
    document = open_cam_file(path)
    return FilmLayer(path=path, role=guess_role(path), document=document)
