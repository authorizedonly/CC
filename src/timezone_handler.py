"""Timezone-safe date helpers.

All user-facing output is Asia/Jakarta (WIB, UTC+7).
All internal storage is UTC ISO-8601 with explicit offsets.

Crucially: we never "add 7 hours" to a naive local time. Every source time
is paired with the IANA zone of the source, converted through UTC.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Optional

try:  # Python >= 3.9
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore

    class ZoneInfoNotFoundError(Exception):
        pass

WIB_TZ_NAME = "Asia/Jakarta"
UTC = timezone.utc

#: Common source zones used by economic-calendar providers.
SOURCE_ZONES = {
    "US": "America/New_York",
    "EU": "Europe/Berlin",
    "UK": "Europe/London",
    "JP": "Asia/Tokyo",
    "CN": "Asia/Shanghai",
    "AU": "Australia/Sydney",
    "ID": "Asia/Jakarta",
}


def wib() -> "ZoneInfo":
    """Return the WIB zone. Falls back to a fixed +07:00 offset if tzdata is missing."""
    if ZoneInfo is None:
        raise RuntimeError("zoneinfo unavailable (Python < 3.9)")
    try:
        return ZoneInfo(WIB_TZ_NAME)
    except ZoneInfoNotFoundError:  # pragma: no cover
        return timezone(timedelta(hours=7))  # type: ignore[return-value]


def zone(name: str):
    """Resolve an IANA zone name, falling back to a fixed offset where sensible."""
    if ZoneInfo is None:  # pragma: no cover
        return UTC
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:  # pragma: no cover
        fixed = {
            "Asia/Jakarta": 7, "America/New_York": -4, "Europe/London": 1,
            "Europe/Berlin": 2, "Asia/Tokyo": 9, "Asia/Shanghai": 8,
            "Australia/Sydney": 11, "UTC": 0,
        }
        hours = fixed.get(name)
        if hours is None:
            return UTC
        return timezone(timedelta(hours=hours))


def parse_iso(value: str | datetime) -> datetime:
    """Parse ISO-8601 into an aware datetime. Naive input is rejected (fail loud, never guess)."""
    if isinstance(value, datetime):
        dt = value
    else:
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        raise ValueError(f"Naive datetime rejected: {value!r}. Attach an explicit offset.")
    return dt


def to_utc(value: str | datetime) -> datetime:
    return parse_iso(value).astimezone(UTC)


def to_wib(value: str | datetime) -> datetime:
    return parse_iso(value).astimezone(wib())


def utc_iso(value: str | datetime) -> str:
    return to_utc(value).strftime("%Y-%m-%dT%H:%M:%SZ")


def wib_iso(value: str | datetime) -> str:
    return to_wib(value).isoformat(timespec="seconds")


def now_utc() -> datetime:
    return datetime.now(UTC)


def now_wib() -> datetime:
    return datetime.now(wib())


# ---------------------------------------------------------------------------
# Week handling (Monday -> Sunday, ISO weeks), always evaluated in WIB.
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Week:
    monday: date
    sunday: date

    @property
    def iso_year(self) -> int:
        return self.monday.isocalendar().year

    @property
    def iso_week(self) -> int:
        return self.monday.isocalendar().week

    @property
    def label(self) -> str:
        return f"{self.monday:%Y-%m-%d}_to_{self.sunday:%Y-%m-%d}"

    @property
    def month_anchor(self) -> date:
        """The day that names this week's month.

        Thursday, because it is the day every week must contain at least four
        of, so it is the day that decides which month owns the week.
        """
        return self.monday + timedelta(days=3)

    @property
    def month_label(self) -> str:
        """Short month + year, e.g. ``NOV 2026``."""
        anchor = self.month_anchor
        return f"{anchor:%b} {anchor:%Y}".upper()

    @property
    def month_name(self) -> str:
        """Full month + year, e.g. ``NOVEMBER 2026``.

        The digest uses the full name because it carries the reader's first
        orientation — which month is this — and an abbreviation spends the same
        space on three capitals that mean nothing to a non-native reader.
        """
        anchor = self.month_anchor
        return f"{anchor:%B} {anchor:%Y}".upper()

    @property
    def week_of_month(self) -> int:
        """Which week of its own month this week is, counted in seven-date blocks.

        ``1`` for the week holding the 1st, ``2`` for the week holding the 8th,
        and so on. The number is taken from ``month_anchor`` — the same day that
        names the month — so the two can never disagree.

        Counting from the Monday instead would label 30 Nov – 6 Dec as
        ``DEC 2026 · WEEK 5``, a fifth week of a month whose 1st falls inside
        that week, and would then jump back to ``WEEK 1`` the following Sunday.
        One rule for both the name and the number keeps the series monotone.
        """
        return (self.month_anchor.day - 1) // 7 + 1

    @property
    def month_span(self) -> str:
        """The month(s) this week touches, e.g. ``NOV 2026`` or ``NOV–DEC 2026``.

        A week that ends in a different month says so, because ``NOV 2026 ·
        WEEK 5`` for a week that finishes on 6 December would hide half of what
        the reader is looking at. The month named first is the one that owns the
        week, so the week number always belongs to the name in front of it.
        """
        end = self.sunday
        if end.month == self.month_anchor.month and end.year == self.month_anchor.year:
            return self.month_label
        if end.year == self.month_anchor.year:
            return f"{self.month_anchor:%b}–{end:%b} {end:%Y}".upper()
        return f"{self.month_anchor:%b %Y}–{end:%b %Y}".upper()

    @property
    def week_profile_label(self) -> str:
        """Month, week-of-month number and the straddle note, in one string.

        ``NOV 2026 · WEEK 4`` normally; ``NOV–DEC 2026 · WEEK 5`` when the week
        runs past the month's last day.
        """
        return f"{self.month_span} · WEEK {self.week_of_month}"

    @property
    def display_title(self) -> str:
        """Compact title for the card header: ``NOV 2026 · WEEK 4``."""
        return self.week_profile_label

    def days(self) -> list[date]:
        return [self.monday + timedelta(days=i) for i in range(7)]

    def contains(self, d: date) -> bool:
        return self.monday <= d <= self.sunday

    def utc_bounds(self) -> tuple[datetime, datetime]:
        """Inclusive start / exclusive end in UTC, based on WIB midnight boundaries."""
        tz = wib()
        start = datetime.combine(self.monday, time.min, tzinfo=tz).astimezone(UTC)
        end = datetime.combine(self.sunday + timedelta(days=1), time.min, tzinfo=tz).astimezone(UTC)
        return start, end


def week_from_monday(monday: date) -> Week:
    return Week(monday=monday, sunday=monday + timedelta(days=6))


def resolve_week(spec: Optional[str] = None) -> Week:
    """Resolve a ``--week`` argument.

    Accepted forms:
      None / "next"  -> the next Monday-to-Sunday period that has not started yet
      "current"      -> the week containing today (WIB)
      "YYYY-MM-DD"   -> the Monday-to-Sunday week containing that date
    """
    today = now_wib().date()

    if spec is None or str(spec).strip().lower() in {"next", ""}:
        days_until_monday = (7 - today.weekday()) % 7
        if days_until_monday == 0:  # today is Monday -> next week
            days_until_monday = 7
        return week_from_monday(today + timedelta(days=days_until_monday))

    text = str(spec).strip().lower()
    if text in {"current", "this", "now"}:
        return week_from_monday(today - timedelta(days=today.weekday()))

    try:
        anchor = date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(
            f"Unrecognised --week value {spec!r}. Use 'next', 'current' or YYYY-MM-DD."
        ) from exc
    # Snap to the Monday of that date's ISO week.
    return week_from_monday(anchor - timedelta(days=anchor.weekday()))


def date_in_wib(value: str | datetime) -> date:
    return to_wib(value).date()


def format_wib_time(value: str | datetime, with_day: bool = False) -> str:
    """'20:30' or 'THU 20:30' in WIB."""
    dt = to_wib(value)
    return f"{dt:%a} {dt:%H:%M}".upper() if with_day else f"{dt:%H:%M}"


def format_wib_date_long(value: str | datetime) -> str:
    return f"{to_wib(value):%a, %d %b %Y}".upper()
