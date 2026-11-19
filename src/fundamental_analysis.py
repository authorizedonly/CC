"""Fundamental interpretation engine.

This module is deliberately deterministic. It is *not* a language model call:
the brief forbids inventing forecasts or predictive claims, and a rules engine
is auditable, reproducible, and free. Every sentence it emits is derived from
the structured fields of one specific event, which is what keeps the
commentary from collapsing into repeated boilerplate.

Interpretation is kept separate from source data:
  * bias          -> derived label (BULLISH/BEARISH/NEUTRAL/VOLATILITY RISK/CONDITIONAL)
  * confidence    -> data quality + forecast availability, never a fake probability
  * mechanism     -> the transmission channel, named explicitly
  * scenarios     -> conditional above / in-line / below framework
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .event_normalizer import MacroEvent, UnlockEvent

# ---------------------------------------------------------------------------
# Vocabulary
# ---------------------------------------------------------------------------

BIAS_BULLISH = "BULLISH BTC"
BIAS_BEARISH = "BEARISH BTC"
BIAS_NEUTRAL = "NEUTRAL"
BIAS_VOL = "VOLATILITY RISK"
BIAS_CONDITIONAL = "CONDITIONAL"

CONF_HIGH = "HIGH CONFIDENCE"
CONF_MODERATE = "MODERATE CONFIDENCE"
CONF_LOW = "LOW CONFIDENCE"


# ---------------------------------------------------------------------------
# Event taxonomies
# ---------------------------------------------------------------------------

INFLATION_KEYS = ("cpi", "pce", "ppi", "producer price", "consumer price", "inflation")
EMPLOYMENT_KEYS = ("payroll", "unemploy", "adp", "jolts", "claims", "employment")
ACTIVITY_KEYS = ("gdp", "pmi", "retail sales", "industrial production", "durable goods")
POLICY_KEYS = ("fomc", "interest rate", "minutes", "beige book", "fed chair", "speech")
HOUSING_KEYS = ("home sales", "housing", "residential")
SENTIMENT_KEYS = ("confidence", "sentiment")

#: Per-event mechanism notes. Keyed by a lowercase substring of the event name.
#: These state the transmission channel, not a price direction.
MECHANISM_NOTES: dict[str, str] = {
    "core pce": (
        "Core PCE is the Federal Reserve's preferred inflation gauge, so it feeds "
        "directly into the rate path rather than acting as a general growth signal."
    ),
    "pce": (
        "PCE lands alongside personal income and spending, and is watched because it "
        "is the Fed's target measure rather than a market proxy for inflation."
    ),
    "cpi": (
        "CPI moves front-end Treasury yields through the rate-expectations channel, "
        "which is the dominant macro driver of BTC beta in rate-sensitive regimes."
    ),
    "ppi": (
        "PPI is an upstream signal: it matters when pipeline pressure contradicts a "
        "benign CPI print, because that gap feeds into margin and rate expectations."
    ),
    "nonfarm payrolls": (
        "Payrolls transmit through the unemployment rate and average hourly earnings, "
        "not the headline alone, which is why a strong print with rising unemployment "
        "often produces an ambiguous reaction."
    ),
    "jolts": (
        "JOLTS measures labour demand with a one-month lag; its value is in confirming "
        "or contradicting the direction of the claims data."
    ),
    "claims": (
        "Weekly claims are the highest-frequency labour-market series, so they set the "
        "tone for the following week's payroll positioning rather than a durable trend."
    ),
    "gdp": (
        "A second GDP estimate mostly matters through revisions to the growth mix: an "
        "upward revision driven by inventories is not the same signal as one driven by "
        "final demand."
    ),
    "pmi": (
        "PMI transmits through the 50 expansion line and through its price and "
        "employment sub-components, which carry more information than the headline."
    ),
    "beige book": (
        "The Beige Book is qualitative, so it shifts narrative around regional labour "
        "demand and pricing power ahead of the December FOMC rather than printing a "
        "numberable surprise."
    ),
    "durable goods": (
        "Headline durable goods are distorted by aircraft orders; the non-defence "
        "capital goods ex-aircraft series is what carries through to investment "
        "expectations and yields."
    ),
    "new home sales": (
        "New home sales are a small, noisy, revision-prone series, so the market "
        "usually treats them as context rather than a catalyst."
    ),
    "consumer confidence": (
        "Confidence surveys lead consumption with mixed reliability; the expectations "
        "sub-index has been the more informative component than the headline."
    ),
    "consumer sentiment": (
        "Sentiment is mostly an inflation-expectations proxy, and its political "
        "polarisation limits how much signal it carries for positioning."
    ),
}

#: Scenario text blocks, specialised per class.
SCENARIO_BLOCKS = {
    "INFLATION": (
        "Below consensus: reduces the expected rate path, typically softer DXY and "
        "yields, generally supportive for BTC.",
        "In line: positioning and the surrounding growth data dominate, so expect a "
        "muted initial move.",
        "Above consensus: revives policy-hold expectations, pressuring duration and "
        "risk assets; this is the bearish BTC path, though an overshoot driven by a "
        "single volatile component is discounted faster than a broad-based one.",
    ),
    "EMPLOYMENT": (
        "Above consensus (strong labour): cuts get pushed out, USD and front-end yields "
        "firm, and BTC usually faces headwind pressure.",
        "In line: the unemployment rate and revisions override the headline for "
        "positioning.",
        "Below consensus (weak labour): raises easing expectations, which is supportive "
        "unless the weakness is severe enough to read as recession risk — in that case "
        "BTC historically trades with risk assets, not against them.",
    ),
    "ACTIVITY": (
        "Above consensus: supports growth expectations and typically lifts yields; "
        "whether BTC benefits depends on whether the move is read as reacceleration or "
        "as a delay to easing.",
        "In line: sub-components and prior revisions matter more than the headline.",
        "Below consensus: softer growth lowers yields and can support the rate-cut "
        "story, but sustained deterioration eventually turns this into a risk-off "
        "transmission instead.",
    ),
    "POLICY": (
        "Hawkish content: pushes real yields and USD higher, compressing the liquidity "
        "premium that BTC has historically traded on.",
        "Neutral content: the calendar's other releases take over as the driver.",
        "Dovish content: improves liquidity expectations; this is usually the cleanest "
        "tailwind channel for crypto risk appetite.",
    ),
    "HOUSING": (
        "Stronger than expected: reinforces the growth narrative and supports yields.",
        "In line: minimal effect on crypto.",
        "Weaker than expected: a marginal easing signal, usually absorbed within the "
        "hour.",
    ),
    "SENTIMENT": (
        "Above consensus: mildly risk-positive, though low signal for rates.",
        "In line: no meaningful effect.",
        "Below consensus: adds to growth-doubt, which helps easing expectations but "
        "can weigh on risk appetite if the drop is abrupt.",
    ),
}


def classify_event(event: MacroEvent) -> str:
    name = event.event_name.lower()
    if any(k in name for k in POLICY_KEYS):
        return "POLICY"
    if any(k in name for k in INFLATION_KEYS):
        return "INFLATION"
    if any(k in name for k in EMPLOYMENT_KEYS):
        return "EMPLOYMENT"
    if any(k in name for k in ACTIVITY_KEYS):
        return "ACTIVITY"
    if any(k in name for k in HOUSING_KEYS):
        return "HOUSING"
    if any(k in name for k in SENTIMENT_KEYS):
        return "SENTIMENT"
    return "ACTIVITY"


def _numeric(text: Optional[str]) -> Optional[float]:
    """Pull a float out of '3.1%' / '200K' / '7.11M'. Returns None if impossible."""
    if not text:
        return None
    cleaned = str(text).strip().replace("%", "").replace(",", "")
    mult = 1.0
    if cleaned and cleaned[-1] in "KMB" and cleaned[:-1].replace(".", "").replace("-", "").isdigit():
        mult = {"K": 1e3, "M": 1e6, "B": 1e9}[cleaned[-1]]
        cleaned = cleaned[:-1]
    try:
        return float(cleaned) * mult
    except ValueError:
        return None


def _confidence(event: MacroEvent) -> str:
    quality = event.provenance.data_quality
    if quality in {"VERIFIED", "CROSS-CHECKED"} and event.forecast:
        return CONF_HIGH
    if quality == "SINGLE-SOURCE" and event.forecast:
        return CONF_MODERATE
    if quality in {"VERIFIED", "CROSS-CHECKED", "SINGLE-SOURCE"}:
        return CONF_MODERATE if event.previous else CONF_LOW
    return CONF_LOW


def _change_phrase(event: MacroEvent) -> str:
    """Describe forecast vs previous without asserting a direction we don't have."""
    prev, est = _numeric(event.previous), _numeric(event.forecast)
    if prev is None and est is None:
        return "Neither a previous print nor a consensus figure is published for this release."
    if est is None:
        return (f"No consensus was published, so the only anchor is the previous reading of "
                f"{event.previous}; treat the reaction as surprise-driven.")
    if prev is None:
        return f"Consensus sits at {event.forecast} with no comparable prior print loaded."
    if est == prev:
        return (f"Consensus of {event.forecast} is unchanged from the previous {event.previous}, "
                f"so the market expects little change and the risk sits in the deviation.")
    direction = "higher" if est > prev else "lower"
    pct = abs(est - prev) / abs(prev) * 100 if prev else None
    magnitude = f" ({pct:.1f}% {direction} on the prior print)" if pct and pct < 1000 else ""
    return (f"Consensus of {event.forecast} is {direction} than the previous {event.previous}"
            f"{magnitude}, which means the market has already positioned for a "
            f"{'firmer' if direction == 'higher' else 'softer'} outcome.")


