"""The style block and the top-bar theme script."""

import re

from ui.theme import THEME_BAR_SCRIPT, clinic_css

MARKUP_INSIDE_SCRIPT = re.compile(r"<[/\w!]")  # what Streamlit's HTML cleaner treats as hidden markup


def script_text() -> str:
    return re.fullmatch(r"\s*<script>(.*)</script>\s*", THEME_BAR_SCRIPT, re.DOTALL).group(1)


def test_theme_script_holds_no_markup_so_streamlit_keeps_it():
    assert not MARKUP_INSIDE_SCRIPT.search(script_text())


def test_button_colour_comes_from_both_palettes():
    css = clinic_css()
    assert "light-dark(#C5BAFF, #535C91)" in css
