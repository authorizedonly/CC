"""Render the real Discord messages to PNG, so the card can be reviewed as an image.

This is a *preview* tool. Calendar and notes use the publisher's exact text.
The calendar PNG is posted last; full schedule and analysis previews stay local.

    python3 tools/preview_discord.py            # schedule card
    python3 tools/preview_discord.py --all      # local card + analysis, calendar + notes

Why it exists: Discord renders colour only inside a ```ansi fence, and only the
16 basic colours. Reading the raw file in an editor shows escape garbage; this
draws the fenced block the way Discord would.

The palette below is copied from Discord's own dark theme so the preview does not
mislead about contrast. If Discord changes its colours this file goes stale — it
is a convenience, not a source of truth.
"""

from __future__ import annotations

import argparse
import glob
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

# -- Discord dark theme ------------------------------------------------------
BG = (49, 51, 56)          # #313338 channel background
CARD = (43, 45, 49)        # #2B2D31 embed background
BORDER = (30, 31, 34)
TEXT = (219, 222, 225)     # default text
MUTED = (148, 155, 164)
FENCE_BG = (43, 45, 49)
BORDER_LIGHT = (79, 84, 92)

#: The 16 ANSI colours as Discord renders them on dark theme (normal, bright).
ANSI = {
    (0, 30): (78, 80, 88), (0, 31): (226, 96, 88), (0, 32): (87, 197, 119),
    (0, 33): (233, 200, 100), (0, 34): (108, 143, 231), (0, 35): (197, 120, 221),
    (0, 36): (93, 199, 204), (0, 37): (198, 204, 210),
    (1, 30): (130, 133, 140), (1, 31): (255, 128, 120), (1, 32): (120, 235, 150),
    (1, 33): (255, 232, 130), (1, 34): (140, 175, 255), (1, 35): (230, 155, 250),
    (1, 36): (125, 235, 240), (1, 37): (255, 255, 255),
}
#: The same 16 slots as Discord renders them on a LIGHT background. Values that
#: are unreadable there are exactly the reason the palette is restricted.
ANSI_LIGHT = {
    (0, 30): (78, 80, 88), (0, 31): (198, 60, 52), (0, 32): (45, 148, 72),
    (0, 33): (176, 132, 10), (0, 34): (50, 100, 200), (0, 35): (160, 60, 190),
    (0, 36): (20, 140, 150), (0, 37): (84, 88, 94),
    (1, 30): (110, 113, 120), (1, 31): (210, 70, 60), (1, 32): (60, 165, 90),
    (1, 33): (190, 145, 20), (1, 34): (70, 120, 220), (1, 35): (180, 80, 205),
    (1, 36): (30, 155, 165), (1, 37): (60, 64, 70),
}

DEFAULT_COLOR = (198, 204, 210)

FONT_DIR = "/usr/share/fonts/truetype/dejavu"
#: Emoji need their own font: DejaVu has no glyph for flags or symbols, so the
#: preview drew tofu boxes and made correct payloads look broken. Bundled rather
#: than assumed, so the preview is reproducible on any machine.
EMOJI_FONT = Path(__file__).resolve().parents[1] / "assets" / "fonts" / "NotoEmoji-Regular.ttf"
ESC_RE = re.compile(r"\x1b\[([0-9;]*)m")

CHAR_W = 13          # DejaVu Sans Mono at size 22 -> 13px advance
LINE_H = 34
PAD = 36
SIZE = 22
MAX_LINES_PER_IMAGE = 42


def _font(bold: bool = False) -> ImageFont.FreeTypeFont:
    name = "DejaVuSansMono-Bold.ttf" if bold else "DejaVuSansMono.ttf"
    return ImageFont.truetype(os.path.join(FONT_DIR, name), SIZE)


def _emoji_font(size: int) -> ImageFont.FreeTypeFont | None:
    if not EMOJI_FONT.exists():
        return None
    return ImageFont.truetype(str(EMOJI_FONT), size)


#: Codepoints that are zero-width or joiners and must not be drawn on their own.
_INVISIBLE = {0xFE0F, 0xFE0E, 0x200D, 0x20E3}


def is_emoji(ch: str) -> bool:
    cp = ord(ch)
    return (0x1F000 <= cp <= 0x1FAFF
            or 0x1F1E6 <= cp <= 0x1F1FF
            or 0x2600 <= cp <= 0x27BF
            or cp in (0x26A0, 0x2B50))


