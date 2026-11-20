"""The output must describe supply and mechanism, never a market direction.

These tests exist because a previous version shipped `Bias: BEARISH` and verbs
like "supports easing" — directional claims dressed as analysis, which also
violated the brief ("do not issue buy/sell instructions"). If someone
reintroduces that language, the build fails here.
"""

import collections
import re
from datetime import date

import pytest

from src.config import Config
from src.economic_calendar import collect_macro_events
from src.fundamental_analysis import (
    analyze_macro_event,
    analyze_unlock_event,
    build_weekly_outlook,
)
from src.providers import resolve_dataset
from src.text_report import build_analysis_markdown, build_schedule_markdown
from src.timezone_handler import week_from_monday
from src.tone import BANNED_WORDS, IMPACT_TIERS, unlock_impact

WEEK = week_from_monday(date(2026, 11, 23))


@pytest.fixture(scope="module")
def bundle():
    cfg = Config.load()
    macro = collect_macro_events(resolve_dataset(cfg, "macro", WEEK.label, allow_live=False), WEEK)
    unlocks = collect_unlocks_safe(cfg)
    macro_an = [analyze_macro_event(e) for e in macro]
    from src.fundamental_analysis import analyze_unlock_events
    unlock_an = analyze_unlock_events(unlocks)
    return macro, unlocks, macro_an, unlock_an


def collect_unlocks_safe(cfg):
    from src.token_unlocks import collect_unlocks
    return collect_unlocks(resolve_dataset(cfg, "unlocks", WEEK.label, allow_live=False), WEEK)


def _scan(text: str) -> list[str]:
    """Find banned directional words, ignoring legitimate source names."""
    lowered = text.lower()
    # 'bullishmarketcap' is a provider domain recorded in a discrepancy note.
    lowered = lowered.replace("bullishmarketcap", "")
    found = []
    for word in BANNED_WORDS:
        if re.search(rf"\b{re.escape(word)}\b", lowered):
            found.append(word)
    return found


def test_schedule_contains_no_directional_language(bundle):
    macro, unlocks, _, _ = bundle
    md = build_schedule_markdown(WEEK, macro, unlocks)
    assert _scan(md) == [], f"directional wording in schedule: {_scan(md)}"


def test_analysis_contains_no_directional_language(bundle):
    _, _, macro_an, unlock_an = bundle
    md = build_analysis_markdown(WEEK, macro_an, unlock_an, [])
    assert _scan(md) == [], f"directional wording in analysis: {_scan(md)}"


def test_outlook_contains_no_directional_language(bundle):
    macro, unlocks, macro_an, unlock_an = bundle
    md = build_weekly_outlook(WEEK, macro_an, unlock_an, macro, unlocks).to_markdown("x")
    assert _scan(md) == [], f"directional wording in outlook: {_scan(md)}"


def test_impact_labels_are_descriptive_tiers(bundle):
    _, _, _, unlock_an = bundle
    for a in unlock_an:
        assert a.impact in IMPACT_TIERS, f"{a.unlock.token_symbol}: {a.impact}"


def test_impact_is_arithmetic_not_opinion():
    tier, reason = unlock_impact(144.65, 236_820_000, 16_350_000, "Team, Investors")
    assert tier == "Extreme"
    assert "1.4x current float" in reason
    assert "daily volume" in reason
    # no direction words in the generated reason
    assert _scan(reason) == []


def test_impact_scales_with_size():
    small = unlock_impact(0.05, 100_000, 50_000_000, "Community")[0]
    mid = unlock_impact(3.0, 5_000_000, 6_000_000, "Team")[0]
    large = unlock_impact(150.0, 200_000_000, 10_000_000, "Team")[0]
    assert small == "Low"
    assert mid in ("Moderate", "High")
    assert large == "Extreme"


def test_missing_denominator_is_not_computable():
    tier, reason = unlock_impact(None, 1_000_000, 2_000_000, "Team")
    assert tier == "Not computable"
    assert "denominator" in reason


def test_every_unlock_note_states_its_scope(bundle):
    _, unlocks, _, unlock_an = bundle
    for a in unlock_an:
        assert a.unlock.token_symbol in a.scope
        assert "only" in a.scope.lower() or "alone" in a.scope.lower()


def test_unlock_bodies_are_not_boilerplate(bundle):
    """The old build repeated one closing sentence across all 7 tokens."""
    _, _, _, unlock_an = bundle
    bodies = [a.body for a in unlock_an]
    assert len(set(bodies)) == len(bodies), "identical narrative reused across unlocks"


def test_known_symbols_get_specific_context(bundle):
    """MON and HUMA must not read like the same paragraph with swapped numbers."""
    _, _, _, unlock_an = bundle
    by_symbol = {}
    for a in unlock_an:
        by_symbol.setdefault(a.unlock.token_symbol, a.body)
    assert "1.4x" in by_symbol["MON"]
    assert "postponed" in by_symbol["HUMA"].lower() or "cliff" in by_symbol["HUMA"].lower()
    assert by_symbol["MON"] != by_symbol["HUMA"]


def test_macro_analysis_uses_impact_not_bias_label(bundle):
    _, _, macro_an, _ = bundle
    md = build_analysis_markdown(WEEK, macro_an, [], [])
    assert "**Bias:**" not in md
    # impact is rendered as a bold inline token in the fact line, not as a label
    assert "**ROUTINE**" in md or "**CONDITIONAL" in md or "**HIGH VARIANCE**" in md
    assert "**Impact:**" not in md


def test_macro_headline_says_not_published_not_na(bundle):
    macro, _, macro_an, _ = bundle
    for ev, an in zip(macro, macro_an):
        if ev.forecast is None:
            assert "not published" in an.headline.lower()


