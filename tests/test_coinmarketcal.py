from urllib.parse import parse_qs, urlsplit

from src.coinmarketcal import fetch_unlock_mentions, format_mentions
from src.config import Config
from src.providers import ProviderError
from src.timezone_handler import resolve_week

WEEK = resolve_week('2026-12-01')


def cfg():
    return Config({'providers': {'coinmarketcal_key_env': 'TEST_CMC_KEY'}})


def row(title='~6% Supply Unlock', date='By 04 Dec 2026', id='1'):
    return {'id': id, 'title': title, 'displayedDate': date, 'coins': [{'symbol': 'abc'}],
            'url': f'https://coinmarketcal.com/event/test-{id}'}


def test_page_search_preserves_source_dates_and_no_structured_claim(monkeypatch):
    import src.coinmarketcal as cmc
    monkeypatch.setenv('TEST_CMC_KEY', 'never-log-this')
    calls = []
    def fake(url, headers, timeout):
        calls.append((url, headers))
        cursor = parse_qs(urlsplit(url).query).get('cursor')
        if not cursor:
            return {'data': [row(), row('Unrelated release', id='2')], 'meta': {'cursor': 'next'}}
        return {'data': [row(), row('Token Unlock', 'Q4 2026', '3')], 'meta': {'cursor': None}}
    monkeypatch.setattr(cmc, '_http_json', fake)
    result = fetch_unlock_mentions(cfg(), WEEK.label)
    assert result.ok and len(result.events) == 2 and len(calls) == 2
    params = parse_qs(urlsplit(calls[0][0]).query)
    assert params['keyword'] == ['unlock'] and 'categories' not in params
    assert calls[0][1]['x-api-key'] == 'never-log-this'
    assert 'never-log-this' not in calls[0][0]
    assert 'By 04 Dec 2026' in format_mentions(result)
    assert 'Q4 2026' in format_mentions(result)
    assert 'ABC ·' in format_mentions(result)
    assert 'partial' in format_mentions(result).lower()
    assert 'not confirmed WIB' in format_mentions(result)


def test_empty_and_failure_are_distinct_and_no_key_leaks(monkeypatch):
    import src.coinmarketcal as cmc
    monkeypatch.setenv('TEST_CMC_KEY', 'sensitive')
    monkeypatch.setattr(cmc, '_http_json', lambda *a, **k: {'data': [], 'meta': {'cursor': None}})
    text = format_mentions(fetch_unlock_mentions(cfg(), WEEK.label))
    assert 'does not mean there are no unlocks' in text
    def fail(*a, **k):
        raise ProviderError('http', 403)
    monkeypatch.setattr(cmc, '_http_json', fail)
    text = format_mentions(fetch_unlock_mentions(cfg(), WEEK.label))
    assert 'HTTP 403' in text and 'sensitive' not in text


def test_bad_pagination_does_not_publish_partial_result(monkeypatch):
    import src.coinmarketcal as cmc
    monkeypatch.setenv('TEST_CMC_KEY', 'secret')
    monkeypatch.setattr(cmc, '_http_json', lambda *a, **k: {'data': [row()], 'meta': {'cursor': 'same'}})
    result = fetch_unlock_mentions(cfg(), WEEK.label)
    assert not result.ok and not result.events and 'pagination' in result.note


def test_reject_unsafe_urls_and_sanitize_mentions(monkeypatch):
    import src.coinmarketcal as cmc
    monkeypatch.setenv('TEST_CMC_KEY', 'secret')
    item = row('@everyone unlock [test]')
    monkeypatch.setattr(cmc, '_http_json', lambda *a, **k: {'data': [item], 'meta': {'cursor': None}})
    assert '@everyone' not in format_mentions(fetch_unlock_mentions(cfg(), WEEK.label))
    item['url'] = 'https://coinmarketcal.com/event/test?x=@everyone'
    assert not fetch_unlock_mentions(cfg(), WEEK.label).ok


def test_integration_does_not_mark_unlocks_available_or_publish_image(tmp_path, monkeypatch):
    import run_calendar
    import src.coinmarketcal as cmc
    monkeypatch.setenv('TEST_CMC_KEY', 'secret')
    monkeypatch.setattr(cmc, '_http_json', lambda *a, **k: {'data': [row()], 'meta': {'cursor': None}})
    config = cfg()
    config._data['paths'] = {'data': str(tmp_path / 'data'), 'outputs': str(tmp_path / 'outputs')}
    assets = run_calendar.build_assets_for_week(config, WEEK)
    out = run_calendar.write_outputs(config, WEEK, assets, dry_run=True)
    assert assets['availability']['unlocks'] is False
    assert out['image_available'] is False
    assert 'POSSIBLE UNLOCK EVENTS' in out['digest'][-1]
    assert 'unlock data unavailable' not in out['digest'][-1]
    assert 'Unlock data unavailable' in out['digest'][0]
