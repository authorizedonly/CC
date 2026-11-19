"""Token unlock math, denominators and supply-impact classification."""

import pytest

from src.event_normalizer import Provenance, UnlockEvent, compute_unlock_percentages
from src.token_unlocks import classify_supply_impact, collect_unlocks
from src.providers import FetchResult
from src.timezone_handler import week_from_monday
from datetime import date


def test_percentage_uses_correct_denominators():
    pct_circ, pct_total = compute_unlock_percentages(
        unlock_amount=75_000_000,
        circulating_supply=3_348_000_000,
        total_supply=10_000_000_000,
    )
    assert pct_circ == pytest.approx(2.2401, abs=1e-3)
    assert pct_total == pytest.approx(0.75, abs=1e-9)
    # The two must never be conflated
    assert pct_circ != pct_total


def test_missing_denominator_yields_none_not_zero():
    pct_circ, pct_total = compute_unlock_percentages(1_000, None, None)
    assert pct_circ is None and pct_total is None


def test_zero_denominator_is_not_divided_by_zero():
    pct_circ, pct_total = compute_unlock_percentages(1_000, 0, 0)
    assert pct_circ is None and pct_total is None


def test_high_relative_supply_is_classified_high():
    label, reason = classify_supply_impact(
        pct_circulating=144.65, usd_value=236_820_000,
        daily_volume_usd=16_350_000, recipient="Team, Investors",
    )
    assert label == "HIGH"
    assert "circulating supply" in reason.lower()


def test_small_ecosystem_linear_unlock_is_classified_low():
    label, reason = classify_supply_impact(
        pct_circulating=0.08, usd_value=500_000,
        daily_volume_usd=30_000_000, recipient="Ecosystem",
        unlock_type="LINEAR",
    )
    assert label == "LOW"


def test_unlock_is_not_automatically_bearish():
    """A tiny unlock must not be labelled HIGH just because it is an unlock."""
    label, _ = classify_supply_impact(0.02, 100_000, 50_000_000, "Community")
    assert label == "LOW"


def test_missing_denominator_is_data_unavailable_not_low():
    label, reason = classify_supply_impact(None, 1_000_000, 2_000_000, "Team")
    assert label == "DATA_UNAVAILABLE"
    assert "denominator" in reason


def test_unlock_pct_label_states_which_denominator():
    un = UnlockEvent(token_symbol="X", project_name="X", unlock_date_wib="2026-11-25",
                     pct_circulating=2.5, pct_total=1.0, provenance=Provenance(
                         source_name="t", source_url="u"))
    assert "Circ" in un.pct_label


def test_total_supply_only_unlock_is_labelled_as_total_supply():
    un = UnlockEvent(token_symbol="X", project_name="X", unlock_date_wib="2026-11-25",
                     pct_circulating=None, pct_total=4.59, provenance=Provenance(
                         source_name="t", source_url="u"))
    assert "Total" in un.pct_label


def test_collect_unlocks_filters_to_requested_week():
    payload = {
        "unlocks": [
            {"token_symbol": "AAA", "project_name": "A", "unlock_date_wib": "2026-11-25",
             "unlock_amount": 100, "circulating_supply": 1000, "provenance": {
                 "source_name": "t", "source_url": "u"}},
            {"token_symbol": "BBB", "project_name": "B", "unlock_date_wib": "2026-12-05",
             "unlock_amount": 100, "circulating_supply": 1000, "provenance": {
                 "source_name": "t", "source_url": "u"}},
        ]
    }
    week = week_from_monday(date(2026, 11, 23))
    events = collect_unlocks(FetchResult(payload=payload, origin="test"), week)
    assert [e.token_symbol for e in events] == ["AAA"]
    assert events[0].pct_circulating == pytest.approx(10.0)


def test_real_snapshot_unlocks_all_compute_or_are_explicitly_unavailable():
    """Guard against silently publishing a percentage with a bad denominator."""
    from src.config import Config
    from src.providers import resolve_dataset
    week = week_from_monday(date(2026, 11, 23))
    res = resolve_dataset(Config.load(), "unlocks", week.label, allow_live=False)
    events = collect_unlocks(res, week)
    assert len(events) >= 5
    for e in events:
        if e.unlock_amount and e.circulating_supply:
            assert e.pct_circulating is not None
            assert e.pct_circulating == pytest.approx(
                e.unlock_amount / e.circulating_supply * 100, rel=1e-9)
