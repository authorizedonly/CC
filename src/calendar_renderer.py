"""PNG calendar renderer — readable-first redesign.

Design decisions, and why:

* **Contrast.** Every text colour is measured against both the page background
  and the card background and must clear WCAG AA (4.5:1) for small text. The
  previous palette had a label colour at 1.75:1, which is the literal reason
  labels were unreadable.
* **Type ladder.** Inter Regular / Medium / SemiBold, so event names, values and
  micro-labels differ in weight — not just in colour (colour-only hierarchy is
  the second reason it looked muddy).
* **Sentence case** for labels. Only weekday abbreviations and tickers stay
  uppercase; ALL-CAPS everywhere forces the eye to work harder per word.
* **Glyph fallback.** Arrows and geometric marks come from DejaVu; see fonts.py.
* **Readability over completeness.** Cards are capped per day and overflow is
  summarised; on a dense day, cards split into two sub-columns instead of type
  shrinking.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Optional, Sequence

from PIL import Image, ImageDraw

from .event_normalizer import MacroEvent, UnlockEvent
from .fonts import draw_text, font, measure, primary_is_bundled
from .timezone_handler import Week

# ---------------------------------------------------------------------------
# Palette — contrast ratios noted against bg (17,19,21) / card (29,32,36)
# ---------------------------------------------------------------------------

COL_BG = (17, 19, 21)
COL_CARD = (30, 33, 37)
COL_CARD_EMPTY = (23, 25, 28)
COL_PANEL = (21, 23, 26)
COL_PANEL_WEEKEND = (20, 22, 25)
COL_BORDER = (47, 52, 58)
COL_RULE = (40, 44, 49)

COL_TEXT = (240, 242, 244)          # 16.6 / 14.6
COL_TEXT_MUTED = (176, 182, 189)    #  9.1 /  8.0  values
COL_TEXT_DIM = (146, 153, 161)      #  6.5 /  5.7  meta
COL_TEXT_FAINT = (138, 145, 153)    #  5.8 /  5.1  labels

COL_EMERALD = (60, 208, 152)        # 10.0 /  8.8  unlock accent
COL_EMERALD_SOFT = (188, 226, 212)  # 12.4 / 10.9  unlock value text
COL_CYAN = (98, 192, 222)           #  9.2 /  8.1  crypto-native accent
COL_AMBER = (214, 170, 84)          #  9.0 /  7.9  holiday badge

# Tinted surfaces (kept subtle so they don't compete with the accents)
COL_EMERALD_BG = (21, 36, 32)
COL_EMERALD_BORDER = (34, 76, 62)
COL_CYAN_BG = (21, 32, 38)
COL_CYAN_BORDER = (32, 68, 84)
COL_AMBER_BG = (44, 35, 24)

FLAG_COLORS = {
    "US": ((178, 34, 52), (238, 238, 238), (54, 54, 104)),
    "EU": ((24, 52, 138), (250, 205, 40), (24, 52, 138)),
    "UK": ((12, 36, 100), (240, 240, 240), (190, 24, 48)),
    "JP": ((242, 242, 242), (186, 0, 40), (242, 242, 242)),
    "CN": ((214, 40, 16), (252, 218, 40), (214, 40, 16)),
    "ID": ((202, 20, 38), (245, 245, 245), (202, 20, 38)),
    "EA": ((24, 52, 138), (250, 205, 40), (24, 52, 138)),
}


@dataclass
class Card:
    kind: str                 # "macro" | "unlock"
    micro: str                # country name or "Unlock"
    micro_short: str
    time: str
    title: str
    values: str
    detail: str = ""
    country_code: str = ""
    importance: str = "MEDIUM"


COUNTRY_SHORT = {
    "United States": "US",
    "Euro Area": "Euro area",
    "United Kingdom": "UK",
    "Japan": "Japan",
    "China": "China",
    "Indonesia": "Indonesia",
}


def _micro_label(country: str, code: str) -> str:
    return COUNTRY_SHORT.get(country, country)


def _val(v: Optional[str]) -> str:
    return v if v not in (None, "") else "N/A"


def macro_to_card(ev: MacroEvent) -> Card:
    # Cards are width-constrained, so the abbreviation stays; the footer defines it.
    est = "N/A" if ev.forecast in (None, "") else ev.forecast
    return Card(
        kind="macro",
        micro=_micro_label(ev.country, ev.country_code),
        micro_short=_micro_label(ev.country, ev.country_code),
        time=("TBA" if not ev.time_known else ev.time_wib),
        title=ev.short_name,
        values=f"Prev {_val(ev.previous)}   ·   Est {est}",
        country_code=ev.country_code,
        importance=ev.importance,
    )


def unlock_to_card(un: UnlockEvent) -> Card:
    if un.pct_circulating is not None:
        pct = f"{un.pct_circulating:.2f}% of circ."
    elif un.pct_total is not None:
        pct = f"{un.pct_total:.2f}% of total"
    else:
        pct = "supply N/A"
    return Card(
        kind="unlock",
        micro="Unlock",
        micro_short="Unlock",
        time=("TBA" if un.time_wib == "TBA" else un.time_wib),
        title=un.token_symbol,
        values=pct,
        detail=(un.usd_display if un.usd_value else ""),
        importance="HIGH" if un.supply_impact in ("HIGH", "EXTREME") else "MEDIUM",
    )


class CalendarRenderer:
    CARD_H = 152
    CARD_GAP = 15

    #: Below this a densified card loses its values row, so overflow is labelled
    #: instead of compressed. 152 is the default card height; 118 keeps three rows.
    MIN_DENSE_CARD_H = 118

    def __init__(self, width: int = 2800, height: int = 2100, max_cards_per_day: int = 8):
        self.w = width
        self.h = height
        self.max_cards = max_cards_per_day
        self.margin = int(width * 0.042)

    # -- primitives -------------------------------------------------------
    def _txt(self, draw, xy, text, size, weight="regular", fill=COL_TEXT, anchor="la"):
        return draw_text(draw, xy, text, size, weight, fill, anchor)

    def _width(self, draw, text, size, weight="regular"):
        return measure(draw, text, size, weight)

    def _flag(self, draw, x, y, code, w=32, h=21) -> None:
        c1, c2, c3 = FLAG_COLORS.get(code, ((78, 84, 92), (120, 126, 134), (78, 84, 92)))
        draw.rectangle([x, y, x + w, y + h], fill=c1)
        if code == "US":
            for i in range(0, h, 4):
                draw.rectangle([x, y + i, x + w, y + min(i + 2, h)], fill=c2)
            draw.rectangle([x, y, x + int(w * 0.44), y + int(h * 0.56)], fill=c3)
        elif code in ("EU", "EA"):
            draw.rectangle([x, y, x + w, y + h], fill=c1)
            cx, cy = x + w // 2, y + h // 2
            for ang in range(0, 360, 45):
                px = cx + int(6.5 * math.cos(math.radians(ang)))
                py = cy + int(4.5 * math.sin(math.radians(ang)))
                draw.ellipse([px - 1.7, py - 1.7, px + 1.7, py + 1.7], fill=c2)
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
            draw.ellipse([x + 4, y + 3, x + 11, y + 10], fill=c2)
        elif code == "ID":
            draw.rectangle([x, y, x + w, y + h // 2], fill=c1)
            draw.rectangle([x, y + h // 2, x + w, y + h], fill=c2)
        else:
            draw.rectangle([x, y, x + w, y + h], fill=c1)
        draw.rectangle([x, y, x + w, y + h], outline=(64, 69, 76), width=1)

    def _fit(self, draw, text, size, weight, max_w):
        """Truncate with a real ellipsis, falling back to a smaller size first."""
        if max_w <= 0:
            return "", size
        if self._width(draw, text, size, weight) <= max_w:
            return text, size
        for smaller in (size - 2, size - 4):
            if smaller >= 18 and self._width(draw, text, smaller, weight) <= max_w:
                return text, smaller
        ell = "…"
        ell_w = self._width(draw, ell, size, weight)
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self._width(draw, text[:mid].rstrip(), size, weight) + ell_w <= max_w:
                lo = mid
            else:
                hi = mid - 1
        return text[:lo].rstrip() + ell, size

    # -- header -----------------------------------------------------------
    def _header(self, draw, week: Week, note: str) -> int:
        m = self.margin
        self._txt(draw, (m, m), "MAINFRAME", 30, "semibold", COL_TEXT)
        draw.rectangle([m, m + 44, m + 150, m + 47], fill=COL_EMERALD)
        self._txt(draw, (m, m + 70), "Crypto Calendar", 92, "semibold", COL_TEXT)

        right = self.w - m
        self._txt(draw, (right, m - 4), week.display_title, 46, "semibold", COL_TEXT, "ra")
        self._txt(draw, (right, m + 56),
                  f"{week.monday:%d %b} – {week.sunday:%d %b %Y}", 28, "regular",
                  COL_TEXT_MUTED, "ra")
        self._txt(draw, (right, m + 96), "Timezone · WIB (UTC+7)", 24, "regular",
                  COL_TEXT_DIM, "ra")

        rule_y = m + 208
        draw.rectangle([m, rule_y, self.w - m, rule_y + 1], fill=COL_RULE)

        ly = rule_y + 26
        x = m
        for fill_c, label, txt_c, border in (
            (COL_CARD, "Macro", COL_TEXT_MUTED, COL_BORDER),
            (COL_EMERALD_BG, "Token unlock", COL_EMERALD, COL_EMERALD_BORDER),
            (COL_CYAN_BG, "Crypto native", COL_CYAN, COL_CYAN_BORDER),
        ):
            tw = self._width(draw, label, 22, "medium")
            draw.rounded_rectangle([x, ly, x + tw + 32, ly + 38], radius=5,
                                   fill=fill_c, outline=border, width=1)
            self._txt(draw, (x + 16, ly + 8), label, 22, "medium", txt_c)
            x += tw + 32 + 14

        self._txt(draw, (self.w - m, ly + 8), note, 21, "regular", COL_TEXT_DIM, "ra")
        return rule_y + 74

    # -- cards -------------------------------------------------------------
    def _card(self, draw, x0, x1, y, card: Card, height: int) -> int:
        pad = 16
        if card.kind == "unlock":
            bg, border, accent = COL_EMERALD_BG, COL_EMERALD_BORDER, COL_EMERALD
        else:
            bg, border, accent = COL_CARD, COL_BORDER, (100, 107, 115)

        draw.rounded_rectangle([x0, y, x1, y + height], radius=7, fill=bg,
                               outline=border, width=1)
        draw.rectangle([x0 + 1, y + 10, x0 + 4, y + height - 10], fill=accent)

        left = x0 + pad + 9
        right = x1 - pad
        avail = right - left
        narrow = avail < 520
        if narrow:
            s_micro, s_time, s_title, s_val, s_detail = 20, 21, 30, 21, 19
        else:
            s_micro, s_time, s_title, s_val, s_detail = 22, 25, 38, 24, 22

        # Row 1 — micro label left, time right
        micro_x = left
        if card.country_code:
            self._flag(draw, left, y + 17, card.country_code)
            micro_x = left + 44
        time_w = self._width(draw, card.time, s_time, "medium") + 16 if card.time else 0
        micro_src = card.micro_short if narrow else card.micro
        micro_text, _ = self._fit(draw, micro_src, s_micro, "regular", right - micro_x - time_w)
        self._txt(draw, (micro_x, y + 15), micro_text, s_micro, "regular",
                  COL_EMERALD if card.kind == "unlock" else COL_TEXT_FAINT)

        if card.time:
            self._txt(draw, (right, y + 12), card.time, s_time, "medium",
                      COL_EMERALD if card.kind == "unlock" else COL_TEXT_MUTED, "ra")

        # Row 2 — title, semibold, this is the primary read target
        title, s_title = self._fit(draw, card.title, s_title, "semibold", avail)
        self._txt(draw, (left, y + 50), title, s_title, "semibold", COL_TEXT)

        # Row 3 — values (muted) + optional detail (right, accent)
        detail_w = 0
        if card.detail:
            detail_w = self._width(draw, card.detail, s_detail, "medium") + 16
            self._txt(draw, (right, y + height - 44), card.detail, s_detail, "medium",
                      COL_EMERALD_SOFT if card.kind == "unlock" else COL_TEXT_MUTED, "ra")

        values, s_val = self._fit(draw, card.values, s_val, "regular", avail - detail_w)
        self._txt(draw, (left, y + height - 46), values, s_val, "regular",
                  COL_TEXT_MUTED if card.kind != "unlock" else COL_EMERALD_SOFT)

        return y + height

    def _empty_card(self, draw, x0, x1, y, height) -> int:
        draw.rounded_rectangle([x0, y, x1, y + height], radius=7,
                               fill=(22, 24, 27), outline=(34, 37, 41), width=1)
        self._txt(draw, ((x0 + x1) // 2, y + height // 2 - 16), "No event",
                  26, "regular", (105, 112, 120), "ma")
        return y + height

    # -- summary panel -----------------------------------------------------
    def _summary_panel(self, draw, x0, x1, top, height, tiles) -> None:
        draw.rounded_rectangle([x0, top - 12, x1, top + height], radius=7, fill=COL_PANEL)
        draw.rectangle([x0, top - 12, x1, top - 11], fill=(36, 40, 45))
        self._txt(draw, (x0 + 20, top), "Week at a glance", 32, "semibold", COL_TEXT)

        n = max(len(tiles), 1)
        ty = top + 62
        gap = 13
        tile_h = int((height - 62 - 14 - gap * (n - 1)) / n)
        for label, value, sub in tiles:
            draw.rounded_rectangle([x0 + 14, ty, x1 - 14, ty + tile_h], radius=6,
                                   fill=(26, 29, 33), outline=(38, 42, 47), width=1)
            self._txt(draw, (x0 + 32, ty + 15), label, 21, "regular", COL_TEXT_FAINT)
            val, s = self._fit(draw, value, 34, "semibold", (x1 - x0) - 64)
            self._txt(draw, (x0 + 32, ty + 42), val, s, "semibold", COL_TEXT)
            if sub:
                sub_t, s2 = self._fit(draw, sub, 21, "regular", (x1 - x0) - 64)
                self._txt(draw, (x0 + 32, ty + 84), sub_t, s2, "regular", COL_TEXT_DIM)
            ty += tile_h + gap

    # -- main ---------------------------------------------------------------
    def render(self, week: Week,
               macro_events: Sequence[MacroEvent],
               unlock_events: Sequence[UnlockEvent],
               out_path: Path,
               generated_note: str = "",
               holidays: set[str] | None = None,
               summary_tiles: Sequence[tuple[str, str, str]] = ()) -> Path:
        """Four columns on row one; three days plus a summary panel on row two."""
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

        footer_y = self.h - m - 10
        grid_bottom = footer_y - 44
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

                draw.rounded_rectangle([x0, row_top - 12, x1, row_top + row_h], radius=7,
                                       fill=COL_PANEL_WEEKEND if is_weekend else COL_PANEL)
                draw.rectangle([x0, row_top - 12, x1, row_top - 11], fill=(36, 40, 45))

                y = row_top
                self._txt(draw, (x0 + 20, y), day.strftime("%a").upper(), 28, "semibold",
                          COL_TEXT if not is_weekend else COL_TEXT_MUTED)
                name_w = self._width(draw, day.strftime("%a").upper(), 28, "semibold")
                self._txt(draw, (x0 + 20 + name_w + 12, y + 2), f"{day:%d %b}", 26,
                          "regular", COL_TEXT_MUTED)

                if is_holiday:
                    lab = "US holiday"
                    lw = self._width(draw, lab, 19, "medium")
                    draw.rounded_rectangle([x1 - 20 - lw - 22, y + 1, x1 - 20, y + 33],
                                           radius=4, fill=COL_AMBER_BG)
                    self._txt(draw, (x1 - 20 - lw - 11, y + 6), lab, 19, "medium", COL_AMBER)
                y += 50

                cards: list[Card] = []
                for un in sorted(by_day_unlock.get(iso, []),
                                 key=lambda u: u.unlock_timestamp_utc or "99"):
                    cards.append(unlock_to_card(un))
                for ev in sorted(by_day_macro.get(iso, []), key=lambda e: e.sort_key):
                    cards.append(macro_to_card(ev))

                if not cards:
                    self._empty_card(draw, x0 + 14, x1 - 14, y, self.CARD_H)
                    continue

                row_limit = row_top + row_h - 36
                stride = self.CARD_H + self.CARD_GAP
                capacity = max(1, (row_limit - y) // stride)

                if len(cards) > capacity:
                    # Dense day: two sub-columns so every event stays visible at
                    # a readable size instead of being truncated away.
                    inner_gap = 14
                    mid = (x1 - x0) // 2
                    lx0, lx1 = x0 + 14, x0 + mid - inner_gap // 2
                    rx0, rx1 = x0 + mid + inner_gap // 2, x1 - 14

                    # Rows needed if we split evenly across the two sub-columns.
                    # Cards are compressed to fit rather than dropped: a slightly
                    # shorter card still reads, a missing event does not exist.
                    rows = (len(cards) + 1) // 2
                    span = row_limit - y
                    card_h = min(self.CARD_H, (span - (rows - 1) * self.CARD_GAP) // rows)
                    if card_h >= self.MIN_DENSE_CARD_H:
                        half = rows
                        for card in cards[:half]:
                            y = self._card(draw, lx0, lx1, y, card, card_h) + self.CARD_GAP
                        ry = row_top + 50
                        for card in cards[half:]:
                            ry = self._card(draw, rx0, rx1, ry, card, card_h) + self.CARD_GAP
                    else:
                        split = capacity * 2
                        half = (split + 1) // 2
                        for card in cards[:half]:
                            y = self._card(draw, lx0, lx1, y, card, self.CARD_H) + self.CARD_GAP
                        ry = row_top + 50
                        for card in cards[half:split]:
                            ry = self._card(draw, rx0, rx1, ry, card, self.CARD_H) + self.CARD_GAP
                        extra = len(cards) - split
                        if extra > 0:
                            self._txt(draw, (rx0 + 4, ry + 2), f"+{extra} more in schedule",
                                      21, "regular", COL_TEXT_FAINT)
                else:
                    for card in cards[: self.max_cards]:
                        y = self._card(draw, x0 + 14, x1 - 14, y, card, self.CARD_H) + self.CARD_GAP
                    extra = max(0, len(cards) - self.max_cards)
                    if extra > 0:
                        self._txt(draw, (x0 + 20, y + 2), f"+{extra} more in schedule",
                                  21, "regular", COL_TEXT_FAINT)

            if row_idx == 1 and summary_tiles:
                x0 = int(m + 3 * (col_w + gap))
                self._summary_panel(draw, x0, x0 + col_w, row_top, row_h, summary_tiles)

        draw.rectangle([m, footer_y - 30, self.w - m, footer_y - 29], fill=COL_RULE)
        self._txt(draw, (m, footer_y), "MAINFRAME · Fundamental Intelligence Desk",
                  21, "regular", COL_TEXT_DIM)
        footer = "Prev = last print · Est = consensus · Est N/A = no consensus published"
        self._txt(draw, (self.w - m, footer_y), footer, 21, "regular", COL_TEXT_DIM, "ra")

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
    """Derived-only stats for the summary panel. Nothing here is an estimate."""
    n_macro = len(macro_events)
    n_high = sum(1 for e in macro_events if e.importance == "HIGH")
    total_usd = sum(u.usd_value or 0 for u in unlock_events)
    biggest = max(unlock_events, key=lambda u: u.pct_circulating or 0, default=None)
    regime = outlook.risk_regime if outlook else "N/A"

    tiles = [
        ("Macro releases", f"{n_macro} events", f"{n_high} high impact"),
        ("Token unlocks", f"{len(unlock_events)} events",
         (f"≈${total_usd/1e6:.0f}M at retrieval marks" if total_usd else "none this week")),
    ]
    if biggest and biggest.pct_circulating is not None:
        tiles.append(("Largest dilution", f"{biggest.token_symbol} {biggest.pct_circulating:.1f}%",
                      "of circulating supply"))
    n_no_cons = sum(1 for e in macro_events if e.forecast is None)
    tiles.append(("No consensus", f"{n_no_cons} of {n_macro} releases",
                  "read as surprise-driven"))
    return tiles


def render_week(week: Week, macro_events, unlock_events, out_path: Path,
                cfg=None, generated_note: str = "", outlook=None) -> Path:
    width = int(cfg.get("render.width", 2800)) if cfg else 2800
    height = int(cfg.get("render.height", 2100)) if cfg else 2100
    max_cards = int(cfg.get("render.max_cards_per_day", 8)) if cfg else 8
    renderer = CalendarRenderer(width=width, height=height, max_cards_per_day=max_cards)
    tiles = build_summary_tiles(macro_events, unlock_events, outlook)
    note = generated_note
    if not primary_is_bundled():
        note = (note + " · fallback font").strip(" ·")
    return renderer.render(week, macro_events, unlock_events, out_path,
                           generated_note=note,
                           holidays=default_holidays(week),
                           summary_tiles=tiles)
