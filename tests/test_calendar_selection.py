from datetime import date

from src.alphagrowth import UnlockFeed
from src.calendar_selection import select_highlights
from src.economic_calendar import collect_macro_events
from src.providers import FetchResult
from src.timezone_handler import week_from_monday
from tests.test_biquote import row

WEEK = week_from_monday(date(2026, 12, 7))


def event(name, **updates):
    data = row(name=name, time='2026-12-09T19:00:00Z')
    data.update(updates)
    return data


def unlock(name, kind='cliff', pct=None, usd=None):
    return {'token': name, 'kind': kind, 'pct_circulating': pct, 'value_usd': usd}


def test_editorial_selection_is_explicit_and_preserves_unfiltered_input():
    entries = [event('Core CPI m/m'), event('PPI y/y'), event('Fed Interest Rate Decision'),
               event('Consumer Confidence'), event('CPI y/y', countryCode='EU'),
               event('CPI m/m', importance='low'), event('Fed speaks on CPI')]
    for i, entry in enumerate(entries):
        entry['id'] = str(i)
    macros = collect_macro_events(FetchResult({'biquote_events': entries}, 'test'), WEEK)
    events = [unlock('Large float', pct=1), unlock('Large dollars', pct=None, usd=10_000_000),
              unlock('Small', pct=.99, usd=9_999_999), unlock('Unknown'),
              unlock('Linear', kind='linear', pct=30, usd=100_000_000)]
    feed = UnlockFeed(True, True, 'partial', events, '2026-12-01T00:00:00Z')
    result = select_highlights(macros, [], feed)
    assert {m.event_name for m in result.macro} == {'Core CPI m/m', 'PPI y/y', 'Fed Interest Rate Decision'}
    assert [e['token'] for e in result.partial.events] == ['Large float', 'Large dollars']
    assert len(feed.events) == 5 and len(macros) == 7
    assert result.partial.ok and result.partial.as_of == feed.as_of


def test_selection_is_not_a_false_no_events_claim():
    from src.alphagrowth import format_unlock_feed_messages
    feed = UnlockFeed(True, True, 'partial', [unlock('Small', pct=.1)], '2026-12-01T00:00:00Z')
    selected = select_highlights([], [], feed)
    text = '\n'.join(format_unlock_feed_messages(selected.partial, highlights=True))
    assert 'No tracked unlocks met the highlight criteria' in text
    assert 'No tracked events returned' not in text


def test_dense_image_keeps_macro_and_unlock_time_and_marks_overflow(tmp_path, monkeypatch):
    from src.calendar_renderer import CalendarRenderer
    from src.featured_calendar import render_featured
    rows = [event('Core CPI y/y', time='2026-12-09T20:30:00Z')]
    macros = collect_macro_events(FetchResult({'biquote_events': rows}, 'test'), WEEK)
    events = [dict(unlock(f'Project {i}', pct=1.5, usd=100), unlock_at='2026-12-09T01:00:00Z')
              for i in range(12)]
    texts = []
    original = CalendarRenderer._txt
    def capture(self, draw, xy, text, *args, **kwargs):
        texts.append(text)
        return original(self, draw, xy, text, *args, **kwargs)
    monkeypatch.setattr(CalendarRenderer, '_txt', capture)
    path = tmp_path / 'calendar.png'
    render_featured(WEEK, macros, [], path, partial_events=events)
    assert path.is_file()
    assert any('CPI' in text for text in texts)
    assert any('Project' in text for text in texts)
    assert any('more · see Discord text' in text for text in texts)
    assert '03:30' in texts  # source UTC converted to WIB, never lost on long titles
    assert any('AlphaGrowth' in text and 'partial' in text.lower() for text in texts)


def test_discord_highlights_keep_impact_labels_and_full_local_schedule(tmp_path, monkeypatch):
    import run_calendar
    from src.config import Config
    from src.providers import FetchResult
    from tests.test_alphagrowth import fetch, item, page
    cfg = Config({'paths': {'data': str(tmp_path / 'data'), 'outputs': str(tmp_path / 'out')},
                  'providers': {'alphagrowth_partial': True}})
    cpi = event('Core CPI m/m')
    excluded_macro = event('Consumer Confidence'); excluded_macro['id'] = 'excluded'
    monkeypatch.setattr(run_calendar, 'resolve_dataset', lambda c, k, *a, **kw:
                        FetchResult({'biquote_events': [cpi, excluded_macro]}, 'http:biquote') if k == 'macro'
                        else FetchResult({'unlocks': []}, 'unavailable', available=False))
    feed = fetch(monkeypatch, page([item(token='Large', pct_of_circulating=1.5),
                                    item(token='Small', pct_of_circulating=.2)]))
    monkeypatch.setattr(run_calendar, 'fetch_unlock_feed', lambda *a: feed)
    assets = run_calendar.build_assets_for_week(cfg, WEEK)
    out = run_calendar.write_outputs(cfg, WEEK, assets, dry_run=True)
    text = '\n'.join(out['digest'])
    assert 'Core CPI' in text and 'Impact: High' in text
    assert 'Large' in text and 'Small' not in text
    assert 'Consumer Confidence' not in text
    assert any(e.event_name == 'Consumer Confidence' for e in assets['macro_events'])
    assert 'Small' in out['schedule'] and 'Selected highlights' in text
    assert out['manifest']['calendar_highlights']['macro_count'] == 1
    assert out['manifest']['calendar_highlights']['unlock_count'] == 1
