"""Compact, date-first Discord calendar of selected source events."""
from __future__ import annotations

import re
from collections import Counter
from datetime import date
from html import unescape

from .alphagrowth import UnlockFeed
from .calendar_selection import MIN_CIRCULATING_PCT, MIN_UNLOCK_USD
from .market_holidays import collect_us_holidays
from .timezone_handler import to_wib
from .tone import unlock_impact


def _safe(value: str, limit: int = 120) -> str:
    text = ' '.join(unescape(str(value)).split())[:limit].replace('@', '@\u200b')
    return re.sub(r'([\\`*_{}\[\]()<>|~])', r'\\\1', text)


def _size(pct, usd) -> str:
    if pct is not None and pct >= MIN_CIRCULATING_PCT:
        return f'{pct:g}% circ.'
    if usd is not None and usd >= MIN_UNLOCK_USD:
        return f'${usd:,.2f}'
    return 'size unavailable'


def build_compact_calendar(week, highlights, availability, *, image_available: bool,
                           macro_renderable: bool, macro_unplaced: int = 0,
                           remaining_from=None, metadata_in_image: bool = False) -> str:
    """One dated bullet per event; no guessed values, dates or ticker symbols."""
    month = week.month_name.split()[0].capitalize()
    lines = [f'**{month}: WEEK #{week.week_of_month} CRYPTO CALENDAR**', '']
    # Sort by WIB date/time. Date-only holidays come first, without implying a time.
    events: list[tuple[str, str, str]] = []
    holidays, holiday_coverage = collect_us_holidays(week)
    for hol in holidays:
        if remaining_from and hol.date_wib < remaining_from.date().isoformat():
            continue
        holiday_day = date.fromisoformat(hol.date_wib)
        label = _safe(f'{hol.label}: {hol.name}')
        events.append((hol.date_wib, '', f'{holiday_day.day} {holiday_day:%b} — {label} · US date {hol.market_date}'))
    for ev in highlights.macro:
        day = to_wib(ev.timestamp_utc).date() if ev.timestamp_utc else date.fromisoformat(ev.date_wib)
        time = f' · {ev.time_wib} WIB' if ev.time_known else ''
        name = _safe(ev.event_name)
        events.append((ev.date_wib, ev.time_wib if ev.time_known else '',
                       f'{day.day} {day:%b} — {name}{time} · Impact: {ev.importance.title()}'))

    complete = highlights.unlocks
    partial = highlights.partial.events
    keys = [(u.token_symbol.casefold(), u.unlock_timestamp_utc or u.unlock_date_wib) for u in complete]
    keys += [(e['token'].casefold(), e['unlock_at']) for e in partial]
    duplicates = Counter(keys)
    for un in complete:
        day = to_wib(un.unlock_timestamp_utc).date() if un.unlock_timestamp_utc else date.fromisoformat(un.unlock_date_wib)
        time = f' · {un.time_wib} WIB' if un.time_wib != 'TBA' else ''
        tier, _ = unlock_impact(un.pct_circulating, un.usd_value, un.daily_volume_usd, un.recipient)
        recipient = (f' · {_safe(un.recipient, 80)}' if un.recipient and
                     duplicates[(un.token_symbol.casefold(), un.unlock_timestamp_utc or un.unlock_date_wib)] > 1 else '')
        events.append((un.unlock_date_wib, un.time_wib if un.time_wib != 'TBA' else '',
                       f'{day.day} {day:%b} — {_safe(un.token_symbol)} Token Unlock{time} · '
                       f'{_size(un.pct_circulating, un.usd_value)} · Impact: {tier}{recipient}'))
    for ev in partial:
        dt = to_wib(ev['unlock_at'])
        tier, _ = unlock_impact(ev['pct_circulating'], ev['value_usd'], None, None)
        recipient = (f' · {_safe(", ".join(ev["recipients"]), 80)}'
                     if duplicates[(ev['token'].casefold(), ev['unlock_at'])] > 1 else '')
        events.append((dt.date().isoformat(), dt.strftime('%H:%M'),
                       f'{dt.day} {dt:%b} — {_safe(ev["token"])} Token Unlock · {dt:%H:%M} WIB · '
                       f'{_size(ev["pct_circulating"], ev["value_usd"])} · Impact: {tier}{recipient}'))
    events.sort(key=lambda e: (e[0], e[1], e[2]))
    lines.extend(f'### • {line}' for _, _, line in events)
    if not events:
        lines.append('No selected highlights to display.')
    # Keep the text clean when the attachment carries the coverage and source
    # information. If no image will be sent, retain the essential context here.
    if not metadata_in_image:
        lines += ['', 'Selected highlights · times in WIB.']
        if remaining_from:
            lines.append(f'Remaining from {remaining_from:%d %b %Y %H:%M} WIB; earlier events not included.')
        if not availability.get('macro'):
            if macro_renderable and macro_unplaced:
                lines.append(f'Macro coverage partial · {macro_unplaced} event(s) omitted: time/date uncertain.')
            else:
                lines.append('Macro data unavailable.')
        elif any(e.provenance.source_name == 'biquote economic calendar' for e in highlights.macro):
            lines.append('Macro data: biquote · coverage may be incomplete.')
        feed: UnlockFeed = highlights.partial
        if not availability.get('unlocks'):
            if feed.ok:
                updated = f' · updated {to_wib(feed.as_of):%d %b %Y %H:%M} WIB' if feed.as_of else ''
                lines.append(f'Unlocks: partial tracked projects · Data: AlphaGrowth (alphagrowth.io){updated}.')
                if feed.omitted_mixed:
                    lines.append(f'{feed.omitted_mixed} mixed-type event(s) omitted; values cannot be separated safely.')
            else:
                lines.append('Unlock data unavailable.' + (f' {_safe(feed.note)}' if feed.attempted and feed.note else ''))
        if 'not fully covered' in holiday_coverage:
            lines.append(holiday_coverage)
        if not image_available:
            lines.append('Calendar image withheld: required source data unavailable.')
    return '\n'.join(lines)
