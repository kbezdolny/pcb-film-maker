from pcb_film.page import FilmPage, PAPER_PRESETS, length_from_display, length_to_display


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


def test_custom_mm() -> None:
    page = FilmPage()
    page.set_custom(100.0, 80.0)
    assert page.preset == "Custom"
    assert page.size_mm() == (100.0, 80.0)
