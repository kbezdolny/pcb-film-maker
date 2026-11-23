"""Which stacks an export writes, and the file names it gives them.

The placed board is the test for the sheet. Crop marks, the frame, and the name
may hang off the paper and still belong in a content file.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from PySide6.QtCore import QRectF

from pcb_film.sheet.document import FilmDocument
from pcb_film.paint.render import drawing_bounds, stack_page_polygon
from pcb_film.sheet.stack import BoardStack

# A corner that lands on the sheet edge is on the sheet. The slack absorbs float noise.
_ON_SHEET_EPS_MM = 1e-4
_INVALID_NAME = re.compile(r"[\x00-\x1f\\/:*?\"<>|]")

EXPORT_KINDS = ("pdf", "png", "jpeg", "svg")
KIND_LABELS = {"pdf": "PDF", "png": "PNG", "jpeg": "JPEG", "svg": "SVG"}
EXPORT_EXTENSIONS = {"pdf": ".pdf", "png": ".png", "jpeg": ".jpg", "svg": ".svg"}
DPI_CHOICES = (300, 600, 1200)
DEFAULT_DPI = 600


@dataclass(frozen=True)
class ExportSettings:
    """Choices remembered for the rest of the session, after a successful export."""

    kind: str = "pdf"
    whole_paper: bool = True
    per_stack: bool = False
    dpi: int = DEFAULT_DPI


@dataclass(frozen=True)
class ExportPlan:
    """Stacks that will be written, and stacks skipped because they leave the sheet."""

    written: tuple[BoardStack, ...]
    outside: tuple[BoardStack, ...]


def whole_paper_default(kind: str) -> bool:
    """PDF, PNG, and JPEG start as the sheet. SVG starts as the drawing."""
    return kind != "svg"


def settings_after_format(current: ExportSettings, kind: str) -> ExportSettings:
    """Changing the format applies that format's whole-paper default, unless a split forces it off."""
    whole = False if current.per_stack else whole_paper_default(kind)
    return ExportSettings(kind, whole, current.per_stack, current.dpi)


def settings_after_per_stack(current: ExportSettings, per_stack: bool) -> ExportSettings:
    """One file per stack is the drawing. Turning the split off returns the format's default."""
    if per_stack:
        return ExportSettings(current.kind, False, True, current.dpi)
    return ExportSettings(current.kind, whole_paper_default(current.kind), False, current.dpi)


def stack_has_drawing(stack: BoardStack) -> bool:
    width, height = stack.size_mm()
    return width > 0.0 and height > 0.0


def stack_is_on_sheet(stack: BoardStack, width_mm: float, height_mm: float) -> bool:
    """True when every corner of the placed board lies on the sheet, edge included."""
    for point in stack_page_polygon(stack):
        x, y = point.x(), point.y()
        if x < -_ON_SHEET_EPS_MM or y < -_ON_SHEET_EPS_MM:
            return False
        if x > width_mm + _ON_SHEET_EPS_MM or y > height_mm + _ON_SHEET_EPS_MM:
            return False
    return True


def plan_export(document: FilmDocument, *, use_selection: bool = True) -> ExportPlan:
    """Selected stacks, or every stack when nothing is selected. Hidden and empty ones drop out.

    ``use_selection=False`` ignores the selection and takes every stack. The file writers use that
    when a caller does not pass a stack list.
    """
    if use_selection and document.selected_stack_ids:
        candidates = document.selected_stacks()
    else:
        candidates = list(document.stacks)
    width_mm, height_mm = document.page.size_mm()
    written: list[BoardStack] = []
    outside: list[BoardStack] = []
    for stack in candidates:
        if not stack.visible or not stack_has_drawing(stack):
            continue
        if stack_is_on_sheet(stack, width_mm, height_mm):
            written.append(stack)
        else:
            outside.append(stack)
    return ExportPlan(tuple(written), tuple(outside))


def content_bounds(stacks: Sequence[BoardStack]) -> QRectF:
    """Page bounds of the drawings that will be written. A skipped stack leaves its gap behind."""
    return drawing_bounds(stacks)


def sanitize_stack_name(name: str) -> str:
    """A stack name that can be a file name. Spaces stay. A blank result becomes ``stack``."""
    cleaned = _INVALID_NAME.sub("-", name).rstrip(" .")
    return cleaned or "stack"