def _mechanism(event: MacroEvent, klass: str) -> str:
    name = event.event_name.lower()
    for needle, note in MECHANISM_NOTES.items():
        if needle in name:
            return note
    fallback = {
        "INFLATION": "Inflation data transmit through rate expectations and the real-yield channel.",
        "EMPLOYMENT": "Labour data transmit through wage pressure and the expected policy path.",
        "ACTIVITY": "Activity data transmit through the growth-versus-rates trade-off.",
        "POLICY": "Policy communication transmits through the expected liquidity path.",
        "HOUSING": "Housing data transmit weakly, mainly through rate sensitivity.",
        "SENTIMENT": "Survey data transmit weakly, mostly through the inflation-expectations component.",
    }
    return fallback.get(klass, "The transmission channel is indirect.")


def _bias(event: MacroEvent, klass: str) -> tuple[str, str]:
    """Return (bias_label, one-line justification tied to this event's own numbers)."""
    prev, est = _numeric(event.previous), _numeric(event.forecast)
    name_l = event.event_name.lower()
    missing_forecast = event.forecast is None

    if "beige book" in name_l:
        return BIAS_VOL, "Qualitative release: no consensus to beat, so the risk is narrative repricing, not a surprise print."
    if missing_forecast:
        return (BIAS_CONDITIONAL,
                "No published consensus means direction cannot be framed in advance; treat the print as a pure surprise event.")
    if prev is None or est is None:
        return (BIAS_CONDITIONAL,
                "Insufficient comparable values to frame a directional expectation.")

    rising = est > prev
    if klass == "INFLATION":
        if rising:
            return (BIAS_VOL,
                    "Consensus already embeds a firmer inflation print, so an in-line result is priced while an overshoot is the live risk.")
        return (BIAS_NEUTRAL,
                "Consensus embeds cooling inflation, which is already the friendly path for risk assets; the upside surprise is the risk.")
    if klass == "EMPLOYMENT":
        if rising:
            return (BIAS_BEARISH,
                    "A firmer labour consensus leans against near-term easing, the less supportive path for BTC.")
        return (BIAS_NEUTRAL,
                "A softer labour consensus is consistent with easing expectations, though weak prints can flip into growth fear.")
    if klass == "ACTIVITY":
        return (BIAS_CONDITIONAL,
                "Growth data cut both ways: strength supports yields, weakness supports easing but can turn into risk-off.")
    if klass == "POLICY":
        return (BIAS_VOL,
                "Policy content is the main re-pricing risk for the week rather than a directional trade on a single number.")
    if klass == "HOUSING":
        return (BIAS_NEUTRAL, "Low macro weight; unlikely to move crypto on its own.")
    if klass == "SENTIMENT":
        return (BIAS_NEUTRAL, "Modest risk-sentiment read with limited direct effect on the rate path.")
    return (BIAS_CONDITIONAL, "Insufficient classification to frame a directional expectation.")


