"""Text outputs: weekly schedule, fundamental analysis document, Discord chunks."""

from __future__ import annotations

from datetime import date as date_cls
from typing import Iterable, Sequence

from .ansi import (
    BOLD, CATEGORY_COLOR, CATEGORY_LABEL, DIM, FAINT, RESET, TIER_COLOR,
    UNLOCK_ACCENT, pad_right, paint, visible_len,
)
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

def _wrap_block(text: str, indent: int, width: int = 60) -> list[str]:
    """Wrap `text` to `width`, hanging every line under one indent column."""
    words, out, cur = text.split(), [], ""
    avail = width - indent
    for word in words:
        trial = f"{cur} {word}".strip()
        if len(trial) <= avail:
            cur = trial
        else:
            if cur:
                out.append(cur)
            cur = word
    if cur:
        out.append(cur)
    return [(" " * indent) + line for line in out]


def _spread(left: str, right: str, width: int = 60) -> str:
    """Left text with `right` pushed to the margin; falls back to inline."""
    gap = width - visible_len(left) - visible_len(right)
    return left + " " * gap + right if gap >= 2 else left


def _compact_reason(reason: str) -> str:
    """Drop the restated float percentage from the impact reason.

    The schedule prints `% of float` on the event's own headline, so repeating it
    inside the reason wastes the one line the reader actually skims.
    """
    parts = [p.strip() for p in (reason or "").split(";") if p.strip()]
    if len(parts) > 1:
        parts = [p for p in parts if "%" not in p]
    return "; ".join(parts)


#: Reading order for the schedule. Unlocks are supply events and come first;
#: macro groups follow from the ones that move the rate path to the ones that
#: only inform it. This ordering IS the categorisation, so it is explicit.
CATEGORY_ORDER = ("UNLOCK", "POLICY", "INFLATION", "EMPLOYMENT", "ACTIVITY",
                  "HOUSING", "SENTIMENT")


def _category_of(klass: str) -> str:
    return klass if klass in CATEGORY_ORDER else "SENTIMENT"


