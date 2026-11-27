"""Separately sourced US holidays; these are not macro releases.

The bundled snapshot is a dated copy of OPM federal holidays and NYSE full-day
closures, not a live FX feed. Dates are US observed dates; each is placed on the
WIB date corresponding to the normal 09:30 New York market session. The time is
used only to select the day and is never presented as a holiday release time.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import date, datetime, time
from pathlib import Path

from .config import REPO_ROOT
from .timezone_handler import Week, to_wib, zone

SNAPSHOT = REPO_ROOT / "data" / "verified" / "us_holidays_2026_2028.json"


@dataclass(frozen=True)
class MarketHoliday:
    name: str
    market_date: str
    date_wib: str
    scope: str
    nyse_closed: bool
    source_url: str
    nyse_source_url: str
    checked_at: str
    event_id: str

    @property
    def label(self) -> str:
        return "US Holiday" if self.scope == "federal" else "US Market Holiday"

    def to_dict(self) -> dict:
        return asdict(self)


def collect_us_holidays(week: Week, path: Path = SNAPSHOT) -> tuple[list[MarketHoliday], str]:
    """Return only sourced records in this week and a coverage statement."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    start = date.fromisoformat(raw["coverage_start"])
    end = date.fromisoformat(raw["coverage_end"])
    if week.monday < start or week.sunday > end:
        coverage = f"US holiday snapshot covers {start} to {end}; this week is not fully covered."
    else:
        coverage = f"US holiday snapshot covers {start} to {end}; checked {raw['checked_at']}."

    events = []
    for item in raw["events"]:
        market_day = date.fromisoformat(item["date"])
        session = datetime.combine(market_day, time(9, 30), tzinfo=zone("America/New_York"))
        day_wib = to_wib(session).date()
        if not week.contains(day_wib):
            continue
        scope = item["scope"]
        if scope not in {"federal", "nyse"}:
            raise ValueError(f"Unknown holiday scope: {scope}")
        event_id = hashlib.sha1(f"us-holiday|{market_day}|{item['name']}".lower().encode()).hexdigest()[:12]
        events.append(MarketHoliday(
            name=item["name"], market_date=market_day.isoformat(), date_wib=day_wib.isoformat(),
            scope=scope, nyse_closed=bool(item["nyse_closed"]),
            source_url=raw["sources"]["federal" if scope == "federal" else "nyse"],
            nyse_source_url=raw["sources"]["nyse"], checked_at=raw["checked_at"],
            event_id=event_id))
    return sorted(events, key=lambda e: (e.date_wib, e.name)), coverage


def is_duplicate_holiday_release(event, holidays: list[MarketHoliday]) -> bool:
    """Suppress exact known holiday names in US macro feeds, not genuine releases.

    Restrict to the matched date and exact title after simple provider prefix
    removal, so e.g. a Thanksgiving-week jobless claims release is retained.
    """
    import re
    country = (event.country_code or "").upper()
    if country not in {"US", "USA"} and (event.country or "").lower() not in {"united states", "united states of america"}:
        return False

    def norm(value: str) -> str:
        value = value.lower().replace("’", "'")
        value = re.sub(r"\b(observed|federal|bank|public|market|holiday|day)\b", " ", value)
        value = re.sub(r"\b(united states|usa|u\.s\.|us)\b", " ", value)
        return re.sub(r"[^a-z0-9]+", " ", value).strip()

    aliases = {
        "birthday of martin luther king jr": "martin luther king jr",
        "martin luther king jr s birthday": "martin luther king jr",
        "juneteenth national independence": "juneteenth",
        "presidents": "washington s birthday",
    }
    title = norm(event.event_name)
    title = aliases.get(title, title)
    for h in holidays:
        name = norm(h.name)
        if event.date_wib == h.date_wib and title and title == aliases.get(name, name):
            return True
    return False
