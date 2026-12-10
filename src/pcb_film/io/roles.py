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


# Board_Top.gbr and board.top.gbr are copper. A name that already says mask, silk,
# paste, or another layer is left for that rule. Each lookbehind is fixed width.
_NOT_OTHER = (
    r"(?<!mask)(?<!silk)(?<!paste)(?<!cream)"
    r"(?<!screen)(?<!legend)"
    r"(?<!overlay)(?<!stencil)"
)
# .gbr and .ger carry no layer of their own. .gts and the other layer suffixes do.
_PLAIN = r"(?:\.(?:gbr|ger|pho|art))?$"
_SIDE_FRONT = rf"(?:^|{_NOT_OTHER}[._-])top{_PLAIN}"
_SIDE_BACK = rf"(?:^|{_NOT_OTHER}[._-])bottom{_PLAIN}"

_RULES: tuple[tuple[re.Pattern[str], LayerRole], ...] = (
    (re.compile(r"edge.?cuts|outline|profile|[.-]gko|gm1(?!\d)|\.gml$|\.dim$|\.mil$", re.I), LayerRole.EDGE_CUTS),
    (
        re.compile(
            rf"f[._-]?cu|top[-_.]?cu|top[-_.]?copper|copper[_-]top|toplayer|\.gtl$|\.cmp$|{_SIDE_FRONT}",
            re.I,
        ),
        LayerRole.COPPER_FRONT,
    ),
    (
        re.compile(
            rf"b[._-]?cu|bottom[-_.]?cu|bottom[-_.]?copper|copper[_-]bottom|bottomlayer|\.gbl$|\.sol$|\.sld$|{_SIDE_BACK}",
            re.I,
        ),
        LayerRole.COPPER_BACK,
    ),
    (re.compile(r"f[._-]?mask|top[-_.]?mask|topsoldermask|mask[_-]top|\.gts$|\.stc$", re.I), LayerRole.MASK_FRONT),
    (
        re.compile(r"b[._-]?mask|bottom[-_.]?mask|bottomsoldermask|mask[_-]bottom|\.gbs$|\.sts$", re.I),
        LayerRole.MASK_BACK,
    ),
    (re.compile(r"f[._-]?silk|top[-_.]?silk|silkscreen[_-]top|\.gto$|\.plc$", re.I), LayerRole.SILK_FRONT),
    (re.compile(r"b[._-]?silk|bottom[-_.]?silk|silkscreen[_-]bottom|\.gbo$|\.pls$", re.I), LayerRole.SILK_BACK),
    (re.compile(r"f[._-]?paste|top[-_.]?paste|paste[_-]top|tcream|\.gtp$|\.crc$", re.I), LayerRole.PASTE_FRONT),
    (re.compile(r"b[._-]?paste|bottom[-_.]?paste|paste[_-]bottom|bcream|\.gbp$|\.crs$", re.I), LayerRole.PASTE_BACK),
    (re.compile(r"\.drl$|\.xln$|\.exc$|drill|npth|(?<![a-z])pth(?![a-z])|plated", re.I), LayerRole.DRILL),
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
