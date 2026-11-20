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
        assert f"{a.unlock.amount_display} {a.unlock.token_symbol}" in md
        if a.unlock.pct_circulating is not None:
            assert f"{a.unlock.pct_circulating:.2f}% of float" in md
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
    assert "Not a Financial Advice, Do Your Own Research" in md
    assert "price target" not in md.lower()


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


def test_outlook_section_a_uses_compact_bullets(bundle):
    macro, unlocks, macro_an, unlock_an = bundle
    outlook = build_weekly_outlook(WEEK, macro_an, unlock_an, macro, unlocks)
    md = outlook.to_markdown(week_display(WEEK))
    section = md.split("**A. Macro Environment**")[1].split("**B.")[0]
    assert "|" not in section
    for group, releases, _ in outlook.macro_groups:
        assert f"• {group} — {releases}" in section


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


def test_analysis_is_a_single_plain_title_and_grouped_bullets(bundle):
    from src.text_report import chunk_analysis_for_discord, discord_payload_size

    macro, unlocks, macro_an, unlock_an = bundle
    doc = build_analysis_markdown(WEEK, macro_an, unlock_an, [])
    assert doc.startswith("**FUNDAMENTAL ANALYSIS**\n")
    assert doc.count("FUNDAMENTAL ANALYSIS") == 1
    assert "MAINFRAME | FUNDAMENTAL ANALYSIS" not in doc
    assert "Interpretation only. Every number" not in doc
    assert "Every unlock below changes" not in doc
    assert "An unlock does not establish that recipients will sell." in doc
    assert "```" not in doc and "`" not in doc and "\n>" not in doc
    assert "**Mon 23 Nov**" in doc and "• MON" in doc
    assert doc.count("• XPL") == 2
    assert "no estimate published" in doc
    assert "Impact: **Extreme**" in doc

    chunks = chunk_analysis_for_discord(doc, 1900)
    assert "\n\n".join(chunks) == doc.strip()
    assert all(discord_payload_size(chunk) <= 1900 for chunk in chunks)
    for chunk in chunks:
        # Never leave a heading on its own or detach an event's fact lines.
        import re
        assert not re.fullmatch(r"\*\*[^\n]+\*\*", chunk.splitlines()[-1])
        assert not chunk.startswith("  ")
    for event in macro:
        matching = [chunk for chunk in chunks if event.event_name in chunk]
        assert len(matching) == 1
        assert f"prev {event.previous or 'not published'}" in matching[0]


def test_macro_analysis_is_grouped_into_concise_event_bullets(bundle):
    macro, _, macro_an, _ = bundle
    doc = build_analysis_markdown(WEEK, macro_an, [], [])
    assert "**Macroeconomic Events**" in doc
    for name in ("Federal Reserve", "Inflation", "Jobs", "Growth", "Housing", "Survey"):
        assert f"**{name}**" in doc
    assert "FED 1" not in doc and "release**" not in doc
    assert "\n>" not in doc and "Channels:" not in doc
    assert "The comparison that matters" not in doc
    rows = [line for line in doc.splitlines() if line.startswith("• ")]
    assert len(rows) == len(macro_an)
    for a in macro_an:
        event = a.event
        row = next(line for line in rows if event.event_name in line)
        assert f"prev {event.previous or 'not published'}" in row
        assert (f"est {event.forecast}" if event.forecast else "no estimate published") in row
        assert f"Impact: **{a.impact.removesuffix(' — no consensus')}**" in row
        if event.time_known:
            assert f"{event.time_wib} WIB" in row
        assert a.confidence not in row and event.provenance.data_quality not in row

    # Each dated heading directly precedes the first bullet in its group.
    lines = doc.splitlines()
    import re
    for i, line in enumerate(lines):
        if re.fullmatch(r"\*\*[A-Za-z]{3} \d{1,2} [A-Za-z]{3}\*\*", line):
            assert lines[i + 1].startswith("• ")


def test_outlook_is_compact_without_repeated_title_or_tables(bundle):
    from src.text_report import chunk_analysis_for_discord, discord_payload_size

    macro, unlocks, macro_an, unlock_an = bundle
    md = build_weekly_outlook(WEEK, macro_an, unlock_an, macro, unlocks).to_markdown("ignored")
    assert md.startswith("**WEEKLY MARKET OUTLOOK**\n")
    assert md.count("WEEKLY MARKET OUTLOOK") == 1
    assert "MAINFRAME |" not in md and WEEK.label not in md
    assert "|" not in md and "```" not in md and "`" not in md
    assert "\n>" not in md and "\n---" not in md and "\n\n\n" not in md
    assert "Not a Financial Advice, Do Your Own Research" in md
    assert "$279.1M" in md and "144.65% of float" in md
    assert "Unlocks do not prove recipients will sell." in md
    assert "Below prior:" in md and "Above prior:" in md
    assert "A prior reading is not a consensus forecast." in md
    assert "Wed 25 Nov 20:30 WIB" in md and "Thu 26 Nov 02:00 WIB" in md
    assert "Busiest day: Wed 25 Nov · 8 scheduled events" in md
    chunks = chunk_analysis_for_discord(md, 1900)
    assert "\n\n".join(chunks) == md.strip()
    assert all(discord_payload_size(c) <= 1900 for c in chunks)


def test_outlook_uses_actual_benchmarks_and_handles_missing_data(bundle):
    import copy
    from src.fundamental_analysis import analyze_macro_event

    macro, unlocks, _, _ = bundle
    inflation = next(copy.deepcopy(e) for e in macro if "Core PCE" in e.short_name)
    inflation.forecast = "2.8%"
    scenarios = build_weekly_outlook(WEEK, [analyze_macro_event(inflation)], [],
                                     [inflation], []).to_markdown("ignored")
    assert "Below consensus:" in scenarios and "Above consensus:" in scenarios
    assert "Below prior:" not in scenarios
    inflation.forecast = None
    inflation.previous = None
    scenarios = build_weekly_outlook(WEEK, [analyze_macro_event(inflation)], [],
                                     [inflation], []).to_markdown("ignored")
    assert "No consensus or prior reading is available" in scenarios
    assert "Below prior:" not in scenarios and "Below consensus:" not in scenarios

    partial = [copy.deepcopy(u) for u in unlocks[:2]]
    partial[0].usd_value = None
    partial_outlook = build_weekly_outlook(WEEK, [], [], [], partial).to_markdown("ignored")
    assert "known values at retrieval-date marks" in partial_outlook
    assert "total at retrieval-date marks" not in partial_outlook


def test_outlook_thanksgiving_is_derived_from_reporting_year():
    future = week_from_monday(date(2027, 11, 22))
    outlook = build_weekly_outlook(future, [], [], [], []).to_markdown("ignored")
    assert "US Thanksgiving: Thu 25 Nov" in outlook
    assert "Thu 26 Nov" not in outlook
    assert "No unlocks scheduled." in outlook


def test_outlook_macro_summary_includes_housing_and_survey(bundle):
    macro, unlocks, macro_an, unlock_an = bundle
    md = build_weekly_outlook(WEEK, macro_an, unlock_an, macro, unlocks).to_markdown("ignored")
    assert "• Housing — New Home Sales" in md
    assert "• Survey — CB Confidence" in md
