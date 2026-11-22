from pcb_film.sheet.page import (
    PAPER_PRESETS,
    FilmPage,
    PaperPreset,
    adopt_user_preset,
    length_from_display,
    length_to_display,
    match_user_preset,
    next_preset_name,
    preset_name_error,
)


def test_a4_portrait() -> None:
    page = FilmPage()
    assert page.size_mm() == PAPER_PRESETS["A4"]


def test_letter_landscape() -> None:
    page = FilmPage()
    page.landscape = True
    page.apply_preset("Letter")
    width, height = PAPER_PRESETS["Letter"]
    assert page.size_mm() == (height, width)


def test_a6_legal_and_tabloid() -> None:
    assert list(PAPER_PRESETS) == ["A6", "A5", "A4", "A3", "Letter", "Legal", "Tabloid"]
    assert PAPER_PRESETS["A6"] == (105.0, 148.0)
    assert PAPER_PRESETS["Legal"] == (215.9, 355.6)
    assert PAPER_PRESETS["Tabloid"] == (279.4, 431.8)
    page = FilmPage()
    page.landscape = True
    page.apply_preset("Tabloid")
    assert page.size_mm() == (431.8, 279.4)


def test_lengths_convert_between_mm_and_inches() -> None:
    assert length_to_display(25.4, "mm") == 25.4
    assert length_to_display(25.4, "in") == 1.0
    assert length_from_display(1.0, "in") == 25.4
    assert abs(length_from_display(length_to_display(215.9, "in"), "in") - 215.9) < 1e-9


def test_preset_names_and_rectangle_matching() -> None:
    assert preset_name_error("  ", []) == "Enter a name."
    assert preset_name_error("a4", []) == "That name is already used."
    assert preset_name_error("Mine", ["mine"]) == "That name is already used."
    assert preset_name_error("Mine", ["Mine"], ignore="Mine") is None
    assert next_preset_name(["Preset 1"]) == "Preset 2"

    wide = PaperPreset("a", "Wide", 300.0, 200.0)
    tall = PaperPreset("b", "Tall", 200.0, 300.0)
    again = PaperPreset("c", "Again", 200.0, 300.0)
    assert match_user_preset(200.0, 300.0, (wide, tall, again)) == ("Tall", False)
    assert match_user_preset(300.0, 200.0, (wide,)) == ("Wide", False)
    assert match_user_preset(300.0, 200.0, (tall,)) == ("Tall", True)
    assert match_user_preset(10.0, 10.0, (tall,)) is None

    page = FilmPage()
    page.set_custom(300.0, 200.0)
    page.landscape = True
    adopt_user_preset(page, (tall,))
    assert page.preset == "Tall"
    assert page.landscape is True
    assert page.size_mm() == (300.0, 200.0)


def test_custom_mm() -> None:
    page = FilmPage()
    page.set_custom(100.0, 80.0)
    assert page.preset == "Custom"
    assert page.size_mm() == (100.0, 80.0)
