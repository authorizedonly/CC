"""Timezone conversion, week resolution and DST handling."""

from datetime import date, datetime

import pytest

from src.timezone_handler import (
    format_wib_time,
    parse_iso,
    resolve_week,
    to_utc,
    to_wib,
    utc_iso,
    week_from_monday,
    wib_iso,
)


def test_us_eastern_release_converts_through_utc_not_fixed_offset():
    """08:30 ET on 25 Nov 2026 is EST (UTC-5) -> 13:30 UTC -> 20:30 WIB."""
    ev = "2026-11-25T08:30:00-05:00"
    assert utc_iso(ev) == "2026-11-25T13:30:00Z"
    assert format_wib_time(ev) == "20:30"


def test_summer_release_uses_edt_and_still_lands_at_2030_wib():
    """08:30 ET on 10 Jun 2026 is EDT (UTC-4) -> 12:30 UTC -> 19:30 WIB.

    The WIB clock time differs from winter: proof we convert zones rather than
    adding a constant offset.
    """
    summer = "2026-06-10T08:30:00-04:00"
    assert utc_iso(summer) == "2026-06-10T12:30:00Z"
    assert format_wib_time(summer) == "19:30"
    assert format_wib_time("2026-11-25T08:30:00-05:00") == "20:30"


def test_wib_midnight_boundary_crosses_to_next_day():
    """14:00 ET on Wed 25 Nov == 02:00 WIB on Thu 26 Nov."""
    ev = "2026-11-25T14:00:00-05:00"
    wib_dt = to_wib(ev)
    assert wib_dt.date() == date(2026, 11, 26)
    assert f"{wib_dt:%H:%M}" == "02:00"


def test_naive_datetime_is_rejected():
    with pytest.raises(ValueError):
        parse_iso("2026-11-25T08:30:00")


def test_week_bounds_are_wib_based():
    week = week_from_monday(date(2026, 11, 23))
    start, end = week.utc_bounds()
    # WIB midnight Monday == 17:00 UTC on Sunday
    assert start.isoformat() == "2026-11-22T17:00:00+00:00"
    assert end.isoformat() == "2026-11-29T17:00:00+00:00"


def test_week_label_and_week_number():
    week = week_from_monday(date(2026, 11, 23))
    assert week.label == "2026-11-23_to_2026-11-29"
    assert week.iso_week == 48
    assert week.display_title == "NOV 2026 | W48"
    assert len(week.days()) == 7
    assert week.days()[0].weekday() == 0 and week.days()[-1].weekday() == 6


def test_week_month_label_uses_majority_month():
    """A week straddling months is labelled by the month holding Thursday."""
    week = week_from_monday(date(2026, 11, 30))  # 30 Nov .. 6 Dec
    assert week.month_label == "DEC 2026"
    assert week.iso_week == 49


def test_resolve_week_explicit_date_snaps_to_monday():
    week = resolve_week("2026-11-26")
    assert week.monday == date(2026, 11, 23)


def test_resolve_week_rejects_garbage():
    with pytest.raises(ValueError):
        resolve_week("next-monday")


def test_wib_iso_has_explicit_offset():
    assert wib_iso("2026-11-25T13:30:00Z") == "2026-11-25T20:30:00+07:00"
