"""Discord calendar and optional, evidence-based weekly notes.

The calendar is grouped by day; notes appear only when missing forecasts or an
unlock above the reported float warrant extra context. Detailed reports remain
local. Message splitting happens at delivery, without dropping events.
"""

from __future__ import annotations

from typing import Iterable, Optional, Sequence
from datetime import date

from .event_normalizer import MacroEvent, UnlockEvent
from .market_holidays import collect_us_holidays
from .fundamental_analysis import MacroAnalysis, UnlockAnalysis
from .timezone_handler import Week

# Historical target for the preview of an ordinary week; actual delivery
# chunks long messages against the configured Discord payload limit.
MESSAGE_LIMIT = 1800


def merge_twin_tranches(unlocks: Iterable[UnlockEvent]) -> list[dict]:
    """Collapse tranches of one token at one minute into a single line.

    Two XPL unlocks at 09:46 are one event for a reader: the same token, the
    same minute, the same market moment. Printing them as two rows doubled the
    line count for no information and pushed the numbers apart, which is exactly
    how "4.79% of float" became invisible.
    """
    groups: dict[tuple[str, str], dict] = {}
    for u in unlocks:
        stamp = "TBA" if u.time_wib == "TBA" else u.time_wib
        key = (u.token_symbol, stamp)
        g = groups.get(key)
        if g is None:
            groups[key] = {
                "token": u.token_symbol,
                "time": stamp,
                "usd": u.usd_value or 0.0,
                "pct": u.pct_circulating,
                "parts": [u],
            }
        else:
            g["usd"] += u.usd_value or 0.0
            if u.pct_circulating is not None:
                g["pct"] = (g["pct"] or 0.0) + u.pct_circulating
            g["parts"].append(u)
    return list(groups.values())


def _fmt_usd(value: Optional[float]) -> str:
    if not value:
        return "—"
    if value >= 1e9:
        return f"${value / 1e9:.2f}B"
    return f"${value / 1e6:.2f}M"


def _fmt_pct(value: Optional[float]) -> str:
    return "—" if value is None else f"{value:.2f}%"


def _volume_multiple(group: dict) -> Optional[float]:
    """Value divided by daily volume, using the first tranche's volume.

    Tranches of one token share a daily volume, so taking it once is correct;
    summing it twice would halve the multiple for two-tranche events.
    """
    first = group["parts"][0]
    if first.usd_value and first.daily_volume_usd:
        return sum((p.usd_value or 0.0) for p in group["parts"]) / first.daily_volume_usd
    return None


def _tier(group: dict) -> str:
    pct = group["pct"]
    mult = _volume_multiple(group)
    if pct is not None and pct >= 100:
        return "Extreme"
    if (pct is not None and pct >= 10) or (mult is not None and mult >= 5):
        return "High"
    if (pct is not None and pct >= 2) or (mult is not None and mult >= 1):
        return "Moderate"
    return "Low"


# -- message one -------------------------------------------------------------
#: One glossary line per concept, not one hint per row. `no est` replaced
#: `Est —` because an em dash reads as missing data; the release simply has no
#: published estimate, which is a different fact and deserves to be named.
SCHEDULE_FOOTNOTE = ("no est = nothing published · x vol = value ÷ daily volume · "
                     "! = unlock above 100% of float")

#: Region abbreviations that already identify the issuing area. ``EU EA
#: Composite PMI`` was the first draft: the code and the abbreviation print the
#: same fact twice, and the pair pushed the name column four characters wider
#: for every row in the message.
REGION_PREFIX = {"US": ("US ",), "EU": ("EA ", "EU "), "UK": ("UK ",), "JP": ("JP ",)}


def _schedule_header(week: Week, unlocks: int, macros: int) -> list[str]:
    """Title in the reference shape: ``November: WEEK #4 CRYPTO CALENDAR``.

    Month in title case, the week as ``WEEK #n`` — the form a reader already
    knows from the calendar this is modelled on. The date range and timezone
    left the header because every bullet now carries its own date; the counts
    stay as a plain second line because they are the week's shape at a glance.
    """
    # `month_name` carries the year ("NOVEMBER 2026"); the reference title does
    # not, and the post date already gives the year its context.
    month = week.month_name.split()[0].capitalize()
    return [
        f"**{month}: WEEK #{week.week_of_month} CRYPTO CALENDAR**",
        f"{unlocks} unlocks · {macros} macro",
    ]


