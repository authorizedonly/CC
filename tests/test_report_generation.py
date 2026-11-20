"""Text outputs, analysis engine, source manifest and Discord chunking."""

from datetime import date

import pytest

from src.config import Config
from src.economic_calendar import collect_macro_events
from src.fundamental_analysis import (
    BIAS_NEUTRAL,
    CONF_LOW,
    analyze_macro_event,
    analyze_unlock_event,
    build_weekly_outlook,
)
from src.providers import resolve_dataset
from src.source_validation import build_source_manifest, validate_events
from src.text_report import (
    build_analysis_markdown,
    build_schedule_markdown,
    chunk_for_discord,
    week_display,
)
from src.timezone_handler import week_from_monday
from src.token_unlocks import collect_unlocks

WEEK = week_from_monday(date(2026, 11, 23))


@pytest.fixture(scope="module")
def bundle():
    cfg = Config.load()
    macro = collect_macro_events(resolve_dataset(cfg, "macro", WEEK.label, allow_live=False), WEEK)
    unlocks = collect_unlocks(resolve_dataset(cfg, "unlocks", WEEK.label, allow_live=False), WEEK)
    macro_an = [analyze_macro_event(e) for e in macro]
    unlock_an = [analyze_unlock_event(u) for u in unlocks]
    return macro, unlocks, macro_an, unlock_an


def test_schedule_covers_every_day_with_events(bundle):
    """Days with no activity are omitted rather than padded with 'no event'."""
    macro, unlocks, _, _ = bundle
    md = build_schedule_markdown(WEEK, macro, unlocks)
    for abbr in ("MON", "TUE", "WED", "THU", "FRI", "SUN"):
        assert abbr in md
    assert "WIB (UTC+7)" in md
    # Month + week-of-month, not the ISO week number: a reader can check
    # "NOVEMBER 2026 · WEEK 4" against a calendar, and cannot check "W48".
    assert "NOVEMBER 2026 · WEEK 4" in md
    assert "W48" not in md
    assert "macro releases" in md


def test_schedule_omits_empty_days(bundle):
    macro, unlocks, _, _ = bundle
    md = build_schedule_markdown(WEEK, macro, unlocks)
    assert "SAT" not in md  # Saturday has no events this week


def test_schedule_uses_label_colon_value_rows(bundle):
    """Desk-card format: `Label : value  (aside)`, aligned label column."""
    macro, unlocks, _, _ = bundle
    md = build_schedule_markdown(WEEK, macro, unlocks)
    for label in ("Float   :", "Impact  :", "Read    :", "To      :"):
        assert label not in md
    assert "│" not in md
    rows = [l for l in md.splitlines() if l.startswith("  ") and ":" in l]
    assert rows, "no label:value rows"
    cols = {l.index(":") for l in rows}
    assert len(cols) == 1, f"label column is ragged: {sorted(cols)}"


def test_schedule_lines_fit_mobile_width(bundle):
    macro, unlocks, _, _ = bundle
    for line in build_schedule_markdown(WEEK, macro, unlocks).splitlines():
        assert len(line) <= 68, f"line too wide ({len(line)}): {line}"


def test_schedule_lines_contain_prev_and_est(bundle):
    macro, unlocks, _, _ = bundle
    from src.tone import short_label

    md = build_schedule_markdown(WEEK, macro, unlocks)
    for ev in macro:
        assert short_label(ev.short_name) in md
        assert "est " in md or "no estimate" in md
        assert "prev " in md


def test_schedule_is_chronological_within_day(bundle):
    macro, _, _, _ = bundle
    from src.economic_calendar import group_by_day
    for day, events in group_by_day(macro, WEEK).items():
        stamps = [e.timestamp_utc for e in events if e.timestamp_utc]
        assert stamps == sorted(stamps)


def test_analysis_doc_covers_every_unlock_and_macro_event(bundle):
    macro, unlocks, macro_an, unlock_an = bundle
    md = build_analysis_markdown(WEEK, macro_an, unlock_an, [])
    for a in unlock_an:
        assert a.headline in md
    for e in macro:
        assert e.event_name in md


def test_every_analysis_states_a_bias(bundle):
    _, _, macro_an, unlock_an = bundle
    for a in macro_an + unlock_an:
        assert a.bias
        assert a.confidence in {"HIGH CONFIDENCE", "MODERATE CONFIDENCE", "LOW CONFIDENCE"}
        assert len(a.body) > 40


def test_analysis_never_emits_price_targets(bundle):
    _, _, macro_an, unlock_an = bundle
    text = " ".join(a.body for a in macro_an + unlock_an).lower()
    for banned in ("target price", "price target", "will reach", "guaranteed"):
        assert banned not in text


def test_analysis_explanations_are_not_identical_across_events(bundle):
    """Guards against boilerplate: bodies must differ per event."""
    _, _, macro_an, _ = bundle
    bodies = [a.body for a in macro_an]
    assert len(set(bodies)) == len(bodies)


def test_missing_consensus_produces_conditional_high_uncertainty(bundle):
    macro, _, macro_an, _ = bundle
    for ev, an in zip(macro, macro_an):
        if ev.forecast is None and ev.previous is not None:
            assert "CONDITIONAL" in an.bias or "VOLATILITY" in an.bias


