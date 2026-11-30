"""The keyless macro feed is real data, but never a guarantee of completeness."""
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

import src.providers as providers
from src.config import Config
from src.economic_calendar import collect_macro_events
from src.providers import FetchResult, ProviderError, resolve_dataset
from src.timezone_handler import resolve_week

WEEK = resolve_week('2026-12-08')


def cfg(tmp_path):
    return Config({'paths': {'data': str(tmp_path / 'data'), 'outputs': str(tmp_path / 'outputs')},
                   'providers': {'macro': 'biquote', 'unlocks': 'auto'}})


def row(time='2026-12-09T19:00:00Z', name='Fed Interest Rate Decision', **kw):
    return {'id': 'mql5:one', 'countryCode': 'US', 'currency': 'USD', 'name': name,
            'time': time, 'importance': 'high', 'timeMode': 'exact', 'unit': 'percent',
            'multiplier': 'none', 'forecast': None, 'previous': 4.0, 'actual': None,
            'source': 'mql5', 'sourceUrl': 'https://www.federalreserve.gov', **kw}


def test_full_week_wib_bounds_and_normalization(tmp_path, monkeypatch):
    calls = []
    def fake(url, **kwargs):
        params = parse_qs(urlsplit(url).query)
        calls.append(params)
        start = datetime.fromisoformat(params['from'][0])
        return [row()] if start.date().isoformat() == '2026-12-09' else []
    monkeypatch.setattr(providers, '_http_json', fake)
    result = resolve_dataset(cfg(tmp_path), 'macro', WEEK.label)
    assert result.available and result.origin == 'http:biquote' and len(calls) == 7
    assert datetime.fromisoformat(calls[0]['from'][0]) == datetime(2026, 12, 6, 17, tzinfo=timezone.utc)
    assert datetime.fromisoformat(calls[-1]['to'][0]).date().isoformat() == '2026-12-13'
    event, = collect_macro_events(result, WEEK)
    assert event.time_wib == '02:00' and event.date_wib == '2026-12-10'
    assert event.previous == '4.0%' and event.forecast is None and event.importance == 'HIGH'
    assert event.provenance.source_name == 'biquote economic calendar'
    assert event.provenance.source_url == 'https://www.federalreserve.gov'
    assert event.event_id == 'biquote:mql5:one'
    assert result.payload == resolve_dataset(cfg(tmp_path), 'macro', WEEK.label, allow_live=False).payload


def test_failures_and_truncation_never_become_zero(tmp_path, monkeypatch):
    for payload in ({'error': 'failed'}, [row()] * 500, []):
        monkeypatch.setattr(providers, '_http_json', lambda *a, **k: payload)
        result = resolve_dataset(cfg(tmp_path), 'macro', WEEK.label, bypass_cache=True)
        assert not result.available
    def fail(*a, **k):
        raise ProviderError('http', 403)
    monkeypatch.setattr(providers, '_http_json', fail)
    result = resolve_dataset(cfg(tmp_path), 'macro', WEEK.label, bypass_cache=True)
    assert not result.available and 'HTTP 403' in result.note


def test_unknown_time_is_not_falsely_placed_or_lost_as_complete(tmp_path, monkeypatch):
    import run_calendar
    tentative = row(); tentative.update({'id': 'mql5:two', 'name': 'CPI y/y', 'timeMode': 'tentative'})
    exact = row()
    macro = FetchResult({'biquote_events': [tentative, exact]}, 'http:biquote', is_live=True)
    monkeypatch.setattr(run_calendar, 'resolve_dataset', lambda cfg, kind, *a, **k:
                        macro if kind == 'macro' else FetchResult({'unlocks': []}, 'unavailable', available=False))
    assets = run_calendar.build_assets_for_week(cfg(tmp_path), WEEK, offline=True)
    assert not assets['availability']['macro'] and len(assets['macro_events']) == 1
    assert 'WIB date cannot be confirmed' in assets['origins']['macro']
    result = run_calendar.write_outputs(cfg(tmp_path), WEEK, assets, dry_run=True)
    assert 'macro unavailable' in result['digest'][0] and 'Interest Rate Decision' in result['digest'][0]
    assert '1 relevant macro event(s) omitted' in result['digest'][0]
    assert not result['image_available']


def test_values_and_names_do_not_collapse_distinct_releases():
    a = row(name='CPI m/m'); a['forecast'] = 0.0
    b = row(name='CPI y/y'); b['id'] = 'mql5:two'; b['previous'] = None
    events = collect_macro_events(FetchResult({'biquote_events': [a, b]}, 'http:biquote'), WEEK)
    assert {e.short_name for e in events} == {'CPI m/m', 'CPI y/y'}
    assert next(e for e in events if e.short_name == 'CPI m/m').forecast == '0.0%'
    assert next(e for e in events if e.short_name == 'CPI y/y').previous is None


def test_out_of_window_and_malformed_rows_are_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(providers, '_http_json', lambda *a, **k: [row()])
    result = resolve_dataset(cfg(tmp_path), 'macro', WEEK.label, bypass_cache=True)
    assert not result.available and 'outside the requested window' in result.note
    monkeypatch.setattr(providers, '_http_json', lambda *a, **k: [{'time': '2026-12-07T00:00:00Z'}])
    assert not resolve_dataset(cfg(tmp_path), 'macro', WEEK.label, bypass_cache=True).available
