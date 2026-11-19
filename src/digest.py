"""Two-message Discord digest: one schedule, one brief.

Why this exists next to the full card
-------------------------------------
The full card is the record: every event, every channel, every caveat, split
across as many messages as it needs. That is the right shape for an archive and
the wrong shape for a phone.

This module produces the short form — exactly two messages, both comfortably
under Discord's per-message limit, built from the same normalised events so the
two can never disagree about a number:

  message 1  the week, grouped by day, unlock tranches that fire on the same
             minute merged into one line
  message 2  four bullets of interpretation, no per-event boilerplate

Design rules, all of them learned from what actually rendered badly:

* **No manual wrapping.** Discord wraps to the viewport, and it does so at word
  boundaries. Breaking a line at a fixed character count cut words in half
  ("slower-m / oving") on one screen and left ragged gaps on another.
* **No long rules.** `────` renders as a smear at phone width and as a hairline
  at desktop width; a blank line separates better than a line does.
* **No repeated boilerplate.** "see the source manifest" belongs once, if at
  all. Fourteen identical caveats is fourteen lines of noise.
* **Markdown, not monospace.** The card is a table and needs a monospace fence;
  this is prose and bullets, so it uses Discord's own heading/bold/code styles
  and reflows properly.

The direction logic lives in `channel_summary()` in `text_report`, which reads
each scenario's own label rather than its position — scenario order is not
stable across events.
"""

from __future__ import annotations

from typing import Iterable, Optional, Sequence

from .event_normalizer import MacroEvent, UnlockEvent
from .fundamental_analysis import MacroAnalysis, UnlockAnalysis
from .text_report import channel_summary
from .timezone_handler import Week

#: Flag per country code. Emoji, not an image, because Discord renders emoji in
#: every client and a flag image would have to be uploaded or linked per message.
FLAG = {
    "US": "🇺🇸",
    "EU": "🇪🇺",
    "UK": "🇬🇧",
    "JP": "🇯🇵",
    "CN": "🇨🇳",
    "ID": "🇮🇩",
    "CA": "🇨🇦",
    "AU": "🇦🇺",
    "CH": "🇨🇭",
    "DE": "🇩🇪",
    "FR": "🇫🇷",
}

#: Discord's hard limit is 2000. The brief targets a lower ceiling on purpose:
#: a message that arrives pre-wrapped by the client is easier to read than one
#: the client has to squeeze, and mobile clients reserve more room for the
#: author line than desktop does.
MESSAGE_LIMIT = 1800

#: How much of the analysis body makes the brief. One sentence is enough for a
#: skim; the full document already holds the detail.
BRIEF_BULLETS = 4


def flag_of(code: str) -> str:
    # A globe for events with no issuing country (token unlocks, Fed). Guessing a
    # flag for a token would be worse than admitting there isn't one.
    return FLAG.get((code or "").upper(), "🌐")


def _short(value: str, limit: int = 58) -> str:
    """Trim a channel clause at a word boundary.

    These clauses come from the analysis layer and can run to a full sentence
    ("an overshoot driven by one volatile component is discounted faster than a
    broad-based one"). In a four-bullet brief the tail is noise; cutting at a
    space keeps the phrase readable instead of shearing a word.
    """
    if len(value) <= limit:
        return value
    cut = value[:limit].rsplit(" ", 1)[0]
    return cut.rstrip(",;.") + "…"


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


def _analyses_by_event(analyses: Sequence[MacroAnalysis]) -> dict[str, MacroAnalysis]:
    return {a.event.event_id: a for a in analyses}


# -- message one -------------------------------------------------------------
def build_schedule_message(week: Week,
                           macro_events: Sequence[MacroEvent],
                           unlock_events: Sequence[UnlockEvent]) -> str:
    by_day_macro: dict[str, list[MacroEvent]] = {}
    for ev in macro_events:
        by_day_macro.setdefault(ev.date_wib, []).append(ev)
    by_day_unlock: dict[str, list[UnlockEvent]] = {}
    for un in unlock_events:
        by_day_unlock.setdefault(un.unlock_date_wib, []).append(un)

    lines = [
        f"### MAINFRAME · WEEKLY SCHEDULE (W{week.iso_week})",
        f"`{week.monday:%d}–{week.sunday:%d} {week.sunday:%b} {week.sunday:%Y}` · "
        f"`WIB (UTC+7)` · `{len(unlock_events)} unlocks` · `{len(macro_events)} macro`",
    ]

    for day in week.days():
        iso = day.isoformat()
        macros = sorted(by_day_macro.get(iso, []), key=lambda e: e.sort_key)
        unlocks = sorted(by_day_unlock.get(iso, []),
                         key=lambda u: (u.time_wib == "TBA", u.time_wib))
        if not (macros or unlocks):
            continue

        lines.append("")
        lines.append(f"**{day:%a, %d %b}**")

        # Unlocks first: supply events are the reason a reader opens this for a
        # specific token, and they are the shorter list.
        for g in merge_twin_tranches(unlocks):
            mult = _volume_multiple(g)
            mult_s = f" · `{mult:.1f}x` vol" if mult is not None else ""
            tier = _tier(g)
            mark = " ⚠️" if tier == "Extreme" else ""
            lines.append(
                f"• `{g['time']:<5}` {flag_of('')} `[ULK]` **{g['token']}** — "
                f"`{_fmt_usd(g['usd'])}` (`{_fmt_pct(g['pct'])}` float{mult_s}){mark}"
            )

        for ev in macros:
            est = f"`{ev.forecast}`" if ev.forecast not in (None, "") else "`—`"
            prev = f"`{ev.previous}`" if ev.previous not in (None, "") else "`—`"
            stamp = "TBA" if not ev.time_known else ev.time_wib
            if ev.forecast in (None, "") and ev.previous in (None, ""):
                # A qualitative release has no numbers to compare; printing
                # "Est — (Prev —)" reads as missing data rather than as a survey.
                lines.append(
                    f"• `{stamp:<5}` {flag_of(ev.country_code)} "
                    f"`[{ev.country_code}]` **{ev.short_name}** — qualitative"
                )
            else:
                lines.append(
                    f"• `{stamp:<5}` {flag_of(ev.country_code)} "
                    f"`[{ev.country_code}]` **{ev.short_name}** — Est {est} (Prev {prev})"
                )

    lines.append("")
    lines.append("`⚠️ = >100% of float · full card in the pinned image`")
    return _fit_message("\n".join(lines))