@dataclass
class MacroAnalysis:
    event: MacroEvent
    klass: str
    bias: str
    confidence: str
    headline: str
    body: str
    scenarios: list[str] = field(default_factory=list)

    def to_text_block(self) -> str:
        lines = [self.headline, f"Bias: {self.bias} — {self.confidence}"]
        lines.append(self.body)
        if self.scenarios:
            lines.append("Scenarios — " + " ".join(self.scenarios))
        return "\n".join(lines)

    def to_dict(self) -> dict:
        return {
            "event_id": self.event.event_id,
            "event": self.event.event_name,
            "short_name": self.event.short_name,
            "class": self.klass,
            "importance": self.event.importance,
            "time_wib": self.event.time_wib,
            "date_wib": self.event.date_wib,
            "bias": self.bias,
            "confidence": self.confidence,
            "headline": self.headline,
            "body": self.body,
            "scenarios": self.scenarios,
        }


def analyze_macro_event(event: MacroEvent, include_scenarios: bool = True) -> MacroAnalysis:
    klass = classify_event(event)
    bias, justification = _bias(event, klass)

    if event.forecast is None and event.previous is None:
        headline = f"{event.event_name} — No numeric consensus"
    elif event.forecast is None:
        headline = f"{event.event_name} — Forecast N/A (Prev {event.previous})"
    else:
        headline = f"{event.event_name} — Forecast {event.forecast}"

    sentences = [_change_phrase(event), _mechanism(event, klass), justification]
    body = " ".join(s.strip() for s in sentences if s)

    scenarios: list[str] = []
    if include_scenarios and event.importance == "HIGH" and klass in SCENARIO_BLOCKS:
        scenarios = list(SCENARIO_BLOCKS[klass])

    return MacroAnalysis(event=event, klass=klass, bias=bias,
                         confidence=_confidence(event), headline=headline,
                         body=body, scenarios=scenarios)


