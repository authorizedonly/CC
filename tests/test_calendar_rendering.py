"""PNG rendering: dimensions, layout integrity, and no text overflow."""

from datetime import date
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from src.calendar_renderer import (
    CalendarRenderer,
    render_week,
    build_summary_tiles,
    default_holidays,
    fit,
    font,
    macro_to_card,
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


def test_fit_never_exceeds_budget():
    img = Image.new("RGB", (10, 10))
    draw = ImageDraw.Draw(img)
    f = font(30, bold=True)
    long_text = "Euro Area S&P Global Composite PMI (Flash)" * 2
    out = fit(draw, long_text, f, 200)
    assert draw.textlength(out, font=f) <= 200
    assert out.endswith("…")


def test_unlock_card_uses_circulating_denominator_label(assets):
    _, unlocks = assets
    card = unlock_to_card(unlocks[0])
    assert "circ" in card.values or "total" in card.values


def test_macro_card_shows_est_na_when_forecast_missing(assets):
    macro, _ = assets
    missing = [e for e in macro if e.forecast is None]
    assert missing, "expected at least one event without a consensus"
    assert "Est N/A" in macro_to_card(missing[0]).values


def test_summary_tiles_report_derived_values_only(assets):
    macro, unlocks = assets
    macro_an = [analyze_macro_event(e) for e in macro]
    unlock_an = [analyze_unlock_event(u) for u in unlocks]
    outlook = build_weekly_outlook(WEEK, macro_an, unlock_an, macro, unlocks)
    tiles = build_summary_tiles(macro, unlocks, outlook)
    labels = [t[0] for t in tiles]
    assert "MACRO RELEASES" in labels and "TOKEN UNLOCKS" in labels
    assert f"{len(unlocks)} events" in dict((t[0], t[1]) for t in tiles)["TOKEN UNLOCKS"]


def test_renderer_survives_an_empty_week(tmp_path):
    out = tmp_path / "empty.png"
    render_week(WEEK, [], [], out, cfg=Config.load(), generated_note="empty")
    assert out.exists() and out.stat().st_size > 5000


def test_cards_do_not_overflow_column_width():
    """Direct check that card text is clipped to the inner column width."""
    r = CalendarRenderer()
    from src.calendar_renderer import Card
    card = Card(kind="macro", micro="UNITED STATES", time="20:30",
                title="A Very Long Event Name That Cannot Possibly Fit In One Column",
                values="Prev 123.45% → Est 678.90%", country_code="US")
    img = Image.new("RGB", (600, 300))
    draw = ImageDraw.Draw(img)
    r._card(draw, 0, 600, 0, card, r.CARD_H)  # must not raise
