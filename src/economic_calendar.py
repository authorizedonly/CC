"""Macroeconomic calendar collection + normalization.

Reads a resolved provider payload (live, cache, or verified snapshot) and
returns MacroEvent objects restricted to the requested WIB week.
"""

from __future__ import annotations

from typing import Any, Iterable, Optional
from datetime import datetime, timezone
import math

from .event_normalizer import MacroEvent, Provenance, classify_macro_importance
from .providers import FetchResult
from .timezone_handler import Week, zone, to_wib, utc_iso

#: Provider-native event names -> (display short name, country code).
#: Only used for *labelling*; never to invent values.
SHORT_NAMES = {
    "consumer price index": "CPI",
    "cpi": "CPI",
    "core cpi": "Core CPI",
    "consumer price index core": "Core CPI",
    "core pce": "Core PCE",
    "pce price index": "PCE",
    "personal consumption expenditures": "PCE",
    "producer price index": "PPI",
    "ppi": "PPI",
    "nonfarm payrolls": "Nonfarm Payrolls",
    "non-farm payrolls": "Nonfarm Payrolls",
    "employment situation": "Nonfarm Payrolls",
    "unemployment rate": "Unemployment",
    "adp nonfarm employment change": "ADP Nonfarm Emp.",
    "adp employment change": "ADP Nonfarm Emp.",
    "jolts job openings": "JOLTS Openings",
    "initial jobless claims": "Initial Claims",
    "continuing jobless claims": "Cont. Claims",
    "gross domestic product": "GDP",
    "gdp": "GDP",
    "ism manufacturing pmi": "ISM Mfg PMI",
    "ism services pmi": "ISM Services PMI",
    "s&p global manufacturing pmi": "Mfg PMI",
    "s&p global services pmi": "Services PMI",
    "retail sales": "Retail Sales",
    "industrial production": "Industrial Prod.",
    "fomc interest rate decision": "FOMC Decision",
    "fomc meeting minutes": "FOMC Minutes",
    "fed interest rate decision": "FOMC Decision",
    "beige book": "Fed Beige Book",
}

#: Crypto-native relevance filter: events with no plausible transmission
#: channel into rates, USD liquidity or risk appetite are dropped.
_US_HIGH_PRIORITY_TOKEN = ("cpi", "payroll", "pce", "gdp", "fomc", "unemploy",
                           "pmi", "retail sales", "ppi", "jolts", "claims",
                           "beige", "durable", "confidence", "sentiment",
                           "industrial production", "home sales", "fed interest rate", "fed monetary policy")

#: Non-US economies whose releases can move global risk appetite. Anything
#: else is excluded rather than padding the calendar.
RELEVANT_NON_US = {"Euro Area", "Germany", "United Kingdom", "Japan", "China", "Indonesia"}
NON_US_GATE = ("pmi", "interest rate", "gdp", "cpi", "inflation", "consum", "sentiment")


def _short_name(name: str) -> str:
    key = name.strip().lower()
    if key in SHORT_NAMES:
        return SHORT_NAMES[key]
    for needle, short in SHORT_NAMES.items():
        if needle in key:
            return short
    # Trim parentheticals and long suffixes, keep it readable on a card.
    cleaned = name.split("(")[0].strip()
    return cleaned if len(cleaned) <= 22 else cleaned[:21].rstrip() + "."


def _fmt_value(raw: Any, unit: str) -> Optional[str]:
    """Format a provider value without inventing precision."""
    if raw is None or raw == "" or (isinstance(raw, str) and raw.strip().lower() in {"n/a", "na", "-"}):
        return None
    if isinstance(raw, (int, float)):
        if unit == "%":
            return f"{raw:g}%"
        if unit in {"K", "M"}:
            return f"{raw:g}{unit}"
        if unit == "index":
            return f"{raw:g}"
        return f"{raw:g}"
    return str(raw)


def _is_relevant(name: str, country: str) -> bool:
    lower = name.lower()
    if country == "United States":
        return any(token in lower for token in _US_HIGH_PRIORITY_TOKEN)
    if country in RELEVANT_NON_US:
        return any(token in lower for token in NON_US_GATE)
    return False


