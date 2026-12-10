from __future__ import annotations

import re
from enum import Enum
from pathlib import Path


class LayerRole(Enum):
    COPPER_FRONT = "F.Cu"
    COPPER_BACK = "B.Cu"
    MASK_FRONT = "F.Mask"
    MASK_BACK = "B.Mask"
    SILK_FRONT = "F.SilkS"
    SILK_BACK = "B.SilkS"
    PASTE_FRONT = "F.Paste"
    PASTE_BACK = "B.Paste"
    EDGE_CUTS = "Edge.Cuts"
    DRILL = "Drill"
    UNKNOWN = "Unknown"


_RULES: tuple[tuple[re.Pattern[str], LayerRole], ...] = (
    # `.gko` is the outline suffix. `-gko` still matches a hyphenated stem.
    # `gm1` is only that layer: `gm10` and the rest are other mechanical files.
    (re.compile(r"edge.?cuts|outline|profile|[.-]gko|gm1(?!\d)", re.I), LayerRole.EDGE_CUTS),
    (re.compile(r"f[._-]?cu|top[-_.]?cu|\.gtl$|topcopper", re.I), LayerRole.COPPER_FRONT),
    (re.compile(r"b[._-]?cu|bottom[-_.]?cu|\.gbl$", re.I), LayerRole.COPPER_BACK),
    (re.compile(r"f[._-]?mask|\.gts$|top[-_.]?mask", re.I), LayerRole.MASK_FRONT),
    (re.compile(r"b[._-]?mask|\.gbs$", re.I), LayerRole.MASK_BACK),
    (re.compile(r"f[._-]?silk|\.gto$", re.I), LayerRole.SILK_FRONT),
    (re.compile(r"b[._-]?silk|\.gbo$", re.I), LayerRole.SILK_BACK),
    (re.compile(r"f[._-]?paste|\.gtp$", re.I), LayerRole.PASTE_FRONT),
    (re.compile(r"b[._-]?paste|\.gbp$", re.I), LayerRole.PASTE_BACK),
    (re.compile(r"\.drl$|\.xln$|\.exc$|drill|npth|plated", re.I), LayerRole.DRILL),
)

_EXCELLON_SUFFIXES = {".drl", ".xln", ".exc"}


def guess_role(path: Path) -> LayerRole:
    name = path.name
    for pattern, role in _RULES:
        if pattern.search(name):
            return role
    return LayerRole.UNKNOWN


def looks_like_excellon(path: Path, role: LayerRole | None = None) -> bool:
    suffix = path.suffix.lower()
    if suffix in _EXCELLON_SUFFIXES:
        return True
    resolved = role if role is not None else guess_role(path)
    return resolved is LayerRole.DRILL
