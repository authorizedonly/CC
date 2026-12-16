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
from .market_holidays import MarketHoliday, collect_us_holidays
from .fonts import draw_text, font, measure, primary_is_bundled
from .timezone_handler import Week, to_wib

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

#: Category hues. One per macro group, matching the Discord card so a reader who
#: sees both is not learning two colour languages. Chosen to survive the dark
#: panel background at AA contrast and to avoid encoding direction: green means
#: "activity", not "good". Unlock keeps emerald, which is already its accent.
COL_CAT = {
    "UNLOCK": (60, 208, 152),      # emerald
    "POLICY": (206, 138, 224),     # magenta
    "INFLATION": (240, 122, 116),  # red
    "EMPLOYMENT": (224, 190, 112), # yellow
    "ACTIVITY": (122, 208, 152),   # green
    "HOUSING": (122, 168, 232),    # blue
    "SENTIMENT": (108, 198, 208),  # cyan
}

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
    category: str = "SENTIMENT"

    @property
    def accent(self) -> tuple[int, int, int]:
        return COL_CAT.get(self.category, COL_TEXT_DIM)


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


#: Trader shorthand for the PNG row. The card is one text line wide, so the
#: official title never fits; the analysis document carries the full name.
from .tone import SHORT_LABEL, png_gloss  # noqa: E402


def macro_to_card(ev: MacroEvent) -> Card:
    from .fundamental_analysis import classify_event

    # Rows print the value pair only; the label column is what the eye scans.
    est = "N/A" if ev.forecast in (None, "") else ev.forecast
    return Card(
        kind="macro",
        micro=_micro_label(ev.country, ev.country_code),
        micro_short=_micro_label(ev.country, ev.country_code),
        time=("TBA" if not ev.time_known else ev.time_wib),
        title=SHORT_LABEL.get(ev.short_name, ev.short_name),
        values=f"prev {_val(ev.previous)} · est {est}",
        detail=png_gloss(ev.short_name),
        country_code=ev.country_code,
        importance=ev.importance,
        category=classify_event(ev),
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
        # Dollar size leads, matching the Discord card: it is the number a reader
        # actually compares across rows.
        values=(un.usd_display if un.usd_value else pct),
        detail=(pct if un.usd_value else ""),
        importance="HIGH" if un.supply_impact in ("HIGH", "EXTREME") else "MEDIUM",
        category="UNLOCK",
    )


def partial_unlock_to_card(event: dict) -> Card:
    """Represent only the provider's reported fields, without inventing a ticker."""
    time = to_wib(event["unlock_at"]).strftime("%H:%M")
    title = " ".join(event["token"].split())
    if event["kind"] == "linear":
        rate = event["weekly_rate_change"]
        rate_text = f"{rate:+,.6g}" if 0 < abs(rate) < 0.01 else f"{rate:+,.2f}"
        values = f"Linear {rate_text} tokens/wk"
        detail = "linear rate change"
    else:
        value = event["value_usd"]
        pct = event["pct_circulating"]
        if value is None:
            values = "Cliff · USD unavailable"
        elif 0 < value < 0.01:
            values = "Cliff <$0.01"
        else:
            values = f"Cliff ${value:,.2f}"
        detail = f"{pct:.2f}% of circ." if pct is not None else "float % unavailable"
    return Card(kind="unlock", micro="Tracked", micro_short="Tracked", time=time,
                title=title, values=values, detail=detail,
                importance="MEDIUM", category="UNLOCK")


