"""PCB Film project file.

A ``.pcbf`` file is a header, a UTF-8 JSON sheet, then the original Gerber and
drill bytes in sheet order. The header is little-endian: 4 bytes ``PCBF``,
uint16 version, uint32 JSON length. This module reads version 1 only.
"""

from __future__ import annotations

import json
import math
import os
import re
import struct
import tempfile
from dataclasses import dataclass
from pathlib import Path

from pcb_film.sheet.document import FilmDocument
from pcb_film.io.gerber_load import FilmLayer, GerberLoadError, open_cam_bytes
from pcb_film.sheet.page import PAPER_PRESETS, FilmPage
from pcb_film.io.roles import LayerRole
from pcb_film.sheet.stack import FRAME_OUTLINE, FRAME_RECTANGLE, BoardStack

_MAGIC = b"PCBF"
_VERSION = 1
_HEADER = struct.Struct("<4sHI")
_STACK_NUMBER = re.compile(r"Stack (\d+)")
_FILE_NAME = re.compile(r"[^\\/]+")

_ROOT_KEYS = frozenset({"page", "stacks"})
_PAGE_KEYS = frozenset({"preset", "width_mm", "height_mm", "landscape"})
_STACK_KEYS = frozenset(
    {
        "name",
        "x_mm",
        "y_mm",
        "rotation_deg",
        "mirror",
        "show_name",
        "show_frame",
        "frame_width_mm",
        "show_crop_marks",
        "visible",
        "layers",
    }
)
_STACK_KEYS_OUTLINE = _STACK_KEYS | {"frame_shape"}
_LAYER_KEYS = frozenset({"name", "role", "visible", "invert", "bytes"})
_PRESETS = frozenset({*PAPER_PRESETS, "Custom"})
_ROLES = {role.value: role for role in LayerRole}


class ProjectFileError(Exception):
    """The file cannot be read as a PCB Film project."""


@dataclass(frozen=True)
class LoadedProject:
    page: FilmPage
    stacks: list[BoardStack]
    stack_serial: int


@dataclass(frozen=True)
class _LayerSpec:
    name: str
    role: LayerRole
    visible: bool
    invert: bool


@dataclass(frozen=True)
class _StackSpec:
    name: str
    x_mm: float
    y_mm: float
    rotation_deg: float
    mirror: bool
    show_name: bool
    show_frame: bool
    frame_width_mm: float
    show_crop_marks: bool
    visible: bool
    frame_shape: str
    pinned: bool
    layers: tuple[_LayerSpec, ...]


