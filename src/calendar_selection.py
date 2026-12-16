"""Explainable highlights for the public calendar; full data remains local.

The reference is an editorial example, not a data source or a known algorithm.
These rules intentionally favor major US releases and sizeable cliff events.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Sequence

from .alphagrowth import UnlockFeed
from .event_normalizer import MacroEvent, UnlockEvent

# Explicit headline families, not a generic substring 'cpi' that matches speech
# titles mentioning inflation. Source impact still has to be medium or high.
MACRO_HEADLINES = re.compile(
    r"\b(?:cpi|consumer price index|ppi|producer price index|pce|personal consumption expenditure|"
    r"retail sales|nonfarm|non-farm|payrolls?|unemployment rate|fomc|federal funds rate|"
    r"fed(?:eral reserve)? interest rate|fed(?:eral reserve)? monetary policy|"
    r"interest rate decision|gross domestic product|gdp)\b", re.I)
NON_RELEASE = re.compile(r"\b(?:speaks?|speech|testimony|interview|panel discussion)\b", re.I)
MIN_CIRCULATING_PCT = 1.0
MIN_UNLOCK_USD = 10_000_000


@dataclass(frozen=True)
class Highlights:
    macro: list[MacroEvent]
    unlocks: list[UnlockEvent]
    partial: UnlockFeed


def is_headline_macro(event: MacroEvent) -> bool:
    return (event.country_code.upper() in {'US', 'USA'} and event.importance in {'HIGH', 'MEDIUM'}
            and bool(MACRO_HEADLINES.search(event.event_name))
            and not NON_RELEASE.search(event.event_name))


def _size_qualifies(pct, usd) -> bool:
    return ((pct is not None and pct >= MIN_CIRCULATING_PCT)
            or (usd is not None and usd >= MIN_UNLOCK_USD))


def select_highlights(macro: Sequence[MacroEvent], unlocks: Sequence[UnlockEvent],
                      partial: UnlockFeed) -> Highlights:
    featured_macro = [e for e in macro if is_headline_macro(e)]
    featured_unlocks = [u for u in unlocks if u.unlock_type == 'CLIFF'
                        and _size_qualifies(u.pct_circulating, u.usd_value)]
    featured_partial = [e for e in partial.events if e['kind'] == 'cliff'
                        and _size_qualifies(e['pct_circulating'], e['value_usd'])]
    return Highlights(featured_macro, featured_unlocks, replace(partial, events=featured_partial))
