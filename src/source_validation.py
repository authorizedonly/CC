"""Source provenance, confidence scoring, and the source manifest.

Design rule: every value that reaches the calendar must be traceable to a
(source_name, source_url, retrieval time). This module is the only place that
decides what a data-quality label means, so labels stay consistent.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Iterable, Sequence

from .event_normalizer import QUALITY_LABELS, MacroEvent, UnlockEvent
from .timezone_handler import now_wib, wib_iso

#: Higher-is-better ordering used to roll per-field provenance up to an event score.
_QUALITY_RANK = {
    "VERIFIED": 4,
    "CROSS-CHECKED": 3,
    "SINGLE-SOURCE": 2,
    "UNVERIFIED": 1,
    "DATA_UNAVAILABLE": 0,
}

_QUALITY_MEANING = {
    "VERIFIED": "Fixed date/value confirmed against the originating official publisher.",
    "CROSS-CHECKED": "Two independent providers agree on the field.",
    "SINGLE-SOURCE": "One reputable provider only; no independent confirmation obtained.",
    "UNVERIFIED": "Retrieved but not reconciled; must not be presented as confirmed.",
    "DATA_UNAVAILABLE": "Field genuinely not published at retrieval time.",
}


def quality_meaning(label: str) -> str:
    return _QUALITY_MEANING.get(label, "Unknown label")


def roll_up_quality(labels: Sequence[str]) -> str:
    """An event is only as strong as its weakest present field."""
    present = [l for l in labels if l in _QUALITY_RANK]
    if not present:
        return "DATA_UNAVAILABLE"
    return min(present, key=lambda l: _QUALITY_RANK[l])


def missing_fields_for_macro(event: MacroEvent) -> list[str]:
    missing = list(event.provenance.missing_fields)
    for field_name in ("previous", "forecast", "actual"):
        value = getattr(event, field_name)
        if value in (None, "") and field_name not in missing:
            # 'actual' is legitimately empty before release; only flag the others.
            if field_name != "actual":
                missing.append(field_name)
    if not event.time_known:
        missing.append("timestamp_utc")
    return sorted(set(missing))


def missing_fields_for_unlock(unlock: UnlockEvent) -> list[str]:
    missing = list(unlock.provenance.missing_fields)
    checks = {
        "usd_value": unlock.usd_value,
        "circulating_supply": unlock.circulating_supply,
        "unlock_amount": unlock.unlock_amount,
        "total_supply": unlock.total_supply,
    }
    for field_name, value in checks.items():
        if value is None and field_name not in missing:
            missing.append(field_name)
    if unlock.pct_circulating is None and "pct_circulating" not in missing:
        missing.append("pct_circulating")
    return sorted(set(missing))


def validate_events(
    macro_events: Iterable[MacroEvent], unlock_events: Iterable[UnlockEvent]
) -> list[dict]:
    """Structural validation. Returns a list of findings; empty means clean."""
    findings: list[dict] = []

    for ev in macro_events:
        if not ev.provenance.source_url:
            findings.append({"severity": "error", "event_id": ev.event_id,
                             "message": f"{ev.short_name}: missing source_url"})
        if ev.provenance.data_quality not in QUALITY_LABELS:
            findings.append({"severity": "error", "event_id": ev.event_id,
                             "message": f"{ev.short_name}: invalid data_quality"})
        if ev.forecast is not None and ev.previous is not None and ev.forecast == ev.actual:
            findings.append({"severity": "warn", "event_id": ev.event_id,
                             "message": f"{ev.short_name}: forecast equals actual"})
        if not ev.date_wib:
            findings.append({"severity": "error", "event_id": ev.event_id,
                             "message": f"{ev.short_name}: no WIB date"})

    for un in unlock_events:
        if not un.provenance.source_url:
            findings.append({"severity": "error", "event_id": un.event_id,
                             "message": f"{un.token_symbol}: missing source_url"})
        if un.pct_circulating is not None and un.pct_circulating > 100:
            findings.append({
                "severity": "warn", "event_id": un.event_id,
                "message": (f"{un.token_symbol}: unlock is {un.pct_circulating:.2f}% of "
                            "circulating supply (>100%). Verify the denominator before publishing."),
            })
        if un.unlock_amount and un.circulating_supply:
            recomputed = un.unlock_amount / un.circulating_supply * 100
            if un.pct_circulating is not None and abs(recomputed - un.pct_circulating) > 0.05:
                findings.append({"severity": "error", "event_id": un.event_id,
                                 "message": f"{un.token_symbol}: pct_circulating inconsistent with amount/supply"})
    return findings


def build_source_manifest(
    macro_events: Iterable[MacroEvent],
    unlock_events: Iterable[UnlockEvent],
    week_label: str,
    snapshot_notes: dict | None = None,
) -> dict:
    """One row per (event, source) with the fields that source supplied."""
    rows: list[dict] = []
    retrieval = wib_iso(now_wib())

    for ev in macro_events:
        prov = ev.provenance
        fields = ["event_name", "timestamp_utc", "previous"]
        if ev.forecast is not None:
            fields.append("forecast")
        if ev.actual is not None:
            fields.append("actual")
        rows.append({
            "event_id": ev.event_id,
            "kind": "MACRO",
            "event": ev.event_name,
            "country": ev.country,
            "source_name": prov.source_name,
            "source_url": prov.source_url,
            "fields_obtained": fields,
            "forecast_source": prov.forecast_source,
            "previous_source": prov.previous_source,
            "retrieved_at_wib": prov.retrieved_at,
            "verified_at_wib": prov.verified_at,
            "data_quality": prov.data_quality,
            "reliability_note": quality_meaning(prov.data_quality),
            "discrepancy": prov.discrepancy,
            "missing_fields": missing_fields_for_macro(ev),
        })

    for un in unlock_events:
        prov = un.provenance
        fields = ["token_symbol", "unlock_timestamp_utc", "unlock_amount"]
        for name, value in (("usd_value", un.usd_value),
                            ("circulating_supply", un.circulating_supply),
                            ("total_supply", un.total_supply),
                            ("pct_circulating", un.pct_circulating)):
            if value is not None:
                fields.append(name)
        rows.append({
            "event_id": un.event_id,
            "kind": "UNLOCK",
            "event": f"{un.token_symbol} — {un.project_name}",
            "source_name": prov.source_name,
            "source_url": prov.source_url,
            "fields_obtained": fields,
            "forecast_source": prov.forecast_source,
            "previous_source": prov.previous_source,
            "retrieved_at_wib": prov.retrieved_at,
            "verified_at_wib": prov.verified_at,
            "data_quality": prov.data_quality,
            "reliability_note": quality_meaning(prov.data_quality),
            "discrepancy": prov.discrepancy,
            "missing_fields": missing_fields_for_unlock(un),
        })

    distinct_sources = sorted({r["source_name"] for r in rows})
    return {
        "manifest_version": 1,
        "brand": "MAINFRAME",
        "reporting_week": week_label,
        "generated_at_wib": retrieval,
        "timezone": "Asia/Jakarta (WIB, UTC+7)",
        "quality_labels": {label: quality_meaning(label) for label in QUALITY_LABELS},
        "source_count": len(distinct_sources),
        "sources": distinct_sources,
        "records": rows,
        "snapshot_notes": snapshot_notes or {},
        "policy": [
            "Forecast values are consensus figures from the cited provider, never this system's estimates.",
            "A missing forecast is recorded as null and displayed as 'Est. N/A'.",
            "Token unlock percentages use circulating supply unless the row says otherwise.",
            "Provider disagreements are retained in 'discrepancy' rather than averaged away.",
        ],
    }


def write_json(path: Path, payload) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False, sort_keys=False)
        fh.write("\n")
    return path


def dataclass_rows(items) -> list[dict]:
    return [asdict(i) for i in items]
