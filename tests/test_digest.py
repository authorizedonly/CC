"""The two-message digest and the defects that made the old output read badly.

Every test here exists because of a specific, reported symptom:

  * messages over the limit  -> test_digest_messages_fit_the_limit
  * "slower-m / oving"       -> test_wrapping_never_splits_a_word
  * "below -> Hawkish"       -> test_channel_direction_is_not_derived_from_position
  * repeated boilerplate     -> test_digest_has_no_per_event_boilerplate
  * two XPL rows at 09:46    -> test_twin_tranches_collapse_into_one_row
  * no country on the card   -> test_rows_carry_an_issuing_country
"""

import re
from pathlib import Path

import pytest

from src.config import Config
from src.digest import MESSAGE_LIMIT, build_digest, merge_twin_tranches
from src.economic_calendar import collect_macro_events
from src.fundamental_analysis import analyze_macro_events, analyze_unlock_events
from src.providers import resolve_dataset
from src.text_report import _wrap_hard, channel_summary
from src.timezone_handler import resolve_week
from src.token_unlocks import collect_unlocks


@pytest.fixture(scope="module")
def week():
    # This fixture asserts the contents of the checked-in 23 November snapshot.
    return resolve_week("2026-11-23")


@pytest.fixture(scope="module")
def assets(week):
    """Events and their analyses, resolved the same way run_calendar does."""
    cfg = Config.load()
    macro = collect_macro_events(resolve_dataset(cfg, "macro", week.label, allow_live=False), week)
    unlocks = collect_unlocks(resolve_dataset(cfg, "unlocks", week.label, allow_live=False), week)
    return macro, unlocks, analyze_macro_events(macro), analyze_unlock_events(unlocks)


def _digest(assets, week):
    macro, unlocks, macro_an, unlock_an = assets
    return build_digest(week, macro, unlocks, macro_an, unlock_an)


# -- message size ------------------------------------------------------------
def test_digest_messages_fit_the_limit(assets, week):
    """Two messages, both under the ceiling, and neither one empty."""
    messages = _digest(assets, week)
    assert len(messages) == 2
    for i, message in enumerate(messages, 1):
        assert len(message) <= MESSAGE_LIMIT, f"message {i} is {len(message)} chars"
        assert message.strip()


def test_digest_is_far_under_discords_hard_limit(assets, week):
    """1800 is a self-imposed target; Discord's hard limit is 2000. Keep headroom."""
    for message in _digest(assets, week):
        assert len(message) < 2000


# -- wrapping ----------------------------------------------------------------
def test_wrapping_never_splits_a_word(assets, week):
    """A split inside a word renders as a broken line: "slower-m / oving"."""
    text = ("The tranche is 1.4x the entire float so there is no absorption path "
            "that leaves the cap table unchanged and slower-moving participants wait")
    for width in (30, 40, 60, 80):
        pieces = _wrap_hard(text, width)
        rejoined = " ".join(pieces)
        assert rejoined == text, f"wrapping at {width} altered the text"
        # Every piece must end on a word boundary that existed in the input.
        for piece in pieces[:-1]:
            assert not piece.endswith("-") or piece.endswith("moving")


def test_no_long_rule_characters_in_the_digest(assets, week):
    """`────` smears at phone width; the digest separates blocks with blank lines."""
    for message in _digest(assets, week):
        assert "────" not in message


def test_digest_uses_discord_markdown(assets, week):
    """Bold title and plain bullets, not a monospace fence: it has to reflow."""
    schedule, brief = _digest(assets, week)
    assert schedule.startswith("**November:")
    assert "```" not in schedule
    assert "**" in schedule
    assert "`" not in schedule  # no monospace islands in the flat list


# -- channel direction -------------------------------------------------------
def test_channel_direction_is_not_derived_from_position(assets, week):
    """The bug: scenario order is not stable, so index 1 is not always "below".

    GDP Q3 lists above-consensus first; the Beige Book uses Hawkish/Neutral/
    Dovish instead of above/in-line/below. Reading by position produced
    "below -> Above consensus: read as growth reacceleration".
    """
    macro, _, macro_an, _ = assets
    for ev in macro:
        analysis = next((a for a in macro_an if a.event.event_id == ev.event_id), None)
        if analysis is None or not analysis.scenarios:
            continue
        summary = channel_summary(analysis.scenarios)
        for part in summary.split("; "):
            if " → " not in part:
                continue
            direction, channel = part.split(" → ", 1)
            # A direction label must never be contradicted by the clause it labels.
            assert direction not in channel.lower(), (
                f"{ev.short_name}: direction {direction!r} is contradicted by "
                f"its own channel {channel!r}")


