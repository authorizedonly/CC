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
    assert '**12:18 · Delysium**' in text and 'DES' not in text
    assert 'Impact: Low' in text and '25,000,000 tokens' in text
    assert 'Data: AlphaGrowth (alphagrowth.io)' in text and 'Partial coverage' in text


def test_linear_changes_not_cliff_and_missing_never_zero(monkeypatch):
    linear = item(token='Solana', tokens=None, pct_of_circulating=None, value_usd=None,
                  weekly_rate_change=-4300, allocations=[{'recipient': 'Staking', 'unlock_type': 'linear_rate_change'}])
    cliff = item(value_usd=None, pct_of_circulating=None)
    result = fetch(monkeypatch, page([linear, cliff]))
    text = ag.format_unlock_feed(result)
    assert result.ok and 'Linear rate change\n  -4,300 tokens/week' in text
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


def test_partial_results_make_labelled_image(tmp_path, monkeypatch):
    import run_calendar
    from src.providers import FetchResult
    from src.timezone_handler import resolve_week
    cfg = Config({'paths': {'data': str(tmp_path / 'data'), 'outputs': str(tmp_path / 'out')},
                  'providers': {'alphagrowth_partial': True}})
    monkeypatch.setattr(run_calendar, 'resolve_dataset', lambda c, k, *a, **kw:
                        FetchResult({'events': []}, 'test') if k == 'macro' else FetchResult({'unlocks': []}, 'unavailable', available=False))
    partial = fetch(monkeypatch, page([item(pct_of_circulating=1.32)]))
    monkeypatch.setattr(run_calendar, 'fetch_unlock_feed', lambda *a: partial)
    week = resolve_week('2026-12-08')
    assets = run_calendar.build_assets_for_week(cfg, week)
    out = run_calendar.write_outputs(cfg, week, assets, dry_run=True)
    assert not assets['availability']['unlocks'] and out['image_available']
    assert 'Unlocks: partial tracked projects' not in out['digest'][0]
    assert 'Outlook withheld' in out['outlook']
    assert any('### • 10 Dec — Delysium' in x for x in out['digest'])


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


def test_partial_png_is_labelled_and_displays_real_cards(tmp_path, monkeypatch):
    import run_calendar
    from src.calendar_renderer import CalendarRenderer
    from src.providers import FetchResult
    from src.timezone_handler import resolve_week
    cfg = Config({'paths': {'data': str(tmp_path / 'data'), 'outputs': str(tmp_path / 'out')},
                  'providers': {'alphagrowth_partial': True}})
    monkeypatch.setattr(run_calendar, 'resolve_dataset', lambda c, k, *a, **kw:
                        FetchResult({'events': []}, 'test') if k == 'macro' else FetchResult({'unlocks': []}, 'unavailable', available=False))
    linear = item(token='Solana', tokens=None, pct_of_circulating=None, value_usd=None,
                  weekly_rate_change=-4300, allocations=[{'recipient': 'Staking', 'unlock_type': 'linear_rate_change'}])
    feed = fetch(monkeypatch, page([item(pct_of_circulating=1.32), linear]))
    monkeypatch.setattr(run_calendar, 'fetch_unlock_feed', lambda *a: feed)
    texts, cards = [], []
    text, row = CalendarRenderer._txt, CalendarRenderer._row
    def capture_text(self, draw, xy, value, *args, **kwargs):
        texts.append(value)
        return text(self, draw, xy, value, *args, **kwargs)
    def capture_card(self, draw, x0, x1, y, card, *args, **kwargs):
        cards.append(card)
        return row(self, draw, x0, x1, y, card, *args, **kwargs)
    monkeypatch.setattr(CalendarRenderer, '_txt', capture_text)
    monkeypatch.setattr(CalendarRenderer, '_row', capture_card)
    week = resolve_week('2026-12-08')
    assets = run_calendar.build_assets_for_week(cfg, week)
    out = run_calendar.write_outputs(cfg, week, assets)
    assert out['png'].exists() and out['image_available']
    assert any('partial' in t.lower() and 'AlphaGrowth' in t for t in texts)
    assert any('Delysium' in t for t in texts)
    assert any('1.32% circ.' in t and 'Impact:' in t for t in texts)
    assert not any('Solana' in t for t in texts)
    assert 'Solana' in out['schedule']
    assert not out['manifest']['dataset_availability']['unlocks']
    assert 'Outlook withheld' in out['outlook']


