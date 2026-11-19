"""Token unlock collection, percentage math, and supply-impact classification.

Two hard rules enforced here:

1. Percentages always use an explicitly-stated denominator. If the provider
   gives "% of total supply" we keep that label; we never silently relabel it
   as "% of circulating supply".
2. An unlock is not automatically bearish. The classifier weighs size against
   liquidity (24h volume) and recipient type, and returns a reason string that
   the analysis layer must echo — so every label is auditable.
"""

from __future__ import annotations

from typing import Any, Iterable, Optional

from .event_normalizer import (
    Provenance,
    UnlockEvent,
    compute_unlock_percentages,
)
from .providers import FetchResult
from .timezone_handler import Week, to_wib

#: Recipient groups historically more likely to distribute than ecosystem funds.
INSIDER_KEYWORDS = ("team", "investor", "contributor", "advisor", "insider",
                    "private", "foundation treasury", "category labs treasury")
ECOSYSTEM_KEYWORDS = ("ecosystem", "community", "growth", "reward", "airdrop",
                      "staking", "public sale", "liquidity")

#: Thresholds for the supply-overhang label (percent of circulating supply).
PCT_HIGH = 5.0
PCT_MODERATE = 1.0

#: Unlock value relative to daily traded volume.
LIQUIDITY_HIGH = 5.0    # unlock worth >5x a day's volume
LIQUIDITY_MODERATE = 1.0


def classify_supply_impact(
    pct_circulating: Optional[float],
    usd_value: Optional[float],
    daily_volume_usd: Optional[float],
    recipient: Optional[str],
    unlock_type: str = "CLIFF",
) -> tuple[str, str]:
    """Return (LOW|MODERATE|HIGH, reason). Deterministic and explainable."""
    if pct_circulating is None:
        return "DATA_UNAVAILABLE", (
            "Circulating-supply denominator not published by the provider, so the "
            "relative supply increase cannot be computed."
        )

    reasons: list[str] = []
    score = 0

    # 1) Size of the relative supply increase.
    if pct_circulating >= PCT_HIGH:
        score += 2
        reasons.append(f"releases {pct_circulating:.1f}% of circulating supply in one event")
    elif pct_circulating >= PCT_MODERATE:
        score += 1
        reasons.append(f"releases {pct_circulating:.2f}% of circulating supply")

    # 2) Size relative to the token's own liquidity.
    if usd_value is not None and daily_volume_usd:
        ratio = usd_value / daily_volume_usd
        if ratio >= LIQUIDITY_HIGH:
            score += 2
            reasons.append(f"value equals {ratio:.1f}x 24h volume, so absorption needs several sessions")
        elif ratio >= LIQUIDITY_MODERATE:
            score += 1
            reasons.append(f"value is {ratio:.1f}x 24h volume")
        else:
            reasons.append(f"value is only {ratio:.2f}x 24h volume")

    # 3) Recipient profile.
    recipient_l = (recipient or "").lower()
    if any(k in recipient_l for k in INSIDER_KEYWORDS):
        score += 1
        reasons.append("recipients are insiders (team/investors/treasury)")
    elif any(k in recipient_l for k in ECOSYSTEM_KEYWORDS):
        score -= 1
        reasons.append("recipients are ecosystem/community allocations, which are less likely to be sold immediately")

    if unlock_type == "LINEAR":
        reasons.append("linear vesting spreads the release over time")
        score -= 1

    if score >= 4:
        label = "HIGH"
    elif score >= 2:
        label = "MODERATE"
    else:
        label = "LOW"

    return label, "; ".join(reasons).capitalize() + "."


def _build_unlock(item: dict[str, Any]) -> UnlockEvent:
    prov_raw = dict(item.get("provenance", {}))
    prov_raw.setdefault("missing_fields", [])
    prov = Provenance(**{k: v for k, v in prov_raw.items()
                         if k in Provenance.__dataclass_fields__})
    pct_circ, pct_total = compute_unlock_percentages(
        item.get("unlock_amount"), item.get("circulating_supply"), item.get("total_supply")
    )
    ev = UnlockEvent(
        token_symbol=item["token_symbol"],
        project_name=item.get("project_name") or item["token_symbol"],
        unlock_date_wib=item.get("unlock_date_wib", ""),
        unlock_timestamp_utc=item.get("unlock_timestamp_utc"),
        unlock_amount=item.get("unlock_amount"),
        unlock_amount_display=item.get("unlock_amount_display"),
        usd_value=item.get("usd_value"),
        price_usd=item.get("price_usd"),
        circulating_supply=item.get("circulating_supply"),
        total_supply=item.get("total_supply"),
        pct_circulating=pct_circ,
        pct_total=pct_total,
        unlock_type=item.get("unlock_type", "CLIFF"),
        recipient=item.get("recipient"),
        daily_volume_usd=item.get("daily_volume_usd"),
        provenance=prov,
    )
    impact, reason = classify_supply_impact(
        ev.pct_circulating, ev.usd_value, ev.daily_volume_usd, ev.recipient, ev.unlock_type
    )
    ev.supply_impact = impact
    ev.supply_impact_reason = reason
    return ev


def collect_unlocks(result: FetchResult, week: Week) -> list[UnlockEvent]:
    payload = result.payload
    if "unlocks" not in payload:
        raise ValueError(f"Unrecognised unlock payload from {result.origin}")
    events: list[UnlockEvent] = []
    for item in payload["unlocks"]:
        ev = _build_unlock(item)
        stamp = ev.unlock_timestamp_utc or f"{ev.unlock_date_wib}T00:00:00+07:00"
        if week.contains(to_wib(stamp).date()):
            events.append(ev)
    events.sort(key=lambda u: (u.unlock_timestamp_utc or "99", -(
        u.pct_circulating if u.pct_circulating is not None else (u.pct_total or 0))))
    return events


def group_by_day(events: Iterable[UnlockEvent], week: Week) -> dict[str, list[UnlockEvent]]:
    buckets: dict[str, list[UnlockEvent]] = {d.isoformat(): [] for d in week.days()}
    for ev in events:
        buckets.setdefault(ev.unlock_date_wib, []).append(ev)
    return dict(sorted(buckets.items()))


def total_unlock_usd(events: Iterable[UnlockEvent]) -> float:
    return sum(e.usd_value or 0.0 for e in events)


def largest_unlocks(events: Iterable[UnlockEvent], n: int = 3) -> list[UnlockEvent]:
    return sorted(events, key=lambda e: e.usd_value or 0.0, reverse=True)[:n]


def highest_relative_dilution(events: Iterable[UnlockEvent], n: int = 3) -> list[UnlockEvent]:
    return sorted(
        [e for e in events if e.pct_circulating is not None],
        key=lambda e: e.pct_circulating or 0.0,
        reverse=True,
    )[:n]