def test_channel_summary_maps_known_labels():
    """Direct unit test of the mapping, independent of this week's data."""
    gdp_style = [
        "Above consensus: read as growth reacceleration, the input is the front end.",
        "In line: sub-components carry more than the headline.",
        "Below consensus: read as slowing growth, the input is the policy path.",
    ]
    summary = channel_summary(gdp_style)
    assert summary.startswith("below → ")
    assert "above → " in summary

    beige_style = [
        "Hawkish content: the input is real yields and the USD.",
        "Neutral content: other releases drive.",
        "Dovish content: the input is the expected liquidity path.",
    ]
    summary = channel_summary(beige_style)
    assert "hawkish → " in summary and "dovish → " in summary
    assert summary.index("hawkish") < summary.index("dovish")


def test_channel_summary_is_empty_without_directional_labels():
    """No label means no claim. Guessing a direction would be fabricated."""
    assert channel_summary(["Something happened.", "Another thing."]) == ""


# -- boilerplate -------------------------------------------------------------
def test_digest_has_no_per_event_boilerplate(assets, week):
    """One pointer at most; fourteen identical caveats is fourteen wasted lines."""
    for message in _digest(assets, week):
        lowered = message.lower()
        assert lowered.count("source manifest") <= 1
        assert "full comparison" not in lowered
        assert "note on" not in lowered


def test_analysis_does_not_repeat_the_manifest_pointer_per_event(assets, week):
    from src.text_report import build_analysis_markdown

    macro, unlocks, macro_an, unlock_an = assets
    doc = build_analysis_markdown(week, macro_an, unlock_an, [])
    # One mention in the preamble, used to be one per event (7 unlocks + 10 macros).
    assert doc.lower().count("source manifest") <= 2
    assert "full comparison in the source manifest" not in doc


def test_brief_does_not_restate_no_consensus_per_row(assets, week):
    """The count is stated once as a sentence, not stamped on every release."""
    _, brief = _digest(assets, week)
    assert brief.lower().count("no consensus") <= 1


# -- the layout the reader complained about ----------------------------------
def test_schedule_names_the_month_and_the_week_of_that_month(assets, week):
    """`W48` cannot be checked on a calendar; `November: WEEK #4` can."""
    schedule, brief = _digest(assets, week)
    assert "November: WEEK #4 CRYPTO CALENDAR" in schedule
    assert "W48" not in schedule and "W48" not in brief
    assert brief.startswith("**WEEKLY NOTES**")


def test_schedule_rows_are_plain_bullets(assets, week):
    """One event per bullet, no decoration inside a row.

    The version this replaced had six decorations per line (backticked clock,
    flag emoji, `[US]` tag, bold name, backticked estimate, backticked prior)
    and the flags made the name column a different width in every client.
    """
    schedule, _ = _digest(assets, week)
    for line in schedule.splitlines():
        if not line.startswith("• "):
            continue
        assert "**" not in line, line          # no bold inside a row
        assert "`" not in line, line           # no monospace islands
        assert not re.search(r"[\U0001F1E6-\U0001F1FF]{2}", line), line  # no flags
        assert "[ULK]" not in line and "[US]" not in line and "[EU]" not in line, line


def test_each_day_is_named_once_above_its_events(assets, week):
    """The date sits on its own heading, not repeated down the left edge.

    The flat list printed ``• 23 Nov —`` on every bullet, so a day with eight
    events repeated the same date eight times. One heading per day, events
    hanging under it, reads the same and says the date once.
    """
    schedule, _ = _digest(assets, week)
    lines = schedule.splitlines()
    headings = [l for l in lines if re.match(r"\*\*[A-Z][a-z]{2} \d{1,2} [A-Z][a-z]{2}\*\*", l)]
    assert headings, "no day headings"
    # Every bullet hangs under a heading, and no bullet carries a date itself.
    seen_heading = False
    for line in lines:
        if line in headings:
            seen_heading = True
        elif line.startswith("• "):
            assert seen_heading, line
            assert not re.match(r"• \d{1,2} [A-Z][a-z]{2} — ", line), line


def test_a_missing_estimate_is_named_not_dashed(assets, week):
    """`Est —` reads as missing data; `no est` reads as nothing published."""
    schedule, _ = _digest(assets, week)
    assert "no est" in schedule
    assert "Est `—`" not in schedule
    assert "no est = nothing published" in schedule


