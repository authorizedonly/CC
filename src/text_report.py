"""Text outputs: weekly schedule, fundamental analysis document, Discord chunks."""

from __future__ import annotations

import re

from datetime import date as date_cls
from typing import Iterable, Sequence

from .ansi import (
    BOLD, CATEGORY_COLOR, CATEGORY_LABEL, DIM, FAINT, RESET, TIER_COLOR,
    UNLOCK_ACCENT, pad_right, paint, strip_ansi, visible_len,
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
    return f"{week.month_name} — WEEK {week.week_of_month}"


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

#: Block header wording. Short, because the header repeats every day and a long
#: one competes with the rows underneath it.
CATEGORY_HEADER: dict[str, str] = {
    "UNLOCK": "UNLOCK",
    "POLICY": "FED",
    "INFLATION": "INFLATION",
    "EMPLOYMENT": "JOBS",
    "ACTIVITY": "GROWTH",
    "HOUSING": "HOUSING",
    "SENTIMENT": "SURVEY",
}

#: One line per event, in the style of a desk card:
#:
#:     Label       : value  (aside)
#:
#: The label column is fixed so values line up; the aside is optional and short.
CARD_WIDTH = 68
LABEL_COL = 14


def _category_of(klass: str) -> str:
    return klass if klass in CATEGORY_ORDER else "SENTIMENT"


def _row(label: str, value: str, aside: str = "") -> list[str]:
    """`Label : value  (aside)` with the value column aligned across rows.

    When the pair does not fit, the aside moves to a continuation line under the
    value column rather than being dropped — a row with parentheses next to a row
    without them reads as a rendering bug, not as a layout choice.
    """
    label = label if len(label) <= LABEL_COL - 2 else label[: LABEL_COL - 3] + "…"
    head = f"  {label:<{LABEL_COL - 1}}:"
    if not aside:
        return [f"{head} {value}"]
    one_line = f"{head} {value}  ({aside})"
    if len(one_line) <= CARD_WIDTH:
        return [one_line]
    if len(f"{head} {value}") <= CARD_WIDTH:
        return [f"{head} {value}", " " * (LABEL_COL + 2) + f"({aside})"]
    return [f"{head} {value}", " " * (LABEL_COL + 2) + f"({aside})"]


def build_schedule_markdown(week: Week,
                            macro_events: Sequence[MacroEvent],
                            unlock_events: Sequence[UnlockEvent],
                            color: bool = False,
                            availability: dict[str, bool] | None = None) -> str:
    """Compact desk-card schedule: one line per event, grouped by category.

    Each day is ordered UNLOCK -> FED -> INFL -> JOBS -> GROWTH -> HOUSING ->
    SURVEY so a week reads as a few short lists instead of one flat run. Every
    row is `Label : value  (aside)` — the reader scans the label column, and the
    bracketed aside is the one thing they would otherwise have to look up.

    `color=True` returns the same card with Discord ANSI escapes. It is used only
    for the message that goes to Discord: the `.md` file stays escape-free, since
    raw ESC bytes are unreadable in a text editor or on GitHub.
    """
    from .fundamental_analysis import classify_event
    from .tone import short_gloss, short_label, unlock_impact

    def c(text: str, col: str) -> str:
        return paint(text, col) if color else text

    from .market_holidays import collect_us_holidays
    holidays, holiday_coverage = collect_us_holidays(week)

    by_day_macro: dict[str, list[MacroEvent]] = {}
    for ev in macro_events:
        by_day_macro.setdefault(ev.date_wib, []).append(ev)
    by_day_unlock: dict[str, list[UnlockEvent]] = {}
    for un in unlock_events:
        by_day_unlock.setdefault(un.unlock_date_wib, []).append(un)

    lines = [
        c("MAINFRAME · CRYPTO CALENDAR", BOLD),
        c(f"{week.month_name} · WEEK {week.week_of_month} · {week.monday:%d}–{week.sunday:%d} "
          f"{week.sunday:%b} · WIB (UTC+7)", DIM),
        c(f"{len(unlock_events)} unlocks · {len(macro_events)} macro releases", DIM),
        "",
    ]

    availability = availability or {"macro": True, "unlocks": True}
    if not all(availability.values()):
        lines[2] = " · ".join([
            f"{len(unlock_events)} unlocks" if availability.get("unlocks", False) else "unlocks unavailable",
            f"{len(macro_events)} macro releases" if availability.get("macro", False) else "macro unavailable",
        ])
        lines.extend(["Data incomplete: unavailable sources are not zero events.", ""])

    for day in week.days():
        iso = day.isoformat()
        day_unlocks = sorted(by_day_unlock.get(iso, []),
                             key=lambda u: u.unlock_timestamp_utc or "99")
        day_macros = sorted(by_day_macro.get(iso, []), key=lambda e: e.sort_key)
        day_holidays = [h for h in holidays if h.date_wib == iso]
        if not (day_unlocks or day_macros or day_holidays):
            continue

        count = len(day_unlocks) + len(day_macros)
        noun = "event" if count == 1 else "events"
        count_label = f"{count} {noun}" if count else ""
        lines.append(_spread(c(f"{day:%a %d %b}".upper(), BOLD), c(count_label, DIM)))
        lines.append(c("─" * CARD_WIDTH, DIM))
        if day_holidays:
            lines.extend(["", "[US HOLIDAYS]"])
            for holiday in day_holidays:
                lines.extend(_wrap_block(f"{holiday.label}: {holiday.name} · US date {holiday.market_date}", 0))

        groups: list[tuple[str, list[MacroEvent]]] = []
        if day_unlocks:
            groups.append(("UNLOCK", []))
        for klass in CATEGORY_ORDER:
            members = [e for e in day_macros if _category_of(classify_event(e)) == klass]
            if members:
                groups.append((klass, members))

        for cat, members in groups:
            if cat == "UNLOCK":
                lines.append("")
                lines.append(c(f"[{CATEGORY_HEADER['UNLOCK']}]", UNLOCK_ACCENT))
                for un in day_unlocks:
                    tier, _ = unlock_impact(un.pct_circulating, un.usd_value,
                                            un.daily_volume_usd, un.recipient, un.unlock_type)
                    stamp = "TBA" if un.time_wib == "TBA" else un.time_wib
                    amount = (f"{un.unlock_amount / 1e9:.2f}B"
                              if un.unlock_amount and un.unlock_amount >= 1e9
                              else f"{un.unlock_amount / 1e6:.1f}M" if un.unlock_amount else "n/a")
                    # Dollar value is the value column; the aside carries what is
                    # not already in it: dilution, time, size multiple.
                    aside = f"{un.pct_circulating:.2f}% float" if un.pct_circulating is not None else "float n/a"
                    aside += f" · {stamp}"
                    if un.usd_value and un.daily_volume_usd:
                        aside += f" · {un.usd_value / un.daily_volume_usd:.1f}x vol"
                    lines.extend(_row(un.token_symbol, un.usd_display or "n/a", aside))
                continue

            lines.append("")
            lines.append(c(f"[{CATEGORY_HEADER.get(cat, cat)}]", CATEGORY_COLOR.get(cat, DIM)))
            for ev in members:
                label = short_label(ev.short_name)
                stamp = "TBA" if not ev.time_known else ev.time_wib
                if ev.forecast not in (None, ""):
                    value = f"{stamp} · est {ev.forecast}"
                else:
                    value = f"{stamp} · no estimate"
                prev = ev.previous or "N/A"
                aside = f"prev {prev}"
                footnote = short_gloss(ev.short_name)
                if footnote:
                    aside += f" · {footnote}"
                lines.extend(_row(label, value, aside))
        lines.append("")

    lines.append(c("─" * CARD_WIDTH, DIM))
    lines.append(c("no estimate = nothing published · x vol = value ÷ daily volume", DIM))
    if holidays:
        lines.append("US observed dates; market schedules vary. Crypto trades 24/7.")
    if "not fully covered" in holiday_coverage:
        lines.extend(_wrap_block(holiday_coverage, 0))
    return "\n".join(lines).rstrip() + "\n"


def build_schedule_ansi(week: Week,
                        macro_events: Sequence[MacroEvent],
                        unlock_events: Sequence[UnlockEvent],
                        availability: dict[str, bool] | None = None) -> str:
    """The coloured schedule body, WITHOUT fences.

    Fencing is owned by `split_schedule_for_discord(..., fence_lang="ansi")` so a
    chunk can close and re-open its own block. Adding fences here produced
    messages with nested, unbalanced ``` pairs.
    """
    return build_schedule_markdown(week, macro_events, unlock_events, color=True,
                                   availability=availability)


# ---------------------------------------------------------------------------
# Output 3 — fundamental analysis document
# ---------------------------------------------------------------------------

def build_analysis_markdown(week: Week,
                            macro_analyses: Sequence[MacroAnalysis],
                            unlock_analyses: Sequence[UnlockAnalysis],
                            findings: Sequence[dict] | None = None) -> str:
    from .fundamental_analysis import classify_event
    lines = ["**FUNDAMENTAL ANALYSIS**", ""]

    def day_label(iso_date: str) -> str:
        day = date_cls.fromisoformat(iso_date)
        return f"{day:%a} {day.day} {day:%b}"

    if unlock_analyses:
        lines.extend(["**Token Unlocks**", ""])
        current_day = None
        ordered = sorted(unlock_analyses, key=lambda a: (
            a.unlock.unlock_date_wib, a.unlock.time_wib == "TBA",
            a.unlock.time_wib, a.unlock.token_symbol))
        for a in ordered:
            u = a.unlock
            if u.unlock_date_wib != current_day:
                if current_day is not None:
                    lines.append("")
                current_day = u.unlock_date_wib
                lines.append(f"**{day_label(current_day)}**")
            when = f" · {u.time_wib} WIB" if u.time_wib != "TBA" else ""
            detail = [f"{u.amount_display} {u.token_symbol}"]
            if u.usd_value is not None:
                detail.append(u.usd_display)
            if u.pct_circulating is not None:
                detail.append(f"{u.pct_circulating:.2f}% of float")
            if u.pct_total is not None:
                detail.append(f"{u.pct_total:.2f}% of total")
            if u.usd_value is not None and u.daily_volume_usd and u.daily_volume_usd > 0:
                detail.append(f"{u.usd_value / u.daily_volume_usd:.1f}x daily volume")
            lines.append(f"• {u.token_symbol}{when} — {' · '.join(detail)}")
            lines.append(f"  {u.recipient or 'Recipient not disclosed'} · "
                         f"Impact: **{a.impact}** · {a.confidence} · {u.provenance.data_quality}")
        lines.extend(["", "An unlock does not establish that recipients will sell.", ""])

    lines.extend(["**Macroeconomic Events**", ""])
    grouped: dict[str, list[MacroAnalysis]] = {}
    for a in macro_analyses:
        grouped.setdefault(_category_of(classify_event(a.event)), []).append(a)

    category_names = {
        "POLICY": "Federal Reserve", "INFLATION": "Inflation",
        "EMPLOYMENT": "Jobs", "ACTIVITY": "Growth",
        "HOUSING": "Housing", "SENTIMENT": "Survey",
    }
    for cat in CATEGORY_ORDER:
        members = grouped.get(cat)
        if not members or cat == "UNLOCK":
            continue
        lines.append(f"**{category_names.get(cat, CATEGORY_LABEL.get(cat, cat))}**")
        current_day = None
        for a in sorted(members, key=lambda x: (x.event.date_wib, x.event.sort_key)):
            ev = a.event
            if ev.date_wib != current_day:
                if current_day is not None:
                    lines.append("")
                current_day = ev.date_wib
                lines.append(f"**{day_label(current_day)}**")
            when = f" · {ev.time_wib} WIB" if ev.time_known else ""
            prev = ev.previous or "not published"
            estimate = f"est {ev.forecast}" if ev.forecast else "no estimate published"
            impact = a.impact.removesuffix(" — no consensus")
            lines.append(f"• {ev.event_name}{when} — {estimate} · prev {prev}"
                         f" · Impact: **{impact}**")
        lines.append("")

    if findings:
        lines.append("**Data Quality Notes**")
        for f in findings:
            message = f["message"].replace("Verify the denominator before publishing.",
                                           "Denominator needs verification.")
            lines.append(f"• {message}")
        lines.append("")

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


#: A continuation line is the wrapped aside belonging to the row above it:
#: `            (prev 91.7 · expectations half)`. A split between a row and its
#: aside orphans a dangling parenthetical, so the two always travel together.
_CONT = re.compile(r"^\s{6,}\(")


def _atoms(lines: list[str]) -> list[list[str]]:
    """Group lines so a row and its continuation aside are never separated."""
    out: list[list[str]] = []
    for line in lines:
        # Test the visible text: in the coloured card every line is prefixed with
        # an escape, so matching the raw string would never see the indentation.
        if out and _CONT.match(strip_ansi(line)):
            out[-1].append(line)
        else:
            out.append([line])
    return out


#: Scenario labels as the analysis layer writes them, mapped to the direction
#: they describe. Matching on the text is the whole point: scenario order is NOT
#: stable. GDP Q3 lists above-consensus first, and the Beige Book uses
#: Hawkish/Neutral/Dovish instead of above/in-line/below. Indexing by position
#: therefore labelled the GDP scenario "below -> Above consensus" and swapped
#: Hawkish for Dovish.
_SCENARIO_DIRECTION = (
    ("above", ("above consensus", "above expectation")),
    ("below", ("below consensus", "below expectation")),
    ("hawkish", ("hawkish",)),
    ("dovish", ("dovish",)),
    ("inline", ("in line", "in-line", "neutral")),
)

#: Which directions are worth printing, in reading order. `inline` is omitted:
#: it says "nothing directional happened", which the reader can infer.
_CHANNEL_ORDER = ("below", "above", "hawkish", "dovish")


def _scenario_direction(scenario: str) -> str:
    lowered = scenario.lower()
    for direction, needles in _SCENARIO_DIRECTION:
        if any(n in lowered for n in needles):
            return direction
    return ""


def _scenario_channel(scenarios: Sequence[str], direction: str) -> str:
    """The transmission channel for one scenario direction.

    Returns the clause after the semicolon — "the input is front-end yields" ->
    "front-end yields" — because that is the part that differs between events.
    """
    for scenario in scenarios:
        if _scenario_direction(scenario) != direction:
            continue
        # Drop the label the analysis layer puts in front ("Below consensus:",
        # "Hawkish content:") before looking for the channel clause.
        body = scenario.split(":", 1)[1] if ":" in scenario else scenario
        # The clause after the semicolon is the channel when there is one;
        # otherwise the remainder after any "read as ..." gloss is.
        tail = body.split(";")[-1] if ";" in body else body
        tail = re.sub(r"^\s*read as [^,]+,", "", tail.strip(), flags=re.I)
        tail = re.sub(r"^the input is\s+", "", tail.strip(), flags=re.I)
        return tail.rstrip(". ").strip()
    return ""


def channel_summary(scenarios: Sequence[str]) -> str:
    """One line of channels, or empty when the scenarios carry no direction.

    Example: `below -> front-end yields; above -> the expected policy path`.
    """
    parts = []
    for direction in _CHANNEL_ORDER:
        channel = _scenario_channel(scenarios, direction)
        if channel:
            parts.append(f"{direction} → {channel}")
    return "; ".join(parts)


def _append_block(body: list[str], block: list[str]) -> list[str]:
    """Concatenate two blocks with exactly one blank line between them.

    The card already carries a trailing blank line inside each block; adding a
    separator on top of that produced a double gap before every `[GROUP]`.
    """
    block = [l for l in block]
    while block and not block[0].strip():
        block.pop(0)
    while block and not block[-1].strip():
        block.pop()
    if not block:
        return body
    if not body:
        return block
    return body + [""] + block


def _category_blocks(lines: list[str]) -> list[list[str]]:
    """Split a day body at `[CATEGORY]` headers, keeping each block whole."""
    blocks: list[list[str]] = []
    for atom in _atoms(lines):
        if strip_ansi(atom[0]).strip().startswith("[") or not blocks:
            blocks.append(list(atom))
        else:
            blocks[-1].extend(atom)
    return [b for b in blocks if b]


def split_schedule_for_discord(markdown: str, limit: int = DISCORD_SAFE_LIMIT,
                               fence_lang: str = "") -> list[str]:
    """Split the schedule card into fenced messages that keep the columns intact.

    Two rules decide where a message may break, and both exist to stop the card
    from looking broken:

    * **Only between days, or between category blocks.** A monospace table cut
      anywhere else shears the alignment.
    * **Never between a row and its continuation aside.** `CB Conf : $…` followed
      by an aside on the next line is one item; sending the aside as its own
      message leaves a dangling parenthetical.

    Only the first message carries the full header — repeating three lines on
    every chunk cost bytes and made a five-message card read as five restarts.
    """
    lines = markdown.rstrip("\n").splitlines()
    if not lines:
        return []

    # Structure is detected on the *plain* text: with colour on, every line also
    # carries ANSI escapes, so the raw string never matches a rule or a header.
    plain = [strip_ansi(l) for l in lines]
    rule_idx = [i for i in range(len(lines) - 1) if set(plain[i + 1].strip()) == {"─"}]
    if not rule_idx:
        return chunk_for_discord(markdown.rstrip("\n"), limit)

    header = lines[:rule_idx[0]]
    fence_open = "```" + fence_lang
    continuation = strip_ansi(header[0]).strip() + "  ·  cont."
    # Discord's ceiling applies to the serialised payload; reserve for the fence,
    # the escaped newlines and the header. Margins are cheap, rejections are not.
    cap = max(limit - 160, 64)

    def wrap(body: list[str], first: bool) -> str:
        head = "\n".join(header).rstrip() if first else continuation
        return f"{fence_open}\n{head}\n\n" + "\n".join(body).rstrip() + "\n```"

    def size(body: list[str], first: bool) -> int:
        return discord_payload_size(wrap(body, first))

    # One day = its heading + rule + its category blocks. Blocks start at a
    # `[GROUP]` line, so a break there never separates a block from its rows.
    days: list[list[list[str]]] = []
    for n, start in enumerate(rule_idx):
        stop = rule_idx[n + 1] if n + 1 < len(rule_idx) else len(lines)
        day = lines[start:stop]
        while day and not day[-1].strip():
            day.pop()
        if day:
            days.append(_category_blocks(day))

    messages: list[str] = []
    body: list[str] = []

    def flush() -> None:
        nonlocal body
        if body:
            messages.append(wrap(body, not messages))
            body = []

    for day in days:
        blocks = day
        # Try to keep the whole day together first: a day split mid-way costs the
        # reader a message boundary for no reason.
        joined: list[str] = []
        for block in blocks:
            joined = _append_block(joined, block)
        trial = body + ([""] if body else []) + joined
        if size(trial, not messages) <= cap:
            body = trial
            continue
        # The day does not fit here. Add its blocks one at a time, flushing
        # between them if needed, so breaks land on block boundaries only.
        for block in blocks:
            trial = _append_block(body, block)
            if body and size(trial, not messages) > cap:
                flush()
                trial = _append_block([], block)
            body = trial
    flush()

    # Hard guarantee: nothing goes over the cap. A single line longer than a
    # whole message is the only case left, and it has no alignment to preserve.
    out: list[str] = []
    for msg in messages:
        if discord_payload_size(msg) <= limit - 128:
            out.append(msg)
            continue
        inner = msg.split("\n", 1)[1] if "\n" in msg else msg
        inner = inner[:-3] if inner.endswith("```") else inner
        head = f"{fence_open}\n{continuation}\n\n"
        close = "\n```"
        avail = limit - discord_payload_size(head + close) - 4
        piece: list[str] = []
        for line in inner.rstrip("\n").splitlines():
            # A line wider than an entire message is the last resort; there is no
            # alignment left to protect. Colour is never split, because half an
            # escape prints as literal text.
            chunks = [line] if len(line) <= avail else _wrap_hard(line, max(16, avail))
            for chunk in chunks:
                trial = piece + [chunk]
                if piece and discord_payload_size(head + "\n".join(trial) + close) > limit:
                    out.append(head + "\n".join(piece) + close)
                    piece = [chunk]
                else:
                    piece = trial
        if piece:
            out.append(head + "\n".join(piece) + close)
    return out


def _wrap_hard(line: str, width: int) -> list[str]:
    """Break an over-long line at word boundaries, never mid-word.

    Only reached for a line that cannot be sent whole. Cutting at exactly
    `width` characters is what produced "slower-m / oving" and "Compo / site" in
    the old output: the split landed inside a word, and Discord then rendered the
    fragment as if it were a line break. Breaking at the last space before the
    limit keeps every word intact; a single word longer than `width` is the only
    case that still has to be cut.
    """
    words = line.split(" ")
    out: list[str] = []
    current = ""
    for word in words:
        candidate = word if not current else f"{current} {word}"
        if len(candidate) <= width:
            current = candidate
            continue
        if current:
            out.append(current)
        # A single word wider than the budget: no space to break on, so cut it.
        while len(word) > width:
            out.append(word[:width])
            word = word[width:]
        current = word
    if current:
        out.append(current)
    return out or [""]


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


def chunk_analysis_for_discord(text: str, limit: int = DISCORD_SAFE_LIMIT) -> list[str]:
    """Keep each event and its preceding headings together across messages.

    Pathologically large blocks fall back to the general line-based splitter.
    """
    blocks = re.split(r"\n\s*\n", text.strip()) if text.strip() else []
    atoms: list[str] = []
    headings: list[str] = []
    for block in blocks:
        if re.fullmatch(r"\*\*[^\n]+\*\*", block):
            headings.append(block)
        else:
            atoms.append("\n\n".join([*headings, block]))
            headings = []
    if headings:
        atoms.append("\n\n".join(headings))
    messages: list[str] = []
    current = ""
    budget = limit - 128
    for atom in atoms:
        trial = f"{current}\n\n{atom}" if current else atom
        if current and discord_payload_size(trial) > budget:
            messages.append(current)
            current = ""
        if discord_payload_size(atom) > budget:
            messages.extend(chunk_for_discord(atom, limit))
        else:
            current = f"{current}\n\n{atom}" if current else atom
    if current:
        messages.append(current)
    return messages


def build_schedule_plain(macro_events: Sequence[MacroEvent],
                         unlock_events: Sequence[UnlockEvent]) -> str:
    """Compact plain-text schedule for chat delivery."""
    lines = [e.schedule_line() for e in unlock_events]
    lines += [e.schedule_line() for e in macro_events]
    return "\n".join(lines)


HEADERS = {
    "schedule": "**MAINFRAME | WEEKLY SCHEDULE**",
    "analysis": "**FUNDAMENTAL ANALYSIS**",
    "outlook": "**WEEKLY MARKET OUTLOOK**",
}
