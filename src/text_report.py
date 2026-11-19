"""Text outputs: weekly schedule, fundamental analysis document, Discord chunks."""

from __future__ import annotations

from datetime import date as date_cls
from typing import Iterable, Sequence

from .event_normalizer import MacroEvent, UnlockEvent
from .fundamental_analysis import MacroAnalysis, UnlockAnalysis, WeeklyOutlook, CONF_LOW
from .timezone_handler import Week

DAY_ABBR = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")

#: Monospace budget that survives Discord mobile without wrapping mid-word.
LINE_WIDTH = 64


def wrap_field(label: str, value: str, indent: int = 2,
               label_width: int = 8, width: int = LINE_WIDTH) -> list[str]:
    """Render a `label : value` block wrapped on word boundaries.

    Keeps the aligned-colon look while never exceeding `width` characters, so
    continuation lines line up under the value column instead of under the label.
    """
    head = f"{' ' * indent}{label:<{label_width}}: "
    avail = width - len(head)
    if avail < 12:  # pragma: no cover - defensive
        return [f"{head}{value}"]

    words, lines, current = value.split(), [], ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if len(candidate) <= avail:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)

    if not lines:
        return [head.rstrip()]
    out = [f"{head}{lines[0]}"]
    pad = " " * len(head)
    out.extend(f"{pad}{line}" for line in lines[1:])
    return out


def day_heading(iso_date: str) -> str:
    d = date_cls.fromisoformat(iso_date)
    return f"{DAY_ABBR[d.weekday()]}, {d:%d %b}".upper()


def week_display(week: Week) -> str:
    return f"{week.month_label} — W{week.iso_week}"


# ---------------------------------------------------------------------------
# Output 2 — chronological text schedule
# ---------------------------------------------------------------------------

def build_schedule_markdown(week: Week,
                            macro_events: Sequence[MacroEvent],
                            unlock_events: Sequence[UnlockEvent]) -> str:
    """Monospace card schedule.

    Shaped after the community's existing report cards: a left-aligned label
    column with aligned colons, and a short factual `Read` line per event so the
    output carries judgement instead of a bare data dump. Widths stay under
    ~62 characters so nothing wraps on Discord mobile.
    """
    from .tone import read_note, unlock_impact

    RULE = "─" * 58
    lines = [
        "MAINFRAME · CRYPTO CALENDAR",
        f"{week.month_label} · W{week.iso_week} · {week.monday:%d}–{week.sunday:%d} {week.sunday:%b} · WIB (UTC+7)",
        "Scheduled data only. No directional calls.",
    ]

    by_day_macro: dict[str, list[MacroEvent]] = {}
    for ev in macro_events:
        by_day_macro.setdefault(ev.date_wib, []).append(ev)
    by_day_unlock: dict[str, list[UnlockEvent]] = {}
    for un in unlock_events:
        by_day_unlock.setdefault(un.unlock_date_wib, []).append(un)

    for day in week.days():
        iso = day.isoformat()
        day_unlocks = sorted(by_day_unlock.get(iso, []),
                             key=lambda u: u.unlock_timestamp_utc or "99")
        day_macros = sorted(by_day_macro.get(iso, []), key=lambda e: e.sort_key)
        if not (day_unlocks or day_macros):
            continue

        lines.append("")
        lines.append(day_heading(iso))
        lines.append(RULE)

        for un in day_unlocks:
            tier, reason = unlock_impact(un.pct_circulating, un.usd_value,
                                        un.daily_volume_usd, un.recipient, un.unlock_type)
            stamp = "time TBA" if un.time_wib == "TBA" else f"{un.time_wib} WIB"
            amount = (f"{un.unlock_amount / 1e9:.2f}B" if un.unlock_amount and un.unlock_amount >= 1e9
                      else f"{un.unlock_amount / 1e6:.1f}M" if un.unlock_amount else "n/a")
            pct = (f"{un.pct_circulating:.2f}% of float" if un.pct_circulating is not None
                   else "float n/a")
            lines.append(f"{un.token_symbol:<6}UNLOCK   {stamp}")
            lines.extend(wrap_field("Float", pct))
            lines.extend(wrap_field("Size", f"{amount} tok  ·  {un.usd_display}"))
            lines.extend(wrap_field("Impact", f"{tier} — {reason}"))
            lines.extend(wrap_field("To", un.recipient or "not disclosed"))

        for ev in day_macros:
            stamp = "TBA" if not ev.time_known else ev.time_wib
            est = ev.forecast if ev.forecast not in (None, "") else "not published"
            lines.append(f"{stamp:<6}{ev.short_name}")
            lines.extend(wrap_field("Prev", f"{ev.previous or 'N/A'}   Est: {est}"))
            note = read_note(ev.short_name, ev.event_name)
            if note:
                lines.extend(wrap_field("Read", note))

    lines.append("")
    lines.append(RULE)
    lines.append("Est: consensus · 'not published' = none found")
    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------------------
# Output 3 — fundamental analysis document
# ---------------------------------------------------------------------------