# -- message two -------------------------------------------------------------
def build_brief_message(week: Week,
                        macro_events: Sequence[MacroEvent],
                        unlock_events: Sequence[UnlockEvent],
                        macro_analyses: Sequence[MacroAnalysis],
                        unlock_analyses: Sequence[UnlockAnalysis]) -> str:
    analyses = _analyses_by_event(macro_analyses)

    no_estimate = [e for e in macro_events if e.forecast in (None, "")]
    lines = [
        f"### MAINFRAME · W{week.iso_week} BRIEF",
        "_Interpretation only · not a trading signal_",
        "",
    ]

    # 1 — the shape of the week, stated as a count rather than a claim about it.
    if macro_events:
        share = len(no_estimate) / len(macro_events)
        if share >= 0.5:
            lines.append(
                f"**No consensus.** {len(no_estimate)} of {len(macro_events)} releases "
                f"publish no estimate, so the print is read against the prior reading "
                f"rather than against a forecast."
            )
        else:
            lines.append(
                f"**Mostly measured.** {len(macro_events) - len(no_estimate)} of "
                f"{len(macro_events)} releases carry a published consensus."
            )

    # 2 — the transmission line. Pick the *tightest* scenario breakdown rather than
    # the first one: an event whose channels are one clause each explains the
    # mechanism in a line, where a wordy one needs truncating to say less.
    best: tuple[int, str, str] | None = None
    for ev in macro_events:
        a = analyses.get(ev.event_id)
        if a is None or not a.scenarios:
            continue
        summary = channel_summary(a.scenarios)
        if not summary:
            continue
        if best is None or len(summary) < best[0]:
            best = (len(summary), summary, ev.country_code)
    if best:
        trimmed = []
        for part in best[1].split("; "):
            if " → " in part:
                direction, channel = part.split(" → ", 1)
                trimmed.append(f"{direction} → {_short(channel)}")
            else:
                trimmed.append(_short(part))
        lines.extend([
            "",
            f"**Transmission.** {flag_of(best[2])} " + "; ".join(trimmed) + ". "
            f"A cooler print lowers yields and the dollar; a hotter print raises them.",
        ])

    # 3 — supply, ordered by size, because that is how a reader triages it.
    groups = sorted(merge_twin_tranches(unlock_events), key=lambda g: -g["usd"])
    if groups:
        top = groups[0]
        rest = len(groups) - 1
        mult = _volume_multiple(top)
        mult_s = f" · `{mult:.1f}x` vol" if mult is not None else ""
        lines.extend([
            "",
            f"**Supply.** Largest single event is **{top['token']}** "
            f"`{_fmt_usd(top['usd'])}` = `{_fmt_pct(top['pct'])}` of float"
            f"{mult_s}, isolated to that token's own cap table"
            + (f"; {rest} smaller events the same week." if rest else "."),
        ])

    # 4 — what to watch, chosen by size and spread, never by predicted outcome.
    if macro_events:
        big = sorted(macro_events, key=lambda e: e.sort_key)
        busiest = max(week.days(),
                      key=lambda d: sum(1 for e in macro_events if e.date_wib == d.isoformat()))
        count = sum(1 for e in macro_events if e.date_wib == busiest.isoformat())
        if count >= 2:
            lines.extend([
                "",
                f"**Watch.** {flag_of('US')} {busiest:%a %d %b} carries {count} releases, "
                f"the densest day of the week; a thinner book around it widens the move "
                f"on each print.",
            ])

    return _fit_message("\n".join(lines))


def _fit_message(text: str) -> str:
    """Last resort: keep a message under the limit without cutting a word.

    Bullets are dropped from the end until it fits. Truncating mid-sentence
    would be worse than losing the least important bullet, and any hard cut is
    exactly the failure this module exists to avoid.
    """
    if len(text) <= MESSAGE_LIMIT:
        return text
    lines = text.split("\n")
    while len("\n".join(lines)) > MESSAGE_LIMIT:
        # Drop the last bullet, then the last non-empty line.
        idx = next((i for i in range(len(lines) - 1, -1, -1)
                    if lines[i].startswith("•")), None)
        if idx is None:
            idx = next((i for i in range(len(lines) - 1, -1, -1) if lines[i].strip()), None)
        if idx is None:
            break
        lines.pop(idx)
    return "\n".join(lines)


def build_digest(week: Week,
                 macro_events: Sequence[MacroEvent],
                 unlock_events: Sequence[UnlockEvent],
                 macro_analyses: Sequence[MacroAnalysis],
                 unlock_analyses: Sequence[UnlockAnalysis]) -> list[str]:
    """The two messages, in order."""
    return [
        build_schedule_message(week, macro_events, unlock_events),
        build_brief_message(week, macro_events, unlock_events,
                            macro_analyses, unlock_analyses),
    ]
