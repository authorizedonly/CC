from copy import deepcopy
from datetime import date

from src.config import Config
from src.digest import build_schedule_message
from src.economic_calendar import collect_macro_events
from src.market_holidays import collect_us_holidays, is_duplicate_holiday_release
from src.providers import resolve_dataset
from src.text_report import build_schedule_markdown, chunk_analysis_for_discord
from src.timezone_handler import resolve_week


def test_thanksgiving_is_a_separate_untimed_holiday_on_us_date():
    week = resolve_week("2026-11-23")
    holidays, coverage = collect_us_holidays(week)
    thanksgiving, = holidays
    assert (thanksgiving.name, thanksgiving.market_date, thanksgiving.date_wib) == (
        "Thanksgiving Day", "2026-11-26", "2026-11-26")
    assert thanksgiving.scope == "federal" and thanksgiving.nyse_closed
    assert "opm.gov" in thanksgiving.source_url and "nyse.com" in thanksgiving.nyse_source_url
    assert "not fully covered" not in coverage
    message = build_schedule_message(week, [], [])
    assert "0 unlocks · 0 macro" in message
    assert "**Thu 26 Nov**\n• US Holiday: Thanksgiving Day · US date 26 Nov" in message
    line = next(line for line in message.splitlines() if "Thanksgiving" in line)
    assert all(x not in line for x in ("est", "prev", "TBA", "09:30"))
    assert "Crypto trades 24/7" in message
    assert "US Holiday: Thanksgiving Day" in build_schedule_markdown(week, [], [])
    assert "Thanksgiving Day" in "".join(chunk_analysis_for_discord(message, 1900))


def test_market_and_federal_scopes_observed_dates_and_new_year_exception():
    cases = [
        ("2026-04-03", "Good Friday", "nyse", True),
        ("2026-07-03", "Independence Day (observed)", "federal", True),
        ("2026-10-12", "Columbus Day", "federal", False),
        ("2027-12-31", "New Year's Day (observed)", "federal", False),
        ("2028-11-23", "Thanksgiving Day", "federal", True),
    ]
    for day, name, scope, nyse_closed in cases:
        holiday = next(h for h in collect_us_holidays(resolve_week(day))[0] if h.market_date == day)
        assert (holiday.name, holiday.scope, holiday.nyse_closed) == (name, scope, nyse_closed)
    assert "US Market Holiday: Good Friday" in build_schedule_message(resolve_week("2026-04-03"), [], [])


def test_snapshot_coverage_is_explicit_in_unknown_week():
    week = resolve_week("2029-11-22")
    assert collect_us_holidays(week)[0] == []
    assert "not fully covered" in build_schedule_message(week, [], [])
    assert "not fully covered" in build_schedule_markdown(week, [], [])


def test_provider_holiday_duplicates_do_not_suppress_actual_releases():
    week = resolve_week("2026-11-23")
    template = collect_macro_events(resolve_dataset(Config.load(), "macro", week.label, allow_live=False), week)[0]
    holiday = deepcopy(template)
    holiday.country, holiday.country_code = "United States", "US"
    holiday.date_wib = "2026-11-26"
    holiday.event_name = "US Thanksgiving Day Holiday"
    holidays, _ = collect_us_holidays(week)
    assert is_duplicate_holiday_release(holiday, holidays)
    holiday.event_name = "Thanksgiving week initial jobless claims"
    assert not is_duplicate_holiday_release(holiday, holidays)
    holiday.event_name = "Thanksgiving Day"
    holiday.country, holiday.country_code = "Canada", "CA"
    assert not is_duplicate_holiday_release(holiday, holidays)


def test_renderer_writes_named_holiday_and_no_empty_card(monkeypatch, tmp_path):
    from src.calendar_renderer import CalendarRenderer, render_week
    labels = []
    empty_days = []
    original_txt, original_empty = CalendarRenderer._txt, CalendarRenderer._empty_card

    def text(self, draw, xy, text, *args, **kwargs):
        labels.append(text)
        return original_txt(self, draw, xy, text, *args, **kwargs)

    def empty(self, draw, x0, x1, y, h):
        empty_days.append((x0, y))
        return original_empty(self, draw, x0, x1, y, h)

    monkeypatch.setattr(CalendarRenderer, "_txt", text)
    monkeypatch.setattr(CalendarRenderer, "_empty_card", empty)
    output = tmp_path / "calendar.png"
    render_week(resolve_week("2026-11-23"), [], [], output, cfg=Config.load())
    assert output.exists()
    assert any("US Holiday: Thanksgiving Day" in text for text in labels)
    assert len(empty_days) == 6


def test_pipeline_deduplicates_provider_holiday_and_records_manifest(monkeypatch):
    import run_calendar
    week = resolve_week("2026-11-23")
    cfg = Config.load()
    events = collect_macro_events(resolve_dataset(cfg, "macro", week.label, allow_live=False), week)
    duplicate = deepcopy(events[0])
    duplicate.event_name = "US Thanksgiving Day Holiday"
    duplicate.country, duplicate.country_code = "United States", "US"
    duplicate.date_wib = "2026-11-26"
    monkeypatch.setattr(run_calendar, "collect_macro_events", lambda *args: events + [duplicate])
    assets = run_calendar.build_assets_for_week(cfg, week, offline=True)
    assert len(assets["macro_events"]) == len(events)
    result = run_calendar.write_outputs(cfg, week, assets, dry_run=True)
    assert result["digest"][0].count("Thanksgiving Day") == 1
    rows = [r for r in result["manifest"]["records"] if r["kind"] == "HOLIDAY"]
    assert len(rows) == 1 and rows[0]["market_date"] == "2026-11-26"
    assert rows[0]["scope"] == "federal" and rows[0]["nyse_closed"]
    assert "forecast" not in rows[0] and "previous" not in rows[0]
