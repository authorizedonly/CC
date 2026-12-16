from datetime import datetime, timezone

from src.alphagrowth import UnlockFeed
from src.calendar_discord import build_compact_calendar
from src.calendar_selection import select_highlights
from src.economic_calendar import collect_macro_events
from src.providers import FetchResult
from src.timezone_handler import resolve_week, wib
from src.text_report import chunk_analysis_for_discord, discord_payload_size
from tests.test_alphagrowth import item, page, fetch
from tests.test_biquote import row

WEEK = resolve_week('2026-12-08')


def test_single_chronological_list_combines_macros_and_tracked_unlocks(monkeypatch):
    first = row(time='2026-12-08T20:00:00Z', name='CPI m/m')
    second = row(time='2026-12-10T19:00:00Z', name='Core PPI m/m'); second['id'] = 'two'
    macro = collect_macro_events(FetchResult({'biquote_events': [second, first]}, 'test'), WEEK)
    feed = fetch(monkeypatch, page([item(token='Alpha', pct_of_circulating=1.5)]))
    selected = select_highlights(macro, [], feed)
    text = build_compact_calendar(WEEK, selected, {'macro': True, 'unlocks': False},
                                  image_available=True, macro_renderable=True)
    assert text.startswith('**December: WEEK #2 CRYPTO CALENDAR**\n\n• 9 Dec — CPI m/m · 03:00 WIB')
    assert text.index('9 Dec — CPI') < text.index('10 Dec — Alpha Token Unlock') < text.index('11 Dec — Core PPI')
    assert '12:18 WIB · 1.5% circ. · Impact: Low' in text
    assert 'Data: AlphaGrowth (alphagrowth.io)' in text and 'partial tracked projects' in text
    assert '**Thu' not in text and 'TRACKED SCHEDULES' not in text
    assert 'image withheld' not in text


def test_unavailable_uncertain_and_remaining_statuses_are_explicit(monkeypatch):
    feed = UnlockFeed(True, False, 'network error')
    selected = select_highlights([], [], feed)
    text = build_compact_calendar(WEEK, selected, {'macro': False, 'unlocks': False},
                                  image_available=False, macro_renderable=False,
                                  remaining_from=datetime(2026, 12, 9, 19, tzinfo=wib()))
    assert 'No selected highlights to display.' in text
    assert 'Macro data unavailable.' in text and 'Unlock data unavailable.' in text
    assert 'image withheld' in text and 'earlier events not included' in text
    assert '0 unlocks' not in text
    text = build_compact_calendar(WEEK, selected, {'macro': False, 'unlocks': False},
                                  image_available=False, macro_renderable=True, macro_unplaced=2)
    assert 'Macro coverage partial' in text and '2 event(s) omitted' in text


def test_untrusted_names_are_escaped_and_duplicate_tranches_distinguished(monkeypatch):
    rows = [item(token='@everyone **Name**', pct_of_circulating=1.5,
                 allocations=[{'recipient': r, 'unlock_type': 'cliff'}])
            for r in ('Team', 'Investor')]
    selected = select_highlights([], [], fetch(monkeypatch, page(rows)))
    text = build_compact_calendar(WEEK, selected, {'macro': True, 'unlocks': False},
                                  image_available=True, macro_renderable=True)
    assert '@everyone' not in text and r'\*\*Name\*\*' in text
    assert 'Impact: Low · Team' in text and 'Impact: Low · Investor' in text
    assert text.count('Token Unlock') == 2


def test_many_bullets_split_without_losing_dates_or_source(monkeypatch):
    rows = [item(token=f'Project {i}', pct_of_circulating=1.5) for i in range(45)]
    selected = select_highlights([], [], fetch(monkeypatch, page(rows)))
    text = build_compact_calendar(WEEK, selected, {'macro': True, 'unlocks': False},
                                  image_available=True, macro_renderable=True)
    chunks = chunk_analysis_for_discord(text, 1900)
    assert len(chunks) > 1 and all(discord_payload_size(c) <= 1900 for c in chunks)
    combined = '\n'.join(chunks)
    for i in range(45):
        assert combined.count(f'10 Dec — Project {i} Token Unlock') == 1
    assert 'Data: AlphaGrowth' in combined