# ---------------------------------------------------------------------------
# Token unlock analysis
# ---------------------------------------------------------------------------

IMPACT_TEXT = {
    "HIGH": ("Potential high supply overhang",
             "meaningful relative to both circulating supply and the token's own traded liquidity"),
    "MODERATE": ("Moderate supply increase",
                 "large enough to require absorption but not extreme relative to float"),
    "LOW": ("Low supply impact",
            "small relative to float or spread over a linear schedule"),
    "DATA_UNAVAILABLE": ("Supply impact not computable",
                         "the provider does not publish a consistent circulating-supply denominator"),
}


@dataclass
class UnlockAnalysis:
    unlock: UnlockEvent
    bias: str
    confidence: str
    headline: str
    body: str

    def to_text_block(self) -> str:
        return f"{self.headline}\nBias: {self.bias} — {self.confidence}\n{self.body}"

    def to_dict(self) -> dict:
        u = self.unlock
        return {
            "event_id": u.event_id,
            "token": u.token_symbol,
            "project": u.project_name,
            "date_wib": u.unlock_date_wib,
            "time_wib": u.time_wib,
            "unlock_amount": u.unlock_amount,
            "usd_value": u.usd_value,
            "pct_circulating": u.pct_circulating,
            "pct_total": u.pct_total,
            "unlock_type": u.unlock_type,
            "recipient": u.recipient,
            "supply_impact": u.supply_impact,
            "supply_impact_reason": u.supply_impact_reason,
            "bias": self.bias,
            "confidence": self.confidence,
            "headline": self.headline,
            "body": self.body,
        }


def _usd(value: float) -> str:
    if value >= 1e9:
        return f"${value/1e9:.2f}B"
    if value >= 1e6:
        return f"${value/1e6:.2f}M"
    return f"${value/1e3:.1f}K"


