"""Event schema normalization, value formatting and provenance."""

import pytest

from src.event_normalizer import (
    MacroEvent,
    Provenance,
    UnlockEvent,
    classify_macro_importance,
    compute_unlock_percentages,
)


def _prov(**kw):
    base = {"source_name": "unit-test", "source_url": "https://example.invalid",
            "data_quality": "SINGLE-SOURCE"}
    base.update(kw)
    return Provenance(**base)


def test_macro_event_derives_wib_date_and_time():
    ev = MacroEvent(
        event_name="US Nonfarm Payrolls", short_name="Nonfarm Payrolls",
        country="United States", country_code="US",
        timestamp_utc="2026-11-25T13:30:00Z", date_wib="",
        previous="29K", forecast="63K", unit="K", importance="HIGH",
        provenance=_prov(),
    )
    assert ev.date_wib == "2026-11-25"
    assert ev.time_wib == "20:30"
    # ASCII-safe separators only: `▪` and `→` are missing from the Inter subset
    assert ev.schedule_line() == "20:30 · Nonfarm Payrolls · Prev 29K · Est 63K"


def test_missing_forecast_renders_as_est_na_never_zero():
    ev = MacroEvent(
        event_name="US New Home Sales", short_name="New Home Sales",
        country="United States", country_code="US",
        timestamp_utc="2026-11-25T15:00:00Z", date_wib="",
        previous="676K", forecast=None, unit="K", importance="LOW",
        provenance=_prov(),
    )
    assert "Est N/A" in ev.schedule_line()
    assert ev.forecast is None  # never coerced to 0 or a guess


def test_unknown_time_is_tba_and_not_fabricated():
    ev = MacroEvent(
        event_name="CB Consumer Confidence", short_name="CB Confidence",
        country="United States", country_code="US",
        timestamp_utc=None, date_wib="2026-11-24",
        previous="91.7", forecast=None, unit="index", importance="MEDIUM",
        provenance=_prov(),
    )
    assert ev.time_wib == "TBA"
    assert ev.time_known is False
    assert "TIME TBA" in ev.schedule_line()


def test_previous_forecast_and_actual_stay_distinct():
    ev = MacroEvent(
        event_name="US CPI", short_name="CPI", country="United States",
        country_code="US", timestamp_utc="2026-11-10T13:30:00Z", date_wib="",
        previous="3.1%", forecast="2.9%", actual="3.0%", unit="%",
        importance="HIGH", provenance=_prov(),
    )
    assert (ev.previous, ev.forecast, ev.actual) == ("3.1%", "2.9%", "3.0%")


def test_tba_events_sort_after_timed_events_same_day():
    timed = MacroEvent(event_name="A", short_name="A", country="US", country_code="US",
                       timestamp_utc="2026-11-25T20:00:00Z", date_wib="",
                       importance="LOW", provenance=_prov())
    tba = MacroEvent(event_name="B", short_name="B", country="US", country_code="US",
                     timestamp_utc=None, date_wib="2026-11-25",
                     importance="HIGH", provenance=_prov())
    assert [timed, tba] == sorted([tba, timed], key=lambda e: e.sort_key)


def test_event_ids_are_stable_and_unique():
    kwargs = dict(event_name="GDP", short_name="GDP", country="United States",
                  country_code="US", timestamp_utc="2026-11-25T13:30:00Z",
                  date_wib="", importance="HIGH", provenance=_prov())
    a, b = MacroEvent(**kwargs), MacroEvent(**kwargs)
    assert a.event_id == b.event_id
    other = MacroEvent(**{**kwargs, "timestamp_utc": "2026-11-25T15:00:00Z"})
    assert other.event_id != a.event_id


def test_importance_classification_reflects_market_relevance():
    assert classify_macro_importance("US Core PCE Price Index") == "HIGH"
    assert classify_macro_importance("Nonfarm Payrolls") == "HIGH"
    assert classify_macro_importance("JOLTS Job Openings") == "MEDIUM"
    assert classify_macro_importance("Treasury Auction") == "LOW"


def test_bad_importance_and_quality_are_rejected():
    with pytest.raises(ValueError):
        MacroEvent(event_name="X", short_name="X", country="US", country_code="US",
                   timestamp_utc=None, date_wib="2026-11-24", importance="CRITICAL",
                   provenance=_prov())
    with pytest.raises(ValueError):
        _prov(data_quality="PROBABLY_TRUE")


def test_macro_event_roundtrips_through_json_dict():
    ev = MacroEvent(event_name="US GDP", short_name="US GDP Q3", country="United States",
                    country_code="US", timestamp_utc="2026-11-25T13:30:00Z",
                    date_wib="", previous="3.4%", forecast="3.4%", unit="%",
                    importance="HIGH", provenance=_prov())
    assert MacroEvent.from_dict(ev.to_dict()).to_dict() == ev.to_dict()


def test_unlock_event_roundtrip_preserves_percentages():
    un = UnlockEvent(token_symbol="MON", project_name="Monad",
                     unlock_date_wib="2026-11-24",
                     unlock_timestamp_utc="2026-11-24T05:48:00Z",
                     unlock_amount=17_105_000_000, usd_value=236_820_000,
                     circulating_supply=11_825_000_000,
                     pct_circulating=144.65, pct_total=None,
                     unlock_type="CLIFF", recipient="Team, Investors",
                     provenance=_prov())
    rt = UnlockEvent.from_dict(un.to_dict())
    assert rt.pct_circulating == 144.65
    assert rt.token_symbol == "MON"
