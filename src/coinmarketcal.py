"""CoinMarketCal Free event search, kept separate from complete unlock data.

The Free API offers title search, not structured unlocks or category filtering.
Results are leads only; never infer amounts, event type, or exact WIB dates.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from urllib.parse import urlencode, urlsplit

from .config import Config
from .providers import ProviderError, _http_json, _week_bounds_from_label

API = "https://api.coinmarketcal.com/v2/events"
LIMIT = 10  # refuse incomplete pagination rather than silently claim a full result


@dataclass
class EventSearch:
    attempted: bool = False
    ok: bool = False
    note: str = ""
    events: list[dict] = field(default_factory=list)


def fetch_unlock_mentions(cfg: Config, week_label: str) -> EventSearch:
    token = cfg.secret("providers.coinmarketcal_key_env")
    if not token:
        return EventSearch(attempted=bool(cfg.get("providers.coinmarketcal_key_env")),
                           note="CoinMarketCal API key is not configured.")
    start, end = _week_bounds_from_label(week_label)
    params = {"from": start.isoformat(), "to": end.isoformat(),
              "keyword": "unlock", "limit": 100, "sortBy": "date_asc"}
    seen_cursors: set[str] = set()
    seen_events: set[str] = set()
    events: list[dict] = []
    try:
        for _ in range(LIMIT):
            payload = _http_json(API + "?" + urlencode(params),
                                 headers={"x-api-key": token, "Accept": "application/json"},
                                 timeout=int(cfg.get("providers.http_timeout_seconds", 20)))
            if not isinstance(payload, dict) or not isinstance(payload.get("data"), list) or not isinstance(payload.get("meta"), dict) or "cursor" not in payload["meta"]:
                return EventSearch(True, False, "CoinMarketCal returned an unrecognized response.")
            for row in payload["data"]:
                if not isinstance(row, dict):
                    return EventSearch(True, False, "CoinMarketCal returned an unrecognized response.")
                title, date, url, event_id = (row.get("title"), row.get("displayedDate"), row.get("url"), row.get("id"))
                if not all(isinstance(x, str) and x.strip() for x in (title, date, url, event_id)):
                    return EventSearch(True, False, "CoinMarketCal returned an incomplete event.")
                if "unlock" not in title.lower():
                    continue  # search may match an unavailable description instead
                parsed = urlsplit(url)
                if (parsed.scheme != "https" or parsed.netloc.lower() != "coinmarketcal.com"
                        or not re.fullmatch(r"/event/[A-Za-z0-9_-]{1,200}", parsed.path)
                        or parsed.query or parsed.fragment):
                    return EventSearch(True, False, "CoinMarketCal returned an invalid event link.")
                if event_id not in seen_events:
                    seen_events.add(event_id)
                    coins = row.get("coins", [])
                    if not isinstance(coins, list):
                        return EventSearch(True, False, "CoinMarketCal returned invalid coin data.")
                    symbols = [coin["symbol"].upper() for coin in coins
                               if isinstance(coin, dict) and isinstance(coin.get("symbol"), str)
                               and coin["symbol"].strip()]
                    events.append({"title": title, "displayed_date": date, "url": url,
                                   "symbols": symbols})
            cursor = payload["meta"]["cursor"]
            if cursor is None or cursor == "":
                return EventSearch(True, True, "CoinMarketCal Free title search; partial coverage.", events)
            if not isinstance(cursor, str) or cursor in seen_cursors:
                return EventSearch(True, False, "CoinMarketCal pagination was invalid.")
            seen_cursors.add(cursor)
            params["cursor"] = cursor
    except ProviderError as exc:
        if exc.category == "http" and isinstance(exc.status, int):
            return EventSearch(True, False, f"CoinMarketCal returned HTTP {exc.status}; check access and provider status.")
        if exc.category == "invalid_json":
            return EventSearch(True, False, "CoinMarketCal returned invalid JSON.")
        return EventSearch(True, False, "CoinMarketCal request failed due to a network or timeout error.")
    except (OSError, TimeoutError, ValueError):
        return EventSearch(True, False, "CoinMarketCal request failed or returned invalid data.")
    return EventSearch(True, False, "CoinMarketCal pagination exceeded the safety limit.")


def _plain(value: str) -> str:
    # Third-party event titles are untrusted. Avoid mentions, formatting and long lines.
    value = " ".join(value.split())[:180]
    value = value.replace("@", "@\u200b")
    return re.sub(r"([\\`*_{}\[\]()<>|~])", r"\\\1", value)


def format_mentions(result: EventSearch) -> str:
    if not result.attempted:
        return ""
    if result.ok and not result.events:
        return ("**COINMARKETCAL · POSSIBLE UNLOCK EVENTS**\n"
                "No matching titles in this partial search; this does not mean there are no unlocks.")
    lines = ["**COINMARKETCAL · POSSIBLE UNLOCK EVENTS**",
             "Partial title search for the requested week · top 100 coins · up to 7 days · 24h delay. "
             "Dates are as displayed by the source, not confirmed WIB dates."]
    if not result.ok:
        lines.append(f"• Search unavailable: {result.note}")
    else:
        last = None
        for event in result.events:
            date = _plain(event["displayed_date"])
            if date != last:
                lines.extend(["", f"**{date}**"])
                last = date
            # Bracket-free link avoids event-title Markdown injection. Do not publish pingable mentions.
            symbols = ", ".join(_plain(symbol) for symbol in event.get("symbols", []))
            prefix = f"{symbols} · " if symbols else ""
            lines.append(f"• {prefix}{_plain(event['title'])} — {event['url']}")
    return "\n".join(lines)