#: Monochrome flag glyphs for the preview. DejaVu has no flag, and the bundled
#: Noto Emoji is outline-only with no combined regional-pair glyph, so a regional
#: pair renders as two letters ("U S"). Drawing the flag from its colours is what
#: Discord shows and what the PNG card already does.
FLAG_ART = {
    "US": ((178, 34, 52), (238, 238, 238), (54, 54, 104)),
    "EU": ((24, 52, 138), (250, 205, 40), (24, 52, 138)),
    "UK": ((12, 36, 100), (240, 240, 240), (190, 24, 48)),
    "JP": ((242, 242, 242), (186, 0, 40), (242, 242, 242)),
    "CN": ((214, 40, 16), (252, 218, 40), (214, 40, 16)),
    "ID": ((202, 20, 38), (245, 245, 245), (202, 20, 38)),
}


def _draw_flag(d, x, y, code, w, h):
    c1, c2, c3 = FLAG_ART.get(code, ((90, 96, 104), (120, 128, 138), (90, 96, 104)))
    d.rectangle([x, y, x + w, y + h], fill=c1)
    if code == "US":
        for i in range(0, h, 4):
            d.rectangle([x, y + i, x + w, y + min(i + 2, h)], fill=c2)
        d.rectangle([x, y, x + int(w * 0.44), y + int(h * 0.56)], fill=c3)
    elif code == "EU":
        for ang in range(0, 360, 45):
            import math
            px = x + w // 2 + int(6 * math.cos(math.radians(ang)))
            py = y + h // 2 + int(4 * math.sin(math.radians(ang)))
            d.ellipse([px - 1, py - 1, px + 1, py + 1], fill=c2)
    elif code == "JP":
        d.ellipse([x + w // 2 - 4, y + h // 2 - 4, x + w // 2 + 4, y + h // 2 + 4], fill=c2)
    elif code == "ID":
        d.rectangle([x, y + h // 2, x + w, y + h], fill=c2)
    d.rectangle([x, y, x + w, y + h], outline=(100, 106, 114), width=1)


#: Regional-indicator pairs that this preview can draw as a flag.
_FLAG_PAIRS = {
    "\U0001F1FA\U0001F1F8": "US", "\U0001F1EA\U0001F1FA": "EU",
    "\U0001F1EC\U0001F1E7": "UK", "\U0001F1EF\U0001F1F5": "JP",
    "\U0001F1E8\U0001F1F3": "CN", "\U0001F1EE\U0001F1E9": "ID",
}


def split_emoji(text: str) -> list[tuple[str, bool]]:
    """Chunk text into (piece, is_emoji) runs, folding variation selectors in."""
    runs: list[tuple[str, bool]] = []
    buf = ""
    for ch in text:
        if ord(ch) in _INVISIBLE:
            continue
        flag = is_emoji(ch)
        if runs and runs[-1][1] == flag:
            runs[-1] = (runs[-1][0] + ch, flag)
        else:
            if buf:
                buf = ""
            runs.append((ch, flag))
    return [(r, f) for r, f in runs if r]


def parse_ansi(line: str, light: bool = False) -> list[tuple[str, tuple[int, int, int], bool]]:
    """Split a line into (text, colour, bold) runs. Unrecognised codes are ignored."""
    table = ANSI_LIGHT if light else ANSI
    default = TEXT if light else DEFAULT_COLOR
    runs: list[tuple[str, tuple[int, int, int], bool]] = []
    color, bold = default, False
    pos = 0
    for m in ESC_RE.finditer(line):
        if m.start() > pos:
            runs.append((line[pos:m.start()], color, bold))
        codes = [c for c in m.group(1).split(";") if c != ""] or ["0"]
        for code in codes:
            n = int(code)
            if n == 0:
                color, bold = default, False
            elif n == 1:
                bold = True
            elif n == 2:
                # faint: no colour is set, so the theme's own text colour is used
                pass
            elif n == 4:
                pass  # underline: not used by the card
            elif 30 <= n <= 37:
                color = table.get((1 if bold else 0, n), default)
        pos = m.end()
    if pos < len(line):
        runs.append((line[pos:], color, bold))
    return runs


MD_BOLD = re.compile(r"\*\*(.+?)\*\*")
MD_CODE = re.compile(r"`([^`]+)`")
MD_ITALIC = re.compile(r"(?<!\*)_([^_]+)_(?!\*)")


def strip_markdown(seg: str) -> tuple[str, bool, bool]:
    """Reduce inline markdown to (text, bold, mono).

    Discord renders `**bold**` and `` `code` ``; showing the raw characters would
    make the preview look worse than the real post. Only the two forms the
    analysis document actually uses are handled.
    """
    bold = "**" in seg
    mono = "`" in seg
    text = MD_BOLD.sub(r"\1", seg)
    text = MD_CODE.sub(r"\1", text)
    text = MD_ITALIC.sub(r"\1", text)
    return text, bold, mono


HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
HEAD_SIZE = {1: 30, 2: 26, 3: 22}


def heading_of(line: str) -> tuple[int, str] | None:
    m = HEADING.match(line.strip())
    if not m:
        return None
    return len(m.group(1)), m.group(2)


#: One drawable line. `size` is the font size, 0 for body text.
Line = tuple[list[tuple[str, tuple[int, int, int], bool]], int]


def to_lines(messages: list[str], light: bool = False) -> list[Line]:
    """Flatten Discord messages into drawable lines, resolving each format.

    Fenced messages are ANSI (the schedule card); everything else is markdown
    (analysis, outlook). Both end up as runs of (text, colour, bold) so the
    drawing code has one path.
    """
    out: list[Line] = []
    for raw in messages:
        text = raw.strip("\n")
        rows = text.split("\n")
        fenced = any(r.strip().startswith("```") for r in rows)
        for row in rows:
            if row.strip().startswith("```"):
                continue
            if not row:
                out.append(([], 0))
                continue
            if fenced:
                out.append((parse_ansi(row, light=light), 0))
                continue

            head = HEADING.match(row.strip())
            if head:
                level = len(head.group(1))
                out.append(([(head.group(2), TEXT, True)], HEAD_SIZE.get(level, SIZE)))
                continue
            if row.strip() in ("---", "***"):
                out.append(([("─" * 72, BORDER_LIGHT, False)], 0))
                continue

            prefix = ""
            body = row
            if row.lstrip().startswith(">"):
                prefix = "│ "
                body = row.lstrip()[1:].lstrip()
            runs: list[tuple[str, tuple[int, int, int], bool]] = []
            for seg in re.split(r"(\*\*[^*]+\*\*|`[^`]+`|_[^_]+_)", body):
                if not seg:
                    continue
                bold = seg.startswith("**") and seg.endswith("**")
                mono = seg.startswith("`") and seg.endswith("`")
                plain = MD_BOLD.sub(r"\1", seg)
                plain = MD_CODE.sub(r"\1", plain)
                plain = MD_ITALIC.sub(r"\1", plain)
                colour = (233, 200, 100) if mono else (MUTED if mono else TEXT)
                runs.append((prefix + plain if not runs else plain, colour, bold))
            out.append((runs, 0))
        out.append(([], 0))  # gap between messages
    return out


def render(messages: list[str], title: str, out: Path, label: str,
           light: bool = False, max_lines: int = MAX_LINES_PER_IMAGE) -> list[Path]:
    """Draw each message group as one image in Discord's dark theme."""
    lines = to_lines(messages, light=light)
    # The separator after the final message must not create a blank extra page.
    while lines and not lines[-1][0]:
        lines.pop()

    pages: list[list[Line]] = []
    page: list[Line] = []
    for line in lines:
        page.append(line)
        if len(page) >= max_lines:
            pages.append(page)
            page = []
    if page:
        pages.append(page)

    paths: list[Path] = []
    for idx, chunk in enumerate(pages, 1):
        widest = max((sum(len(t) for t, _, _ in runs) for runs, _ in chunk), default=60)
        width = max(widest * CHAR_W + 18 * 2 + PAD * 2 + 8, 900)

        def height_of(runs: list, size: int) -> int:
            return LINE_H + (16 if size > SIZE else 0)

        height = sum(height_of(r, sz) for r, sz in chunk) + PAD * 2 + 150
        img = Image.new("RGB", (width, height), BG)
        d = ImageDraw.Draw(img)

        d.text((PAD, 26), title, font=_font(True), fill=TEXT)
        d.text((PAD, 56), label, font=_font(), fill=MUTED)
        if len(pages) > 1:
            d.text((width - PAD - 96, 56), f"page {idx}/{len(pages)}",
                   font=_font(), fill=MUTED)

        top = PAD + 84
        d.rounded_rectangle([PAD, top, width - PAD, height - PAD],
                            radius=8, fill=FENCE_BG, outline=BORDER)
        y = top + 24
        for runs, size in chunk:
            if runs:
                font = ImageFont.truetype(
                    os.path.join(FONT_DIR, "DejaVuSansMono-Bold.ttf"), size) if size else None
                x = PAD + 18
                for text, colour, bold in runs:
                    f = font or _font(bold)
                    rest = text
                    while rest:
                        pair = next((p for p in _FLAG_PAIRS if rest.startswith(p)), None)
                        if pair:
                            _draw_flag(d, x, y + 3, _FLAG_PAIRS[pair], 24, 16)
                            x += 30
                            rest = rest[len(pair):]
                            continue
                        # consume the next emoji (or a run of plain text)
                        nxt = next((i for i, c in enumerate(rest)
                                    if i and is_emoji(c) != is_emoji(rest[0])), len(rest))
                        piece, emoji = rest[:nxt], is_emoji(rest[0])
                        rest = rest[nxt:]
                        if emoji:
                            ef = _emoji_font(size or SIZE)
                            if ef is not None:
                                d.text((x, y), piece, font=ef, fill=colour,
                                       embedded_color=True)
                                x += ef.getlength(piece)
                                continue
                            # No emoji font available: draw a visible placeholder
                            # rather than tofu, so the preview never looks like a
                            # corrupted payload.
                            d.text((x, y), "▯", font=f, fill=colour)
                            x += CHAR_W
                            continue
                        d.text((x, y), piece, font=f, fill=colour)
                        x += len(piece) * (f.getlength("M") if size else CHAR_W)
            y += height_of(runs, size)

        path = out.with_name(f"{out.stem}_{idx}{out.suffix}") if len(pages) > 1 else out
        img.save(path)
        paths.append(path)
    return paths


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true", help="also render analysis + outlook")
    ap.add_argument("--digest", action="store_true",
                    help="render the calendar and optional notes posted to Discord")
    args = ap.parse_args()

    from src.config import Config
    from src.timezone_handler import resolve_week
    from src.text_report import (build_analysis_markdown, build_schedule_ansi,
                                 split_schedule_for_discord)
    import run_calendar

    cfg = Config.load()
    week = resolve_week("next")
    assets = run_calendar.build_assets_for_week(cfg, week)

    out_dir = Path("outputs/preview")
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = f"{week.monday}_{week.sunday}"

    ansi = build_schedule_ansi(week, assets["macro_events"], assets["unlock_events"],
                               availability=assets["availability"])
    chunks = split_schedule_for_discord(ansi, 1900, fence_lang="ansi")
    made = render(chunks, "MAINFRAME · CRYPTO CALENDAR",
                  out_dir / f"discord_preview_schedule_{stamp}.png",
                  f"{week.week_profile_label} · local report only")

    if args.all:
        analysis = build_analysis_markdown(
            week, assets["macro_analyses"], assets["unlock_analyses"], assets["findings"])
        if not all(assets["availability"].values()):
            analysis = "Data incomplete: available-source analysis only.\n\n" + analysis
        from src.text_report import chunk_analysis_for_discord
        made += render(chunk_analysis_for_discord(analysis, 1900),
                       "DISCORD PREVIEW · ANALYSIS",
                       out_dir / f"discord_preview_analysis_{stamp}.png",
                       f"{week.week_profile_label} · local report only")

    if args.digest or args.all:
        from src.digest import build_digest
        msgs = build_digest(week, assets["macro_events"], assets["unlock_events"],
                            assets["macro_analyses"], assets["unlock_analyses"],
                            availability=assets["availability"])
        from src.text_report import chunk_analysis_for_discord, discord_payload_size
        limit = int(cfg.get("discord.max_message_chars", 1900))
        for i, msg in enumerate(msgs, 1):
            chunks = chunk_analysis_for_discord(msg, limit)
            largest = max((discord_payload_size(c) for c in chunks), default=0)
            made += render(chunks, "DISCORD PREVIEW · " + ("CALENDAR" if i == 1 else "WEEKLY NOTES"),
                           out_dir / f"discord_digest_{stamp}_{i}.png",
                           f"{len(chunks)} message(s) · largest {largest} bytes · limit {limit}")

    for p in made:
        print(f"wrote {p}  ({p.stat().st_size / 1024:.0f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


def render_light(messages: list[str], title: str, out: Path, label: str):
    """Same payloads on Discord's LIGHT theme, to prove the colour choice holds.

    This is not a second design: it is the same message drawn on the other
    background. If a colour is invisible here, it is invisible for every reader
    who uses a light theme, and no test would have caught it.
    """
    global BG, CARD, BORDER, TEXT, MUTED, FENCE_BG, BORDER_LIGHT, DEFAULT_COLOR
    saved = (BG, CARD, BORDER, TEXT, MUTED, FENCE_BG, BORDER_LIGHT, DEFAULT_COLOR)
    BG = (255, 255, 255)
    CARD = (247, 248, 250)
    BORDER = (222, 225, 229)
    TEXT = (49, 51, 56)
    MUTED = (94, 100, 108)
    FENCE_BG = (247, 248, 250)
    BORDER_LIGHT = (200, 205, 210)
    DEFAULT_COLOR = (49, 51, 56)
    try:
        return render(messages, title + " · light", out, label, light=True)
    finally:
        (BG, CARD, BORDER, TEXT, MUTED, FENCE_BG, BORDER_LIGHT,
         DEFAULT_COLOR) = saved
