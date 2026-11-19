"""Calendar placement: weekday/date consistency and no wrong-day events."""

from datetime import date

import pytest

from src.config import Config
from src.economic_calendar import collect_macro_events
from src.providers import resolve_dataset
from src.timezone_handler import to_wib, week_from_monday

WEEK = week_from_monday(date(2026, 11, 23))


@pytest.fixture(scope="module")
def macro_events():
    cfg = Config.load()
    res = resolve_dataset(cfg, "macro", WEEK.label, allow_live=False)
    return collect_macro_events(res, WEEK)


def test_all_events_fall_inside_the_reporting_week(macro_events):
    assert macro_events
    for ev in macro_events:
        assert WEEK.contains(date.fromisoformat(ev.date_wib)), ev.event_name


def test_date_wib_always_matches_converted_timestamp(macro_events):
    for ev in macro_events:
        if ev.timestamp_utc:
            assert to_wib(ev.timestamp_utc).date().isoformat() == ev.date_wib


def test_weekday_is_derived_from_the_actual_date(macro_events):
    """A 'Wednesday 25 Nov' event must actually be a Wednesday."""
    for ev in macro_events:
        if not ev.timestamp_utc:
            continue
        d = to_wib(ev.timestamp_utc).date()
        assert d.weekday() < 7
        if ev.short_name == "US GDP Q3":
            assert d == date(2026, 11, 25) and d.weekday() == 2


def test_thanksgiving_beige_book_bleeds_into_thursday_wib(macro_events):
    """02:00 UTC+7 on 26 Nov is still 25 Nov in New York — the classic off-by-one."""
    beige = [e for e in macro_events if e.short_name == "Fed Beige Book"]
    assert len(beige) == 1
    ev = beige[0]
    assert ev.date_wib == "2026-11-26"           # WIB day
    assert to_wib(ev.timestamp_utc).strftime("%a") == "Thu"


def test_no_duplicate_events(macro_events):
    ids = [e.event_id for e in macro_events]
    assert len(ids) == len(set(ids))


def test_events_without_time_are_kept_but_marked(macro_events):
    for ev in macro_events:
        if not ev.time_known:
            assert ev.time_wib == "TBA"
            assert ev.date_wib


def test_week_number_matches_iso_calendar():
    assert WEEK.iso_week == date(2026, 11, 23).isocalendar().week == 48
