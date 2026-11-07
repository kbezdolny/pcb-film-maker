from pcb_film.page import FilmPage, PAPER_PRESETS


def test_a4_portrait() -> None:
    page = FilmPage()
    assert page.size_mm() == PAPER_PRESETS["A4"]


def test_letter_landscape() -> None:
    page = FilmPage()
    page.landscape = True
    page.apply_preset("Letter")
    width, height = PAPER_PRESETS["Letter"]
    assert page.size_mm() == (height, width)


def test_custom_mm() -> None:
    page = FilmPage()
    page.set_custom(100.0, 80.0)
    assert page.preset == "Custom"
    assert page.size_mm() == (100.0, 80.0)