def test_macro_or_partial_source_failure_blocks_image(tmp_path, monkeypatch):
    import run_calendar
    from src.providers import FetchResult
    from src.timezone_handler import resolve_week
    cfg = Config({'paths': {'data': str(tmp_path / 'data'), 'outputs': str(tmp_path / 'out')},
                  'providers': {'alphagrowth_partial': True}})
    partial = fetch(monkeypatch, page([item()]))
    monkeypatch.setattr(run_calendar, 'fetch_unlock_feed', lambda *a: partial)
    def unavailable(c, kind, *a, **kw):
        return FetchResult({'events' if kind == 'macro' else 'unlocks': []}, 'unavailable', available=False)
    monkeypatch.setattr(run_calendar, 'resolve_dataset', unavailable)
    week = resolve_week('2026-12-08')
    assets = run_calendar.build_assets_for_week(cfg, week)
    assert not run_calendar.write_outputs(cfg, week, assets, dry_run=True)['image_available']
    partial.ok = False
    monkeypatch.setattr(run_calendar, 'resolve_dataset', lambda c, k, *a, **kw:
                        FetchResult({'events': []}, 'test') if k == 'macro' else FetchResult({'unlocks': []}, 'unavailable', available=False))
    assets = run_calendar.build_assets_for_week(cfg, week)
    assert not run_calendar.write_outputs(cfg, week, assets, dry_run=True)['image_available']


def test_partial_publish_sends_uncaptioned_png_last_and_keeps_incomplete_exit(tmp_path, monkeypatch):
    import run_calendar
    import src.discord_publisher as dp
    from src.providers import FetchResult
    from src.coinmarketcal import EventSearch
    cfg = Config({'paths': {'data': str(tmp_path / 'data'), 'outputs': str(tmp_path / 'out')},
                  'providers': {'alphagrowth_partial': True},
                  'discord': {'webhook_url_env': 'TEST_ALPHA_WEBHOOK', 'auto_post': True,
                              'post_digest': True, 'post_image': True,
                              'inter_message_delay_seconds': 0, 'max_message_chars': 1900}})
    monkeypatch.setattr(run_calendar.Config, 'load', lambda *a: cfg)
    monkeypatch.setenv('TEST_ALPHA_WEBHOOK', 'https://discord.com/api/webhooks/1/test')
    monkeypatch.setattr(run_calendar, 'resolve_dataset', lambda c, k, *a, **kw:
                        FetchResult({'events': []}, 'test') if k == 'macro' else FetchResult({'unlocks': []}, 'unavailable', available=False))
    feed = fetch(monkeypatch, page([item(token=f'Project {i}', pct_of_circulating=1.32) for i in range(30)]))
    monkeypatch.setattr(run_calendar, 'fetch_unlock_feed', lambda *a: feed)
    monkeypatch.setattr(run_calendar, 'fetch_unlock_mentions', lambda *a: EventSearch())
    sent = []
    monkeypatch.setattr(dp, '_post', lambda url, payload, headers: (sent.append(('text', payload['content'])), (200, {}))[1])
    monkeypatch.setattr(dp, '_post_multipart', lambda url, fields, path, headers:
                        (sent.append(('image', fields, path.read_bytes())), (200, {}))[1])
    code = run_calendar.main(['--week', '2026-12-08', '--publish', '--quiet'])
    assert code == 1  # complete unlock coverage is still unavailable
    assert sent[-1][0] == 'image' and sent[-1][1]['content'] == ''
    assert sent[-1][2].startswith(b'\x89PNG')
    assert all(message[0] == 'text' for message in sent[:-1])
    all_text = '\n'.join(message[1] for message in sent[:-1])
    assert 'Unlocks: partial tracked projects' not in all_text
    assert 'image withheld' not in all_text
    assert all(f'Project {i}' in all_text for i in range(30))


