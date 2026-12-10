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


def test_other_cad_names() -> None:
    assert guess_role(Path("top_copper.gbr")) is LayerRole.COPPER_FRONT
    assert guess_role(Path("bottom_copper.gbr")) is LayerRole.COPPER_BACK
    assert guess_role(Path("Board_Top.gbr")) is LayerRole.COPPER_FRONT
    assert guess_role(Path("Board_Bottom.gbr")) is LayerRole.COPPER_BACK
    assert guess_role(Path("board.top.gbr")) is LayerRole.COPPER_FRONT
    assert guess_role(Path("board.bottom.gbr")) is LayerRole.COPPER_BACK
    assert guess_role(Path("Gerber_TopLayer.gbr")) is LayerRole.COPPER_FRONT
    assert guess_role(Path("Gerber_BottomLayer.gbr")) is LayerRole.COPPER_BACK
    assert guess_role(Path("Gerber_TopSolderMaskLayer.gbr")) is LayerRole.MASK_FRONT
    assert guess_role(Path("Gerber_BottomSolderMaskLayer.gbr")) is LayerRole.MASK_BACK
    assert guess_role(Path("board.toplayer.ger")) is LayerRole.COPPER_FRONT
    assert guess_role(Path("board.bottomlayer.ger")) is LayerRole.COPPER_BACK
    assert guess_role(Path("board.topsoldermask.ger")) is LayerRole.MASK_FRONT
    assert guess_role(Path("board.bottomsoldermask.ger")) is LayerRole.MASK_BACK
    assert guess_role(Path("board.tcream.ger")) is LayerRole.PASTE_FRONT
    assert guess_role(Path("board.bcream.ger")) is LayerRole.PASTE_BACK
    assert guess_role(Path("board.cmp")) is LayerRole.COPPER_FRONT
    assert guess_role(Path("board.sol")) is LayerRole.COPPER_BACK
    assert guess_role(Path("board.sld")) is LayerRole.COPPER_BACK
    assert guess_role(Path("board.stc")) is LayerRole.MASK_FRONT
    assert guess_role(Path("board.sts")) is LayerRole.MASK_BACK
    assert guess_role(Path("board.plc")) is LayerRole.SILK_FRONT
    assert guess_role(Path("board.pls")) is LayerRole.SILK_BACK
    assert guess_role(Path("board.crc")) is LayerRole.PASTE_FRONT
    assert guess_role(Path("board.crs")) is LayerRole.PASTE_BACK
    assert guess_role(Path("board.gml")) is LayerRole.EDGE_CUTS
    assert guess_role(Path("board.dim")) is LayerRole.EDGE_CUTS
    assert guess_role(Path("board.mil")) is LayerRole.EDGE_CUTS
    assert guess_role(Path("board-PTH.txt")) is LayerRole.DRILL
    assert looks_like_excellon(Path("board-PTH.txt"))
    assert guess_role(Path("board-NPTH.txt")) is LayerRole.DRILL
    assert guess_role(Path("board.txt")) is LayerRole.UNKNOWN
    assert not looks_like_excellon(Path("board.txt"))
    assert guess_role(Path("board-In1_Cu.gbr")) is LayerRole.UNKNOWN
    assert guess_role(Path("board-F_Fab.gbr")) is LayerRole.UNKNOWN
    assert guess_role(Path("legend_top.gbr")) is LayerRole.UNKNOWN
    assert guess_role(Path("Gerber_DocumentLayer.GDL")) is LayerRole.UNKNOWN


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