def build_schedule_markdown(week: Week,
                            macro_events: Sequence[MacroEvent],
                            unlock_events: Sequence[UnlockEvent],
                            color: bool = False) -> str:
    """Monospace card schedule, grouped by event category.

    Each day is ordered UNLOCK -> FED -> INFL -> JOBS -> GROWTH -> HOUSING ->
    SURVEY, with an underlined category header, so a week reads as a few small
    lists instead of one flat run. Within a category events stay chronological.

    `color=True` returns the same card with Discord ANSI escapes. It is used only
    for the message that goes to Discord: the `.md` file stays escape-free, since
    raw ESC bytes are unreadable in a text editor or on GitHub.
    """
    from .fundamental_analysis import classify_event
    from .tone import read_note, unlock_impact

    WIDTH = 60
    RULE = "─" * WIDTH

    def c(text: str, col: str) -> str:
        return paint(text, col) if color else text

    by_day_macro: dict[str, list[MacroEvent]] = {}
    for ev in macro_events:
        by_day_macro.setdefault(ev.date_wib, []).append(ev)
    by_day_unlock: dict[str, list[UnlockEvent]] = {}
    for un in unlock_events:
        by_day_unlock.setdefault(un.unlock_date_wib, []).append(un)

    lines = [
        c("MAINFRAME · CRYPTO CALENDAR", BOLD),
        c(f"{week.month_label} · W{week.iso_week} · {week.monday:%d}–{week.sunday:%d} "
          f"{week.sunday:%b} · WIB (UTC+7)", DIM),
        c(f"{len(unlock_events)} token unlocks · {len(macro_events)} macro releases", DIM),
        RULE,
    ]

    for day in week.days():
        iso = day.isoformat()
        day_unlocks = sorted(by_day_unlock.get(iso, []),
                             key=lambda u: u.unlock_timestamp_utc or "99")
        day_macros = sorted(by_day_macro.get(iso, []), key=lambda e: e.sort_key)
        if not (day_unlocks or day_macros):
            continue

        count = len(day_unlocks) + len(day_macros)
        lines.append("")
        lines.append(_spread(c(f"{day:%a %d %b}".upper(), BOLD), c(str(count), DIM), WIDTH))
        lines.append(RULE)

        # -- categorised blocks ----------------------------------------
        groups: list[tuple[str, list[MacroEvent]]] = []
        if day_unlocks:
            groups.append(("UNLOCK", []))
        for klass in CATEGORY_ORDER:
            members = [e for e in day_macros if _category_of(classify_event(e)) == klass]
            if members:
                groups.append((klass, members))

        for cat, members in groups:
            label = CATEGORY_LABEL.get(cat, "UNLOCK" if cat == "UNLOCK" else cat)
            sub = f"{len(day_unlocks)}" if cat == "UNLOCK" else f"{len(members)}"
            lines.append("")
            lines.append(_spread(
                c(f"  {label}", UNLOCK_ACCENT if cat == "UNLOCK" else CATEGORY_COLOR.get(cat, DIM)),
                c(sub, DIM), WIDTH))

            if cat == "UNLOCK":
                for un in day_unlocks:
                    tier, _ = unlock_impact(un.pct_circulating, un.usd_value,
                                            un.daily_volume_usd, un.recipient, un.unlock_type)
                    stamp = "TBA " if un.time_wib == "TBA" else un.time_wib
                    amount = (f"{un.unlock_amount / 1e9:.2f}B"
                              if un.unlock_amount and un.unlock_amount >= 1e9
                              else f"{un.unlock_amount / 1e6:.1f}M" if un.unlock_amount else "n/a")
                    share = (f"{un.pct_circulating:.2f}% float" if un.pct_circulating is not None
                             else "float n/a")
                    # Exchange rate: value relative to the token's own daily volume —
                    # how many sessions of trading the tranche equals.
                    vol = (f" · {un.usd_value / un.daily_volume_usd:.1f}x vol"
                           if un.usd_value and un.daily_volume_usd else "")
                    lines.append(_spread(
                        f"    {c(stamp, DIM)}  {c(un.token_symbol, BOLD)}",
                        c(share, TIER_COLOR.get(tier, "")), WIDTH))
                    lines.append(
                        c(f"          {amount} tok · {un.usd_display} · {tier}{vol}", DIM))
                continue

            for ev in members:
                stamp = "TBA " if not ev.time_known else ev.time_wib
                est = (c(f"est {ev.forecast}", CATEGORY_COLOR.get(cat, ""))
                       if ev.forecast not in (None, "") else c("no estimate", FAINT))
                lines.append(_spread(f"    {c(stamp, DIM)}  {ev.short_name}", est, WIDTH))
                prev = ev.previous or "N/A"
                lines.append(c(f"          prev {prev}", DIM))
                note = read_note(ev.short_name, ev.event_name)
                if note:
                    lines.extend(_wrap_block(note, 10, WIDTH))

    lines.append("")
    lines.append(RULE)
    lines.append(c("no estimate = nothing published · x vol = value ÷ daily volume", DIM))
    return "\n".join(lines).rstrip() + "\n"


def build_schedule_ansi(week: Week,
                        macro_events: Sequence[MacroEvent],
                        unlock_events: Sequence[UnlockEvent]) -> str:
    """The coloured schedule body, WITHOUT fences.

    Fencing is owned by `split_schedule_for_discord(..., fence_lang="ansi")` so a
    chunk can close and re-open its own block. Adding fences here produced
    messages with nested, unbalanced ``` pairs.
    """
    return build_schedule_markdown(week, macro_events, unlock_events, color=True)


# ---------------------------------------------------------------------------
# Output 3 — fundamental analysis document
# ---------------------------------------------------------------------------