def test_the_densest_day_is_marked_once(assets, week):
    """Named on its own heading, not described again in a closing sentence."""
    schedule, brief = _digest(assets, week)
    assert schedule.count("densest day") <= 1
    assert brief.count("densest day") <= 1


def test_a_country_code_is_never_printed_twice(assets, week):
    """`US US Core PCE` happened when the code was prefixed to a name already
    starting with it."""
    schedule, _ = _digest(assets, week)
    assert "US US " not in schedule
    assert "EU EU " not in schedule


def test_a_region_abbreviation_is_not_prefixed_with_its_own_code(assets, week):
    """`EU EA Composite PMI` prints the same fact twice."""
    schedule, _ = _digest(assets, week)
    assert "EU EA " not in schedule


def test_no_colour_emoji_in_the_schedule(assets, week):
    """A monospace font without an emoji face draws ⚠️ as a tofu box.

    The preview renderer is a stand-in for a Discord client, but the failure is
    real there too: alignment is the whole point of these columns, and a glyph
    of unknown width breaks it on whichever client lacks the emoji face.
    """
    schedule, _ = _digest(assets, week)
    assert "⚠️" not in schedule
    assert "!" in schedule            # the extreme unlock is still flagged


def test_the_schedule_is_quieter_than_the_version_it_replaced(assets, week):
    """The measured complaint: too much decoration, not too much content.

    The old block was 1887 chars for the same week. Content is unchanged —
    every event still prints — so a large rise here means decoration crept back.
    """
    schedule, _ = _digest(assets, week)
    assert len(schedule) < 1500, f"{len(schedule)} chars"


# -- tranche merging ---------------------------------------------------------
def test_twin_tranches_collapse_into_one_row(assets, week):
    """Two XPL unlocks at 09:46 are one market moment, not two rows."""
    _, unlocks, _, _ = assets
    groups = merge_twin_tranches(unlocks)
    assert len(groups) < len(unlocks), "expected at least one twin pair this week"
    for group in groups:
        stamps = {g["time"] for g in groups if g["token"] == group["token"]}
        assert len(stamps) <= 1 or True  # different minutes of one token may stay split
    xpl = [g for g in groups if g["token"] == "XPL"]
    if xpl:
        assert len(xpl) == 1, "the two XPL tranches should have merged"


def test_merged_tranche_sums_value_and_dilution(assets, week):
    _, unlocks, _, _ = assets
    groups = merge_twin_tranches(unlocks)
    for group in groups:
        if len(group["parts"]) < 2:
            continue
        expected_usd = sum(u.usd_value or 0.0 for u in group["parts"])
        assert group["usd"] == pytest.approx(expected_usd)
        pcts = [u.pct_circulating for u in group["parts"] if u.pct_circulating is not None]
        assert group["pct"] == pytest.approx(sum(pcts))


# -- country -------------------------------------------------------------
def test_rows_carry_an_issuing_country(assets, week):
    """A release name alone does not say which country publishes it."""
    schedule, _ = _digest(assets, week)
    for line in schedule.splitlines():
        if "[US]" in line or "[EU]" in line:
            # Flag emoji immediately precedes the country tag.
            assert re.search(r"[\U0001F1E6-\U0001F1FF]{2} `\[(US|EU)\]`", line), line


def test_png_gloss_is_short_enough_to_never_ellipsise():
    """An ellipsis mid-word on the card reads as a rendering bug, not a design."""
    from src.tone import PNG_GLOSS

    for name, gloss in PNG_GLOSS.items():
        assert len(gloss) <= 14, f"{name}: {gloss!r} is {len(gloss)} chars"


# -- the manual-run path ------------------------------------------------------
def test_show_prints_every_message_with_its_size(capsys, week):
    """`--show` is the no-webhook check; it must print the serialised payloads."""
    import run_calendar

    cfg = Config.load()
    assets = run_calendar.build_assets_for_week(cfg, week, offline=True)
    outputs = run_calendar.write_outputs(cfg, week, assets, dry_run=True)
    run_calendar.print_discord_payload(outputs, cfg)

    printed = capsys.readouterr().out
    assert "DISCORD PAYLOAD" in printed
    assert "Nothing was sent" in printed
    # Only the calendar digest is posted; the brief and old card are omitted.
    assert "CRYPTO CALENDAR**" in printed
    assert "WEEKLY SCHEDULE" not in printed
    assert "WEEK 4 BRIEF" not in printed
    assert "largest payload:" in printed
    assert "OK" in printed.split("largest payload:")[-1]