def test_partial_card_keeps_tiny_values_distinct_from_zero():
    from src.calendar_renderer import partial_unlock_to_card
    event = {'unlock_at': '2026-12-10T05:18:12Z', 'token': 'Example',
             'kind': 'linear', 'weekly_rate_change': 0.00001}
    assert '0.00 tokens' not in partial_unlock_to_card(event).values
    event.update(kind='cliff', value_usd=0.001, pct_circulating=None)
    assert '<$0.01' in partial_unlock_to_card(event).values


def test_partial_overflow_is_labelled_and_macro_categories_remain_visible(tmp_path, monkeypatch):
    from pathlib import Path
    from src.calendar_renderer import CalendarRenderer, render_week
    from src.config import Config
    from src.economic_calendar import collect_macro_events
    from src.providers import resolve_dataset
    from src.timezone_handler import resolve_week
    cfg = Config.load()
    week = resolve_week('2026-11-23')
    macro = collect_macro_events(resolve_dataset(cfg, 'macro', week.label, allow_live=False), week)
    events = [{'token': f'Project {i}', 'unlock_at': '2026-11-25T05:18:12Z', 'kind': 'cliff',
               'value_usd': 100, 'pct_circulating': 1} for i in range(40)]
    texts, cards = [], []
    orig_text, orig_row = CalendarRenderer._txt, CalendarRenderer._row
    def text(self, draw, xy, value, *args, **kwargs):
        texts.append(value)
        return orig_text(self, draw, xy, value, *args, **kwargs)
    def row(self, draw, x0, x1, y, card, height):
        cards.append((y, height, card))
        return orig_row(self, draw, x0, x1, y, card, height)
    monkeypatch.setattr(CalendarRenderer, '_txt', text)
    monkeypatch.setattr(CalendarRenderer, '_row', row)
    render_week(week, macro, [], Path(tmp_path / 'out.png'), cfg=cfg, partial_events=events)
    assert any('more · see Discord text' in t for t in texts)
    assert any(card.kind == 'macro' for _, _, card in cards)
    wed_rows = [(y, h) for y, h, c in cards if c.kind == 'unlock']
    assert all(y + h <= next_y for (y, h), (next_y, _) in zip(wed_rows, wed_rows[1:]))


def test_day_headers_and_complete_rows_survive_discord_chunking(monkeypatch):
    from src.text_report import chunk_analysis_for_discord, discord_payload_size
    events = [item(token=f'Project {i}', allocations=[{'recipient': 'R&amp;D &amp; Ecosystem', 'unlock_type': 'cliff'}])
              for i in range(35)]
    feed = fetch(monkeypatch, page(events))
    messages = ag.format_unlock_feed_messages(feed, 1900)
    chunks = [chunk for message in messages for chunk in chunk_analysis_for_discord(message, 1900)]
    assert len(chunks) > 1
    assert all(discord_payload_size(chunk) <= 1900 for chunk in chunks)
    assert all('**Thu 10 Dec**' in chunk for chunk in chunks)
    text = '\n'.join(chunks)
    for i in range(35):
        assert text.count(f'· Project {i}**') == 1
    assert text.count('R&D & Ecosystem') == 35
    assert 'R&amp;' not in text
    assert all('Partial coverage' in chunk for chunk in chunks[:1])


def test_small_nonzero_values_never_render_as_zero(monkeypatch):
    linear = item(token='Linear', tokens=None, pct_of_circulating=None, value_usd=None,
                  weekly_rate_change=-0.0001,
                  allocations=[{'recipient': 'Staking', 'unlock_type': 'linear_rate_change'}])
    cliff = item(token='Cliff', tokens=0.00001, value_usd=0.001, pct_of_circulating=0.0002)
    text = ag.format_unlock_feed(fetch(monkeypatch, page([linear, cliff])))
    assert '-0.0001 tokens/week' in text
    assert '1e-05 tokens' in text and '$0.001' in text and '0.0002% of circulating' in text


def test_formatted_feed_escapes_untrusted_project_names(monkeypatch):
    event = item(token='@everyone **Name**')
    text = ag.format_unlock_feed(fetch(monkeypatch, page([event])))
    assert '@everyone' not in text
    assert r'\*\*Name\*\*' in text