def build_analysis_markdown(week: Week,
                            macro_analyses: Sequence[MacroAnalysis],
                            unlock_analyses: Sequence[UnlockAnalysis],
                            findings: Sequence[dict] | None = None) -> str:
    from .tone import meaning

    lines = [
        "# MAINFRAME | FUNDAMENTAL ANALYSIS",
        "",
        f"{week_display(week)} · {week.monday:%d %b} — {week.sunday:%d %b %Y} · WIB (UTC+7)",
        "",
        "Interpretation only. Every number below is in the weekly schedule and the source manifest.",
        "",
        "---",
        "",
    ]

    if unlock_analyses:
        lines.append("## Token Unlocks")
        lines.append("")
        for a in sorted(unlock_analyses, key=lambda x: -(x.unlock.pct_circulating or 0)):
            u = a.unlock
            lines.append(f"### {a.headline}")
            when = day_heading(u.unlock_date_wib) + (
                "" if u.time_wib == "TBA" else f" {u.time_wib} WIB")
            lines.append(f"`{when}` · {u.recipient or 'recipient not disclosed'}"
                         f" · **{a.impact}** · {a.confidence}  ")
            detail = [f"{u.amount_display} {u.token_symbol}"]
            if u.usd_value:
                detail.append(u.usd_display)
            if u.pct_circulating is not None:
                detail.append(f"{u.pct_circulating:.2f}% of float")
            if u.pct_total is not None:
                detail.append(f"{u.pct_total:.2f}% of total")
            lines.append(f"`{' · '.join(detail)}` · {u.provenance.data_quality}  ")
            lines.append("")
            lines.append(a.body)
            if a.scope:
                lines.append("")
                lines.append(f"**{a.scope}**")
            if u.provenance.discrepancy:
                lines.append("")
                lines.append(f"> **Provider discrepancy:** {u.provenance.discrepancy}")
            lines.append("")

    # Grouped by category, in the same order as the schedule card, so the two
    # documents read in the same sequence instead of two different ones.
    from .fundamental_analysis import classify_event

    # Grouped by category, in the same order as the schedule card, so the two
    # documents read in one sequence instead of two different ones.
    from .fundamental_analysis import classify_event

    lines.append("## Macroeconomic Events")
    lines.append("")
    grouped: dict[str, list] = {}
    for a in macro_analyses:
        grouped.setdefault(_category_of(classify_event(a.event)), []).append(a)

    # Index first: the reader sees the shape of the week before the detail.
    index = " · ".join(f"{CATEGORY_LABEL.get(c, c)} {len(grouped[c])}"
                       for c in CATEGORY_ORDER if c != "UNLOCK" and grouped.get(c))
    if index:
        lines.append(f"_{index}_")
        lines.append("")

    for cat in CATEGORY_ORDER:
        members = grouped.get(cat)
        if not members or cat == "UNLOCK":
            continue
        lines.append(f"### {CATEGORY_LABEL.get(cat, cat)} · {len(members)} release(s)")
        lines.append("")
        for a in members:
            ev = a.event
            lines.append(f"#### {a.headline}")
            # Two inline fact lines instead of four labelled ones: scan the header
            # once, then read prose. A label on every field was the monotony.
            when = day_heading(ev.date_wib) + ("" if not ev.time_known else f" {ev.time_wib} WIB")
            unit = "" if ev.unit in ("", None) else f" {ev.unit}"
            prev = ev.previous if ev.previous else "N/A"
            est = ev.forecast if ev.forecast else "not published"
            lines.append(f"`{when}` · {ev.country} · **{a.impact}** · {a.confidence}  ")
            lines.append(f"`prev {prev}` → `est {est}`{unit}"
                         f" · {ev.provenance.data_quality}  ")
            lines.append("")
            gloss = meaning(ev.short_name)
            channel = a.body
            if gloss and channel.endswith(gloss.rstrip(".") + "."):
                channel = channel[: -len(gloss.rstrip(".") + ".")].strip()
            lines.append(channel)
            if gloss:
                lines.append("")
                lines.append(f"> {gloss}")
            if a.scenarios:
                lines.append("")
                lines.append("**Scenario framework**")
                for i, sc in enumerate(a.scenarios, 1):
                    lines.append(f"{i}. {sc}")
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

#: Discord hard-limits a message to 2000 characters; config defaults to 1900.
DISCORD_SAFE_LIMIT = 1900


def discord_payload_size(text: str) -> int:
    """Bytes Discord will actually receive for this content.

    Not the same as len(text): `json.dumps` escapes non-ASCII to \\uXXXX, so the
    `·`, `—` and `≈` in the card cost 6 bytes each. Sizing on raw characters
    under-counts a typographic card by roughly 40% and gets the message rejected.
    """
    import json
    return len(json.dumps({"content": text}, ensure_ascii=True).encode())