def _from_snapshot_item(item: dict[str, Any]) -> MacroEvent:
    prov_raw = item.get("provenance", {})
    prov_raw = dict(prov_raw)
    if "missing_fields" not in prov_raw:
        prov_raw["missing_fields"] = []
    prov = Provenance(**{k: v for k, v in prov_raw.items()
                         if k in Provenance.__dataclass_fields__})
    unit = item.get("unit", "")
    return MacroEvent(
        event_name=item["event_name"],
        short_name=item.get("short_name") or _short_name(item["event_name"]),
        country=item["country"],
        country_code=item["country_code"],
        timestamp_utc=item.get("timestamp_utc"),
        date_wib=item.get("date_wib", ""),
        previous=_fmt_value(item.get("previous"), item.get("unit_raw", unit)),
        forecast=_fmt_value(item.get("forecast"), item.get("unit_raw", unit)),
        actual=_fmt_value(item.get("actual"), item.get("unit_raw", unit)),
        unit=unit,
        importance=item.get("importance") or classify_macro_importance(item["event_name"]),
        period=item.get("period"),
        provenance=prov,
        cross_check_note=item.get("cross_check_note"),
    )


def _from_finnhub_item(item: dict[str, Any]) -> Optional[MacroEvent]:
    name = item.get("event") or item.get("event_name")
    raw_country = (item.get("country") or "").strip()
    countries = {"US": ("United States", "US"), "USA": ("United States", "US"),
                 "EA": ("Euro Area", "EU"), "EU": ("Euro Area", "EU"),
                 "DE": ("Germany", "DE"), "GB": ("United Kingdom", "UK"),
                 "UK": ("United Kingdom", "UK"), "JP": ("Japan", "JP"),
                 "CN": ("China", "CN"), "ID": ("Indonesia", "ID")}
    names = {name: (name, code) for name, code in countries.values()}
    country, country_code = countries.get(raw_country.upper(), names.get(raw_country, (raw_country, raw_country.upper())))
    if not name or not _is_relevant(name, country):
        return None
    unit = item.get("unit") or ""
    stamp = item.get("time") or item.get("date")
    if not stamp:
        raise ValueError("Relevant Finnhub event is missing its release timestamp")
    # Finnhub's examples omit offsets. Preserve any explicit offset rather
    # than treating a negative one as a naive timestamp.
    parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    ts = utc_iso(parsed)
    prov = Provenance(
        source_name="Finnhub economic calendar",
        source_url="https://finnhub.io/docs/api/economic-calendar",
        data_quality="SINGLE-SOURCE",
        forecast_source="Finnhub consensus",
        previous_source="Finnhub previous",
        missing_fields=[] if item.get("estimate") is not None else ["forecast"],
    )
    return MacroEvent(
        event_name=name,
        short_name=_short_name(name),
        country=country,
        country_code=(item.get("country_code") or country_code).upper(),
        timestamp_utc=ts,
        date_wib="",
        previous=_fmt_value(item.get("prev"), unit),
        forecast=_fmt_value(item.get("estimate"), unit),
        actual=_fmt_value(item.get("actual"), unit),
        unit=unit,
        importance=(str(item.get("impact", "")).upper()
                    if str(item.get("impact", "")).upper() in {"HIGH", "MEDIUM", "LOW"}
                    else classify_macro_importance(name)),
        period=item.get("period"),
        provenance=prov,
    )


BIQUOTE_COUNTRIES = {
    "US": ("United States", "US"), "EU": ("Euro Area", "EU"),
    "DE": ("Germany", "DE"), "GB": ("United Kingdom", "UK"),
    "JP": ("Japan", "JP"), "CN": ("China", "CN"), "ID": ("Indonesia", "ID"),
}


def _biquote_relevant(item: dict[str, Any]) -> bool:
    name = item.get("name")
    country = BIQUOTE_COUNTRIES.get(item.get("countryCode"), ("", ""))[0]
    if not isinstance(name, str):
        return False
    extra_us = ("average hourly earnings", "nonfarm", "non-farm", "personal consumption expenditure")
    return _is_relevant(name, country) or (country == "United States" and any(k in name.lower() for k in extra_us))


def biquote_unplaced_count(result: FetchResult) -> int:
    """Non-exact source dates have no reliably convertible WIB date/time."""
    return sum(1 for row in result.payload.get("biquote_events", [])
               if _biquote_relevant(row) and row.get("timeMode") != "exact")


