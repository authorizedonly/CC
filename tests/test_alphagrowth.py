from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

import src.alphagrowth as ag
from src.config import Config
from src.providers import ProviderError

NOW = datetime(2026, 11, 30, 5, 30, tzinfo=timezone.utc)
WEEK = '2026-12-07_to_2026-12-13'


def item(token='Delysium', unlock_at='2026-12-10T05:18:12Z', **updates):
    row = {'token': token, 'project': {'symbol': 'DES'}, 'gecko_id': 'delysium',
           'unlock_at': unlock_at, 'schedule_as_of': '2026-11-30T05:20:30Z',
           'price_as_of': '2026-11-30T04:03:54Z', 'implausible': False,
           'allocations': [{'recipient': 'Team', 'unlock_type': 'cliff'}],
           'tokens': 25000000, 'pct_of_circulating': .96, 'value_usd': 74656,
           'weekly_rate_change': None}
    row.update(updates)
    return row


def page(rows, page=1, total=None):
    if total is None:
        total = len(rows)
    return {'page': page, 'per_page': 50, 'total': total, 'total_pages': (total + 49) // 50,
            'unlocks': rows, 'source': {'name': 'AlphaGrowth', 'as_of': '2026-11-30T05:20:36Z'}}


def fetch(monkeypatch, payload):
    monkeypatch.setattr(ag, '_http_json', lambda *a, **k: payload)
    return ag.fetch_unlock_feed(Config({}), WEEK, NOW)


def test_pagination_wib_and_no_unverified_symbol(monkeypatch):
    calls = []
    first = [item(unlock_at='2026-12-03T12:00:00Z') for _ in range(50)]
    def fake(url, **kwargs):
        p = int(parse_qs(urlsplit(url).query)['page'][0]); calls.append(p)
        return page(first if p == 1 else [item()], p, 51)
    monkeypatch.setattr(ag, '_http_json', fake)
    result = ag.fetch_unlock_feed(Config({}), WEEK, NOW)
    assert result.ok and calls == [1, 2] and len(result.events) == 1
    text = ag.format_unlock_feed(result)
    assert 'Delysium 12:18' in text and 'DES' not in text
    assert 'Impact: Low' in text and '25,000,000.00 tokens' in text
    assert 'Data: AlphaGrowth (alphagrowth.io)' in text and 'Partial coverage' in text


def test_linear_changes_not_cliff_and_missing_never_zero(monkeypatch):
    linear = item(token='Solana', tokens=None, pct_of_circulating=None, value_usd=None,
                  weekly_rate_change=-4300, allocations=[{'recipient': 'Staking', 'unlock_type': 'linear_rate_change'}])
    cliff = item(value_usd=None, pct_of_circulating=None)
    result = fetch(monkeypatch, page([linear, cliff]))
    text = ag.format_unlock_feed(result)
    assert result.ok and 'linear rate change -4,300.00 tokens/week' in text
    assert 'value unavailable' in text and 'Impact: Not computable' in text


def test_stale_price_is_not_presented_as_current(monkeypatch):
    result = fetch(monkeypatch, page([item(price_as_of='2026-11-01T00:00:00Z')]))
    assert result.ok and result.events[0]['value_usd'] is None


def test_data_failure_never_becomes_empty_complete(monkeypatch):
    for payload in [page([item(schedule_as_of='2026-11-01T00:00:00Z')]),
                    page([item(tokens=None)]), page([item(allocations=[{'unlock_type': 'unknown'}])]),
                    {'unlocks': []}, page([], total=51)]:
        result = fetch(monkeypatch, payload)
        assert not result.ok and result.events == []
    def fail(*args, **kwargs):
        raise ProviderError('http', 429)
    monkeypatch.setattr(ag, '_http_json', fail)
    result = ag.fetch_unlock_feed(Config({}), WEEK, NOW)
    assert not result.ok and '429' in result.note


def test_future_only_and_no_results(monkeypatch):
    result = fetch(monkeypatch, page([]))
    assert result.ok and 'does not establish' in ag.format_unlock_feed(result)
    result = ag.fetch_unlock_feed(Config({}), WEEK, datetime(2026, 12, 8, tzinfo=timezone.utc))
    assert not result.ok and 'full requested week' in result.note


def test_partial_results_keep_image_withheld(tmp_path, monkeypatch):
    import run_calendar
    from src.providers import FetchResult
    from src.timezone_handler import resolve_week
    cfg = Config({'paths': {'data': str(tmp_path / 'data'), 'outputs': str(tmp_path / 'out')},
                  'providers': {'alphagrowth_partial': True}})
    monkeypatch.setattr(run_calendar, 'resolve_dataset', lambda c, k, *a, **kw:
                        FetchResult({'events': []}, 'test') if k == 'macro' else FetchResult({'unlocks': []}, 'unavailable', available=False))
    partial = fetch(monkeypatch, page([item()]))
    monkeypatch.setattr(run_calendar, 'fetch_unlock_feed', lambda *a: partial)
    week = resolve_week('2026-12-08')
    assets = run_calendar.build_assets_for_week(cfg, week)
    out = run_calendar.write_outputs(cfg, week, assets, dry_run=True)
    assert not assets['availability']['unlocks'] and not out['image_available']
    assert any('Delysium' in x and 'Partial coverage' in x for x in out['digest'])


def test_partial_feed_publishes_in_chunks_with_no_image(tmp_path, monkeypatch):
    import src.discord_publisher as dp
    from src.discord_publisher import DiscordPublisher
    from src.text_report import discord_payload_size
    cfg = Config({'discord': {'webhook_url_env': 'TEST_ALPHA_WEBHOOK', 'post_digest': True,
                               'post_image': True, 'inter_message_delay_seconds': 0, 'max_message_chars': 1900}})
    monkeypatch.setenv('TEST_ALPHA_WEBHOOK', 'https://discord.com/api/webhooks/1/test')
    monkeypatch.setattr(dp, '_post_multipart', lambda *a, **k: (_ for _ in ()).throw(AssertionError('image must be withheld')))
    sent = []
    monkeypatch.setattr(dp, '_post', lambda url, payload, headers: (sent.append(payload['content']), (200, {}))[1])
    events = [item(token=f'Project {i}') for i in range(30)]
    feed = fetch(monkeypatch, page(events))
    text = ag.format_unlock_feed(feed)
    result = DiscordPublisher(cfg).publish(None, '', '', '', enabled=True,
                                           digest=['calendar', text], include_image=False)
    assert result.ok and not result.image_uploaded and len(sent) > 2
    assert all(discord_payload_size(chunk) <= 1900 for chunk in sent)
    assert all(f'Project {i}' in '\n'.join(sent) for i in range(30))
    assert 'Data: AlphaGrowth' in '\n'.join(sent)