def test_remaining_feed_filters_elapsed_events(monkeypatch):
    earlier = item(unlock_at='2026-12-09T05:18:12Z')
    later = item(unlock_at='2026-12-10T05:18:12Z')
    monkeypatch.setattr(ag, '_http_json', lambda *a, **kw: page([earlier, later]))
    now = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
    # Use timestamps fresh relative to the chosen cutoff.
    payload = page([earlier, later]); payload['source']['as_of'] = '2026-12-09T11:59:00Z'
    later['schedule_as_of'] = '2026-12-09T11:59:00Z'
    later['price_as_of'] = '2026-12-09T11:59:00Z'
    monkeypatch.setattr(ag, '_http_json', lambda *a, **kw: payload)
    feed = ag.fetch_unlock_feed(Config({}), WEEK, now, remaining=True)
    assert feed.ok and len(feed.events) == 1
    assert feed.events[0]['unlock_at'] == later['unlock_at']
    assert not ag.fetch_unlock_feed(Config({}), WEEK, now).ok
    assert not ag.fetch_unlock_feed(Config({}), WEEK, datetime(2026, 12, 20, tzinfo=timezone.utc), remaining=True).ok


def test_remaining_run_filters_past_events_and_labels_discord_and_png(tmp_path, monkeypatch):
    import run_calendar
    from datetime import timedelta
    from src.calendar_renderer import CalendarRenderer
    from src.providers import FetchResult
    from src.timezone_handler import resolve_week, wib
    cfg = Config({'paths': {'data': str(tmp_path / 'data'), 'outputs': str(tmp_path / 'out')},
                  'providers': {'alphagrowth_partial': True}})
    cutoff = datetime(2026, 12, 9, 19, 0, tzinfo=wib())
    rows = {'economicCalendar': [
        {'country': 'US', 'event': 'Earlier CPI', 'time': '2026-12-09T10:00:00Z'},
        {'country': 'US', 'event': 'Later CPI', 'time': '2026-12-10T10:00:00Z'},
    ]}
    monkeypatch.setattr(run_calendar, 'resolve_dataset', lambda c, kind, *a, **kw:
                        FetchResult(rows, 'http:finnhub') if kind == 'macro'
                        else FetchResult({'unlocks': []}, 'unavailable', available=False))
    feed = ag.UnlockFeed(True, True, 'partial', [{
        'token': 'Project', 'unlock_at': '2026-12-10T05:18:12Z', 'kind': 'cliff',
        'amount': 100, 'value_usd': 50, 'pct_circulating': 1, 'weekly_rate_change': None,
        'recipients': ['Team']}], '2026-12-09T11:59:00Z')
    def fake_feed(cfg, week, now, remaining):
        assert now == cutoff and remaining
        return feed
    monkeypatch.setattr(run_calendar, 'fetch_unlock_feed', fake_feed)
    labels = []
    original = CalendarRenderer._txt
    def capture(self, draw, xy, text, *args, **kwargs):
        labels.append(text)
        return original(self, draw, xy, text, *args, **kwargs)
    monkeypatch.setattr(CalendarRenderer, '_txt', capture)
    week = resolve_week('2026-12-09')
    assets = run_calendar.build_assets_for_week(cfg, week, remaining_from=cutoff)
    out = run_calendar.write_outputs(cfg, week, assets)
    assert len(assets['macro_events']) == 1 and assets['macro_events'][0].event_name == 'Later CPI'
    assert out['png'].is_file() and out['image_available']
    assert 'Remaining from 09 Dec 2026 19:00 WIB' not in out['digest'][0]
    assert 'earlier events not included' not in out['digest'][0]
    assert any('Remaining from 09 Dec 2026 19:00 WIB' in label for label in labels)
    assert any('Earlier events not included' in label for label in labels)
    assert out['manifest']['remaining_from_wib'].startswith('2026-12-09T19:00')


