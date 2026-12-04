"""Confirm an export and write the files. Print stays on the window."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QLabel,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from pcb_film.export.export import ExportError, export_jpeg, export_pdf, export_png, export_svg
from pcb_film.export.export_plan import (
    EXPORT_EXTENSIONS,
    KIND_LABELS,
    ExportPlan,
    ExportSettings,
    export_file_names,
    one_file_name,
    sample_export_name,
)
from pcb_film.sheet.document import FilmDocument
from pcb_film.ui.export.export_dialog import ExportDialog, OutsideNameList


def run_export(parent: QWidget, document: FilmDocument, token: str, settings: ExportSettings) -> ExportSettings | None:
    """Write the files the dialog describes. None means the remembered settings stay as they were."""
    dialog = ExportDialog(document, token, settings, parent)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None

    settings = dialog.settings()
    plan = dialog.plan()
    if not plan.written and not plan.outside:
        QMessageBox.information(parent, "Export", "Nothing to export.")
        return None
    if plan.outside and not confirm_outside(parent, plan):
        return None

    paths = choose_export_paths(parent, token, settings, plan)
    if not paths:
        return None
    if not confirm_replace(parent, paths):
        return None

    try:
        write_export(document, settings, plan, paths)
    except (ExportError, OSError) as exc:
        QMessageBox.warning(parent, "Could not export", str(exc))
        return None

    return settings


def confirm_outside(parent: QWidget, plan: ExportPlan) -> bool:
    """Warn about stacks left off the sheet. False means write nothing."""
    box = QDialog(parent)
    box.setWindowTitle("Export")
    layout = QVBoxLayout(box)
    layout.addWidget(QLabel("These stacks are outside the paper and will be skipped."))
    layout.addWidget(OutsideNameList([stack.name for stack in plan.outside]))
    if not plan.written:
        layout.addWidget(QLabel("Nothing will be exported."))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        buttons.accepted.connect(box.accept)
        layout.addWidget(buttons)
        box.exec()
        return False

    buttons = QDialogButtonBox()
    buttons.addButton("Continue", QDialogButtonBox.ButtonRole.AcceptRole)
    buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(box.accept)
    buttons.rejected.connect(box.reject)
    layout.addWidget(buttons)
    return box.exec() == QDialog.DialogCode.Accepted


def choose_export_paths(parent: QWidget, token: str, settings: ExportSettings, plan: ExportPlan) -> list[Path]:
    extension = EXPORT_EXTENSIONS[settings.kind]
    if settings.per_stack and len(plan.written) >= 2:
        folder = QFileDialog.getExistingDirectory(parent, "Export stacks")
        if not folder:
            return []
        return [Path(folder) / name for name in export_file_names(token, plan.written, extension)]

    suggested = sample_export_name(token, plan.written, kind=settings.kind, per_stack=settings.per_stack)
    if not suggested:
        suggested = one_file_name(token, extension)
    label = KIND_LABELS[settings.kind]
    path, _selected = QFileDialog.getSaveFileName(
        parent,
        "Export",
        suggested,
        f"{label} (*{extension})",
        options=QFileDialog.Option.DontConfirmOverwrite,
    )
    if not path:
        return []
    chosen = Path(path)
    if chosen.suffix.lower() != extension:
        chosen = chosen.with_suffix(extension)
    return [chosen]


def confirm_replace(parent: QWidget, paths: list[Path]) -> bool:
    existing = [path for path in paths if path.exists()]
    if not existing:
        return True
    if len(existing) == 1:
        text = f"{existing[0].name} already exists. Replace it?"
    else:
        text = "Some of these files already exist. Replace them?"

    answer = QMessageBox.question(
        parent,
        "Export",
        text,
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return answer == QMessageBox.StandardButton.Yes


def write_export(document: FilmDocument, settings: ExportSettings, plan: ExportPlan, paths: list[Path]) -> None:
    if settings.per_stack:
        for stack, path in zip(plan.written, paths, strict=True):
            _write_one(document, settings, [stack], path, whole_paper=False)
        return
    _write_one(document, settings, list(plan.written), paths[0], whole_paper=settings.whole_paper)


def _write_one(document, settings: ExportSettings, stacks: list, path: Path, *, whole_paper: bool) -> None:
    if settings.kind == "pdf":
        export_pdf(document, path, stacks=stacks, whole_paper=whole_paper)
    elif settings.kind == "png":
        export_png(document, path, stacks=stacks, whole_paper=whole_paper, dpi=settings.dpi)
    elif settings.kind == "jpeg":
        export_jpeg(document, path, stacks=stacks, whole_paper=whole_paper, dpi=settings.dpi)
    elif settings.kind == "svg":
        export_svg(document, path, stacks=stacks, whole_paper=whole_paper)
    else:
        raise ExportError(f"Unknown export format {settings.kind}.")