def save_project(path: Path, document: FilmDocument) -> None:
    """Write the sheet to ``path``, replacing it only after the bytes are on disk."""
    path = Path(path)
    payload = _encode(document)
    directory = path.parent
    descriptor, raw = tempfile.mkstemp(prefix=".pcbf-", suffix=".tmp", dir=directory)
    temporary = Path(raw)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def load_project(path: Path) -> LoadedProject:
    path = Path(path)
    if not path.is_file():
        raise ProjectFileError(f"File not found: {path}")
    data = path.read_bytes()
    if len(data) < _HEADER.size:
        raise ProjectFileError("This project file is incomplete.")
    magic, version, json_length = _HEADER.unpack_from(data)
    if magic != _MAGIC:
        raise ProjectFileError("This file is not a PCB Film project.")
    if version != _VERSION:
        raise ProjectFileError(f"This file uses format version {version}, which this app cannot open.")
    json_end = _HEADER.size + json_length
    if json_end > len(data):
        raise ProjectFileError("This project file is incomplete.")
    try:
        payload = json.loads(data[_HEADER.size : json_end].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ProjectFileError("This project file is damaged.") from None
    page, specs, lengths = _read_payload(payload)
    blobs = _take_blobs(data[json_end:], lengths)
    stacks = _build_stacks(specs, blobs)
    return LoadedProject(page=page, stacks=stacks, stack_serial=_next_serial(stacks))


def _encode(document: FilmDocument) -> bytes:
    blobs: list[bytes] = []
    stacks: list[dict[str, object]] = []
    for stack in document.stacks:
        layers: list[dict[str, object]] = []
        for layer in stack.layers:
            name = layer.path.name
            if not name:
                raise ProjectFileError("A layer is missing its file name.")
            blob = layer.source_bytes
            blobs.append(blob)
            layers.append(
                {
                    "name": name,
                    "role": layer.role.value,
                    "visible": layer.visible,
                    "invert": layer.invert,
                    "bytes": len(blob),
                }
            )
        if stack.name == "":
            raise ProjectFileError("A stack is missing its name.")
        stacks.append(
            {
                "name": stack.name,
                "x_mm": stack.x_mm,
                "y_mm": stack.y_mm,
                "rotation_deg": stack.rotation_deg,
                "mirror": stack.mirror,
                "show_name": stack.show_name,
                "show_frame": stack.show_frame,
                "frame_width_mm": stack.frame_width_mm,
                "show_crop_marks": stack.show_crop_marks,
                "visible": stack.visible,
                "layers": layers,
            }
        )
        # A rectangle keeps today's keys, so an older build still opens the file.
        # Outline is the one new field. An older build refuses a file that has it.
        if stack.frame_shape == FRAME_OUTLINE:
            stacks[-1]["frame_shape"] = FRAME_OUTLINE
        # Same rule for the pin. An unpinned stack omits the key.
        if stack.pinned:
            stacks[-1]["pinned"] = True
    page = document.page
    # A user preset is this app's name for the rectangle. The file keeps Custom so an
    # older build, which only knows the built-in names, still opens at the same size.
    known = page.preset in _PRESETS
    encoded = json.dumps(
        {
            "page": {
                "preset": page.preset if known else "Custom",
                "width_mm": page.width_mm,
                "height_mm": page.height_mm,
                "landscape": page.landscape if known else False,
            },
            "stacks": stacks,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    return _HEADER.pack(_MAGIC, _VERSION, len(encoded)) + encoded + b"".join(blobs)


def _read_payload(payload: object) -> tuple[FilmPage, tuple[_StackSpec, ...], list[int]]:
    root = _object(payload, _ROOT_KEYS)
    raw_page = _object(root["page"], _PAGE_KEYS)
    preset = _text(raw_page["preset"])
    if preset not in _PRESETS:
        raise ProjectFileError("This project file is damaged.")
    width = _millimetres(raw_page["width_mm"])
    height = _millimetres(raw_page["height_mm"])
    page = FilmPage()
    # Assign the stored sides. apply_preset would swap a landscape sheet a second time.
    page.preset = preset
    page.width_mm = width
    page.height_mm = height
    page.landscape = _flag(raw_page["landscape"])
    if not isinstance(root["stacks"], list):
        raise ProjectFileError("This project file is damaged.")
    specs: list[_StackSpec] = []
    lengths: list[int] = []
    for item in root["stacks"]:
        raw, frame_shape, pinned = _stack_dict(item)
        layers: list[_LayerSpec] = []
        if not isinstance(raw["layers"], list):
            raise ProjectFileError("This project file is damaged.")
        for raw_layer in raw["layers"]:
            layer = _object(raw_layer, _LAYER_KEYS)
            name = _file_name(layer["name"])
            role_name = _text(layer["role"])
            role = _ROLES.get(role_name)
            if role is None:
                raise ProjectFileError(f"{name} has an unknown role.")
            length = _byte_length(layer["bytes"])
            layers.append(_LayerSpec(name, role, _flag(layer["visible"]), _flag(layer["invert"])))
            lengths.append(length)
        specs.append(
            _StackSpec(
                name=_text(raw["name"]),
                x_mm=_number(raw["x_mm"]),
                y_mm=_number(raw["y_mm"]),
                rotation_deg=_number(raw["rotation_deg"]),
                mirror=_flag(raw["mirror"]),
                show_name=_flag(raw["show_name"]),
                show_frame=_flag(raw["show_frame"]),
                frame_width_mm=_number(raw["frame_width_mm"]),
                show_crop_marks=_flag(raw["show_crop_marks"]),
                visible=_flag(raw["visible"]),
                frame_shape=frame_shape,
                pinned=pinned,
                layers=tuple(layers),
            )
        )
    return page, tuple(specs), lengths


def _take_blobs(rest: bytes, lengths: list[int]) -> list[bytes]:
    blobs: list[bytes] = []
    cursor = 0
    for length in lengths:
        end = cursor + length
        if end > len(rest):
            raise ProjectFileError("This project file is incomplete.")
        blobs.append(rest[cursor:end])
        cursor = end
    if cursor != len(rest):
        raise ProjectFileError("This project file is damaged.")
    return blobs


def _build_stacks(specs: tuple[_StackSpec, ...], blobs: list[bytes]) -> list[BoardStack]:
    cursor = 0
    stacks: list[BoardStack] = []
    for spec in specs:
        layers: list[FilmLayer] = []
        for layer in spec.layers:
            blob = blobs[cursor]
            cursor += 1
            try:
                parsed = open_cam_bytes(layer.name, blob)
            except GerberLoadError as exc:
                raise ProjectFileError(f"{layer.name}: {exc}") from None
            layers.append(
                FilmLayer(
                    path=Path(layer.name),
                    role=layer.role,
                    document=parsed,
                    source_bytes=blob,
                    visible=layer.visible,
                    invert=layer.invert,
                )
            )
        stacks.append(
            BoardStack(
                name=spec.name,
                layers=layers,
                x_mm=spec.x_mm,
                y_mm=spec.y_mm,
                rotation_deg=spec.rotation_deg,
                mirror=spec.mirror,
                show_name=spec.show_name,
                show_frame=spec.show_frame,
                frame_width_mm=spec.frame_width_mm,
                show_crop_marks=spec.show_crop_marks,
                visible=spec.visible,
                frame_shape=spec.frame_shape,
                pinned=spec.pinned,
            )
        )
    return stacks


def _next_serial(stacks: list[BoardStack]) -> int:
    highest = 0
    for stack in stacks:
        match = _STACK_NUMBER.fullmatch(stack.name)
        if match is not None:
            highest = max(highest, int(match.group(1)))
    return highest + 1


def _stack_dict(value: object) -> tuple[dict, str, bool]:
    if not isinstance(value, dict):
        raise ProjectFileError("This project file is damaged.")
    keys = set(value)
    # The pin is written only when it is on, the same way an outline frame is.
    pinned = False
    if "pinned" in keys:
        if value.get("pinned") is not True:
            raise ProjectFileError("This project file is damaged.")
        pinned = True
        keys.remove("pinned")
    if keys == _STACK_KEYS:
        return value, FRAME_RECTANGLE, pinned
    if keys != _STACK_KEYS_OUTLINE or value.get("frame_shape") != FRAME_OUTLINE:
        raise ProjectFileError("This project file is damaged.")
    return value, FRAME_OUTLINE, pinned


def _object(value: object, keys: frozenset[str]) -> dict:
    if not isinstance(value, dict) or set(value) != keys:
        raise ProjectFileError("This project file is damaged.")
    return value


def _text(value: object) -> str:
    if not isinstance(value, str) or value == "":
        raise ProjectFileError("This project file is damaged.")
    return value


def _file_name(value: object) -> str:
    name = _text(value)
    if _FILE_NAME.fullmatch(name) is None or name in {".", ".."}:
        raise ProjectFileError("This project file is damaged.")
    return name


def _flag(value: object) -> bool:
    if not isinstance(value, bool):
        raise ProjectFileError("This project file is damaged.")
    return value


def _number(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ProjectFileError("This project file is damaged.")
    number = float(value)
    if not math.isfinite(number):
        raise ProjectFileError("This project file is damaged.")
    return number


def _millimetres(value: object) -> float:
    number = _number(value)
    if number <= 0:
        raise ProjectFileError("The paper size in this project is not usable.")
    return number


def _byte_length(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ProjectFileError("This project file is damaged.")
    return value