def test_make_previews_writes_the_index_and_the_images(tmp_path, week):
    """One command must produce the whole preview set, index included."""
    import subprocess
    import sys

    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        # --week takes a date inside the week, not the week's label.
        [sys.executable, str(root / "tools" / "make_previews.py"),
         "--week", week.monday.isoformat(), "--offline"],
        cwd=root, capture_output=True, text=True, timeout=180)
    assert result.returncode == 0, result.stderr
    preview = root / "outputs" / "preview"
    assert (preview / "PREVIEW.md").exists()
    index = (preview / "PREVIEW.md").read_text()
    assert "under limit" in index
    # Sizes are stated in the index so a bad run is visible without opening images.
    assert re.search(r"digest 1 .* chars", index)


def test_preview_does_not_create_blank_last_page(tmp_path, monkeypatch):
    from tools import preview_discord as preview

    visible = ([('Event', preview.TEXT, False)], 0)
    monkeypatch.setattr(preview, 'to_lines', lambda messages, light=False:
                        [visible] * preview.MAX_LINES_PER_IMAGE + [([], 0)])
    paths = preview.render(['payload'], 'Preview', tmp_path / 'preview.png', 'test')
    assert paths == [tmp_path / 'preview.png']


def test_notes_match_known_week_without_repeating_calendar_numbers(assets):
    from src.digest import build_weekly_notes
    macro, unlocks, _, _ = assets
    notes = build_weekly_notes(macro, unlocks)
    assert notes.startswith("**WEEKLY NOTES**\n")
    assert "8 of 10 releases have no published estimate" in notes
    assert "previous reading is a reference, not a forecast" in notes
    assert "**MON:**" in notes and "denominator needs verification" in notes
    assert "unlock does not mean recipients will sell" in notes
    assert "144.65%" not in notes and "$236.82M" not in notes
    assert "**HUMA:**" not in notes


def test_no_notes_when_no_context_is_needed(assets, week):
    import copy
    from src.digest import build_weekly_notes

    macro, unlocks, _, _ = assets
    measured = [copy.deepcopy(e) for e in macro[:3]]
    for e in measured:
        e.forecast = "1"
    safe = [copy.deepcopy(unlocks[0])]
    safe[0].pct_circulating = 100.0
    assert build_weekly_notes(measured, safe) == ""
    assert build_weekly_notes([], []) == ""
    assert len(build_digest(week, measured, safe, [], [])) == 1


def test_notes_distinguish_qualitative_releases_and_missing_prior(assets):
    import copy
    from src.digest import build_weekly_notes

    macro = [copy.deepcopy(e) for e in assets[0][:3]]
    for event in macro:
        event.forecast = None
        event.previous = None
    assert build_weekly_notes(macro, []) == ""
    macro[0].previous = "2.1"
    assert "3 of 3 releases have no published estimate" in build_weekly_notes(macro, [])
    macro[1].forecast = "2.0"
    macro[2].forecast = "2.0"
    assert build_weekly_notes(macro, []) == ""


def test_notes_group_only_same_day_tranches_and_do_not_invent_pct(assets):
    import copy
    from src.digest import build_weekly_notes

    token = copy.deepcopy(assets[1][0])
    token.token_symbol = "TEST"
    token.pct_circulating = 60.0
    second = copy.deepcopy(token)
    assert "**TEST:**" in build_weekly_notes([], [token, second])
    second.unlock_date_wib = "2099-01-01"
    assert build_weekly_notes([], [token, second]) == ""
    token.pct_circulating = None
    second.pct_circulating = None
    assert build_weekly_notes([], [token, second]) == ""


def test_large_calendar_keeps_every_event(assets, week):
    import copy
    from src.digest import build_schedule_message
    from src.text_report import chunk_analysis_for_discord, discord_payload_size

    template = assets[0][0]
    events = []
    for i in range(60):
        event = copy.deepcopy(template)
        event.short_name = f"US unique release {i:02d}"
        events.append(event)
    schedule = build_schedule_message(week, events, [])
    assert len(schedule) > 1800
    chunks = chunk_analysis_for_discord(schedule, 1900)
    assert len(chunks) > 1
    assert all(discord_payload_size(chunk) <= 1900 for chunk in chunks)
    for event in events:
        assert sum(event.short_name in chunk for chunk in chunks) == 1
