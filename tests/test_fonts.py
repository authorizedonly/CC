"""Font loading, glyph fallback and text-contrast guarantees.

The contrast tests exist because the previous palette shipped a label colour at
1.75:1 against the card background — unreadable by any standard. They now fail
the build if that regresses.
"""

import pytest
from PIL import Image, ImageDraw

from src.fonts import draw_text, font, has_glyph, measure, primary_is_bundled


def _lum(rgb):
    def ch(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    la, lb = _lum(a), _lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def test_bundled_inter_is_used():
    assert primary_is_bundled(), "assets/fonts/Inter-*.woff2 missing"


def test_all_text_colours_meet_wcag_aa():
    from src import calendar_renderer as r
    for bg_name, bg in (("bg", r.COL_BG), ("card", r.COL_CARD), ("panel", r.COL_PANEL)):
        for fg_name, fg in (
            ("TEXT", r.COL_TEXT), ("MUTED", r.COL_TEXT_MUTED),
            ("DIM", r.COL_TEXT_DIM), ("FAINT", r.COL_TEXT_FAINT),
            ("EMERALD", r.COL_EMERALD), ("CYAN", r.COL_CYAN),
            ("EMERALD_SOFT", r.COL_EMERALD_SOFT),
        ):
            ratio = contrast(fg, bg)
            assert ratio >= 4.5, f"{fg_name} on {bg_name} is {ratio:.2f}:1 (need 4.5)"


def test_arrow_falls_back_when_primary_lacks_glyph():
    base = font(40, "regular")
    # Inter latin has no arrow; the fallback must supply it either way.
    rendered = measure(ImageDraw.Draw(Image.new("RGB", (10, 10))), "→", 40, "regular")
    assert rendered > 0


def test_measure_matches_draw_advance():
    draw = ImageDraw.Draw(Image.new("RGB", (600, 200)))
    text = "Prev 3.1% → Est 3.2%"
    measured = measure(draw, text, 40, "regular")
    drawn = draw_text(draw, (10, 10), text, 40, "regular")
    assert measured == pytest.approx(drawn, rel=1e-6)


def test_mixed_run_keeps_a_shared_baseline():
    """A line with an arrow must not sit higher than one without it."""
    img = Image.new("L", (600, 90), 0)
    draw = ImageDraw.Draw(img)
    draw_text(draw, (10, 10), "Prev 3.1% — Est 3.2%", 40, "regular", (255,))
    plain = img.crop((0, 0, 600, 90))

    img2 = Image.new("L", (600, 90), 0)
    draw_text(ImageDraw.Draw(img2), (10, 10), "Prev 3.1% → Est 3.2%", 40, "regular", (255,))

    def first_ink_row(im):
        bbox = im.getbbox()
        return bbox[1] if bbox else None

    a, b = first_ink_row(plain), first_ink_row(img2)
    # allow 2px tolerance for the different glyph shapes at the start
    assert a is not None and b is not None and abs(a - b) <= 2


def test_renderer_works_without_bundled_fonts(monkeypatch):
    """Graceful degradation: no Inter -> DejaVu, still renders."""
    import src.fonts as f
    monkeypatch.setattr(f, "primary_is_bundled", lambda: False)
    draw = ImageDraw.Draw(Image.new("RGB", (200, 60)))
    assert draw_text(draw, (5, 5), "No event", 24, "regular") > 0


def test_caps_are_limited_to_weekday_and_ticker():
    """Sentence-case labels were a readability fix; guard against drift."""
    from src.calendar_renderer import _micro_label
    assert _micro_label("United States", "US") == "US"
    assert _micro_label("Euro Area", "EU") == "Euro area"