def _unlock_row(group: dict, show_impact: bool = False) -> tuple[str, str, str]:
    """``TBA  MON  unlock  $236.82M · 144.65% of float · 14.5x vol`` as columns.

    The word ``unlock`` replaces the ``[ULK]`` tag and the globe emoji: the tag
    needed a legend, and the globe was identical on every row, which is another
    way of saying it carried nothing. What remains are the three things a
    reader triages a supply event on — when, which token, how big.
    """
    mult = _volume_multiple(group)
    mult_s = f" · {mult:.1f}x vol" if mult is not None else ""
    # ASCII, not ⚠️: the emoji renders as a tofu box in any monospace font that
    # ships without an emoji face, and it drags the row's alignment with it.
    mark = " !" if _tier(group) == "Extreme" else ""
    body = (f"unlock {_fmt_usd(group['usd'])} · {_fmt_pct(group['pct'])} of float"
            f"{mult_s}{mark}")
    if show_impact:
        from .tone import unlock_impact
        tier, _ = unlock_impact(group['pct'], group['usd'] or None,
                                group['parts'][0].daily_volume_usd, None)
        body += f" · Impact: {tier}"
    return group["time"], group["token"], body


def _macro_row(ev: MacroEvent, show_impact: bool = False) -> tuple[str, str, str]:
    """``20:30  US Core PCE  no est · prev 3.1%`` as columns.

    The country code is folded into the release name rather than printed as a
    separate ``🇺🇸 [US]`` prefix. Two tags for one fact, in front of every row,
    was the largest single source of visual noise in this block — and several
    release names already begin with the code ("US Core PCE"), which is how
    "US US Core PCE" happened the first time this was written.
    """
    stamp = "TBA" if not ev.time_known else ev.time_wib
    name = ev.short_name
    prefixes = REGION_PREFIX.get((ev.country_code or "").upper(),
                                 (f"{(ev.country_code or '').upper()} ",))
    if ev.country_code and not name.upper().startswith(prefixes):
        name = f"{ev.country_code} {name}"
    if ev.forecast in (None, "") and ev.previous in (None, ""):
        body = "qualitative"
    elif ev.forecast in (None, ""):
        body = f"no est · prev {ev.previous or '—'}"
    else:
        body = f"est {ev.forecast} · prev {ev.previous or '—'}"
    if show_impact:
        body += f" · Impact: {ev.importance.title()}"
    return stamp, name, body


def _bullet(stamp: str, name: str, body: str) -> str:
    """One event as ``• EA Composite PMI 15:00 est 51.5 · prev 51.7``.

    The day heading above carries the date, so a bullet never repeats it — on a
    day with eight events the flat list printed the same date eight times.
    ``TBA`` is omitted rather than printed: the absence of a time already means
    untimed, and a bullet that says ``TBA`` for every untimed unlock is noise.
    """
    when = "" if stamp in ("TBA", "") else f" {stamp}"
    return f"• {name}{when} {body}"


