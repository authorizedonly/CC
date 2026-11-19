"""Every colour the card emits must be readable on both Discord themes.

This is arithmetic, not taste. Discord renders the 16 basic ANSI colours with
fixed RGB values, and the two themes are nearly opposite in luminance, so a
palette that looks fine to one group of readers can be invisible to the other.
The module under test is `src/ansi.py`; the numbers below are Discord's own.
"""

import re

import pytest

from src.ansi import (BOLD, CATEGORY_COLOR, DIM, FAINT, TIER_COLOR,
                      UNLOCK_ACCENT)

# Discord's ANSI palette (rgb as rendered), measured on the two theme
# backgrounds. Source: Discord client values, rounded.
ANSI_RGB = {
    30: (78, 80, 88), 31: (226, 96, 88), 32: (87, 197, 119),
    33: (233, 200, 100), 34: (108, 143, 231), 35: (197, 120, 221),
    36: (93, 199, 204), 37: (198, 204, 210),
}
BRIGHT_RGB = {
    30: (130, 133, 140), 31: (255, 128, 120), 32: (120, 235, 150),
    33: (255, 232, 130), 34: (140, 175, 255), 35: (230, 155, 250),
    36: (125, 235, 240), 37: (255, 255, 255),
}
BG_LIGHT = (255, 255, 255)   # Discord light theme message background
BG_DARK = (49, 51, 56)       # Discord dark theme message background
MIN_RATIO = 3.0              # WCAG AA for large/bold text; the card is chunky


def _channel(v: float) -> float:
    v /= 255
    return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4


def luminance(rgb) -> float:
    r, g, b = (_channel(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b) -> float:
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def colours_of(escape: str):
    """(fg_rgb) for an SGR sequence, or None when it sets no foreground."""
    m = re.match(r"\x1b\[([0-9;]*)m$", escape)
    if not m:
        return None
    codes = [int(c) for c in m.group(1).split(";") if c != ""] or [0]
    bold = 1 in codes
    fg = next((c for c in codes if 30 <= c <= 37), None)
    if fg is None:
        return None
    table = BRIGHT_RGB if bold else ANSI_RGB
    return table[fg]


def test_no_palette_colour_is_invisible_on_either_theme():
    """Red and blue are the only ANSI hues that clear 3:1 on white AND dark."""
    seen = []
    for name, escape in {**CATEGORY_COLOR, **TIER_COLOR,
                         "UNLOCK_ACCENT": UNLOCK_ACCENT,
                         "DIM": DIM, "FAINT": FAINT, "BOLD": BOLD}.items():
        rgb = colours_of(escape)
        if rgb is None:
            continue          # inherits the theme's text colour: always safe
        seen.append(name)
        on_light = contrast(rgb, BG_LIGHT)
        on_dark = contrast(rgb, BG_DARK)
        assert on_light >= MIN_RATIO, (
            f"{name} {escape!r} is {on_light:.2f}:1 on the light theme")
        assert on_dark >= MIN_RATIO, (
            f"{name} {escape!r} is {on_dark:.2f}:1 on the dark theme")
    assert seen, "no coloured entries found — the palette silently emptied"


def test_muted_roles_set_no_colour():
    """White and light grey are the two values that vanish on a light theme."""
    for name, escape in (("DIM", DIM), ("FAINT", FAINT), ("BOLD", BOLD)):
        assert colours_of(escape) is None, (
            f"{name} sets a foreground colour; it will be invisible on one theme")


def test_white_is_rejected_as_a_text_colour():
    """Guard the specific regression: ESC[1;37m (white) on a white theme."""
    assert contrast(ANSI_RGB[37], BG_LIGHT) < MIN_RATIO
    assert contrast(BRIGHT_RGB[37], BG_LIGHT) < MIN_RATIO


@pytest.mark.parametrize("category", sorted(CATEGORY_COLOR))
def test_every_category_is_distinguishable_without_colour(category):
    """Colour is decoration; the bracketed label is the actual signal."""
    from src.ansi import CATEGORY_LABEL

    assert CATEGORY_LABEL[category].strip()