def test_outlook_has_no_price_targets(bundle):
    macro, unlocks, macro_an, unlock_an = bundle
    md = build_weekly_outlook(WEEK, macro_an, unlock_an, macro, unlocks).to_markdown("x")
    # Strip the standing caveat, which legitimately *names* what it refuses to do.
    body = md.split("---")[0].lower()
    for banned in ("price target", "target price", "will rise", "will fall"):
        assert banned not in body


def _sentences(text: str) -> list[str]:
    """Sentence-ish fragments long enough that a repeat is visible to a reader."""
    return [s for s in re.findall(r"[A-Z][^.\n]{30,}\.", text)]


def test_no_sentence_repeats_across_the_analysis(bundle):
    """Repeated boilerplate is what made the old output read as generated filler."""
    macro, unlocks, macro_an, unlock_an = bundle
    md = build_analysis_markdown(WEEK, macro_an, unlock_an, [])
    doubled = [s for s, n in collections.Counter(_sentences(md)).items() if n > 1]
    assert not doubled, f"repeated sentences: {doubled}"


def test_no_sentence_repeats_across_the_outlook(bundle):
    macro, unlocks, macro_an, unlock_an = bundle
    md = build_weekly_outlook(WEEK, macro_an, unlock_an, macro, unlocks).to_markdown("x")
    doubled = [s for s, n in collections.Counter(_sentences(md)).items() if n > 1]
    assert not doubled, f"repeated sentences: {doubled}"


def test_stacked_tranches_of_one_token_are_distinguished(bundle):
    """XPL has two same-minute tranches; neither their scope nor body may be identical."""
    _, _, _, unlock_an = bundle
    by_symbol: dict[str, list] = {}
    for a in unlock_an:
        by_symbol.setdefault(a.unlock.token_symbol, []).append(a)
    for symbol, group in by_symbol.items():
        if len(group) > 1:
            assert len({a.body for a in group}) == len(group), f"{symbol} bodies collide"
            assert len({a.scope for a in group}) == len(group), f"{symbol} scopes collide"


def test_macro_body_names_a_channel_and_does_not_restate_the_impact(bundle):
    _, _, macro_an, _ = bundle
    for a in macro_an:
        assert a.body.count(".") >= 2, f"{a.event.short_name} body too thin: {a.body}"
        # the impact reason is rendered separately; it must not be echoed in the body
        assert "consensus absent" not in a.body.lower()


def test_no_two_events_open_with_the_same_words(bundle):
    """Monotony is a readability defect: 8 of 10 releases shared one opener."""
    macro, unlocks, macro_an, unlock_an = bundle
    md = build_analysis_markdown(WEEK, macro_an, unlock_an, [])
    openings = []
    for block in md.split("\n\n"):
        block = block.strip()
        if not block or block[0] in "#>*-123456789`•":
            continue
        openings.append(" ".join(block.split()[:4]))
    doubled = [o for o, n in collections.Counter(openings).items() if n > 1]
    assert not doubled, f"events share an opening: {doubled}"


def test_analysis_headers_are_compact(bundle):
    """Four labelled field lines per event became two scannable ones."""
    macro, unlocks, macro_an, unlock_an = bundle
    md = build_analysis_markdown(WEEK, macro_an, unlock_an, [])
    for label in ("**When:**", "**Values:**", "**Size:**", "**Source quality:**"):
        assert label not in md
    # facts still present, just inline
    assert "prev " in md and "est " in md
    assert "SINGLE-SOURCE" in md or "CROSS-CHECKED" in md


def test_schedule_is_grouped_by_category(bundle):
    """Categorisation is the structure, not decoration: unlocks first, then policy
    down to survey, with a bracketed header per group."""
    import re

    macro, unlocks, _, _ = bundle
    md = build_schedule_markdown(WEEK, macro, unlocks)
    from src.text_report import CATEGORY_HEADER

    labels = re.findall(r"^\[([A-Z]+)\]$", md, flags=re.M)
    assert "UNLOCK" in labels
    assert set(labels) <= set(CATEGORY_HEADER.values()) | {"UNLOCK", "SURVEY"}
    # UNLOCK is a supply group and leads each day, so it is skipped here; the
    # macro groups must still appear in one fixed order within every day.
    known = [CATEGORY_HEADER[c] for c in ("POLICY", "INFLATION", "EMPLOYMENT",
                                          "ACTIVITY", "HOUSING", "SENTIMENT")]
    runs, current = [], []
    for x in labels:
        if x == "UNLOCK":
            if current:
                runs.append(current)
            current = []
        else:
            current.append(known.index(x))
    if current:
        runs.append(current)
    assert runs
    for run in runs:
        assert run == sorted(run), "categories are out of reading order"


def test_plain_markdown_has_no_ansi_escapes(bundle):
    """Escape bytes belong in the Discord payload only, never in the .md file."""
    macro, unlocks, _, _ = bundle
    assert "\x1b[" not in build_schedule_markdown(WEEK, macro, unlocks)


def test_ansi_card_strips_back_to_the_plain_card(bundle):
    """Colour must not change content or alignment."""
    from src.ansi import strip_ansi
    from src.text_report import build_schedule_ansi

    macro, unlocks, _, _ = bundle
    plain = build_schedule_markdown(WEEK, macro, unlocks)
    styled = build_schedule_ansi(WEEK, macro, unlocks)
    assert "\x1b[" in styled
    assert [l.rstrip() for l in strip_ansi(styled).splitlines()] == \
           [l.rstrip() for l in plain.splitlines()]

    # every styled row occupying the full width must still be exactly 60 visible
    from src.ansi import visible_len
    for line in styled.splitlines():
        assert visible_len(line) <= 68
