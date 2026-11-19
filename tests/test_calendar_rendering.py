"""PNG rendering: dimensions, layout integrity, and no text overflow."""

from datetime import date
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from src.calendar_renderer import (
    CalendarRenderer,
    build_summary_tiles,
    default_holidays,
    macro_to_card,
    render_week,
    unlock_to_card,
)
from src.config import Config
from src.economic_calendar import collect_macro_events
from src.fundamental_analysis import analyze_unlock_event, build_weekly_outlook, analyze_macro_event
from src.providers import resolve_dataset
from src.timezone_handler import week_from_monday
from src.token_unlocks import collect_unlocks

WEEK = week_from_monday(date(2026, 11, 23))


@pytest.fixture(scope="module")
def assets():
    cfg = Config.load()
    macro = collect_macro_events(resolve_dataset(cfg, "macro", WEEK.label, allow_live=False), WEEK)
    unlocks = collect_unlocks(resolve_dataset(cfg, "unlocks", WEEK.label, allow_live=False), WEEK)
    return macro, unlocks


@pytest.fixture(scope="module")
def rendered(tmp_path_factory, assets):
    macro, unlocks = assets
    out = tmp_path_factory.mktemp("png") / "test.png"
    render_week(WEEK, macro, unlocks, out, cfg=Config.load(),
                generated_note="test", outlook=None)
    return out


def test_output_is_4_3_at_expected_resolution(rendered):
    with Image.open(rendered) as img:
        assert img.size == (2800, 2100)
        assert img.format == "PNG"
        assert img.mode == "RGB"


def test_background_is_dark_charcoal(rendered):
    with Image.open(rendered) as img:
        r, g, b = img.convert("RGB").getpixel((5, 5))
        assert max(r, g, b) < 40


def test_image_is_not_blank(rendered):
    with Image.open(rendered) as img:
        colors = img.convert("RGB").getcolors(maxcolors=200000)
        assert colors is not None
        assert len(colors) > 50, "image looks blank — rendering probably failed"


def test_holiday_detection_for_thanksgiving():
    assert "2026-11-26" in default_holidays(WEEK)


def test_truncation_never_exceeds_budget():
    r = CalendarRenderer()
    img = Image.new("RGB", (10, 10))
    draw = ImageDraw.Draw(img)
    long_text = "Euro Area S&P Global Composite PMI (Flash)" * 2
    out, _size = r._fit(draw, long_text, 30, "semibold", 200)
    assert r._width(draw, out, 30, "semibold") <= 200
    assert out.endswith("…")


def test_truncation_prefers_a_smaller_size_over_cutting_text():
    """Full names should survive by stepping type down before ellipsis."""
    r = CalendarRenderer()
    draw = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    text = "EA Composite PMI"
    out, size = r._fit(draw, text, 38, "semibold", 400)
    assert out == text and size <= 38


def test_unlock_card_uses_circulating_denominator_label(assets):
    """Dollar size is the value column; dilution is the gloss. Either way the
    denominator has to be named, because "of float" and "of total" differ."""
    _, unlocks = assets
    card = unlock_to_card(unlocks[0])
    assert "circ" in card.detail or "total" in card.detail


def test_macro_card_shows_est_na_when_forecast_missing(assets):
    macro, _ = assets
    missing = [e for e in macro if e.forecast is None]
    assert missing, "expected at least one event without a consensus"
    # "est N/A" is the card's shorthand for "no consensus published"; the footer
    # spells it out. Lowercase now, because the row reads as running text.
    assert "est N/A" in macro_to_card(missing[0]).values


def test_summary_tiles_report_derived_values_only(assets):
    macro, unlocks = assets
    macro_an = [analyze_macro_event(e) for e in macro]
    unlock_an = [analyze_unlock_event(u) for u in unlocks]
    outlook = build_weekly_outlook(WEEK, macro_an, unlock_an, macro, unlocks)
    tiles = build_summary_tiles(macro, unlocks, outlook)
    labels = [t[0] for t in tiles]
    assert "Macro releases" in labels and "Token unlocks" in labels
    assert f"{len(unlocks)} events" in dict((t[0], t[1]) for t in tiles)["Token unlocks"]


def test_renderer_survives_an_empty_week(tmp_path):
    out = tmp_path / "empty.png"
    render_week(WEEK, [], [], out, cfg=Config.load(), generated_note="empty")
    assert out.exists() and out.stat().st_size > 5000


def test_cards_do_not_overflow_column_width():
    """Card text must stay inside the column, even with an overlong title."""
    from src.calendar_renderer import Card
    r = CalendarRenderer()
    card = Card(kind="macro", micro="United States", micro_short="US", time="20:30",
                title="A Very Long Event Name That Cannot Possibly Fit In One Column",
                values="prev 123.45% → est 678.90%", country_code="US")
    img = Image.new("RGB", (620, 300), (17, 19, 21))
    draw = ImageDraw.Draw(img)
    # Card ends at x=560; nothing may paint past it into the dead zone.
    r._row(draw, 0, 560, 0, card, r.ROW_H)   # must not raise
    gutter = img.crop((562, 0, 620, r.ROW_H))
    assert set(gutter.getdata()) == {(17, 19, 21)}