def _biquote_value(value: Any, unit: Any, multiplier: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("Invalid biquote numeric value")
    suffix = {"thousands": "K", "millions": "M", "billions": "B", "trillions": "T"}.get(multiplier, "")
    if multiplier not in (None, "none", "thousands", "millions", "billions", "trillions"):
        raise ValueError("Unknown biquote multiplier")
    unit_suffix = {"percent": "%", "usd": " USD", "currency": "", "none": "", None: ""}.get(unit)
    # Preserve unknown source units explicitly instead of inventing a conversion.
    if unit_suffix is None:
        if not isinstance(unit, str):
            raise ValueError("Invalid biquote unit")
        unit_suffix = " " + unit
    return f"{value}{suffix}{unit_suffix}"


def _from_biquote_item(item: dict[str, Any]) -> Optional[MacroEvent]:
    if not _biquote_relevant(item) or item.get("timeMode") != "exact":
        return None
    name = item["name"]
    country, country_code = BIQUOTE_COUNTRIES[item["countryCode"]]
    importance = str(item.get("importance", "")).upper()
    if importance not in {"HIGH", "MEDIUM", "LOW"}:
        raise ValueError("Invalid biquote impact")
    source_url = item.get("sourceUrl")
    if not isinstance(source_url, str) or not source_url.startswith(("https://", "http://")):
        source_url = "https://biquote.io/guides/economic-calendar-api.html"
    provider_id = item.get("id")
    if not isinstance(provider_id, str) or not provider_id:
        raise ValueError("Missing biquote event id")
    unit, multiplier = item.get("unit"), item.get("multiplier")
    return MacroEvent(
        event_name=name, short_name=name, country=country, country_code=country_code,
        timestamp_utc=utc_iso(item["time"]), date_wib="",
        previous=_biquote_value(item.get("previous"), unit, multiplier),
        forecast=_biquote_value(item.get("forecast"), unit, multiplier),
        actual=_biquote_value(item.get("actual"), unit, multiplier),
        unit=unit or "", importance=importance, period=item.get("period"),
        event_id="biquote:" + provider_id,
        provenance=Provenance(source_name="biquote economic calendar", source_url=source_url,
            data_quality="SINGLE-SOURCE", forecast_source="biquote" if item.get("forecast") is not None else None,
            previous_source="biquote" if item.get("previous") is not None else None,
            missing_fields=[f for f in ("forecast", "previous") if item.get(f) is None],
            notes="Via biquote; upstream source: " + str(item.get("source") or "not provided")),
    )


def collect_macro_events(result: FetchResult, week: Week,
                         require_time: bool = False) -> list[MacroEvent]:
    """Normalize provider rows into MacroEvents inside ``week`` (WIB)."""
    payload = result.payload
    events: list[MacroEvent] = []

    if "biquote_events" in payload:
        for item in payload["biquote_events"]:
            ev = _from_biquote_item(item)
            if ev is not None and week.contains(to_wib(ev.timestamp_utc).date()):
                events.append(ev)
    elif "events" in payload:                    # verified snapshot shape
        for item in payload["events"]:
            ev = _from_snapshot_item(item)
            if week.contains(to_wib(ev.timestamp_utc or ev.date_wib + "T00:00:00+07:00").date()):
                events.append(ev)
    elif "economicCalendar" in payload:          # finnhub shape
        for item in payload["economicCalendar"]:
            ev = _from_finnhub_item(item)
            if ev is None:
                continue
            if week.contains(to_wib(ev.timestamp_utc).date()):
                events.append(ev)
    else:
        raise ValueError(f"Unrecognised macro payload from {result.origin}")

    if require_time:
        events = [e for e in events if e.time_known]

    events.sort(key=lambda e: e.sort_key)
    return events


def group_by_day(events: Iterable[MacroEvent], week: Week) -> dict[str, list[MacroEvent]]:
    """Map ISO date -> ordered events, with all seven days always present."""
    buckets: dict[str, list[MacroEvent]] = {d.isoformat(): [] for d in week.days()}
    for ev in events:
        buckets.setdefault(ev.date_wib, []).append(ev)
    for day in buckets:
        buckets[day].sort(key=lambda e: e.sort_key)
    return dict(sorted(buckets.items()))
