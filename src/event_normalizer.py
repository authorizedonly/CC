"""Normalized event schema + builders.

Two distinct schemas are kept deliberately separate:
  * MacroEvent  – economic releases
  * UnlockEvent – token unlocks / vesting releases

They share a small provenance/verification mixin instead of being forced into
one misleading "event" shape. Both serialise to plain JSON for the cache and
for the source manifest.
"""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Literal, Optional

from .timezone_handler import now_wib, to_utc, to_wib, utc_iso, wib_iso

Importance = Literal["HIGH", "MEDIUM", "LOW"]
Category = Literal["MACRO", "CRYPTO_NATIVE"]
UnlockType = Literal["CLIFF", "LINEAR", "OTHER"]

#: Data-quality labels required by the brief.
QUALITY_LABELS = (
    "VERIFIED",
    "CROSS-CHECKED",
    "SINGLE-SOURCE",
    "UNVERIFIED",
    "DATA_UNAVAILABLE",
)


def _event_id(*parts: str) -> str:
    raw = "|".join(p for p in parts if p).lower()
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def _fmt_num(value: float, unit: str) -> str:
    """Human-readable number formatting used for amounts/values."""
    if unit in {"%", "index", "usd_bn", "usd_mn"}:
        return f"{value:,.2f}".rstrip("0").rstrip(".") + ("" if unit == "index" else unit)
    if abs(value) >= 1_000_000_000:
        return f"{value / 1_000_000_000:,.2f}B"
    if abs(value) >= 1_000_000:
        return f"{value / 1_000_000:,.1f}M"
    if abs(value) >= 1_000:
        return f"{value:,.3f}K"
    return f"{value:,.4f}".rstrip("0").rstrip(".")


@dataclass
class Provenance:
    """Everything needed to trace a value back to where it came from."""

    source_name: str
    source_url: str
    retrieved_at: str = field(default_factory=lambda: wib_iso(now_wib()))
    verified_at: str = field(default_factory=lambda: wib_iso(now_wib()))
    data_quality: str = "SINGLE-SOURCE"
    forecast_source: Optional[str] = None
    previous_source: Optional[str] = None
    discrepancy: Optional[str] = None
    missing_fields: list[str] = field(default_factory=list)
    notes: Optional[str] = None

    def __post_init__(self) -> None:
        if self.data_quality not in QUALITY_LABELS:
            raise ValueError(f"Unknown data_quality {self.data_quality!r}")


@dataclass
class MacroEvent:
    """A single macroeconomic release."""

    event_name: str
    short_name: str
    country: str
    country_code: str
    #: UTC timestamp of the release. None => official date known, time not confirmed.
    timestamp_utc: Optional[str]
    #: WIB calendar date. Always present, even when the time is unknown.
    date_wib: str
    previous: Optional[str] = None
    forecast: Optional[str] = None
    actual: Optional[str] = None
    unit: str = ""
    importance: Importance = "MEDIUM"
    category: Category = "MACRO"
    period: Optional[str] = None
    provenance: Provenance = field(
        default_factory=lambda: Provenance(source_name="unknown", source_url="")
    )
    event_id: str = ""
    status: str = "UPCOMING"
    cross_check_note: Optional[str] = None

    def __post_init__(self) -> None:
        if not self.event_id:
            self.event_id = _event_id(
                "macro", self.event_name, self.country_code, self.timestamp_utc or self.date_wib
            )
        if self.timestamp_utc:
            # Normalise to canonical UTC form (validates parseability).
            self.timestamp_utc = utc_iso(self.timestamp_utc)
            self.date_wib = to_wib(self.timestamp_utc).date().isoformat()
        if self.importance not in {"HIGH", "MEDIUM", "LOW"}:
            raise ValueError(f"Bad importance {self.importance!r}")

    # -- derived ---------------------------------------------------------
    @property
    def time_wib(self) -> str:
        """'20:30' in WIB, or 'TBA' when the time is not confirmed."""
        if not self.timestamp_utc:
            return "TBA"
        return f"{to_wib(self.timestamp_utc):%H:%M}"

    @property
    def time_known(self) -> bool:
        return bool(self.timestamp_utc)

    @property
    def sort_key(self) -> tuple:
        # Timed events first (chronological), then TBA events, then by importance.
        rank = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}[self.importance]
        return (0 if self.timestamp_utc else 1, self.timestamp_utc or "99", rank, self.short_name)

    def schedule_line(self) -> str:
        """Compact one-line form for the text schedule."""
        if not self.time_known:
            stamp = "TIME TBA"
        else:
            stamp = self.time_wib
        prev = self.previous if self.previous not in (None, "") else "N/A"
        est = self.forecast if self.forecast not in (None, "") else "N/A"
        return f"▪ [{stamp}] {self.short_name} │ Prev {prev} → Est {est}"

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "MacroEvent":
        d = dict(d)
        prov = Provenance(**d.pop("provenance"))
        return cls(provenance=prov, **d)


