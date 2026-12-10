from pathlib import Path

from pcb_film.io.roles import LayerRole, guess_role, looks_like_excellon


def test_guess_kicad_names() -> None:
    assert guess_role(Path("board-F_Cu.gbr")) is LayerRole.COPPER_FRONT
    assert guess_role(Path("board-B_Cu.gbr")) is LayerRole.COPPER_BACK
    assert guess_role(Path("board-F_Mask.gbr")) is LayerRole.MASK_FRONT
    assert guess_role(Path("board-F_SilkS.gbr")) is LayerRole.SILK_FRONT
    assert guess_role(Path("board-Edge_Cuts.gbr")) is LayerRole.EDGE_CUTS
    assert guess_role(Path("board.drl")) is LayerRole.DRILL
    assert guess_role(Path("mystery.gbr")) is LayerRole.UNKNOWN


def test_eagle_layer_first_names() -> None:
    assert guess_role(Path("copper_top.gbr")) is LayerRole.COPPER_FRONT
    assert guess_role(Path("copper_bottom.gbr")) is LayerRole.COPPER_BACK
    assert guess_role(Path("silkscreen_top.gbr")) is LayerRole.SILK_FRONT
    assert guess_role(Path("silkscreen_bottom.gbr")) is LayerRole.SILK_BACK
    assert guess_role(Path("soldermask_top.gbr")) is LayerRole.MASK_FRONT
    assert guess_role(Path("soldermask_bottom.gbr")) is LayerRole.MASK_BACK
    assert guess_role(Path("solderpaste_top.gbr")) is LayerRole.PASTE_FRONT
    assert guess_role(Path("solderpaste_bottom.gbr")) is LayerRole.PASTE_BACK
    assert guess_role(Path("profile.gbr")) is LayerRole.EDGE_CUTS


def test_legacy_extensions() -> None:
    assert guess_role(Path("top.gtl")) is LayerRole.COPPER_FRONT
    assert guess_role(Path("bottom.gbl")) is LayerRole.COPPER_BACK
    assert guess_role(Path("top.gts")) is LayerRole.MASK_FRONT
    assert guess_role(Path("bottom.gbs")) is LayerRole.MASK_BACK
    assert guess_role(Path("top.gto")) is LayerRole.SILK_FRONT
    assert guess_role(Path("bottom.gbo")) is LayerRole.SILK_BACK
    assert guess_role(Path("top.gtp")) is LayerRole.PASTE_FRONT
    assert guess_role(Path("bottom.gbp")) is LayerRole.PASTE_BACK
    assert guess_role(Path("board.gko")) is LayerRole.EDGE_CUTS
    assert guess_role(Path("Board.GKO")) is LayerRole.EDGE_CUTS
    assert guess_role(Path("board-gko.gbr")) is LayerRole.EDGE_CUTS
    assert guess_role(Path("board.gm1")) is LayerRole.EDGE_CUTS
    assert guess_role(Path("board.gm10")) is LayerRole.UNKNOWN
    assert guess_role(Path("board.gm13")) is LayerRole.UNKNOWN
    assert guess_role(Path("board.drl")) is LayerRole.DRILL
    assert guess_role(Path("board.xln")) is LayerRole.DRILL
    assert guess_role(Path("board.exc")) is LayerRole.DRILL
    assert guess_role(Path("board-PTH.exc")) is LayerRole.DRILL
    assert guess_role(Path("board-NPTH.exc")) is LayerRole.DRILL
    assert looks_like_excellon(Path("holes.drl"))
    assert looks_like_excellon(Path("holes.exc"))
    assert looks_like_excellon(Path("holes.xln"))