def test_outlook_contains_required_sections(bundle):
    macro, unlocks, macro_an, unlock_an = bundle
    outlook = build_weekly_outlook(WEEK, macro_an, unlock_an, macro, unlocks)
    md = outlook.to_markdown(week_display(WEEK))
    for section in ("A. Macro Environment", "B. Cryptocurrency Supply Events",
                    "C. BTC Transmission Channels", "D. Measured Week Profile"):
        assert section in md
    # the week profile is a set of counts, not a directional state label
    assert outlook.risk_regime.split()[0].isdigit()
    assert "high-relevance" in outlook.risk_regime
    # pluralisation is resolved at build time; "(s)" was the template showing
    assert "(s)" not in md


def test_outlook_states_it_is_not_a_trading_signal(bundle):
    macro, unlocks, macro_an, unlock_an = bundle
    md = build_weekly_outlook(WEEK, macro_an, unlock_an, macro, unlocks).to_markdown("x")
    assert "not a trading signal" in md.lower()
    assert "price target" not in md.lower().split("not a trading signal")[0]


def test_source_manifest_is_complete_and_traceable(bundle):
    macro, unlocks, _, _ = bundle
    manifest = build_source_manifest(macro, unlocks, WEEK.label)
    assert manifest["source_count"] >= 1
    assert len(manifest["records"]) == len(macro) + len(unlocks)
    for row in manifest["records"]:
        assert row["source_name"] and row["source_url"]
        assert row["retrieved_at_wib"]
        assert row["data_quality"] in {"VERIFIED", "CROSS-CHECKED", "SINGLE-SOURCE",
                                       "UNVERIFIED", "DATA_UNAVAILABLE"}


def test_manifest_records_discrepancies(bundle):
    _, unlocks, _, _ = bundle
    manifest = build_source_manifest([], unlocks, WEEK.label)
    assert any(r["discrepancy"] for r in manifest["records"])


def test_validation_flags_impossible_percentage():
    """A >100% of-float unlock must raise a warning for human review."""
    from src.event_normalizer import Provenance, UnlockEvent
    un = UnlockEvent(token_symbol="ZZZ", project_name="Z", unlock_date_wib="2026-11-24",
                     unlock_timestamp_utc="2026-11-24T00:00:00Z",
                     unlock_amount=200, circulating_supply=100, pct_circulating=200.0,
                     provenance=Provenance(source_name="t", source_url="u"))
    findings = validate_events([], [un])
    assert any(f["severity"] == "warn" and "denominator" in f["message"] for f in findings)


def test_discord_chunking_respects_limit():
    text = "\n\n".join(f"Block {i}: " + "x" * 300 for i in range(30))
    chunks = chunk_for_discord(text, 1900)
    assert all(len(c) <= 1900 for c in chunks)
    assert sum(len(c) for c in chunks) >= len(text) - len(chunks) * 4


def test_discord_chunking_keeps_small_text_whole():
    assert chunk_for_discord("short text", 1900) == ["short text"]


def test_outlook_section_a_is_a_table_of_groups(bundle):
    """The four macro groups are compared side by side, not read as prose.

    A paragraph cannot be scanned for a comparison: by the fourth sentence the
    reader has lost the first three. One row per group solves that, and each row
    must carry the releases it covers.
    """
    macro, unlocks, macro_an, unlock_an = bundle
    outlook = build_weekly_outlook(WEEK, macro_an, unlock_an, macro, unlocks)
    md = outlook.to_markdown(week_display(WEEK))

    section = md.split("## A. Macro Environment")[1].split("## B.")[0]
    assert "| Group | Releases | Read |" in section

    rows = [l for l in section.splitlines() if l.startswith("| ") and "---" not in l]
    rows = rows[1:]                      # drop the header row
    assert rows, "no group rows"
    labels = [r.split("|")[1].strip() for r in rows]
    assert set(labels) <= {"Inflation", "Labour", "Growth", "Policy"}
    # Every row names at least one release; an empty row tells the reader nothing.
    for row in rows:
        cells = [c.strip() for c in row.split("|")[1:-1]]
        assert cells[1], f"{cells[0]} row has no releases"


def test_outlook_section_a_has_no_duplicate_group(bundle):
    """One row per group. Two rows for one group is the old repetition returning."""
    macro, unlocks, macro_an, unlock_an = bundle
    outlook = build_weekly_outlook(WEEK, macro_an, unlock_an, macro, unlocks)
    labels = [g[0] for g in outlook.macro_groups]
    assert len(labels) == len(set(labels))


def test_outlook_weight_line_reports_counts_not_a_verdict(bundle):
    """The lead-in is numbers only: state the count, let the reader judge."""
    macro, unlocks, macro_an, unlock_an = bundle
    outlook = build_weekly_outlook(WEEK, macro_an, unlock_an, macro, unlocks)
    weight = outlook.macro_weight
    assert weight
    assert any(ch.isdigit() for ch in weight)
    for banned in ("bullish", "bearish", "good", "bad", "strong", "weak"):
        assert banned not in weight.lower()
