"""Partial, keyless token unlock calendar from AlphaGrowth.

This is a separate feed, not evidence of complete market coverage. Names are
reported as supplied; project.symbol is intentionally not used as a ticker.
Linear rate changes are not discrete cliff unlocks.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import math
import re
from html import unescape
from itertools import groupby
from urllib.parse import urlencode

from .config import Config
from .providers import ProviderError, _http_json, _week_bounds_from_label
from .timezone_handler import to_utc, to_wib
from .tone import unlock_impact

API = 'https://alphagrowth.io/api/v1/token-unlocks'
MAX_PAGES = 20


@dataclass
class UnlockFeed:
    attempted: bool = False
    ok: bool = False
    note: str = ''
    events: list[dict] = field(default_factory=list)
    as_of: str | None = None
    omitted_mixed: int = 0


def _number(value, *, nonnegative=True):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError('invalid number')
    if nonnegative and value < 0:
        raise ValueError('negative value')
    return value


def fetch_unlock_feed(cfg: Config, week_label: str, now: datetime | None = None,
                      remaining: bool = False) -> UnlockFeed:
    start, end = _week_bounds_from_label(week_label)
    now = to_utc(now or datetime.now(timezone.utc))
    if end <= now or (start < now and not remaining):
        return UnlockFeed(True, False, 'AlphaGrowth only provides upcoming events; the full requested week is no longer in the future.')
    if remaining:
        start = max(start, now)
    # Include a spare day because the API's days parameter is relative to now.
    days = math.ceil((end - now).total_seconds() / 86400) + 1
    if days > 90:
        return UnlockFeed(True, False, 'Requested week is beyond the 90-day lookahead used by this adapter.')
    rows = []
    expected_total = expected_pages = None
    source_as_of = None
    omitted_mixed = 0
    try:
        for page in range(1, MAX_PAGES + 1):
            url = API + '?' + urlencode({'days': days, 'page': page, 'sort_by': 'date'})
            data = _http_json(url, headers={'Accept': 'application/json'},
                              timeout=int(cfg.get('providers.http_timeout_seconds', 20)))
            if not isinstance(data, dict) or not isinstance(data.get('unlocks'), list):
                raise ValueError('response shape')
            total, pages, per_page = data.get('total'), data.get('total_pages'), data.get('per_page')
            if any(type(x) is not int for x in (total, pages, per_page)) or total < 0 or per_page != 50 or pages != math.ceil(total / 50) or data.get('page') != page:
                raise ValueError('pagination')
            if pages > MAX_PAGES or (expected_total is not None and (total, pages) != (expected_total, expected_pages)):
                raise ValueError('pagination changed or exceeded limit')
            expected_total, expected_pages = total, pages
            source = data.get('source')
            if not isinstance(source, dict) or source.get('name') != 'AlphaGrowth':
                raise ValueError('source')
            as_of = source.get('as_of')
            source_time = to_utc(as_of)
            if source_time > now + timedelta(minutes=10) or now - source_time > timedelta(days=3):
                raise ValueError('stale source')
            source_as_of = as_of if source_as_of is None else min(source_as_of, as_of)
            entries = data['unlocks']
            if len(entries) != (min(50, max(0, total - (page - 1) * 50))):
                raise ValueError('incomplete page')
            for row in entries:
                if not isinstance(row, dict) or not isinstance(row.get('token'), str) or not row['token'].strip():
                    raise ValueError('event identity')
                stamp = to_utc(row['unlock_at'])
                if not start <= stamp <= end:
                    continue
                schedule_at = to_utc(row['schedule_as_of'])
                if schedule_at > now + timedelta(minutes=10) or now - schedule_at > timedelta(days=3):
                    raise ValueError('stale schedule')
                allocations = row.get('allocations')
                if not isinstance(allocations, list) or not allocations or any(not isinstance(a, dict) or a.get('unlock_type') not in {'cliff', 'linear_start', 'linear_rate_change', 'linear_end'} for a in allocations):
                    raise ValueError('unknown allocation type')
                kinds = {a['unlock_type'] for a in allocations}
                if 'cliff' in kinds and len(kinds) > 1:
                    # The aggregate values cannot be safely assigned to either
                    # component. Exclude this one row, never mislabel it.
                    omitted_mixed += 1
                    continue
                amount = _number(row.get('tokens'))
                pct = _number(row.get('pct_of_circulating'))
                value = _number(row.get('value_usd'))
                rate = _number(row.get('weekly_rate_change'), nonnegative=False)
                if row.get('implausible') is not False:
                    pct = value = None
                price_as_of = row.get('price_as_of')
                if value is not None and (not price_as_of or now - to_utc(price_as_of) > timedelta(days=2) or to_utc(price_as_of) > now + timedelta(minutes=10)):
                    value = None
                if kinds == {'cliff'} and amount is None:
                    raise ValueError('missing cliff amount')
                if kinds != {'cliff'} and rate is None:
                    raise ValueError('missing rate change')
                recipients = [a.get('recipient') for a in allocations]
                if any(not isinstance(r, str) or not r.strip() for r in recipients):
                    raise ValueError('missing recipient')
                rows.append({'token': row['token'], 'unlock_at': row['unlock_at'], 'kind': 'cliff' if kinds == {'cliff'} else 'linear',
                             'amount': amount, 'value_usd': value, 'pct_circulating': pct, 'weekly_rate_change': rate,
                             'recipients': recipients, 'gecko_id': row.get('gecko_id'), 'schedule_as_of': row['schedule_as_of'],
                             'price_as_of': price_as_of})
            if page >= max(pages, 1):
                return UnlockFeed(True, True, 'Partial coverage: AlphaGrowth tracked schedules; not all market unlocks.', rows, source_as_of, omitted_mixed)
    except ProviderError as exc:
        note = f'HTTP {exc.status}' if exc.category == 'http' and isinstance(exc.status, int) else 'network or invalid response'
        return UnlockFeed(True, False, f'AlphaGrowth unavailable ({note}).')
    except (ValueError, KeyError, TypeError, OverflowError, OSError) as exc:
        safe = {'response shape', 'pagination', 'pagination changed or exceeded limit', 'source',
                'stale source', 'incomplete page', 'event identity', 'stale schedule',
                'unknown allocation type', 'mixed event type', 'invalid number', 'negative value',
                'missing cliff amount', 'missing rate change', 'missing recipient'}
        reason = str(exc) if isinstance(exc, ValueError) and str(exc) in safe else 'invalid field'
        return UnlockFeed(True, False, f'AlphaGrowth returned stale, incomplete, or inconsistent data ({reason}).')
    return UnlockFeed(True, False, 'AlphaGrowth pagination exceeded the safety limit.')


def _plain(value: str) -> str:
    value = ' '.join(unescape(value).split())[:120].replace('@', '@\u200b')
    return re.sub(r'([\\`*_{}\[\]()<>|~])', r'\\\1', value)


def _display_number(value: float, *, signed: bool = False) -> str:
    """Readable precision without turning a small nonzero value into zero."""
    sign = "+" if signed else ""
    if 0 < abs(value) < 0.01:
        return format(value, sign + ",.6g")
    text = format(value, sign + ",.2f")
    return text.rstrip("0").rstrip(".")


def _feed_parts(feed: UnlockFeed, *, highlights: bool = False) -> tuple[str, list[tuple[str, list[str]]]]:
    header = ["**TOKEN UNLOCKS · TRACKED SCHEDULES**",
              "Partial coverage · source-reported WIB times · project names, not tickers.",
              "Data: AlphaGrowth (alphagrowth.io) · schedules may change."]
    if feed.omitted_mixed:
        header.append(f"{feed.omitted_mixed} mixed-type event(s) omitted; aggregate values cannot be separated safely.")
    if not feed.ok:
        header.append(f"• {feed.note}")
        return "\n".join(header), []
    if not feed.events:
        header.append("• No tracked unlocks met the highlight criteria." if highlights else
                      "• No tracked events returned; this does not establish that there are no unlocks.")
        return "\n".join(header), []
    header.append(f"Schedules updated {to_utc(feed.as_of):%d %b %Y %H:%M} UTC · USD marks may be up to 2 days old.")
    days = []
    events = sorted(feed.events, key=lambda e: to_utc(e["unlock_at"]))
    for day, entries in groupby(events, key=lambda e: to_wib(e["unlock_at"]).date()):
        rows = []
        for event in entries:
            dt = to_wib(event["unlock_at"])
            name = _plain(event["token"])
            recipients = ", ".join(_plain(r) for r in event["recipients"])
            if event["kind"] == "linear":
                rate = _display_number(event["weekly_rate_change"], signed=True)
                rows.append(f"• **{dt:%H:%M} · {name}** · Linear rate change\n"
                            f"  {rate} tokens/week · {recipients}")
            else:
                pct, value = event["pct_circulating"], event["value_usd"]
                tier, _ = unlock_impact(pct, value, None, None)
                usd = f"${_display_number(value)}" if value is not None else "value unavailable"
                pct_text = f"{_display_number(pct)}% of circulating" if pct is not None else "float % unavailable"
                amount = _display_number(event["amount"])
                rows.append(f"• **{dt:%H:%M} · {name}** · Impact: {tier}\n"
                            f"  {amount} tokens · {usd} · {pct_text} · {recipients}")
        days.append((f"**{day:%a %d %b}**", rows))
    return "\n".join(header), days


def format_unlock_feed(feed: UnlockFeed) -> str:
    if not feed.attempted:
        return ""
    header, days = _feed_parts(feed)
    return "\n\n".join([header, *("\n".join([day, *rows]) for day, rows in days)])


def format_unlock_feed_messages(feed: UnlockFeed, limit: int = 1900, *, highlights: bool = False) -> list[str]:
    """Pack complete event rows and repeat the date when a day spans messages."""
    if not feed.attempted:
        return []
    from .text_report import discord_payload_size

    header, days = _feed_parts(feed, highlights=highlights)
    messages, current = [], header
    budget = limit - 128
    for day, rows in days:
        for index, row in enumerate(rows):
            prefix = "\n\n" + day + "\n" if index == 0 else "\n"
            trial = current + prefix + row
            if discord_payload_size(trial) > budget and current:
                messages.append(current)
                current = day + "\n" + row
            else:
                current = trial
    if current:
        messages.append(current)
    return messages