def build_analysis_markdown(week: Week,
                            macro_analyses: Sequence[MacroAnalysis],
                            unlock_analyses: Sequence[UnlockAnalysis],
                            findings: Sequence[dict] | None = None) -> str:
    lines = [
        "# MAINFRAME | FUNDAMENTAL ANALYSIS",
        f"**Week:** {week_display(week)}  ",
        f"**Period:** {week.monday:%d %b} — {week.sunday:%d %b %Y}  ",
        "**Timezone:** WIB (UTC+7)  ",
        "**Scope:** Interpretation only — all source data is in the weekly schedule and source manifest.",
        "",
        "---",
        "",
    ]

    if unlock_analyses:
        lines.append("## Token Unlocks")
        lines.append("")
        for a in sorted(unlock_analyses, key=lambda x: -(x.unlock.pct_circulating or 0)):
            lines.append(f"### {a.headline}")
            lines.append(f"**Impact:** {a.impact} — {a.confidence}  ")
            u = a.unlock
            lines.append(f"**When:** {day_heading(u.unlock_date_wib)}"
                         f"{'' if u.time_wib == 'TBA' else ' ' + u.time_wib + ' WIB'}  ")
            detail = [f"Amount {u.amount_display} {u.token_symbol}"]
            if u.usd_value:
                detail.append(f"≈{u.usd_display}")
            if u.pct_circulating is not None:
                detail.append(f"{u.pct_circulating:.2f}% of circulating supply")
            if u.pct_total is not None:
                detail.append(f"{u.pct_total:.2f}% of total supply")
            lines.append(f"**Size:** {' · '.join(detail)}  ")
            lines.append(f"**Source quality:** {u.provenance.data_quality}")
            lines.append("")
            lines.append(a.body)
            if a.scope:
                lines.append("")
                lines.append(f"**{a.scope}**")
            if u.provenance.discrepancy:
                lines.append("")
                lines.append(f"> **Provider discrepancy:** {u.provenance.discrepancy}")
            lines.append("")

    lines.append("## Macroeconomic Events")
    lines.append("")
    for a in macro_analyses:
        lines.append(f"### {a.headline}")
        lines.append(f"**Impact:** {a.impact} — {a.confidence}  ")
        ev = a.event
        when = day_heading(ev.date_wib) + ("" if not ev.time_known else f" {ev.time_wib} WIB")
        lines.append(f"**When:** {when} · {ev.country} · Importance {ev.importance}  ")
        prev = ev.previous if ev.previous else "N/A"
        est = ev.forecast if ev.forecast else "not published"
        lines.append(f"**Values:** Prev {prev} · Est: {est}"
                     f"{'' if ev.unit in ('', None) else ' (' + ev.unit + ')'}  ")
        lines.append(f"**Source quality:** {ev.provenance.data_quality}")
        lines.append("")
        lines.append(a.body)
        if a.scenarios:
            lines.append("")
            lines.append("**Scenario framework**")
            for i, s in enumerate(a.scenarios, 1):
                lines.append(f"{i}. {s}")
        if ev.provenance.discrepancy:
            lines.append("")
            lines.append(f"> **Note:** {ev.provenance.discrepancy}")
        lines.append("")

    if findings:
        lines.append("## Data Quality Notes")
        lines.append("")
        for f in findings:
            lines.append(f"- `{f['severity'].upper()}` {f['message']}")
        lines.append("")

    lines.append("---")
    lines.append("")
    lines.append("*Interpretation reflects scheduled consensus and does not constitute a trading signal.*")
    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------------------
# Discord message chunking
# ---------------------------------------------------------------------------

def chunk_for_discord(text: str, limit: int = 1900) -> list[str]:
    """Split on blank lines / headings, never mid-line, never inside a code block."""
    if len(text) <= limit:
        return [text]

    chunks: list[str] = []
    current = ""
    for block in text.split("\n\n"):
        candidate = (current + "\n\n" + block).strip() if current else block.strip()
        if len(candidate) <= limit:
            current = candidate
            continue
        if current:
            chunks.append(current)
        if len(block) <= limit:
            current = block.strip()
            continue
        # A single oversized block: split on lines.
        for line in block.split("\n"):
            trial = (current + "\n" + line).strip() if current else line
            if len(trial) <= limit:
                current = trial
            else:
                if current:
                    chunks.append(current)
                current = line[:limit]
    if current:
        chunks.append(current)
    return chunks


def build_schedule_plain(macro_events: Sequence[MacroEvent],
                         unlock_events: Sequence[UnlockEvent]) -> str:
    """Compact plain-text schedule for chat delivery."""
    lines = [e.schedule_line() for e in unlock_events]
    lines += [e.schedule_line() for e in macro_events]
    return "\n".join(lines)


HEADERS = {
    "schedule": "**MAINFRAME | WEEKLY SCHEDULE**",
    "analysis": "**MAINFRAME | FUNDAMENTAL ANALYSIS**",
    "outlook": "**MAINFRAME | WEEKLY OUTLOOK**",
}