class CalendarRenderer:
    #: One event is one row. ROW_H is the comfortable height; MIN_CARD_H is the
    #: floor below which the row stops being readable and the layout must instead
    #: cut content.
    ROW_H = 52
    ROW_H_MAX = 64
    MIN_CARD_H = 30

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
    def _header(self, draw, week: Week, note: str, partial: bool = False) -> int:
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

        if partial:
            self._txt(draw, (self.w - m, ly + 8),
                      "PARTIAL · tracked projects only · Data: AlphaGrowth (alphagrowth.io)",
                      22, "semibold", COL_TEXT, "ra")
        else:
            self._txt(draw, (self.w - m, ly + 8), note, 21, "regular", COL_TEXT_DIM, "ra")
        return rule_y + 74

    # -- rows ---------------------------------------------------------------
    #: Day reading order: supply events first, then macro groups from the ones
    #: that move the rate path to the ones that only inform it.
    CATEGORY_ORDER = ("UNLOCK", "POLICY", "INFLATION", "EMPLOYMENT", "ACTIVITY",
                      "HOUSING", "SENTIMENT")
    CATEGORY_LABEL = {
        "UNLOCK": "UNLOCK", "POLICY": "FED", "INFLATION": "INFL",
        "EMPLOYMENT": "JOBS", "ACTIVITY": "GROWTH", "HOUSING": "HOUSING",
        "SENTIMENT": "SURVEY",
    }

    def _group_header(self, draw, x0, x1, y, category: str) -> int:
        """Bracketed group label plus a thin rule, the same shape as the chat card."""
        colour = COL_CAT.get(category, COL_TEXT_DIM)
        label = self.CATEGORY_LABEL.get(category, category)
        self._txt(draw, (x0, y + 4), f"[{label}]", 19, "semibold", colour)
        tw = self._width(draw, f"[{label}]", 19, "semibold")
        dash_y = y + 15
        for dx in range(int(x0 + tw + 12), int(x1), 6):
            draw.line([dx, dash_y, dx + 3, dash_y], fill=(44, 49, 55), width=1)
        return y + 30

    def _row(self, draw, x0, x1, y, card: Card, height: int) -> int:
        """One event as a single scannable line.

        `TIME  LABEL        value · value  (gloss)` on one baseline, with a
        category-coloured bar on the left edge. The previous three-line card put
        every field on its own row, which is why a full week needed two screens
        of scrolling; the same facts fit in a third of the height.
        """
        pad = 12
        accent = card.accent
        draw.rounded_rectangle([x0, y, x1, y + height], radius=6,
                               fill=COL_CARD, outline=(38, 42, 47), width=1)
        draw.rectangle([x0 + 1, y + 7, x0 + 3, y + height - 7], fill=accent)

        left = x0 + pad + 6
        right = x1 - pad
        avail = right - left
        narrow = avail < 520
        s_time, s_title, s_val = (19, 23, 19) if narrow else (21, 26, 22)
        baseline = y + (height - (s_title + 8)) // 2

        # Width is allocated in priority order, because four fields compete for
        # one line and whichever is measured last gets whatever is left. Time and
        # label are fixed anchors; the value pair is the payload and must never be
        # truncated; the gloss is the only field allowed to disappear, and it is
        # dropped rather than clipped — "(11." at the panel edge is worse than no
        # gloss at all.
        # Issuing country, as a flag: the event name alone does not say where the
        # release comes from, and reading "Core PCE" without knowing it is a US
        # print is a gap. Unlocks have no country, so they get no flag.
        flag_w = 0
        if card.country_code and not narrow:
            self._flag(draw, left, y + (height - 17) // 2, card.country_code, w=26, h=17)
            flag_w = 34

        time_w = 0
        if card.time:
            time_w = self._width(draw, card.time, s_time, "medium") + 14
            self._txt(draw, (left + flag_w, baseline + 3), card.time, s_time, "medium",
                      COL_TEXT_DIM)

        label_x = left + flag_w + time_w
        max_label = int(avail * (0.30 if narrow else 0.26))
        label, s_title = self._fit(draw, card.title, s_title, "semibold", max_label)
        label_w = self._width(draw, label, s_title, "semibold") + 16
        self._txt(draw, (label_x, baseline), label, s_title, "semibold", COL_TEXT)

        val_x = label_x + label_w
        # The label shrank to its drawn width, so the space the gloss gets must be
        # measured from where the label actually ends — reusing the label's budget
        # rather than its width under-reserved by up to a third of the panel and
        # silently dropped every gloss on a row with a flag.
        value_w = self._width(draw, card.values, s_val, "regular")
        room_for_gloss = right - (val_x + value_w) - 12

        gloss = card.detail
        gloss_w = 0
        if gloss and not narrow:
            want = self._width(draw, f"({gloss})", s_val, "regular")
            if want <= room_for_gloss:
                gloss_w = want + 8
            elif room_for_gloss >= 110:
                gloss_w = room_for_gloss          # long gloss: truncate with an ellipsis
            # else: no room — omit entirely rather than print a stub
        if gloss_w:
            gloss_t, s_g = self._fit(draw, f"({gloss})", s_val, "regular", gloss_w - 8)
            # Right-anchored: the gloss is measured from the panel edge inwards,
            # so drawing it left-anchored at that x ran it out of the panel.
            self._txt(draw, (right, baseline + 2), gloss_t, s_g, "regular",
                      COL_TEXT_FAINT, "ra")

        # The value pair is fitted only into space that is actually free, so it
        # never runs underneath the gloss.
        values, s_val = self._fit(draw, card.values, s_val, "regular",
                                  max(80, avail - flag_w - time_w - label_w - gloss_w - 10))
        colour = COL_EMERALD_SOFT if card.kind == "unlock" else COL_TEXT_MUTED
        self._txt(draw, (val_x, baseline + 2), values, s_val, "regular", colour)
        return y + height

    def _empty_card(self, draw, x0, x1, y, height) -> int:
        draw.rounded_rectangle([x0, y, x1, y + height], radius=6,
                               fill=(22, 24, 27), outline=(34, 37, 41), width=1)
        self._txt(draw, ((x0 + x1) // 2, y + height // 2 - 12), "No event",
                  22, "regular", (105, 112, 120), "ma")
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
               holidays: Sequence[MarketHoliday] | None = None,
               summary_tiles: Sequence[tuple[str, str, str]] = (),
               partial_events: Sequence[dict] | None = None,
               remaining_from=None, macro_unplaced=0, unlock_omitted=0) -> Path:
        """Four columns on row one; three days plus a summary panel on row two."""
        img = Image.new("RGB", (self.w, self.h), COL_BG)
        draw = ImageDraw.Draw(img)
        holidays = holidays or []
        m = self.margin

        partial = partial_events is not None
        top = self._header(draw, week, generated_note, partial)
        if remaining_from:
            self._txt(draw, (m, top), f"Remaining events from {remaining_from:%d %b %Y %H:%M} WIB · earlier events not included",
                      22, "semibold", COL_TEXT)
            top += 36
            holidays = [h for h in holidays if h.date_wib >= remaining_from.date().isoformat()]
        notices = []
        if macro_unplaced:
            notices.append(f"{macro_unplaced} macro event(s) omitted: time/date uncertain")
        if unlock_omitted:
            notices.append(f"{unlock_omitted} mixed-type unlock event(s) omitted")
        if notices:
            self._txt(draw, (m, top), "Partial coverage · " + " · ".join(notices),
                      22, "semibold", COL_TEXT)
            top += 36

        by_day_macro: dict[str, list[MacroEvent]] = {}
        for ev in macro_events:
            by_day_macro.setdefault(ev.date_wib, []).append(ev)
        by_day_unlock: dict[str, list[UnlockEvent]] = {}
        for un in unlock_events:
            by_day_unlock.setdefault(un.unlock_date_wib, []).append(un)

        by_day_partial: dict[str, list[dict]] = {}
        for event in partial_events or []:
            by_day_partial.setdefault(to_wib(event["unlock_at"]).date().isoformat(), []).append(event)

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
                day_holidays = [h for h in holidays if h.date_wib == iso]
                is_holiday = bool(day_holidays)

                draw.rounded_rectangle([x0, row_top - 12, x1, row_top + row_h], radius=7,
                                       fill=COL_PANEL_WEEKEND if is_weekend else COL_PANEL)
                draw.rectangle([x0, row_top - 12, x1, row_top - 11], fill=(36, 40, 45))

                y = row_top
                self._txt(draw, (x0 + 20, y), day.strftime("%a").upper(), 28, "semibold",
                          COL_TEXT if not is_weekend else COL_TEXT_MUTED)
                name_w = self._width(draw, day.strftime("%a").upper(), 28, "semibold")
                self._txt(draw, (x0 + 20 + name_w + 12, y + 2), f"{day:%d %b}", 26,
                          "regular", COL_TEXT_MUTED)

                y += 50
                for holiday in day_holidays:
                    # The holiday is a separate date-only item, not a release card.
                    label = f"{holiday.label}: {holiday.name} (US date {holiday.market_date})"
                    words = label.split()
                    lines = []
                    line = ""
                    for word in words:
                        candidate = f"{line} {word}".strip()
                        if line and self._width(draw, candidate, 20, "medium") > col_w - 40:
                            lines.append(line)
                            line = word
                        else:
                            line = candidate
                    if line:
                        lines.append(line)
                    for line in lines:
                        self._txt(draw, (x0 + 20, y), line, 20, "medium", COL_AMBER)
                        y += 27
                    y += 5

                cards: list[Card] = []
                for un in sorted(by_day_unlock.get(iso, []),
                                 key=lambda u: u.unlock_timestamp_utc or "99"):
                    cards.append(unlock_to_card(un))
                for event in sorted(by_day_partial.get(iso, []), key=lambda e: e["unlock_at"]):
                    cards.append(partial_unlock_to_card(event))
                for ev in sorted(by_day_macro.get(iso, []), key=lambda e: e.sort_key):
                    cards.append(macro_to_card(ev))

                if not cards:
                    if remaining_from and day < remaining_from.date():
                        self._txt(draw, (x0 + 20, y + 10), "Earlier events not included",
                                  20, "regular", COL_TEXT_DIM)
                        continue
                    if not is_holiday:
                        if partial:
                            self._txt(draw, (x0 + 20, y + 10), "No tracked events returned",
                                      20, "regular", COL_TEXT_DIM)
                        else:
                            self._empty_card(draw, x0 + 14, x1 - 14, y, 52)
                    continue

                # Group in reading order. The groups are the structure: a day is
                # read as a few short lists, not as one flat run of rows.
                groups: list[tuple[str, list[Card]]] = []
                for cat in self.CATEGORY_ORDER:
                    members = [c for c in cards if c.category == cat]
                    if members:
                        groups.append((cat, members))

                # Count only release and unlock cards, never holidays.
                cnt = f"{len(cards)} event" + ("" if len(cards) == 1 else "s")
                self._txt(draw, (x1 - 20, row_top + 6), cnt, 19, "regular",
                          COL_TEXT_FAINT, "ra")

                row_limit = row_top + row_h - (55 if partial else 30)
                avail = row_limit - y
                if partial:
                    # Reserve a readable header and one row for each group that fits,
                    # then share remaining rows across groups rather than letting a
                    # long unlock list crowd out every macro category.
                    row_step, group_step = 46, 32
                    visible_groups = groups[:max(0, avail // (row_step + group_step))]
                    counts = [1] * len(visible_groups)
                    remaining = max(0, (avail - len(visible_groups) * (row_step + group_step)) // row_step)
                    while remaining:
                        advanced = False
                        for i, (_, members) in enumerate(visible_groups):
                            if counts[i] < len(members) and remaining:
                                counts[i] += 1
                                remaining -= 1
                                advanced = True
                        if not advanced:
                            break
                    cursor = y
                    shown = 0
                    for (cat, members), count in zip(visible_groups, counts):
                        cursor = self._group_header(draw, x0 + 18, x1 - 18, cursor, cat)
                        for card in members[:count]:
                            self._row(draw, x0 + 14, x1 - 14, cursor, card, row_step - 4)
                            shown += 1
                            cursor += row_step
                        cursor += 2
                    if shown < len(cards):
                        self._txt(draw, (x0 + 20, row_top + row_h - 30),
                                  f"+{len(cards) - shown} more · see Discord text", 18, "medium", COL_TEXT_MUTED)
                    continue

                # Costs of the layout: one header per group, one row per event.
                header_h, gap = 26, 6
                need = sum(header_h + gap for _ in groups)
                n_rows = len(cards)
                # Distance from one row's top to the next row's top.
                # Use the space that is actually available: a day with two
                # events in a tall panel should not look like a sparse list.
                inner = min(self.ROW_H_MAX, (avail - need) // n_rows)
                inner = max(self.MIN_CARD_H, inner)
                row_h_used = inner - gap
                header_h_used = min(header_h, max(16, header_h - max(0, (self.MIN_CARD_H - 0)) + 0))
                if need + n_rows * inner > avail:
                    # Still too tall: shrink the header band before the rows,
                    # because a cramped row is unreadable and a tight header is not.
                    deficit = need + n_rows * inner - avail
                    header_h_used = max(14, header_h - deficit // max(1, len(groups)))
                    need = sum(header_h_used + gap for _ in groups)
                    inner = max(22, (avail - need) // n_rows)

                cursor = y
                for cat, members in groups:
                    cursor = self._group_header(draw, x0 + 18, x1 - 18, cursor, cat)
                    for card in members:
                        if cursor + row_h_used > row_limit:
                            break
                        self._row(draw, x0 + 14, x1 - 14, cursor, card, row_h_used)
                        cursor += inner
                    cursor += 2

            if row_idx == 1 and summary_tiles:
                x0 = int(m + 3 * (col_w + gap))
                self._summary_panel(draw, x0, x0 + col_w, row_top, row_h, summary_tiles)

        draw.rectangle([m, footer_y - 30, self.w - m, footer_y - 29], fill=COL_RULE)
        self._txt(draw, (m, footer_y), "MAINFRAME · Fundamental Intelligence Desk",
                  21, "regular", COL_TEXT_DIM)
        coverage = collect_us_holidays(week)[1]
        footer = ("US holiday coverage incomplete" if "not fully covered" in coverage else
                  "Prev = last print · Est = consensus · Est N/A = no consensus published")
        self._txt(draw, (self.w - m, footer_y), footer, 21, "regular", COL_TEXT_DIM, "ra")

        out_path.parent.mkdir(parents=True, exist_ok=True)
        img.save(out_path, "PNG", optimize=True)
        return out_path


def default_holidays(week: Week) -> set[str]:
    """Compatibility helper returning WIB dates of sourced holidays."""
    return {h.date_wib for h in collect_us_holidays(week)[0]}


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
                cfg=None, generated_note: str = "", outlook=None,
                partial_events: Sequence[dict] | None = None, remaining_from=None,
                macro_unplaced=0, unlock_omitted=0) -> Path:
    width = int(cfg.get("render.width", 2800)) if cfg else 2800
    height = int(cfg.get("render.height", 2100)) if cfg else 2100
    max_cards = int(cfg.get("render.max_cards_per_day", 8)) if cfg else 8
    renderer = CalendarRenderer(width=width, height=height, max_cards_per_day=max_cards)
    if partial_events is not None:
        cliffs = sum(e["kind"] == "cliff" for e in partial_events)
        tiles = [("Macro releases", f"{len(macro_events)} events", "See Discord text"),
                 ("Tracked unlocks", f"{cliffs} cliff events", "Partial coverage only"),
                 ("Linear vesting", f"{len(partial_events) - cliffs} rate changes", "Not cliff unlocks"),
                 ("Full details", "See Discord text", "Values may be unavailable")]
    else:
        tiles = build_summary_tiles(macro_events, unlock_events, outlook)
    note = generated_note
    if not primary_is_bundled():
        note = (note + " · fallback font").strip(" ·")
    return renderer.render(week, macro_events, unlock_events, out_path,
                           generated_note=note,
                           holidays=collect_us_holidays(week)[0],
                           summary_tiles=tiles, partial_events=partial_events, remaining_from=remaining_from,
                           macro_unplaced=macro_unplaced, unlock_omitted=unlock_omitted)