@dataclass
class UnlockEvent:
    """A scheduled token unlock / vesting release."""

    token_symbol: str
    project_name: str
    unlock_date_wib: str
    unlock_timestamp_utc: Optional[str] = None
    unlock_amount: Optional[float] = None
    unlock_amount_display: Optional[str] = None
    usd_value: Optional[float] = None
    price_usd: Optional[float] = None
    circulating_supply: Optional[float] = None
    total_supply: Optional[float] = None
    pct_circulating: Optional[float] = None
    pct_total: Optional[float] = None
    unlock_type: UnlockType = "CLIFF"
    recipient: Optional[str] = None
    daily_volume_usd: Optional[float] = None
    #: 'HIGH' / 'MODERATE' / 'LOW' supply-impact classification (see token_unlocks.py)
    supply_impact: Optional[str] = None
    supply_impact_reason: Optional[str] = None
    provenance: Provenance = field(
        default_factory=lambda: Provenance(source_name="unknown", source_url="")
    )
    event_id: str = ""

    def __post_init__(self) -> None:
        if not self.event_id:
            self.event_id = _event_id(
                "unlock", self.token_symbol, self.unlock_timestamp_utc or self.unlock_date_wib
            )
        if self.unlock_timestamp_utc:
            self.unlock_timestamp_utc = utc_iso(self.unlock_timestamp_utc)
            self.unlock_date_wib = to_wib(self.unlock_timestamp_utc).date().isoformat()
        if self.unlock_type not in {"CLIFF", "LINEAR", "OTHER"}:
            raise ValueError(f"Bad unlock_type {self.unlock_type!r}")

    # -- derived ---------------------------------------------------------
    @property
    def time_wib(self) -> str:
        if not self.unlock_timestamp_utc:
            return "TBA"
        return f"{to_wib(self.unlock_timestamp_utc):%H:%M}"

    @property
    def pct_label(self) -> str:
        """Percentage of *circulating* supply, the denominator used for the calendar."""
        if self.pct_circulating is not None:
            return f"{self.pct_circulating:.2f}% of Circ. Supply"
        if self.pct_total is not None:
            return f"{self.pct_total:.2f}% of Total Supply"
        return "Supply % N/A"

    @property
    def usd_display(self) -> str:
        if self.usd_value is None:
            return "N/A"
        if self.usd_value >= 1e9:
            return f"${self.usd_value / 1e9:.2f}B"
        if self.usd_value >= 1e6:
            return f"${self.usd_value / 1e6:.2f}M"
        return f"${self.usd_value / 1e3:.1f}K"

    @property
    def amount_display(self) -> str:
        if self.unlock_amount_display:
            return self.unlock_amount_display
        if self.unlock_amount is None:
            return "N/A"
        return _fmt_num(self.unlock_amount, "")

    def schedule_line(self) -> str:
        pct = (
            f"{self.pct_circulating:.2f}% circ. supply"
            if self.pct_circulating is not None
            else ("supply % N/A" if self.pct_total is None else f"{self.pct_total:.2f}% total supply")
        )
        stamp = "" if self.time_wib == "TBA" else f" ({self.time_wib})"
        return f"▪ [UNLOCK] {self.token_symbol}{stamp} — {pct}"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "UnlockEvent":
        d = dict(d)
        prov = Provenance(**d.pop("provenance"))
        return cls(provenance=prov, **d)


Event = MacroEvent | UnlockEvent


# ---------------------------------------------------------------------------
# Percentage math — the single place these formulas are implemented.
# ---------------------------------------------------------------------------

def compute_unlock_percentages(
    unlock_amount: Optional[float],
    circulating_supply: Optional[float],
    total_supply: Optional[float],
) -> tuple[Optional[float], Optional[float]]:
    """Return (pct_of_circulating, pct_of_total).

    Missing denominators yield None, never 0.0 — a zero would read as "no
    dilution", which is a different claim from "unknown".
    """
    pct_circ = pct_total = None
    if unlock_amount and circulating_supply and circulating_supply > 0:
        pct_circ = unlock_amount / circulating_supply * 100.0
    if unlock_amount and total_supply and total_supply > 0:
        pct_total = unlock_amount / total_supply * 100.0
    return pct_circ, pct_total


def classify_macro_importance(event_name: str) -> Importance:
    """Map an event to a market-relevance tier.

    This is OUR classification (impact on crypto risk appetite, rates, USD
    liquidity), deliberately not a copy of a provider's impact label.
    """
    name = event_name.lower()
    high = (
        "cpi", "consumer price", "core pce", "pce price", "personal consumption",
        "nonfarm payroll", "non-farm payroll", "unemployment rate", "fomc",
        "interest rate decision", "gdp", "beige book", "fed chair", "powell",
        "ecb interest", "boj", "monetary policy", "retail sales", "adp",
    )
    medium = (
        "ppi", "producer price", "jolts", "jobless claims", "ism", "pmi",
        "durable goods", "consumer confidence", "consumer sentiment",
        "industrial production", "average hourly", "trade balance",
        "new home sales", "existing home sales", "housing",
    )
    low = ("speech", "testimony", "auction", "holiday", "beige", "survey")
    if any(k in name for k in high):
        return "HIGH"
    if any(k in name for k in medium):
        return "MEDIUM"
    if any(k in name for k in low):
        return "LOW"
    return "MEDIUM"


def hours_until(event: MacroEvent | UnlockEvent, reference: Optional[datetime] = None) -> Optional[float]:
    ts = getattr(event, "timestamp_utc", None) or getattr(event, "unlock_timestamp_utc", None)
    if not ts:
        return None
    ref = reference or now_wib()
    delta = to_utc(ts) - to_utc(ref)
    return delta.total_seconds() / 3600.0