def analyze_unlock_event(unlock: UnlockEvent) -> UnlockAnalysis:
    u = unlock
    impact = u.supply_impact or "DATA_UNAVAILABLE"
    label, qualifier = IMPACT_TEXT.get(impact, IMPACT_TEXT["DATA_UNAVAILABLE"])

    if u.pct_circulating is not None:
        headline = (f"[UNLOCK] {u.token_symbol} Token Unlock — "
                    f"{u.pct_circulating:.2f}% of Circulating Supply")
    elif u.pct_total is not None:
        headline = (f"[UNLOCK] {u.token_symbol} Token Unlock — "
                    f"{u.pct_total:.2f}% of Total Supply")
    else:
        headline = f"[UNLOCK] {u.token_symbol} Token Unlock — Supply % N/A"

    if impact == "HIGH":
        bias = f"BEARISH — Individual Token"
        conf = CONF_HIGH if u.pct_circulating and u.daily_volume_usd else CONF_MODERATE
    elif impact == "MODERATE":
        bias = "CAUTIOUS — Individual Token"
        conf = CONF_MODERATE
    elif impact == "LOW":
        bias = "NEUTRAL — Individual Token"
        conf = CONF_MODERATE
    else:
        bias = "UNCERTAIN — Individual Token"
        conf = CONF_LOW

    parts: list[str] = []
    parts.append(f"{label}: the tranche adds {u.amount_display} {u.token_symbol}"
                 f"{' (~' + u.usd_display + ')' if u.usd_value else ''}, {qualifier}.")
    if u.supply_impact_reason:
        parts.append(u.supply_impact_reason)
    if u.daily_volume_usd and u.usd_value:
        ratio = u.usd_value / u.daily_volume_usd
        vol_display = _usd(u.daily_volume_usd)
        if ratio >= 1:
            parts.append(f"Against roughly {vol_display} of daily traded value, absorbing the "
                         f"release at current liquidity would take more than a single session.")
        else:
            parts.append(f"Against roughly {vol_display} of daily traded value, the tranche is "
                         f"small enough that liquidity alone does not force a distressed reaction.")
    if u.recipient:
        parts.append(f"Recipients are {u.recipient.lower()}; whether they distribute or hold "
                     f"is the swing factor, and the schedule alone does not prove selling.")
    parts.append("Impact is token-specific and should not be generalised to BTC.")

    return UnlockAnalysis(unlock=u, bias=bias, confidence=conf,
                          headline=headline, body=" ".join(p.strip() for p in parts if p))


# ---------------------------------------------------------------------------
# Weekly outlook
# ---------------------------------------------------------------------------

@dataclass
class WeeklyOutlook:
    week_label: str
    macro_environment: str
    supply_events: str
    btc_bias: str
    btc_upside: list[str]
    btc_downside: list[str]
    volatility_windows: list[str]
    invalidation: list[str]
    risk_regime: str
    risk_reason: str
    caveat: str

    def to_markdown(self, week_display: str) -> str:
        def bullets(items: list[str]) -> str:
            return "\n".join(f"  - {i}" for i in items) if items else "  - None identified"

        return f"""# MAINFRAME | WEEKLY MARKET OUTLOOK
**Week:** {week_display}
**Timezone:** WIB (UTC+7)
**Reporting period:** {self.week_label}

## A. Macro Environment
{self.macro_environment}

## B. Cryptocurrency Supply Events
{self.supply_events}

## C. Bitcoin Outlook
**Weekly fundamental bias:** {self.btc_bias}

**Primary upside catalysts**
{bullets(self.btc_upside)}

**Primary downside catalysts**
{bullets(self.btc_downside)}

**Important volatility windows**
{bullets(self.volatility_windows)}

**What would invalidate this bias**
{bullets(self.invalidation)}

## D. Overall Risk Environment
**Classification:** {self.risk_regime}

{self.risk_reason}

---

*{self.caveat}*
"""