def test_remaining_publish_fails_closed_if_feed_unavailable(tmp_path, monkeypatch):
    import run_calendar
    from src.providers import FetchResult
    from src.timezone_handler import wib
    cfg = Config({'paths': {'data': str(tmp_path / 'data'), 'outputs': str(tmp_path / 'out')},
                  'providers': {'alphagrowth_partial': True},
                  'discord': {'auto_post': True, 'post_digest': True, 'post_image': True}})
    monkeypatch.setattr(run_calendar.Config, 'load', lambda *a: cfg)
    monkeypatch.setattr(run_calendar, 'now_wib', lambda: datetime(2026, 12, 9, 19, tzinfo=wib()))
    monkeypatch.setattr(run_calendar, 'resolve_dataset', lambda c, k, *a, **kw:
                        FetchResult({'events': []}, 'test') if k == 'macro' else FetchResult({'unlocks': []}, 'unavailable', available=False))
    monkeypatch.setattr(run_calendar, 'fetch_unlock_feed', lambda *a, **kw: ag.UnlockFeed(True, False, 'Unavailable'))
    monkeypatch.setattr(run_calendar.DiscordPublisher, 'publish', lambda *a, **kw: (_ for _ in ()).throw(AssertionError('must not publish')))
    assert run_calendar.main(['--week', 'current', '--remaining', '--publish', '--quiet']) == 1


def test_mixed_type_row_omitted_not_misclassified(monkeypatch):
    mixed = item(token='Mixed', allocations=[{'recipient': 'Team', 'unlock_type': 'cliff'},
                                              {'recipient': 'Other', 'unlock_type': 'linear_start'}])
    feed = fetch(monkeypatch, page([item(), mixed]))
    assert feed.ok and feed.omitted_mixed == 1
    assert [event['token'] for event in feed.events] == ['Delysium']
    assert '1 mixed-type event(s) omitted' in ag.format_unlock_feed(feed)
    assert 'Mixed**' not in ag.format_unlock_feed(feed)


def test_partial_macro_and_mixed_unlock_image_discloses_omissions(tmp_path, monkeypatch):
    import run_calendar
    from src.calendar_renderer import CalendarRenderer
    from src.providers import FetchResult
    from src.timezone_handler import resolve_week
    from tests.test_biquote import row
    cfg = Config({'paths': {'data': str(tmp_path / 'data'), 'outputs': str(tmp_path / 'out')},
                  'providers': {'alphagrowth_partial': True}})
    exact = row(time='2026-12-10T05:18:12Z')
    uncertain = row(time='2026-12-10T05:18:12Z')
    uncertain.update(id='other', timeMode='tentative')
    monkeypatch.setattr(run_calendar, 'resolve_dataset', lambda c, k, *a, **kw:
                        FetchResult({'biquote_events': [exact, uncertain]}, 'http:biquote') if k == 'macro'
                        else FetchResult({'unlocks': []}, 'unavailable', available=False))
    mixed = item(token='Mixed', allocations=[{'recipient': 'Team', 'unlock_type': 'cliff'},
                                              {'recipient': 'Other', 'unlock_type': 'linear_start'}])
    feed = fetch(monkeypatch, page([item(), mixed]))
    monkeypatch.setattr(run_calendar, 'fetch_unlock_feed', lambda *a: feed)
    labels = []
    original = CalendarRenderer._txt
    def capture(self, draw, xy, text, *args, **kwargs):
        labels.append(text)
        return original(self, draw, xy, text, *args, **kwargs)
    monkeypatch.setattr(CalendarRenderer, '_txt', capture)
    week = resolve_week('2026-12-08')
    assets = run_calendar.build_assets_for_week(cfg, week)
    out = run_calendar.write_outputs(cfg, week, assets)
    assert not assets['availability']['macro'] and assets['macro_renderable']
    assert out['png'].is_file() and out['image_available']
    assert 'event(s) omitted' not in out['digest'][0]
    assert any('1 macro event(s) omitted' in line and '1 mixed-type unlock event(s) omitted' in line for line in labels)
    assert any('Macro coverage partial' in line for line in labels)
    assert any('Data: AlphaGrowth (alphagrowth.io)' in line and 'tracked projects only' in line for line in labels)
    assert any('AlphaGrowth updated 30 Nov 2026 12:20 WIB' in line for line in labels)
    assert out['manifest']['alphagrowth_partial']['omitted_mixed'] == 1
    assert 'Outlook withheld' in out['outlook']
