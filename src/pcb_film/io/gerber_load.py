from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

from gerbonara import ExcellonFile, GerberFile, Inch, MM
from gerbonara.cam import FileSettings

from pcb_film.io.roles import LayerRole, guess_role, looks_like_excellon

# KiCad: "; FORMAT={2:4/ absolute / metric / suppress trailing zeros}"
_KICAD_DRILL_FORMAT = re.compile(
    r";\s*FORMAT=\{\s*(-|\d+)\s*:\s*(-|\d+)\s*/\s*([^/]*?)\s*/\s*(inch|metric)\s*/\s*([^}]*)\}",
    re.IGNORECASE,
)
_ZERO_FLAG = re.compile(r"\b(METRIC|INCH|M71|M72)\s*,\s*(LZ|TZ)\b", re.IGNORECASE)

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


def _kicad_drill_settings(text: str) -> tuple[FileSettings | None, str]:
    """KiCad's non-decimal drill comment is not enough for gerbonara, which then mis-scales the holes."""
    match = _KICAD_DRILL_FORMAT.search(text)
    if match is None:
        return None, text
    integer, fractional, notation, unit_name, mode = match.groups()
    if integer == "-" and fractional == "-" and "decimal" in mode.lower():
        return None, text

    def digits(value: str) -> int | None:
        return None if value == "-" else int(value)

    settings = FileSettings(
        number_format=(digits(integer), digits(fractional)),
        zeros="trailing" if "trail" in mode.lower() else "leading",
        unit=Inch if unit_name.lower() == "inch" else MM,
        notation="incremental" if "increment" in notation.lower() else "absolute",
    )
    # METRIC,TZ would override the zero mode and shift every hole.
    return settings, _ZERO_FLAG.sub(r"\1", text)


def _open_excellon(path: Path):
    text = path.read_text(encoding="utf-8", errors="replace")
    settings, text = _kicad_drill_settings(text)
    if settings is None:
        # Opening the real path lets gerbonara read nc_param.txt beside an Allegro drill.
        return ExcellonFile.open(path)
    return ExcellonFile.from_string(text, settings=settings, filename=str(path))


def _open_excellon_text(text: str, filename: str):
    settings, text = _kicad_drill_settings(text)
    if settings is None:
        return ExcellonFile.from_string(text, filename=filename)
    return ExcellonFile.from_string(text, settings=settings, filename=filename)


def open_cam_bytes(name: str, data: bytes):
    """Parse CAM data. ``name`` is the original file name, used in errors and for the drill role."""
    named = Path(name)
    text = data.decode("utf-8", errors="replace")
    return _parse_text(text, named.name, guess_role(named))


def open_cam_file(path: Path):
    path = Path(path)
    if not path.is_file():
        raise GerberLoadError(f"File not found: {path}")
    return _parse_path(path)


def _parse_path(path: Path):
    role = guess_role(path)
    errors: list[str] = []
    if looks_like_excellon(path, role):
        try:
            return _open_excellon(path)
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
            return _open_excellon(path)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"Excellon: {exc}")
    raise GerberLoadError(f"Could not open {path.name}: {'; '.join(errors)}")


def _parse_text(text: str, filename: str, role: LayerRole):
    named = Path(filename)
    errors: list[str] = []
    if looks_like_excellon(named, role):
        try:
            return _open_excellon_text(text, filename)
        except Exception as exc:  # noqa: BLE001 — gerbonara raises mixed types
            errors.append(f"Excellon: {exc}")
        try:
            return GerberFile.from_string(text, filename=filename)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"Gerber: {exc}")
    else:
        try:
            return GerberFile.from_string(text, filename=filename)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"Gerber: {exc}")
        try:
            return _open_excellon_text(text, filename)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"Excellon: {exc}")
    raise GerberLoadError(f"Could not open {filename}: {'; '.join(errors)}")


@dataclass
class FilmLayer:
    path: Path
    role: LayerRole
    document: object
    source_bytes: bytes
    id: str = field(default_factory=_new_id)
    visible: bool = True
    invert: bool = False

    @property
    def name(self) -> str:
        return self.path.name

    def bounds_mm(self) -> Bounds:
        # The file is not edited after load. Walking every object on each
        # repaint is what made a dense board feel stuck while panning.
        cached = getattr(self, "_bounds_mm", None)
        if cached is None:
            cached = bounding_box_mm(self.document)
            self._bounds_mm = cached
        return cached


def load_layer(path: Path) -> FilmLayer:
    path = Path(path)
    if not path.is_file():
        raise GerberLoadError(f"File not found: {path}")
    # The copy is what a project file stores. A later save does not read this path again.
    data = path.read_bytes()
    # Parse the path, not only the copy, so a drill file can still see notes beside it.
    document = open_cam_file(path)
    role = guess_role(path)
    # Drill hits are clear by default so they read as holes on top of copper.
    # Uncheck Invert, or move the file under the copper, for solid black hits.
    return FilmLayer(
        path=path,
        role=role,
        document=document,
        source_bytes=data,
        invert=role is LayerRole.DRILL,
    )