def build_weekly_outlook(week, macro_analyses: list[MacroAnalysis],
                         unlock_analyses: list[UnlockAnalysis],
                         macro_events: list[MacroEvent],
                         unlock_events: list[UnlockEvent]) -> WeeklyOutlook:
    from .timezone_handler import format_wib_time

    def day_name(iso: str) -> str:
        from datetime import date
        return date.fromisoformat(iso).strftime("%a %d %b").upper()

    highs = [a for a in macro_analyses if a.event.importance == "HIGH"]
    low_conf = [a for a in macro_analyses if a.confidence == CONF_LOW]
    no_consensus = [a for a in macro_analyses if a.event.forecast is None]

    # ---- A. macro ------------------------------------------------------
    inflation = [a for a in macro_analyses if a.klass == "INFLATION"]
    employment = [a for a in macro_analyses if a.klass == "EMPLOYMENT"]
    activity = [a for a in macro_analyses if a.klass == "ACTIVITY"]
    policy = [a for a in macro_analyses if a.klass == "POLICY"]

    macro_bits: list[str] = []
    if highs:
        listed = "; ".join(f"{a.event.short_name} ({a.event.time_wib} WIB, {day_name(a.event.date_wib)})"
                           for a in highs)
        macro_bits.append(f"The week's macro weight sits in {len(highs)} high-relevance release(s): {listed}.")
    else:
        macro_bits.append("No high-relevance macro releases fall inside this reporting week.")

    if inflation:
        macro_bits.append(
            f"Inflation coverage is {', '.join(a.event.short_name for a in inflation)}, covering both the "
            f"headline and core PCE measures. The binding question is whether core services inflation keeps "
            f"the Fed on hold rather than whether the headline falls.")
    if employment:
        macro_bits.append(
            f"Labour data ({', '.join(a.event.short_name for a in employment)}) arrives in a holiday-shortened "
            f"week, so positioning is thin and the reaction function is more about the December FOMC than "
            f"about the print itself.")
    if activity:
        macro_bits.append(
            f"Activity releases ({', '.join(a.event.short_name for a in activity)}) frame the growth side of "
            f"the trade-off; revisions to the GDP mix carry more information than the second-estimate headline.")
    if policy:
        macro_bits.append(
            "Policy communication is qualitative this week (no rate decision), so it influences the narrative "
            "around the 8-9 December FOMC rather than the level of rates.")
    if no_consensus:
        macro_bits.append(
            f"{len(no_consensus)} of the week's {len(macro_analyses)} releases have no published consensus "
            f"({', '.join(a.event.short_name for a in no_consensus)}), so they are treated as surprise-driven "
            f"and are not used to anchor the weekly bias.")
    macro_bits.append(
        "USD and front-end Treasury yields remain the operative transmission channel into crypto; a "
        "rate-expectations shift matters more for BTC than the raw growth numbers.")

    # ---- B. supply -----------------------------------------------------
    supply_bits: list[str] = []
    total_usd = sum(u.usd_value or 0 for u in unlock_events)
    if unlock_events:
        supply_bits.append(
            f"{len(unlock_events)} scheduled unlock event(s) land in the week, worth roughly "
            f"${total_usd/1e6:.1f}m at retrieval-date marks.")
        by_value = sorted([u for u in unlock_events if u.usd_value],
                          key=lambda u: u.usd_value or 0, reverse=True)[:3]
        if by_value:
            supply_bits.append(
                "Largest by USD value: " + "; ".join(
                    f"{u.token_symbol} {u.usd_display} on {day_name(u.unlock_date_wib)}" for u in by_value) + ".")
        by_pct = sorted([u for u in unlock_events if u.pct_circulating is not None],
                        key=lambda u: u.pct_circulating or 0, reverse=True)[:3]
        if by_pct:
            supply_bits.append(
                "Largest by relative dilution: " + "; ".join(
                    f"{u.token_symbol} at {u.pct_circulating:.2f}% of circulating supply"
                    for u in by_pct) + ".")
        high = [u for u in unlock_events if u.supply_impact == "HIGH"]
        if high:
            supply_bits.append(
                f"{', '.join(u.token_symbol for u in high)} carry the highest supply-overhang "
                f"classification. That is a dilution risk for those tokens specifically, not evidence "
                f"of broad-market selling.")
    else:
        supply_bits.append("No material token unlock falls inside this reporting week.")
    supply_bits.append(
        "Unlock schedules increase potential supply; they do not prove recipients sell. Treat them as "
        "token-level risk, not as a BTC-level signal.")

    # ---- C. BTC --------------------------------------------------------
    bearish = [a for a in macro_analyses if a.bias == BIAS_BEARISH]
    vol = [a for a in macro_analyses if a.bias == BIAS_VOL]
    bullish_q = [a for a in macro_analyses if a.bias == BIAS_BULLISH]
    conditional = [a for a in macro_analyses if a.bias == BIAS_CONDITIONAL]

    if len(bearish) > len(bullish_q) and vol:
        btc_bias = "NEUTRAL-TO-CAUTIOUS — event risk skews to volatility rather than direction"
    elif vol:
        btc_bias = "NEUTRAL WITH ELEVATED VOLATILITY — no clean directional edge from the calendar"
    else:
        btc_bias = "NEUTRAL — no dominant macro catalyst identified in this week"

    upside: list[str] = []
    downside: list[str] = []
    windows: list[str] = []

    for a in macro_analyses:
        if a.klass == "INFLATION":
            ref = f" than the {a.event.forecast} consensus" if a.event.forecast else ""
            use = (f" on {day_name(a.event.date_wib)}"
                   if a.event.date_wib else "")
            upside.append(f"A cooler-than-expected {a.event.short_name} print{use}{ref} — "
                          f"lowers the expected policy path.")
            downside.append(f"A hotter-than-expected {a.event.short_name} print{use}{ref} — "
                            f"revives hold/hike expectations.")
        if a.klass == "EMPLOYMENT" and a.event.forecast:
            downside.append(f"A firmer {a.event.short_name} outcome than {a.event.forecast} — delays easing.")
            upside.append(f"A softer {a.event.short_name} outcome than {a.event.forecast} — supports easing "
                          f"expectations, unless the miss is large enough to read as recession.")
        if a.klass == "POLICY":
            upside.append(f"Dovish tone in the {a.event.short_name} on {day_name(a.event.date_wib)} — "
                          f"improves the liquidity narrative.")
            downside.append(f"Hawkish tone in the {a.event.short_name} — pushes real yields and USD higher.")
    if not upside:
        upside.append("No calendar-driven upside catalyst identified; flows and positioning dominate.")
    if not downside:
        downside.append("No calendar-driven downside catalyst identified; flows and positioning dominate.")

    for a in macro_analyses:
        if a.event.importance == "HIGH":
            when = (f"{day_name(a.event.date_wib)} {a.event.time_wib} WIB"
                    if a.event.time_known else f"{day_name(a.event.date_wib)} (time TBA)")
            windows.append(f"{a.event.short_name} — {when}")

    invalidation: list[str] = []
    if bearish or vol:
        invalidation.append("A clear downside inflation surprise combined with softening claims would flip the "
                            "cautionary framing toward an easing-led risk bid.")
    invalidation.append("A macro-driven repricing of the December FOMC path supersedes everything in this "
                        "calendar-based view.")
    invalidation.append("Large, sustained spot ETF flows or an idiosyncratic crypto event can dominate the "
                        "macro calendar entirely for a full session.")
    if no_consensus:
        invalidation.append(f"{len(no_consensus)} release(s) carry no publishable consensus, so their outcome "
                            f"is unmodelled and can invalidate the weekly narrative in a single print.")

    # ---- D. risk regime ------------------------------------------------
    if any(u.supply_impact == "HIGH" for u in unlock_events) and (vol or bearish):
        regime = "MIXED / NEUTRAL — tilted defensive into event risk"
        reason = ("Macro event risk and a high-overhang token unlock land in the same holiday-shortened week, "
                  "which compresses liquidity and amplifies single-print reactions. Neither the macro nor the "
                  "supply side provides a clean one-directional signal, so the honest classification is mixed.")
    elif vol:
        regime = "MIXED / NEUTRAL"
        reason = ("Policy-adjacent releases dominate without a published consensus to beat, which produces "
                  "two-sided volatility rather than a trend.")
    else:
        regime = "NEUTRAL"
        reason = "No dominant macro or supply catalyst points consistently in one direction this week."

    caveat = ("Fundamental bias is not a trading signal. This calendar does not produce price targets, and "
              "macro-calendar analysis alone cannot reliably predict BTC price. Confidence labels reflect data "
              "completeness, not probability.")

    return WeeklyOutlook(
        week_label=week.label,
        macro_environment=" ".join(macro_bits),
        supply_events=" ".join(supply_bits),
        btc_bias=btc_bias,
        btc_upside=upside,
        btc_downside=downside,
        volatility_windows=windows,
        invalidation=invalidation,
        risk_regime=regime,
        risk_reason=reason,
        caveat=caveat,
    )