def split_schedule_for_discord(markdown: str, limit: int = DISCORD_SAFE_LIMIT,
                               fence_lang: str = "") -> list[str]:
    """Split the schedule card into per-day fenced messages that stay aligned.

    Splitting a monospace table anywhere except on a day boundary breaks the
    columns, so days are packed greedily into messages that each carry their own
    fence and a repeated header.
    """
    lines = markdown.rstrip("\n").splitlines()
    if not lines:
        return []

    rule_idx = {i for i in range(len(lines) - 1) if set(lines[i + 1].strip()) == {"─"}}
    day_starts = sorted(rule_idx)
    if not day_starts:
        # No day boundaries (unexpected shape): fall back to fence-aware chunking
        # so every message still fits inside Discord's hard cap.
        return chunk_for_discord(markdown.rstrip("\n"), limit)

    header = lines[:day_starts[0]]
    groups: list[list[str]] = []
    for n, start in enumerate(day_starts):
        stop = day_starts[n + 1] if n + 1 < len(day_starts) else len(lines)
        group = lines[start:stop]
        while group and not group[-1].strip():
            group.pop()
        if group:
            groups.append(group)

    # Discord's ceiling is on the *serialised* payload: newlines and quotes are
    # escaped, which can add ~1 char per line. Reserve for that plus the fence.
    cap = limit - 128

    fence_open = "```" + fence_lang

    def wrap(chunk_lines: list[str]) -> str:
        head = "\n".join(header).rstrip()
        return f"{fence_open}\n{head}\n\n" + "\n".join(chunk_lines).rstrip() + "\n```"

    def fits(chunk_lines: list[str]) -> bool:
        return discord_payload_size(wrap(chunk_lines)) <= cap

    def emit(chunk_lines: list[str]) -> None:
        """Wrap one day group; a day too large for one message is re-chunked."""
        msg = wrap(chunk_lines)
        if fits(chunk_lines):
            messages.append(msg)
            return
        # A single day exceeds the cap on its own: split its body lines, keeping
        # the header and a balanced fence on every piece.
        head = ["\n".join(header).rstrip(), ""]
        piece: list[str] = []
        for line in chunk_lines:
            trial = piece + [line]
            if piece and discord_payload_size(wrap(piece)) > cap:
                messages.append(wrap(piece))
                piece = [line]
            else:
                piece = trial
        if piece:
            messages.append(wrap(piece))

    messages: list[str] = []
    pending: list[str] = []
    for group in groups:
        trial = pending + ([""] if pending else []) + group
        if pending and not fits(trial):
            emit(pending)
            pending = list(group)
        else:
            pending = trial
    if pending:
        emit(pending)
    # Hard guarantee: Discord rejects anything over the cap. A line longer than a
    # whole message is the only remaining overflow case, so split that line.
    out: list[str] = []
    for msg in messages:
        if discord_payload_size(msg) <= cap:
            out.append(msg)
            continue
        inner = msg.strip()
        if inner.startswith(fence_open):
            inner = inner[len(fence_open):]
        elif inner.startswith("```"):
            inner = inner[3:]
        if inner.endswith("```"):
            inner = inner[:-3]
        width = max(16, (cap // 7) - 8)
        lines: list[str] = []
        for line in inner.strip("\n").splitlines():
            if len(line) <= width:
                lines.append(line)
            else:
                lines.extend(line[i:i + width] for i in range(0, len(line), width))
        piece: list[str] = []
        for line in lines:
            trial = piece + [line]
            if piece and discord_payload_size(fence_open + "\n" + "\n".join(trial) + "\n```") > cap:
                out.append(fence_open + "\n" + "\n".join(piece) + "\n```")
                piece = [line]
            else:
                piece = trial
        if piece:
            out.append(fence_open + "\n" + "\n".join(piece) + "\n```")
    return out


def _wrap_hard(line: str, width: int) -> list[str]:
    """Break one indivisible line into pieces of at most `width` characters."""
    return [line[i:i + width] for i in range(0, len(line), width)] or [""]


def chunk_for_discord(text: str, limit: int = DISCORD_SAFE_LIMIT) -> list[str]:
    """Split text into Discord-safe messages: no line split, fences balanced.

    Sizing is on the serialised payload (see `discord_payload_size`), because `·`,
    `—` and `≈` cost 6 bytes once JSON-escaped. Lines are packed greedily; any
    chunk that inherits an open fence is closed, and the next chunk re-opens it,
    so monospace survives the split. No line is ever dropped or duplicated.
    """
    budget = limit - 128
    if discord_payload_size(text) <= budget:
        return [text]

    # Break pathological lines first so packing never has to split one mid-line.
    width = max(40, budget // 6)
    lines: list[str] = []
    for line in text.split("\n"):
        lines.extend(_wrap_hard(line, width) if len(line) > width else [line])

    fence_open = False
    chunks: list[str] = []
    current: list[str] = []

    def rendered(body: list[str], closes: bool) -> str:
        text_ = "\n".join(body)
        return text_ + ("\n```" if closes else "")

    def flush() -> None:
        nonlocal current
        if not any(l.strip() for l in current):
            current = []
            return
        chunks.append(rendered(current, fence_open))
        current = ["```"] if fence_open else []

    for line in lines:
        is_fence = line.strip().startswith("```")
        if current and discord_payload_size(rendered(current + [line], fence_open)) > budget:
            flush()
        current.append(line)
        if is_fence:
            fence_open = not fence_open
    if any(l.strip() for l in current):
        chunks.append(rendered(current, fence_open))
    return [c for c in chunks if c.strip()]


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
