"""PNG calendar renderer.

Design goals (from the MAINFRAME reference):
  * 2800 x 2100, dark charcoal, thin gray rules, generous margins
  * Seven-day grid, Monday first, WIB times
  * Neutral-gray macro cards, emerald unlock cards, cyan crypto-native cards
  * Country flags drawn as vector-style glyphs (no external image dependency)
  * Readability beats completeness: text is measured and truncated with an
    ellipsis rather than allowed to overlap, and per-day overflow is summarised
    explicitly with "+N more" instead of shrinking type.

The renderer never invents values: it formats exactly what the normalized
events contain, using "Est. N/A" where a forecast is absent.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Optional, Sequence

from PIL import Image, ImageDraw, ImageFont

from .event_normalizer import MacroEvent, UnlockEvent
from .timezone_handler import Week

# ---------------------------------------------------------------------------
# Palette — dark charcoal with restrained accents
# ---------------------------------------------------------------------------

COL_BG = (17, 19, 21)
COL_CARD = (29, 32, 36)
COL_CARD_EMPTY = (22, 24, 27)
COL_BORDER = (45, 49, 54)
COL_RULE = (38, 41, 45)
COL_TEXT = (240, 242, 244)
COL_TEXT_MUTED = (152, 158, 165)
COL_TEXT_DIM = (104, 110, 117)
COL_TEXT_FAINT = (66, 71, 78)
COL_EMERALD = (52, 199, 143)
COL_EMERALD_DIM = (23, 62, 49)
COL_EMERALD_BG = (21, 33, 29)
COL_CYAN = (88, 184, 216)
COL_CYAN_DIM = (26, 62, 76)
COL_AMBER = (208, 162, 74)
COL_AMBER_BG = (48, 38, 26)

FONT_DIRS = [
    Path("/usr/share/fonts/truetype/dejavu"),
    Path("/usr/share/fonts/truetype/liberation"),
    Path("/usr/share/fonts/TTF"),
    Path("C:/Windows/Fonts"),
]

FLAG_COLORS = {
    "US": ((178, 34, 52), (238, 238, 238), (54, 54, 104)),
    "EU": ((24, 52, 138), (250, 205, 40), (24, 52, 138)),
    "UK": ((12, 36, 100), (240, 240, 240), (190, 24, 48)),
    "JP": ((242, 242, 242), (186, 0, 40), (242, 242, 242)),
    "CN": ((214, 40, 16), (252, 218, 40), (214, 40, 16)),
    "ID": ((202, 20, 38), (245, 245, 245), (202, 20, 38)),
    "EA": ((24, 52, 138), (250, 205, 40), (24, 52, 138)),
}

_font_cache: dict[tuple[int, bool], ImageFont.FreeTypeFont] = {}


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    key = (size, bold)
    if key in _font_cache:
        return _font_cache[key]
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    chosen = None
    for d in FONT_DIRS:
        p = d / name
        if p.exists():
            chosen = ImageFont.truetype(str(p), size)
            break
    if chosen is None:  # pragma: no cover
        chosen = ImageFont.load_default()
    _font_cache[key] = chosen
    return chosen


def text_w(draw: ImageDraw.ImageDraw, text: str, fnt) -> float:
    return draw.textlength(text, font=fnt)


def fit(draw: ImageDraw.ImageDraw, text: str, fnt, max_w: float) -> str:
    """Truncate with a real ellipsis so text can never overlap its neighbour."""
    if max_w <= 0:
        return ""
    if text_w(draw, text, fnt) <= max_w:
        return text
    ell = "…"
    ell_w = text_w(draw, ell, fnt)
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if text_w(draw, text[:mid].rstrip(), fnt) + ell_w <= max_w:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + ell


@dataclass
class Card:
    kind: str                 # "macro" | "unlock" | "crypto"
    micro: str                # small uppercase label, e.g. "UNLOCK" or country name
    time: str
    title: str
    values: str
    detail: str = ""
    country_code: str = ""
    importance: str = "MEDIUM"
    accent_value: str = ""    # right-aligned headline metric
    micro_short: str = ""     # compact fallback for narrow cards


def _val(v: Optional[str]) -> str:
    return v if v not in (None, "") else "N/A"


def macro_to_card(ev: MacroEvent) -> Card:
    est = "N/A" if ev.forecast in (None, "") else ev.forecast
    return Card(
        kind="macro",
        micro=ev.country.upper(),
        micro_short=ev.country_code.upper(),
        time=("TBA" if not ev.time_known else ev.time_wib),
        title=ev.short_name,
        values=f"Prev {_val(ev.previous)}  →  Est {est}",
        country_code=ev.country_code,
        importance=ev.importance,
    )


def unlock_to_card(un: UnlockEvent) -> Card:
    if un.pct_circulating is not None:
        pct, metric = f"{un.pct_circulating:.2f}% circ.", f"{un.pct_circulating:.2f}%"
    elif un.pct_total is not None:
        pct, metric = f"{un.pct_total:.2f}% total", f"{un.pct_total:.2f}%"
    else:
        pct, metric = "supply N/A", "N/A"
    return Card(
        kind="unlock",
        micro="UNLOCK",
        micro_short="UNLOCK",
        time=("TBA" if un.time_wib == "TBA" else un.time_wib),
        title=un.token_symbol,
        values=pct,
        detail=(un.usd_display if un.usd_value else ""),
        accent_value=metric,
        importance="HIGH" if un.supply_impact == "HIGH" else "MEDIUM",
    )


class CalendarRenderer:
    CARD_H = 150
    CARD_GAP = 13

    def __init__(self, width: int = 2800, height: int = 2100, max_cards_per_day: int = 6):
        self.w = width
        self.h = height
        self.max_cards = max_cards_per_day
        self.margin = int(width * 0.042)

    # -- primitives -------------------------------------------------------
    @staticmethod
    def _txt(draw, xy, text, fnt, fill, anchor="la"):
        draw.text(xy, text, font=fnt, fill=fill, anchor=anchor)

    def _flag(self, draw, x, y, code, w=30, h=20) -> None:
        c1, c2, c3 = FLAG_COLORS.get(code, ((78, 84, 92), (120, 126, 134), (78, 84, 92)))
        draw.rectangle([x, y, x + w, y + h], fill=c1)
        if code in ("US",):
            for i in range(0, h, 4):
                draw.rectangle([x, y + i, x + w, y + min(i + 2, h)], fill=c2)
            draw.rectangle([x, y, x + int(w * 0.44), y + int(h * 0.56)], fill=c3)
        elif code in ("EU", "EA"):
            draw.rectangle([x, y, x + w, y + h], fill=c1)
            cx, cy = x + w // 2, y + h // 2
            for ang in range(0, 360, 45):
                px = cx + int(6.5 * math.cos(math.radians(ang)))
                py = cy + int(4.5 * math.sin(math.radians(ang)))
                draw.ellipse([px - 1.6, py - 1.6, px + 1.6, py + 1.6], fill=c2)
        elif code == "UK":
            draw.line([x, y, x + w, y + h], fill=c2, width=4)
            draw.line([x + w, y, x, y + h], fill=c2, width=4)
            draw.line([x + w // 2, y, x + w // 2, y + h], fill=c3, width=6)
            draw.line([x, y + h // 2, x + w, y + h // 2], fill=c3, width=6)
        elif code == "JP":
            draw.rectangle([x, y, x + w, y + h], fill=c1)
            draw.ellipse([x + w // 2 - 5, y + h // 2 - 5, x + w // 2 + 5, y + h // 2 + 5], fill=c2)
        elif code == "CN":
            draw.rectangle([x, y, x + w, y + h], fill=c1)
            draw.ellipse([x + 4, y + 3, x + 10, y + 9], fill=c2)
        elif code == "ID":
            draw.rectangle([x, y, x + w, y + h // 2], fill=c1)
            draw.rectangle([x, y + h // 2, x + w, y + h], fill=c2)
        else:
            draw.rectangle([x, y, x + w, y + h], fill=c1)
        draw.rectangle([x, y, x + w, y + h], outline=(60, 65, 71), width=1)

    # -- header -----------------------------------------------------------
    def _header(self, draw, week: Week, note: str) -> int:
        m = self.margin
        self._txt(draw, (m, m), "MAINFRAME", font(38, bold=True), COL_TEXT)
        draw.rectangle([m, m + 50, m + 172, m + 54], fill=COL_EMERALD)
        self._txt(draw, (m, m + 82), "CRYPTO CALENDAR", font(112, bold=True), COL_TEXT)

        right = self.w - m
        self._txt(draw, (right, m + 2), week.display_title, font(50, bold=True), COL_TEXT, anchor="ra")
        self._txt(draw, (right, m + 66),
                  f"{week.monday:%d %b} — {week.sunday:%d %b %Y}".upper(),
                  font(31), COL_TEXT_MUTED, anchor="ra")
        self._txt(draw, (right, m + 108), "TIMEZONE  WIB (UTC+7)", font(25), COL_TEXT_DIM, anchor="ra")

        rule_y = m + 232
        draw.rectangle([m, rule_y, self.w - m, rule_y + 1], fill=COL_RULE)

        ly = rule_y + 24
        x = m
        f = font(24)
        for fill_c, label, txt_c in ((COL_CARD, "MACRO", COL_TEXT_MUTED),
                                     (COL_EMERALD_DIM, "TOKEN UNLOCK", COL_EMERALD),
                                     (COL_CYAN_DIM, "CRYPTO NATIVE", COL_CYAN)):
            tw = text_w(draw, label, f)
            draw.rounded_rectangle([x, ly, x + tw + 30, ly + 32], radius=4, fill=fill_c)
            draw.text((x + 15, ly + 7), label, font=f, fill=txt_c)
            x += int(tw + 30 + 16)

        self._txt(draw, (self.w - m, ly + 8), note, font(22), COL_TEXT_DIM, anchor="ra")
        return rule_y + 74

    # -- cards -------------------------------------------------------------
    def _card(self, draw, x0, x1, y, card: Card, height: int) -> int:
        pad = 15
        if card.kind == "unlock":
            bg, border, accent = COL_EMERALD_BG, COL_EMERALD_DIM, COL_EMERALD
        elif card.kind == "crypto":
            bg, border, accent = (20, 30, 35), COL_CYAN_DIM, COL_CYAN
        else:
            bg, border, accent = COL_CARD, COL_BORDER, (86, 92, 99)

        draw.rounded_rectangle([x0, y, x1, y + height], radius=5, fill=bg, outline=border, width=1)
        draw.rectangle([x0 + 1, y + 8, x0 + 4, y + height - 8], fill=accent)

        left = x0 + pad + 8
        right_edge = x1 - pad
        avail_check = right_edge - left
        scale = 1.0 if avail_check >= 520 else 0.82

        # Row 1: micro label (+ flag) on the left, time on the right
        f_micro = font(22 if scale >= 1.0 else 19, bold=True)
        micro_x = left
        if card.country_code:
            self._flag(draw, left, y + 18, card.country_code, w=32, h=21)
            micro_x = left + 46
        micro_col = COL_EMERALD if card.kind == "unlock" else COL_TEXT_FAINT
        f_time = font(26 if scale >= 1.0 else 21, bold=True)
        time_w = int(text_w(draw, card.time, f_time)) + 18 if card.time else 0
        micro_src = card.micro_short if (scale < 1.0 and card.micro_short) else card.micro
        micro_text = fit(draw, micro_src, f_micro, right_edge - micro_x - time_w)
        self._txt(draw, (micro_x, y + 20), micro_text, f_micro, micro_col)

        if card.time:
            f_time = font(26 if scale >= 1.0 else 21, bold=True)
            tw = text_w(draw, card.time, f_time)
            tcol = COL_EMERALD if card.kind == "unlock" else COL_TEXT_MUTED
            self._txt(draw, (right_edge - tw, y + 16), card.time, f_time, tcol)

        # Row 2: title — step the size down before truncating, so full names survive
        avail = right_edge - left
        f_title = font(32, bold=True)
        title = card.title
        for size in ([36, 33, 30, 27] if scale >= 1.0 else [29, 27, 25, 23]):
            f_try = font(size, bold=True)
            if text_w(draw, card.title, f_try) <= avail:
                f_title, title = f_try, card.title
                break
        else:
            f_title = font(27 if scale >= 1.0 else 23, bold=True)
            title = fit(draw, card.title, f_title, avail)
        self._txt(draw, (left, y + 56), title, f_title, COL_TEXT)

        # Row 3: values, plus optional right-aligned detail
        detail_w = 0
        f_detail = font(24 if scale >= 1.0 else 20, bold=True)
        if card.detail:
            detail_w = int(text_w(draw, card.detail, f_detail)) + 14
            self._txt(draw, (right_edge - text_w(draw, card.detail, f_detail), y + height - 46),
                      card.detail, f_detail, COL_EMERALD if card.kind == "unlock" else COL_TEXT_DIM)

        avail_v = right_edge - left - detail_w
        f_body, values = font(26), card.values
        for size in ([26, 24, 22, 20, 18] if scale >= 1.0 else [21, 19, 18, 17]):
            f_try = font(size)
            if text_w(draw, card.values, f_try) <= avail_v:
                f_body, values = f_try, card.values
                break
        else:
            f_body = font(18 if scale >= 1.0 else 17)
            values = fit(draw, card.values, f_body, avail_v)
        vcol = COL_TEXT_MUTED if card.kind != "unlock" else (198, 228, 216)
        self._txt(draw, (left, y + height - 46), values, f_body, vcol)
        return y + height

    def _empty_card(self, draw, x0, x1, y, height) -> int:
        draw.rounded_rectangle([x0, y, x1, y + height], radius=5,
                               fill=COL_CARD_EMPTY, outline=(32, 35, 39), width=1)
        self._txt(draw, ((x0 + x1) // 2, y + height // 2 - 11), "No Event",
                  font(24), COL_TEXT_FAINT, anchor="ma")
        return y + height

    # -- summary band ------------------------------------------------------
    def _summary_band(self, draw, y0, y1, tiles: Sequence[tuple[str, str, str]]) -> None:
        m = self.margin
        draw.rectangle([m, y0 - 26, self.w - m, y0 - 25], fill=COL_RULE)
        gap = 18
        n = max(len(tiles), 1)
        tw = int((self.w - 2 * m - gap * (n - 1)) / n)
        for i, (label, value, sub) in enumerate(tiles):
            x0 = m + i * (tw + gap)
            x1 = x0 + tw
            draw.rounded_rectangle([x0, y0, x1, y1], radius=5, fill=(23, 25, 28),
                                   outline=(34, 37, 41), width=1)
            self._txt(draw, (x0 + 18, y0 + 16), label, font(19, bold=True), COL_TEXT_FAINT)
            self._txt(draw, (x0 + 18, y0 + 46), fit(draw, value, font(33, bold=True), tw - 36),
                      font(33, bold=True), COL_TEXT)
            if sub:
                self._txt(draw, (x0 + 18, y0 + 92), fit(draw, sub, font(20), tw - 36),
                          font(20), COL_TEXT_DIM)

    # -- main ---------------------------------------------------------------
    def render(self, week: Week,
               macro_events: Sequence[MacroEvent],
               unlock_events: Sequence[UnlockEvent],
               out_path: Path,
               generated_note: str = "",
               holidays: set[str] | None = None,
               summary_tiles: Sequence[tuple[str, str, str]] = ()) -> Path:
        """Four columns on the first row, three days plus a summary panel below.

        The two-row split is what keeps type large: seven columns across 2800px
        forces ~380px cards, where event names and percentages cannot render at
        a readable size without truncation.
        """
        img = Image.new("RGB", (self.w, self.h), COL_BG)
        draw = ImageDraw.Draw(img)
        holidays = holidays or set()
        m = self.margin

        top = self._header(draw, week, generated_note)

        by_day_macro: dict[str, list[MacroEvent]] = {}
        for ev in macro_events:
            by_day_macro.setdefault(ev.date_wib, []).append(ev)
        by_day_unlock: dict[str, list[UnlockEvent]] = {}
        for un in unlock_events:
            by_day_unlock.setdefault(un.unlock_date_wib, []).append(un)

        footer_y = self.h - m - 12
        grid_bottom = footer_y - 40
        row_gap = 30
        row_h = (grid_bottom - top - row_gap) // 2

        gap = 16
        grid_w = self.w - 2 * m
        col_w = (grid_w - gap * 3) // 4

        days = week.days()
        rows = [(days[0:4], top), (days[4:7], top + row_h + row_gap)]

        for row_idx, (row_days, row_top) in enumerate(rows):
            for col_idx, day in enumerate(row_days):
                iso = day.isoformat()
                x0 = int(m + col_idx * (col_w + gap))
                x1 = x0 + col_w
                is_weekend = day.weekday() >= 5
                is_holiday = iso in holidays

                panel_fill = (19, 21, 24) if is_weekend else (21, 23, 26)
                draw.rounded_rectangle([x0, row_top - 12, x1, row_top + row_h], radius=7,
                                       fill=panel_fill)
                draw.rectangle([x0, row_top - 12, x1, row_top - 11], fill=(34, 37, 41))

                y = row_top
                f_day = font(31, bold=True)
                col = COL_TEXT if not is_weekend else COL_TEXT_MUTED
                self._txt(draw, (x0 + 18, y), day.strftime("%a").upper(), f_day, col)
                name_w = text_w(draw, day.strftime("%a").upper(), f_day)
                self._txt(draw, (x0 + 20 + name_w + 12, y + 2), f"{day:%d} {day:%b}".upper(),
                          font(28), COL_TEXT_MUTED)

                if is_holiday:
                    lab = "US HOLIDAY"
                    f_h = font(18, bold=True)
                    lw = text_w(draw, lab, f_h)
                    draw.rounded_rectangle([x1 - 18 - lw - 20, y + 3, x1 - 18, y + 33],
                                           radius=3, fill=COL_AMBER_BG)
                    draw.text((x1 - 18 - lw - 10, y + 8), lab, font=f_h, fill=COL_AMBER)
                y += 52

                cards: list[Card] = []
                for un in sorted(by_day_unlock.get(iso, []),
                                 key=lambda u: u.unlock_timestamp_utc or "99"):
                    cards.append(unlock_to_card(un))
                for ev in sorted(by_day_macro.get(iso, []), key=lambda e: e.sort_key):
                    cards.append(macro_to_card(ev))

                if not cards:
                    self._empty_card(draw, x0 + 12, x1 - 12, y, self.CARD_H)
                    continue

                row_limit = row_top + row_h - 34
                stride = self.CARD_H + self.CARD_GAP
                capacity = max(1, (row_limit - y) // stride)

                if len(cards) > capacity:
                    # Dense day: split into two sub-columns inside the same cell so
                    # every event stays visible instead of shrinking the type.
                    inner_gap = 14
                    mid = (x1 - x0) // 2
                    left_x0, left_x1 = x0 + 12, x0 + mid - inner_gap // 2
                    right_x0, right_x1 = x0 + mid + inner_gap // 2, x1 - 12
                    split = min(len(cards), capacity * 2)
                    half = (split + 1) // 2
                    for card in cards[:half]:
                        y = self._card(draw, left_x0, left_x1, y, card, self.CARD_H) + self.CARD_GAP
                    ry = row_top + 52
                    for card in cards[half:split]:
                        ry = self._card(draw, right_x0, right_x1, ry, card, self.CARD_H) + self.CARD_GAP
                    overflow = len(cards) - split
                    if overflow > 0:
                        self._txt(draw, (right_x0, ry + 2),
                                  f"+{overflow} more in text schedule", font(21), COL_TEXT_FAINT)
                else:
                    overflow = max(0, len(cards) - self.max_cards)
                    for card in cards[: self.max_cards]:
                        y = self._card(draw, x0 + 12, x1 - 12, y, card, self.CARD_H) + self.CARD_GAP
                    if overflow > 0:
                        self._txt(draw, (x0 + 18, y + 2),
                                  f"+{overflow} more in text schedule", font(21), COL_TEXT_FAINT)

            # Second row: summary panel occupies the fourth column
            if row_idx == 1 and summary_tiles:
                x0 = int(m + 3 * (col_w + gap))
                x1 = x0 + col_w
                draw.rounded_rectangle([x0, row_top - 12, x1, row_top + row_h], radius=7,
                                       fill=(19, 21, 24))
                draw.rectangle([x0, row_top - 12, x1, row_top - 11], fill=(34, 37, 41))
                self._txt(draw, (x0 + 18, row_top), "WEEK AT A GLANCE",
                          font(31, bold=True), COL_TEXT)
                ty = row_top + 62
                tile_h = int((row_h - 74 - 12 * (len(summary_tiles) - 1)) / max(len(summary_tiles), 1))
                for label, value, sub in summary_tiles:
                    draw.rounded_rectangle([x0 + 12, ty, x1 - 12, ty + tile_h], radius=5,
                                           fill=(25, 27, 31), outline=(36, 39, 44), width=1)
                    self._txt(draw, (x0 + 30, ty + 18), label, font(19, bold=True), COL_TEXT_FAINT)
                    self._txt(draw, (x0 + 30, ty + 46),
                              fit(draw, value, font(36, bold=True), col_w - 60),
                              font(36, bold=True), COL_TEXT)
                    if sub:
                        self._txt(draw, (x0 + 30, ty + 96),
                                  fit(draw, sub, font(21), col_w - 60), font(21), COL_TEXT_DIM)
                    ty += tile_h + 12

        draw.rectangle([m, footer_y - 26, self.w - m, footer_y - 25], fill=COL_RULE)
        self._txt(draw, (m, footer_y), "MAINFRAME — Fundamental Intelligence Desk",
                  font(22), COL_TEXT_DIM)
        self._txt(draw, (self.w - m, footer_y),
                  "Prev = last print   ·   Est = consensus   ·   Est. N/A = no published consensus",
                  font(22), COL_TEXT_DIM, anchor="ra")

        out_path.parent.mkdir(parents=True, exist_ok=True)
        img.save(out_path, "PNG", optimize=True)
        return out_path


def default_holidays(week: Week) -> set[str]:
    """US market holidays inside the reporting week only (documented exchange dates)."""
    known = {
        "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25",
        "2026-06-19", "2026-07-03", "2026-09-07", "2026-11-26", "2026-12-25",
        "2027-01-01", "2027-01-18", "2027-02-15", "2027-05-31", "2027-07-05",
    }
    return {h for h in known if week.contains(date.fromisoformat(h))}


def build_summary_tiles(macro_events, unlock_events, outlook) -> list[tuple[str, str, str]]:
    """Derived-only stats for the bottom band. Nothing here is an estimate."""
    n_macro = len(macro_events)
    n_high = sum(1 for e in macro_events if e.importance == "HIGH")
    total_usd = sum(u.usd_value or 0 for u in unlock_events)
    biggest = max(unlock_events, key=lambda u: u.pct_circulating or 0, default=None)
    regime = outlook.risk_regime.split("—")[0].strip() if outlook else "N/A"

    tiles = [
        ("MACRO RELEASES",
         f"{n_macro} events",
         f"{n_high} high-impact · consensus where published"),
        ("TOKEN UNLOCKS",
         f"{len(unlock_events)} events",
         (f"≈${total_usd/1e6:.0f}M scheduled at retrieval marks"
          if total_usd else "no material unlock this week")),
    ]
    if biggest and biggest.pct_circulating is not None:
        tiles.append(("LARGEST REL. DILUTION",
                      f"{biggest.token_symbol} {biggest.pct_circulating:.1f}% circ.",
                      "share of circulating supply — verify denominator"))
    tiles.append(("RISK REGIME", regime, "see weekly outlook for reasoning"))
    return tiles


def render_week(week: Week, macro_events, unlock_events, out_path: Path,
                cfg=None, generated_note: str = "", outlook=None) -> Path:
    width = int(cfg.get("render.width", 2800)) if cfg else 2800
    height = int(cfg.get("render.height", 2100)) if cfg else 2100
    max_cards = int(cfg.get("render.max_cards_per_day", 6)) if cfg else 6
    renderer = CalendarRenderer(width=width, height=height, max_cards_per_day=max_cards)
    tiles = build_summary_tiles(macro_events, unlock_events, outlook)
    return renderer.render(week, macro_events, unlock_events, out_path,
                           generated_note=generated_note,
                           holidays=default_holidays(week),
                           summary_tiles=tiles)