def export_file_names(project: str, stacks: Sequence[BoardStack], extension: str) -> list[str]:
    """``{project}_{stack}.ext`` in sheet order. A repeated name gets ``-2``, then ``-3``."""
    used: set[str] = set()
    names: list[str] = []
    for stack in stacks:
        base = f"{project}_{sanitize_stack_name(stack.name)}"
        names.append(_unique_name(base, extension, used))
    return names


def one_file_name(project: str, extension: str) -> str:
    return f"{project}{extension}"


@dataclass(frozen=True)
class ExportScene:
    """The left pane of the export dialog: one file, fitted, plus preview-only warnings.

    ``red`` is stacks that miss the sheet during a whole-paper export. They are drawn
    in the pane and are not part of the file. ``fit`` includes them so a board that
    sits off the paper stays on screen. A drawing page leaves ``red`` empty.
    """

    stacks: tuple[BoardStack, ...]
    bounds: QRectF
    include_paper: bool
    checkerboard: bool
    red: tuple[BoardStack, ...]
    fit: QRectF
    show_pager: bool
    index: int
    count: int
    file_name: str


def _clamp_index(index: int, count: int) -> int:
    if count <= 0:
        return 0
    return max(0, min(index, count - 1))


def _union_rect(base: QRectF, extra: QRectF) -> QRectF:
    if extra.isEmpty():
        return base
    if base.isEmpty():
        return extra
    return base.united(extra)


def export_scene(
    document: FilmDocument,
    plan: ExportPlan,
    settings: ExportSettings,
    project: str,
    index: int,
) -> ExportScene:
    """The file the current choices would write, and the red outlines for a whole-paper miss.

    One file per stack is always the drawing, one stack at a time. The pager appears
    only when that split writes two or more files. DPI is not part of the picture.
    """
    written = plan.written
    count = len(written)
    if count == 0:
        return ExportScene((), QRectF(), False, False, (), QRectF(), False, 0, 0, "")

    extension = EXPORT_EXTENSIONS[settings.kind]
    if settings.per_stack:
        page = _clamp_index(index, count)
        stacks = (written[page],)
        bounds = content_bounds(stacks)
        include_paper = False
        red: tuple[BoardStack, ...] = ()
        show_pager = count >= 2
        file_name = export_file_names(project, written, extension)[page]
    else:
        page = 0
        stacks = written
        show_pager = False
        file_name = one_file_name(project, extension)
        if settings.whole_paper:
            width_mm, height_mm = document.page.size_mm()
            bounds = QRectF(0.0, 0.0, width_mm, height_mm)
            include_paper = True
            red = plan.outside
        else:
            bounds = content_bounds(stacks)
            include_paper = False
            red = ()

    fit = QRectF(bounds)
    for stack in red:
        fit = _union_rect(fit, stack_page_polygon(stack).boundingRect())
    checkerboard = not include_paper and settings.kind in ("png", "svg")
    return ExportScene(
        stacks,
        bounds,
        include_paper,
        checkerboard,
        red,
        fit,
        show_pager,
        page,
        count,
        file_name,
    )


def sample_export_name(project: str, stacks: Sequence[BoardStack], *, kind: str, per_stack: bool) -> str:
    """The first file that would be written. Empty when nothing will be written."""
    if not stacks:
        return ""
    extension = EXPORT_EXTENSIONS[kind]
    if per_stack:
        return export_file_names(project, stacks[:1], extension)[0]
    return one_file_name(project, extension)


def stacks_label(plan: ExportPlan, *, had_selection: bool) -> str:
    count = len(plan.written)
    if count == 0:
        return "Nothing to export"
    if not had_selection and not plan.outside:
        return "All visible stacks"
    if had_selection:
        return "1 selected" if count == 1 else f"{count} selected"
    return "1 stack" if count == 1 else f"{count} stacks"


def _unique_name(base: str, extension: str, used: set[str]) -> str:
    candidate = f"{base}{extension}"
    if candidate not in used:
        used.add(candidate)
        return candidate
    number = 2
    while True:
        candidate = f"{base}-{number}{extension}"
        if candidate not in used:
            used.add(candidate)
            return candidate
        number += 1
