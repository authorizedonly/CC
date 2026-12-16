"""Reference-inspired editorial calendar, rendered from selected source data."""
from pathlib import Path
from PIL import Image, ImageDraw

from .calendar_renderer import CalendarRenderer, COL_TEXT, COL_TEXT_MUTED, COL_TEXT_DIM
from .market_holidays import collect_us_holidays
from .timezone_handler import to_wib
from .tone import unlock_impact


def render_featured(week, macro, unlocks, out_path: Path, *, cfg=None, partial_events=None,
                    remaining_from=None, macro_unplaced=0, unlock_omitted=0,
                    partial_as_of=None, macro_partial=False, macro_biquote=False):
    w = int(cfg.get('render.width', 2800)) if cfg else 2800
    h = int(cfg.get('render.height', 2100)) if cfg else 2100
    r = CalendarRenderer(width=w, height=h)
    image = Image.new('RGB', (w, h), (10, 14, 22))
    d = ImageDraw.Draw(image)
    m = r.margin
    r._txt(d, (m, m - 10), 'MAINFRAME', 35, 'semibold', COL_TEXT)
    r._txt(d, (m, m + 68), 'CRYPTO CALENDAR', 78, 'semibold', COL_TEXT)
    r._txt(d, (w - m, m + 28), week.display_title, 40, 'semibold', COL_TEXT, 'ra')
    r._txt(d, (w - m, m + 83), 'WIB · UTC+7', 24, 'regular', COL_TEXT_MUTED, 'ra')
    y = m + 185
    note = 'SELECTED HIGHLIGHTS · Not a complete calendar'
    r._txt(d, (m, y), note, 25, 'semibold', COL_TEXT_MUTED)
    y += 32
    if partial_events is not None:
        r._txt(d, (m, y), 'Unlock coverage partial · tracked projects only · Data: AlphaGrowth (alphagrowth.io) · USD marks up to 2 days old',
               21, 'regular', COL_TEXT_MUTED)
        y += 30
        if partial_as_of:
            r._txt(d, (m, y), f'AlphaGrowth updated {to_wib(partial_as_of):%d %b %Y %H:%M} WIB',
                   21, 'regular', COL_TEXT_MUTED)
            y += 30
    if macro_partial or macro_biquote:
        macro_note = 'Macro coverage partial' if macro_partial else 'Macro data: biquote · coverage may be incomplete'
        r._txt(d, (m, y), macro_note, 21, 'regular', COL_TEXT_MUTED)
        y += 30
    if remaining_from:
        r._txt(d, (m, y), f'Remaining from {remaining_from:%d %b %Y %H:%M} WIB · earlier events not included',
               21, 'regular', COL_TEXT_MUTED)
        y += 30
    notices = []
    if macro_unplaced:
        notices.append(f'{macro_unplaced} macro event(s) omitted: uncertain time/date')
    if unlock_omitted:
        notices.append(f'{unlock_omitted} mixed-type unlock event(s) omitted')
    if notices:
        r._txt(d, (m, y), ' · '.join(notices), 21, 'regular', COL_TEXT_MUTED)
        y += 30
    y += 18
    bottom = h - m - 44
    row_h = (bottom - y) // 2
    grid_w = w - 2 * m
    holidays, coverage = collect_us_holidays(week)
    if remaining_from:
        holidays = [x for x in holidays if x.date_wib >= remaining_from.date().isoformat()]

    for index, day in enumerate(week.days()):
        # 4 equal columns above, 3 below. No fictional eighth day/summary cell.
        row = 0 if index < 4 else 1
        col = index if row == 0 else index - 4
        n = 4 if row == 0 else 3
        x0 = m + col * grid_w // n
        x1 = m + (col + 1) * grid_w // n
        y0 = y + row * row_h
        y1 = y0 + row_h
        d.rectangle([x0, y0, x1, y1], fill=(14, 23, 33) if day.weekday() < 5 else (15, 25, 30),
                    outline=(52, 62, 73), width=2)
        r._txt(d, (x0 + 24, y0 + 22), f'{day:%d}  {day:%A}', 32, 'semibold', COL_TEXT)
        iso = day.isoformat()
        entries = []
        for e in macro:
            if e.date_wib == iso:
                title = e.event_name
                entries.append((e.timestamp_utc or '', title, f'Prev {e.previous or "N/A"} · Est {e.forecast or "N/A"} · Impact: {e.importance.title()}', 'macro', e.country_code, e.time_wib if e.time_known else 'TBA'))
        for u in unlocks:
            if u.unlock_date_wib == iso:
                amount = f'{u.pct_circulating:g}% circ.' if u.pct_circulating is not None else 'float % N/A'
                tier, _ = unlock_impact(u.pct_circulating, u.usd_value, u.daily_volume_usd, None)
                entries.append((u.unlock_timestamp_utc or '', f'{u.token_symbol} · Unlock', f'{amount} · Impact: {tier} · {u.usd_display if u.usd_value is not None else "USD N/A"}', 'unlock', '', u.time_wib))
        for event in partial_events or []:
            dt = to_wib(event['unlock_at'])
            if dt.date() == day:
                pct = event['pct_circulating']
                amount = f'{pct:g}% circ.' if pct is not None else 'float % N/A'
                tier, _ = unlock_impact(pct, event['value_usd'], None, None)
                usd = f'${event["value_usd"]:,.2f}' if event['value_usd'] is not None else 'USD N/A'
                entries.append((event['unlock_at'], f'{event["token"]} · Unlock', f'{amount} · Impact: {tier} · {usd}', 'unlock', '', dt.strftime('%H:%M')))
        for hol in holidays:
            if hol.date_wib == iso:
                entries.append(('', hol.name, f'{hol.label} · US date {hol.market_date}', 'holiday', '', ''))
        entries.sort(key=lambda a: (a[0], a[1]))
        if not entries:
            message = 'Earlier events not included' if remaining_from and day < remaining_from.date() else 'No selected highlights'
            r._txt(d, (x0 + 24, y0 + row_h // 2), message, 27, 'regular', COL_TEXT_DIM)
            continue
        cy = y0 + 83
        card_h, gap = 115, 14
        capacity = max(0, (y1 - cy - 50) // (card_h + gap))
        # On busy days preserve representation for both macro and unlocks,
        # then fill chronologically; otherwise an early cluster can hide a whole category.
        visible = entries[:capacity]
        if len(entries) > capacity and capacity >= 2:
            for kind_needed in ('macro', 'unlock'):
                if not any(e[3] == kind_needed for e in visible):
                    replacement = next((e for e in entries if e[3] == kind_needed), None)
                    if replacement:
                        replace_at = next((i for i in range(len(visible) - 1, -1, -1)
                                           if visible[i][3] not in ('macro', 'unlock') or
                                           sum(e[3] == visible[i][3] for e in visible) > 1), None)
                        if replace_at is not None:
                            visible[replace_at] = replacement
            visible.sort(key=lambda a: (a[0], a[1]))
        for _, title, detail, kind, country, stamp in visible:
            background = (20, 46, 79) if kind == 'macro' else ((25, 43, 57) if kind == 'unlock' else (38, 40, 42))
            d.rounded_rectangle([x0 + 20, cy, x1 - 20, cy + card_h], radius=10, fill=background)
            x = x0 + 35
            if country:
                r._flag(d, x, cy + 19, country, w=29, h=19)
                x += 39
            time_width = r._width(d, stamp, 23, 'medium') + 16 if stamp else 0
            title, size = r._fit(d, title, 32, 'semibold', x1 - 35 - x - time_width)
            r._txt(d, (x, cy + 14), title, size, 'semibold', COL_TEXT)
            if stamp:
                r._txt(d, (x1 - 35, cy + 18), stamp, 23, 'medium', COL_TEXT_MUTED, 'ra')
            detail, size = r._fit(d, detail, 24, 'regular', x1 - 35 - x)
            r._txt(d, (x, cy + 65), detail, size, 'regular', COL_TEXT_MUTED)
            cy += card_h + gap
        if len(entries) > capacity:
            r._txt(d, (x0 + 24, y1 - 40), f'+{len(entries)-capacity} more · see Discord text', 21, 'medium', COL_TEXT_MUTED)
    footer = 'MAINFRAME · Selected highlights · Full source data and analysis retained locally'
    r._txt(d, (m, h - m - 12), footer, 21, 'regular', COL_TEXT_DIM)
    if 'not fully covered' in coverage:
        r._txt(d, (w - m, h - m - 12), 'US holiday coverage incomplete', 21, 'regular', COL_TEXT_DIM, 'ra')
    out_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(out_path, 'PNG', optimize=True)
    return out_path