def build_schedule_message(week: Week,
                           macro_events: Sequence[MacroEvent],
                           unlock_events: Sequence[UnlockEvent],
                           availability: dict[str, bool] | None = None,
                           remaining_day: str | None = None,
                           show_impact: bool = False) -> str:
    by_day_macro: dict[str, list[MacroEvent]] = {}
    for ev in macro_events:
        by_day_macro.setdefault(ev.date_wib, []).append(ev)
    by_day_unlock: dict[str, list[UnlockEvent]] = {}
    for un in unlock_events:
        by_day_unlock.setdefault(un.unlock_date_wib, []).append(un)

    holidays, coverage = collect_us_holidays(week)
    if remaining_day:
        holidays = [h for h in holidays if h.date_wib >= remaining_day]
    lines = _schedule_header(week, len(unlock_events), len(macro_events))
    availability = availability or {"macro": True, "unlocks": True}
    if not all(availability.values()):
        lines[1] = " · ".join([
            f"{len(unlock_events)} unlocks" if availability.get("unlocks", False) else "unlocks unavailable",
            f"{len(macro_events)} macro" if availability.get("macro", False) else "macro unavailable",
        ])
        lines.extend(["", "**Data incomplete:** Unavailable sources are not zero events. "
                      "Calendar image withheld until both sources are available."])
    elif not macro_events and not unlock_events:
        lines.extend(["", "No matching releases or unlocks returned by the available sources."])
    for day in week.days():
        iso = day.isoformat()
        macros = sorted(by_day_macro.get(iso, []), key=lambda e: e.sort_key)
        unlocks = sorted(by_day_unlock.get(iso, []),
                         key=lambda u: (u.time_wib == "TBA", u.time_wib))
        day_holidays = [h for h in holidays if h.date_wib == iso]
        if not (macros or unlocks or day_holidays):
            continue
        # The date sits on its own heading and the day's events hang under it,
        # so a busy day never repeats the same date down the left edge. Unlocks
        # first within a day: supply events are the reason a reader opens this
        # for a specific token, and they are the shorter list.
        lines.append("")
        lines.append(f"**{day:%a %d %b}**")
        for holiday in day_holidays:
            date_label = date.fromisoformat(holiday.market_date).strftime("%d %b")
            lines.append(f"• {holiday.label}: {holiday.name} · US date {date_label}")
        for g in merge_twin_tranches(unlocks):
            lines.append(_bullet(*_unlock_row(g, show_impact)))
        for ev in macros:
            lines.append(_bullet(*_macro_row(ev, show_impact)))

    lines.append("")
    if holidays:
        lines.append("US holidays use local observed dates; market schedules vary. Crypto trades 24/7.")
    if "not fully covered" in coverage:
        lines.append(coverage)
    if macro_events or unlock_events:
        lines.append(SCHEDULE_FOOTNOTE)
    return "\n".join(lines)


# -- optional context ---------------------------------------------------------
def build_weekly_notes(macro_events: Sequence[MacroEvent],
                       unlock_events: Sequence[UnlockEvent]) -> str:
    """Only publish notes that add context absent from the calendar.

    An estimate is considered absent when it is null or empty. Qualitative
    releases count as having no estimate too, but do not on their own trigger a
    note about prior readings. Group tranches by date as well as token and time;
    the same token at the same time on a different day is not the same unlock.
    """
    notes: list[str] = []
    missing = [e for e in macro_events if e.forecast in (None, "")]
    if (macro_events and len(missing) >= 2 and len(missing) * 2 >= len(macro_events)
            and any(e.previous not in (None, "") for e in missing)):
        notes.append(f"• **Macro:** {len(missing)} of {len(macro_events)} releases have "
                     "no published estimate. The previous reading is a reference, not a forecast.")

    by_day: dict[str, list[UnlockEvent]] = {}
    for unlock in unlock_events:
        by_day.setdefault(unlock.unlock_date_wib, []).append(unlock)
    flagged: set[str] = set()
    for day in sorted(by_day):
        for group in merge_twin_tranches(by_day[day]):
            if group["pct"] is not None and group["pct"] > 100:
                flagged.add(group["token"])
    for symbol in sorted(flagged):
        notes.append(f"• **{symbol}:** The unlock exceeds reported circulating supply. "
                     "The float denominator needs verification; an unlock does not mean recipients will sell.")

    return "\n".join(["**WEEKLY NOTES**", *notes]) if notes else ""


def build_digest(week: Week,
                 macro_events: Sequence[MacroEvent],
                 unlock_events: Sequence[UnlockEvent],
                 macro_analyses: Sequence[MacroAnalysis],
                 unlock_analyses: Sequence[UnlockAnalysis],
                 availability: dict[str, bool] | None = None,
                 remaining_day: str | None = None,
                 show_impact: bool = False) -> list[str]:
    """The calendar followed by optional, data-driven notes."""
    schedule = build_schedule_message(week, macro_events, unlock_events, availability, remaining_day, show_impact)
    notes = build_weekly_notes(macro_events, unlock_events)
    return [schedule, notes] if notes else [schedule]
