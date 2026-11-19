"""Discord-compatible ANSI colour, and the reason it needs its own module.

Discord renders colour only inside a ```ansi fenced code block, and only for the
basic 16-colour set — no 256-colour, no truecolour. The supported forms are:

    ESC[0;3Xm   foreground, X = 0..7
    ESC[1;3Xm   foreground, bright
    ESC[4;3Xm   underline
    ESC[0m      reset

Two consequences drive the design here:

1. **Width is not length.** An escape is zero columns wide on screen but 5-7
   characters in the string. Every alignment calculation must pad the *visible*
   text, then wrap the colour around it — otherwise the columns are ragged the
   moment a row is coloured.
2. **Payload size.** `\\x1b` JSON-escapes to `\\u001b`, so each escape costs 12-13
   bytes on the wire instead of 5-7. A card that fits as plain text can be
   rejected once coloured, so `discord_payload_size` must see the coloured form.
   That is why the publisher renders ANSI separately from the .md files rather
   than post-processing them.

Nothing in the .md outputs contains these escapes: they are meant to be read in
an editor or on GitHub, where raw ESC bytes would be noise.
"""

from __future__ import annotations

ESC = "\x1b["
RESET = "\x1b[0m"

# -- roles ------------------------------------------------------------------
# Muted chrome: times, labels, secondary values. Bright enough to read on both
# Discord light and dark themes, which is why 37 (light grey) rather than 30.
DIM = "\x1b[0;37m"
FAINT = "\x1b[0;37m"
BOLD = "\x1b[1;37m"
UNDER = "\x1b[4;37m"

# -- categories -------------------------------------------------------------
# One hue per macro group, chosen to stay distinguishable on a dark background
# and to avoid implying direction: green is "activity", not "good".
CATEGORY_COLOR: dict[str, str] = {
    "INFLATION": "\x1b[1;31m",    # red    — prices
    "EMPLOYMENT": "\x1b[1;33m",   # yellow — labour
    "ACTIVITY": "\x1b[1;32m",     # green  — growth
    "POLICY": "\x1b[1;35m",       # magenta— Fed
    "HOUSING": "\x1b[1;34m",      # blue   — rates sensitivity
    "SENTIMENT": "\x1b[0;36m",    # cyan   — surveys
    "OTHER": "\x1b[0;37m",
}

#: Short label printed on the card so the colour has a word attached, for
#: colour-blind readers and for anyone copying the text out of Discord.
CATEGORY_LABEL: dict[str, str] = {
    "INFLATION": "INFL",
    "EMPLOYMENT": "JOBS",
    "ACTIVITY": "GROWTH",
    "POLICY": "FED",
    "HOUSING": "HOUSING",
    "SENTIMENT": "SURVEY",
    "OTHER": "OTHER",
}

# -- token unlocks ----------------------------------------------------------
# Two separate colour languages on one card would collide: the category palette
# already owns red / yellow / green, so a red "Extreme" and a red "INFL" would
# mean different things in the same hue. Tier therefore uses ONE attention hue
# and only for the two tiers that warrant a second look; everything else stays
# default, which also makes the exceptional rows stand out more, not less.
TIER_COLOR: dict[str, str] = {
    "Extreme": "\x1b[1;31m",   # bold red
    "High": "\x1b[0;31m",      # red
    "Moderate": "",             # default colour
    "Low": "",                  # default colour
    "Not computable": "\x1b[0;37m",
}

UNLOCK_ACCENT = "\x1b[1;36m"


def paint(text: str, color: str) -> str:
    """Wrap `text` in an ANSI colour, or return it untouched if `color` is empty."""
    if not text or not color:
        return text
    return f"{color}{text}{RESET}"


def visible_len(text: str) -> int:
    """Length ignoring ANSI escapes — the width the terminal actually uses."""
    out, i = 0, 0
    while i < len(text):
        if text[i] == "\x1b":
            end = text.find("m", i)
            if end == -1:  # pragma: no cover - malformed escape
                break
            i = end + 1
            continue
        out += 1
        i += 1
    return out


def pad_right(plain_left: str, plain_right: str, width: int,
              left_color: str = "", right_color: str = "") -> str:
    """Left text, right text pushed to the margin, both colour-wrapped.

    Padding is computed from the plain strings so escapes never eat a column.
    Falls back to two spaces of separation when the pair does not fit.
    """
    gap = width - len(plain_left) - len(plain_right)
    if gap < 2:
        return f"{paint(plain_left, left_color)}  {paint(plain_right, right_color)}"
    spacer = " " * gap
    return f"{paint(plain_left, left_color)}{spacer}{paint(plain_right, right_color)}"


def strip_ansi(text: str) -> str:
    """Remove every escape — used by tests to compare styled and plain output."""
    out, i = [], 0
    while i < len(text):
        if text[i] == "\x1b":
            end = text.find("m", i)
            if end == -1:  # pragma: no cover - malformed escape
                break
            i = end + 1
            continue
        out.append(text[i])
        i += 1
    return "".join(out)
