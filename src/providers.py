"""HTTP provider layer.

Every provider is *optional*. Resolution order for each dataset:

    1. Live HTTP API   (only if a key is configured AND the host is reachable)
    2. Local JSON cache (fresh within cache_ttl_hours)
    3. Exact-week verified snapshot shipped with the repo (data/verified/*.json)

Step 3 exists because the brief requires output that is real and traceable in
an environment where no economic-calendar API key has been supplied yet. A
snapshot is clearly labelled as such in the manifest — it is never passed off
as a live fetch.

Finnhub's economic calendar requires an entitled API key. The old unlock
adapter did not match DefiLlama's documented Pro response and is disabled;
no undocumented endpoint is substituted.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from urllib.parse import urlencode
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from .config import REPO_ROOT, Config
from .timezone_handler import to_utc, utc_iso

VERIFIED_DIR = REPO_ROOT / "data" / "verified"


@dataclass
class FetchResult:
    payload: dict[str, Any]
    origin: str          # "http:<provider>" | "cache" | "snapshot"
    note: str = ""
    is_live: bool = False
    available: bool = True


class ProviderError(RuntimeError):
    """Safe provider failure category. Never retain a URL or response body."""

    def __init__(self, category: str, status: int | None = None):
        super().__init__(category)
        self.category = category
        self.status = status


def _http_json(url: str, headers: dict[str, str] | None = None, timeout: int = 20) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "MAINFRAME-CryptoCalendar/1.0",
                                               **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise ProviderError("http", exc.code) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProviderError("network") from exc
    except (ValueError, UnicodeError) as exc:
        raise ProviderError("invalid_json") from exc


def host_reachable(url: str, timeout: int = 6) -> bool:
    """Cheap HEAD/GET probe so we fail fast instead of hanging on blocked egress."""
    try:
        req = urllib.request.Request(url, method="GET",
                                     headers={"User-Agent": "MAINFRAME-CryptoCalendar/1.0"})
        with urllib.request.urlopen(req, timeout=timeout):
            return True
    except urllib.error.HTTPError:
        return True          # reachable, just not 200
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Macro provider: Finnhub economic calendar
# ---------------------------------------------------------------------------

FINNHUB_URL = ("https://finnhub.io/api/v1/calendar/economic"
               "?from={frm}&to={to}&token={token}")


def fetch_macro_finnhub(cfg: Config, start: datetime, end: datetime) -> FetchResult:
    def unavailable(note: str) -> FetchResult:
        return FetchResult(payload={}, origin="unavailable", note=note, available=False)

    token = cfg.secret("providers.finnhub_key_env")
    if not token:
        return unavailable("Finnhub API key is not configured in this run.")
    url = FINNHUB_URL.format(frm=start.date().isoformat(), to=end.date().isoformat(), token=token)
    try:
        payload = _http_json(url, timeout=int(cfg.get("providers.http_timeout_seconds", 20)))
    except ProviderError as exc:
        if exc.category == "http" and isinstance(exc.status, int):
            return unavailable(f"Finnhub returned HTTP {exc.status}; check access and provider status.")
        if exc.category == "invalid_json":
            return unavailable("Finnhub returned invalid JSON.")
        return unavailable("Finnhub request failed due to a network or timeout error.")
    except (OSError, TimeoutError):
        return unavailable("Finnhub request failed due to a network or timeout error.")
    return FetchResult(payload=payload, origin="http:finnhub",
                       note="Live Finnhub economic calendar", is_live=True)


# ---------------------------------------------------------------------------
# Macro provider: biquote economic calendar (public keyless REST)
# ---------------------------------------------------------------------------

BIQUOTE_URL = "https://biquote.io/api/calendar"
BIQUOTE_COUNTRIES = "US,EU,DE,GB,JP,CN,ID"
BIQUOTE_LIMIT = 500


def fetch_macro_biquote(cfg: Config, start: datetime, end: datetime) -> FetchResult:
    """Fetch each WIB day separately; reject truncated or ambiguous responses."""
    def unavailable(note: str) -> FetchResult:
        return FetchResult({}, "unavailable", note=note, available=False)

    rows: list[dict] = []
    seen: dict[str, dict] = {}
    current = start
    try:
        while current <= end:
            day_end = min(current + timedelta(days=1) - timedelta(microseconds=1), end)
            params = {"from": current.isoformat(), "to": day_end.isoformat(),
                      "countries": BIQUOTE_COUNTRIES, "limit": BIQUOTE_LIMIT}
            data = _http_json(BIQUOTE_URL + "?" + urlencode(params),
                              headers={"Accept": "application/json"},
                              timeout=int(cfg.get("providers.http_timeout_seconds", 20)))
            if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
                return unavailable("biquote returned an unrecognized calendar response.")
            if len(data) >= BIQUOTE_LIMIT:
                return unavailable("biquote calendar hit the daily response limit; coverage is incomplete.")
            for row in data:
                if not all(isinstance(row.get(k), str) and row[k].strip()
                           for k in ("id", "name", "countryCode", "time", "importance", "timeMode")):
                    return unavailable("biquote returned an incomplete calendar event.")
                stamp = to_utc(row["time"])
                if not current <= stamp <= day_end:
                    return unavailable("biquote returned an event outside the requested window.")
                if row["timeMode"] not in {"exact", "date", "notime", "tentative"}:
                    return unavailable("biquote returned an unknown event time mode.")
                if row["id"] in seen:
                    if row != seen[row["id"]]:
                        return unavailable("biquote returned conflicting event identifiers.")
                    continue
                seen[row["id"]] = row
                rows.append(row)
            current = day_end + timedelta(microseconds=1)
    except ProviderError as exc:
        if exc.category == "http" and isinstance(exc.status, int):
            return unavailable(f"biquote returned HTTP {exc.status}; check provider status.")
        if exc.category == "invalid_json":
            return unavailable("biquote returned invalid JSON.")
        return unavailable("biquote request failed due to a network or timeout error.")
    except (ValueError, TypeError, OSError, TimeoutError, OverflowError):
        return unavailable("biquote returned invalid data or the request failed.")
    if not rows:
        return unavailable("biquote returned no events for the requested week; coverage cannot be confirmed.")
    return FetchResult({"biquote_events": rows}, "http:biquote", is_live=True,
                       note="Live biquote economic calendar; availability and coverage are not guaranteed.")


# ---------------------------------------------------------------------------
# Unlock provider
# ---------------------------------------------------------------------------
# DefiLlama documents emissions as a Pro API returning an array, not the
# {"unlocks": [...]} shape consumed by our snapshot adapter. Do not call the
# old undocumented free endpoint or cache that response as if it were usable.
# See https://github.com/DefiLlama/api-docs/blob/main/llms-pro.txt

def fetch_unlocks_defillama(cfg: Config) -> Optional[FetchResult]:
    return None


# ---------------------------------------------------------------------------
# Cache + snapshot resolution
# ---------------------------------------------------------------------------

def _snapshot_candidates(kind: str, week_label: str) -> list[Path]:
    # Another week's snapshot cannot establish this week's coverage.
    exact = VERIFIED_DIR / f"{kind}_snapshot_{week_label}.json"
    return [exact] if exact.exists() else []


def _valid_shape(kind: str, payload: Any) -> bool:
    if not isinstance(payload, dict):
        return False
    keys = ("events", "economicCalendar", "biquote_events") if kind == "macro" else ("unlocks",)
    return any(isinstance(payload.get(key), list) and
               all(isinstance(row, dict) for row in payload[key]) for key in keys)


def _cache_path(cfg: Config, kind: str, week_label: str) -> Path:
    return cfg.path_for("data") / "cache" / f"{kind}_{week_label}.json"


def _cache_is_fresh(path: Path, ttl_hours: float) -> bool:
    if not path.exists():
        return False
    age = datetime.now(timezone.utc) - datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
    return age < timedelta(hours=ttl_hours)


def _read_json(path: Path) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def resolve_dataset(cfg: Config, kind: str, week_label: str,
                    allow_live: bool = True,
                    bypass_cache: bool = False) -> FetchResult:
    """Resolve macro or unlock data through http -> cache -> snapshot.

    `allow_live` and `bypass_cache` are deliberately independent:
      * allow_live=False  -> never touch the network (offline/CI-safe reads)
      * bypass_cache=True -> skip the local cache and re-fetch live

    Conflating them was a bug: --refresh-data used to disable the live fetch
    instead of forcing it, so "refresh" quietly guaranteed stale data.
    """
    ttl = float(cfg.get("providers.cache_ttl_hours", 12))
    cache_file = _cache_path(cfg, kind, week_label)

    failure_note = "Live fetching was not attempted."
    if allow_live:
        live: Optional[FetchResult] = None
        if kind == "macro":
            start, end = _week_bounds_from_label(week_label)
            mode = cfg.get("providers.macro", "auto")
            if mode == "biquote":
                live = fetch_macro_biquote(cfg, start, end)
            elif mode in {"auto", "finnhub"}:
                live = fetch_macro_finnhub(cfg, start, end)
        elif kind == "unlocks":
            mode = cfg.get("providers.unlocks", "auto")
            if mode in {"auto", "defillama"}:
                live = fetch_unlocks_defillama(cfg)
                if live is None:
                    failure_note = "No supported live unlock adapter is configured."
        if live and not live.available:
            failure_note = live.note or "Live provider unavailable."
        elif live and not _valid_shape(kind, live.payload):
            failure_note = "Live provider returned an unrecognized response."
        elif live is None and kind == "macro":
            failure_note = "No live macro provider was available."
        if live and live.available and _valid_shape(kind, live.payload):
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(json.dumps(live.payload, indent=2), encoding="utf-8")
            return live

    if not bypass_cache and _cache_is_fresh(cache_file, ttl):
        try:
            cached = _read_json(cache_file)
        except (ValueError, OSError):
            cached = None
        if _valid_shape(kind, cached):
            return FetchResult(payload=cached, origin="cache",
                               note=f"Local cache (fresh < {ttl:g}h)", is_live=False)

    candidates = _snapshot_candidates(kind, week_label)
    if candidates:
        path = candidates[0]
        try:
            payload = _read_json(path)
        except (ValueError, OSError):
            payload = None
        if _valid_shape(kind, payload):
            return FetchResult(payload=payload, origin="snapshot",
                               note=f"Verified snapshot {path.name}", is_live=False)

    empty = {"events" if kind == "macro" else "unlocks": []}
    return FetchResult(payload=empty, origin="unavailable", available=False,
                       note=f"{failure_note} No usable fresh cache or exact-week snapshot.")


def _week_bounds_from_label(week_label: str) -> tuple[datetime, datetime]:
    start_s, _, end_s = week_label.partition("_to_")
    from .timezone_handler import wib
    # The API takes inclusive UTC calendar dates. WIB Monday starts on Sunday
    # UTC; request both boundary dates, then filter exactly after normalization.
    start = datetime.fromisoformat(start_s).replace(tzinfo=wib()).astimezone(timezone.utc)
    end = (datetime.fromisoformat(end_s).replace(tzinfo=wib()) + timedelta(days=1) -
           timedelta(microseconds=1)).astimezone(timezone.utc)
    return start, end


def write_live_cache(cfg: Config, kind: str, week_label: str, payload: dict) -> Path:
    path = _cache_path(cfg, kind, week_label)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def provider_status_report(cfg: Config) -> list[dict]:
    """Human-readable status of every configured provider (no secrets echoed)."""
    return [
        {
            "dataset": "macro",
            "preferred": cfg.get("providers.macro", "auto"),
            "finnhub_key_configured": bool(cfg.secret("providers.finnhub_key_env")),
            "tradingeconomics_key_configured": bool(cfg.secret("providers.tradingeconomics_key_env")),
        },
        {
            "dataset": "unlocks",
            "preferred": cfg.get("providers.unlocks", "auto"),
            "live_adapter_configured": False,
            "note": "DefiLlama emissions is a Pro API and is not yet adapted; use an exact-week verified snapshot.",
        },
    ]


def utc_bounds_iso(week) -> tuple[str, str]:
    start, end = week.utc_bounds()
    return utc_iso(start), utc_iso(end)


def parse_provider_time(value: str, source_zone: str) -> str:
    """Convert a provider-local timestamp into canonical UTC ISO."""
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        from .timezone_handler import zone
        dt = dt.replace(tzinfo=zone(source_zone))
    return utc_iso(to_utc(dt))
