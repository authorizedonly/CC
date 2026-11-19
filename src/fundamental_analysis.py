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

#: Kept as names so callers/tests import cleanly, but the values are now
#: descriptive tiers, not directional calls.
BIAS_BULLISH = "AMPLIFIER — if it prints below consensus"
BIAS_BEARISH = "AMPLIFIER — if it prints above consensus"
BIAS_NEUTRAL = "ROUTINE"
BIAS_VOL = "HIGH VARIANCE"
BIAS_CONDITIONAL = "CONDITIONAL — no consensus"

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
        "Below consensus: the expected policy path moves lower; the input is front-end yields.",
        "In line: positioning and the surrounding growth data dominate the session.",
        "Above consensus: the expected policy path moves higher; an overshoot driven by "
        "one volatile component is discounted faster than a broad-based one.",
    ),
    "EMPLOYMENT": (
        "Above consensus: the expected policy path shifts later; input is front-end yields and USD.",
        "In line: the unemployment rate and revisions override the headline.",
        "Below consensus: the expected policy path shifts earlier, unless the miss is "
        "large enough to be read as recession risk — in which case the growth channel "
        "dominates the rates channel.",
    ),
    "ACTIVITY": (
        "Above consensus: read as growth reacceleration, the input is the front end "
        "of the curve.",
        "In line: sub-components and prior revisions carry more than the headline.",
        "Below consensus: read as slowing growth, the input is the expected policy "
        "path rather than the activity level itself.",
    ),
    "POLICY": (
        "Hawkish content: the input is real yields and the USD.",
        "Neutral content: other releases in the week become the driver.",
        "Dovish content: the input is the expected liquidity path.",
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


def _impact(event: MacroEvent, klass: str) -> tuple[str, str]:
    """Return (impact label, one-line factual justification).

    The label describes how much the release can move rate expectations, not
    which way. Nothing here states a market direction.
    """
    prev, est = _numeric(event.previous), _numeric(event.forecast)
    name_l = event.event_name.lower()

    if "beige book" in name_l:
        return (BIAS_VOL, "qualitative release · no numeric consensus exists")
    if event.forecast is None:
        return (BIAS_CONDITIONAL,
                f"no consensus · prior {event.previous} is the only reference"
                if event.previous else "no consensus · no prior reading either")
    if prev is None or est is None:
        return (BIAS_CONDITIONAL, f"consensus {event.forecast} · prior not comparable")
    # Express the expectation gap as a ratio where the units are plain numbers.
    gap = ""
    if prev not in (None, 0) and est is not None:
        try:
            ratio = est / prev - 1
            if abs(ratio) >= 0.0005:
                gap = f" · consensus {ratio * 100:+.1f}% vs prior"
        except ZeroDivisionError:  # pragma: no cover - defensive
            gap = ""
    if klass in ("INFLATION", "EMPLOYMENT") and event.importance == "HIGH":
        return (BIAS_VOL,
                f"high-relevance · consensus {event.forecast} vs prior {event.previous}{gap}")
    if klass == "POLICY":
        return (BIAS_VOL, "policy content re-prices the expected path without a data surprise")
    return (BIAS_NEUTRAL,
            f"consensus {event.forecast} vs prior {event.previous}{gap}")


@dataclass
class MacroAnalysis:
    event: MacroEvent
    klass: str
    impact: str
    confidence: str
    headline: str
    body: str
    scenarios: list[str] = field(default_factory=list)

    @property
    def bias(self) -> str:
        """Backwards-compatible alias; the field is now `impact`."""
        return self.impact

    def to_text_block(self) -> str:
        lines = [self.headline, f"Impact: {self.impact} — {self.confidence}"]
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
            "impact": self.impact,
            "confidence": self.confidence,
            "headline": self.headline,
            "body": self.body,
            "scenarios": self.scenarios,
        }


_KNOWN = frozenset({
    "US Core PCE", "US PCE", "US GDP Q3", "Jobless Claims", "Fed Beige Book",
    "EA Composite PMI", "EA Mfg. PMI", "CB Confidence", "Durable Goods",
    "New Home Sales",
})


def analyze_macro_event(event: MacroEvent, include_scenarios: bool = True,
                        variant: int = 0) -> MacroAnalysis:
    from .tone import macro_narrative

    klass = classify_event(event)
    impact, justification = _impact(event, klass)

    if event.forecast is None and event.previous is None:
        headline = f"{event.event_name} — consensus not published; no prior reading"
    elif event.forecast is None:
        headline = f"{event.event_name} — consensus not published (prior {event.previous})"
    else:
        headline = f"{event.event_name} — consensus {event.forecast}"

    # Body = one sentence saying what is compared + one sentence naming the
    # transmission channel. The `read_note` gloss and the impact justification are
    # NOT repeated here: the gloss already appears in the schedule card's Read line
    # and the justification is printed verbatim as the Impact label's reason, so
    # including them produced three near-identical statements per event.
    # Two sentences: what is being compared, and the transmission channel. The
    # inline gloss and the impact reason are printed in the header by the
    # renderer, so including them here produced a visible repeat per event.
    # macro_narrative already returns comparison + channel. For a release with no
    # stored per-release note, add the impact justification so the body still
    # explains what is being measured.
    sentences = [
        macro_narrative(klass, event.previous, event.forecast, event.forecast is not None,
                        name=event.short_name, variant=variant),
    ]
    if event.short_name not in _KNOWN:
        sentences.append(justification)
    body = " ".join(t.strip().rstrip(".") + "." for t in sentences if t)

    scenarios: list[str] = []
    if include_scenarios and event.importance == "HIGH" and klass in SCENARIO_BLOCKS:
        scenarios = list(SCENARIO_BLOCKS[klass])

    return MacroAnalysis(event=event, klass=klass, impact=impact,
                         confidence=_confidence(event), headline=headline,
                         body=body, scenarios=scenarios)


# ---------------------------------------------------------------------------
# Token unlock analysis — descriptive, per token, no templates
# ---------------------------------------------------------------------------

@dataclass
class UnlockAnalysis:
    unlock: UnlockEvent
    impact: str
    confidence: str
    headline: str
    body: str
    scope: str = ""

    @property
    def bias(self) -> str:
        """Backwards-compatible alias; the field is now `impact`."""
        return self.impact

    def to_text_block(self) -> str:
        parts = [self.headline, f"Impact: {self.impact} — {self.confidence}", self.body]
        if self.scope:
            parts.append(self.scope)
        return "\n".join(parts)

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
            "impact": self.impact,
            "confidence": self.confidence,
            "headline": self.headline,
            "body": self.body,
            "scope": self.scope,
        }


def analyze_unlock_event(unlock: UnlockEvent, variant: int = 0) -> UnlockAnalysis:
    """Build a descriptive, token-specific note.

    The body comes from tone.UNLOCK_CONTEXT where a documented fact exists for
    that symbol, otherwise from the arithmetic alone. Every note ends with an
    explicit scope so a reader cannot mistake it for a market-wide call.
    """
    from .tone import unlock_impact, unlock_narrative, unlock_scope, unlock_tranche_key

    u = unlock
    tier, reason = unlock_impact(
        u.pct_circulating, u.usd_value, u.daily_volume_usd, u.recipient, u.unlock_type
    )

    if u.pct_circulating is not None:
        headline = f"{u.token_symbol} — {u.pct_circulating:.2f}% of float"
    elif u.pct_total is not None:
        headline = f"{u.token_symbol} — {u.pct_total:.2f}% of total supply"
    else:
        headline = f"{u.token_symbol} — supply share not computable"

    confidence = CONF_HIGH if (u.pct_circulating is not None and u.provenance.data_quality
                               in ("VERIFIED", "CROSS-CHECKED")) else CONF_MODERATE
    if u.pct_circulating is None:
        confidence = CONF_LOW

    # The reason (percentage, volume multiple, recipient class) is already on the
    # card header and in the impact label; repeating it as the first sentence made
    # every unlock open identically. The body carries only the token-specific note.
    body = unlock_narrative(u.token_symbol, tier, reason, u.pct_circulating, variant)
    return UnlockAnalysis(
        unlock=u,
        impact=tier,
        confidence=confidence,
        headline=headline,
        body=body,
        scope=unlock_scope(unlock_tranche_key(u.token_symbol, u.unlock_date_wib,
                                              u.unlock_amount, variant), variant),
    )


def analyze_macro_events(events: list[MacroEvent]) -> list[MacroAnalysis]:
    """Analyse every macro release, rotating the no-consensus phrasing.

    Eight of ten releases can lack a published consensus in one week; without a
    rotating variant they all opened with the identical sentence.
    """
    out: list[MacroAnalysis] = []
    n = 0
    for e in events:
        out.append(analyze_macro_event(e, variant=n if e.forecast is None else 0))
        if e.forecast is None:
            n += 1
    return out


def analyze_unlock_events(unlocks: list[UnlockEvent]) -> list[UnlockAnalysis]:
    """Analyse every unlock, rotating per-symbol variants.

    A token that unlocks twice in one week needs distinct notes, so the variant
    counter is per symbol rather than per list index.
    """
    seen: dict[str, int] = {}
    out: list[UnlockAnalysis] = []
    for u in unlocks:
        n = seen.get(u.token_symbol, 0)
        seen[u.token_symbol] = n + 1
        out.append(analyze_unlock_event(u, variant=n))
    return out


# ---------------------------------------------------------------------------
# Weekly outlook
# ---------------------------------------------------------------------------

@dataclass
class WeeklyOutlook:
    week_label: str
    #: Section A as (group, releases, read) rows. A table because the four
    #: groups are meant to be compared, and a paragraph cannot be scanned for a
    #: comparison — you have to hold all seven sentences in your head at once.
    macro_groups: list[tuple[str, str, str]]
    #: The one sentence that is genuinely a conclusion, so it stays prose.
    macro_channel: str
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
    #: Compact weight line, e.g. "3 high-relevance · 8 of 10 without consensus".
    #: Trailing because it has a default, and every other field is required.
    macro_weight: str = ""

    def to_markdown(self, week_display: str) -> str:
        def _prose(text: str) -> list[str]:
            """Turn newline-separated statements into markdown blocks.

            A blank line between statements is what makes prose scannable, but a
            blank line between a heading and the list it introduces is a gap, not
            a paragraph break. Bullets therefore stay glued to their heading.
            """
            out: list[str] = []
            for line in text.split("\n"):
                line = line.strip()
                if not line:
                    continue
                if line.startswith("- "):
                    # bullets are contiguous: no blank line before or between them
                    out.append(line)
                    continue
                if out and out[-1].startswith("- "):
                    out.append("")      # close the list before a new block
                out += [line, ""]
            return out

        """Render the outlook as something a person reads, not a wall of prose.

        The previous version emitted each section as one 1,600-character
        paragraph followed by four bullet lists whose entries were produced from
        the same template. Two things were wrong with that:

        1. A paragraph with no line breaks is not scannable. Nobody reads nine
           sentences to find the two numbers that matter.
        2. `upside` and `downside` were near-mirrors of each other
           ("prints below ... / prints above ... same channel, opposite sign"),
           so the same information appeared twice, in the same shape, with the
           same connective tissue. That is what makes generated text feel
           generated.

        The shape below states each fact once, in the structure the fact has:
        releases as a table row, the two scenarios as one row with two columns,
        counts as a single line.
        """
        def bullets(items: list[str]) -> str:
            return "\n".join(f"- {i}" for i in items) if items else "- None identified"

        def table(rows: list[tuple[str, str, str]], head: tuple[str, str, str]) -> str:
            if not rows:
                return "_None._"
            out = [f"| {head[0]} | {head[1]} | {head[2]} |",
                   "| --- | --- | --- |"]
            out += [f"| {a} | {b} | {c} |" for a, b, c in rows]
            return "\n".join(out)

        body = [
            "# MAINFRAME | WEEKLY MARKET OUTLOOK",
            "",
            f"`{week_display}` · `WIB (UTC+7)` · `{self.week_label}`",
            "",
            "---",
            "",
            "## A. Macro Environment",
            "",
        ]
        # Each paragraph in `macro_environment` is already a self-contained
        # statement; rendering them as separate paragraphs is all that is needed
        # to break the wall. Blank line per statement, no reflow into one block.
        groups = self.macro_groups or []
        if groups:
            # A one-line lead-in: what the table covers and how much weight sits
            # in it. These numbers used to be buried at the start of the
            # paragraph, which nobody finished reading.
            n_groups = len(groups)
            head = f"{n_groups} {'group' if n_groups == 1 else 'groups'} this week"
            if self.macro_weight:
                head += f" · {self.macro_weight}"
            body += [f"_{head}_", ""]
            body += ["| Group | Releases | Read |", "| --- | --- | --- |"]
            body += [f"| {g} | {r} | {read} |" for g, r, read in groups]
            body += [""]
        else:
            body += _prose(str(self.macro_environment))
        if self.macro_channel:
            body += [str(self.macro_channel).strip(), ""]

        body += ["## B. Cryptocurrency Supply Events", ""]
        body += _prose(str(self.supply_events))

        body += [
            "## C. BTC Transmission Channels",
            "",
            f"_{self.btc_bias}_",
            "",
        ]

        # The two directions are columns of one row, not two lists of the same
        # sentence. Pairing them as a table removes the duplication and makes the
        # symmetry explicit rather than implied by repetition.
        # The per-release explanations are generated from one template, so two
        # inflation prints produced the identical clause twice — two rows, one
        # fact. Releases that share an explanation are merged into a single row.
        # This is the honest fix: the rows genuinely behave the same way, and
        # saying so once is both shorter and more accurate than saying it twice.
        grouped: dict[tuple[str, str], list[str]] = {}
        order: list[tuple[str, str]] = []
        for up, down in zip(self.btc_upside, self.btc_downside):
            event = up.split(" — ")[0].split(" prints ")[0].split(" on ")[0]
            below = up.split(" — ", 1)[1] if " — " in up else up
            above = down.split(" — ", 1)[1] if " — " in down else down
            key = (below, above)
            if key not in grouped:
                grouped[key] = []
                order.append(key)
            grouped[key].append(event)

        pairs = [(" · ".join(grouped[key]), key[0], key[1]) for key in order]
        body += [table(pairs, ("Release", "Prints below", "Prints above")), ""]

        # Volatility windows: the table already names the releases, so only the
        # timestamps are new. Two releases often share one minute, and printing
        # that minute twice reads as a copy-paste error rather than a coincidence.
        stamps: list[str] = []
        for w in self.volatility_windows:
            stamp = w.split(" — ", 1)[1] if " — " in w else w
            if stamp not in stamps:
                stamps.append(stamp)
        body += ["**Volatility windows**", ""]
        body += [f"- `{x}`" for x in stamps] if stamps else ["- None identified"]
        body += ["", "**What this framing does not cover**", "", bullets(self.invalidation), ""]

        body += [
            "## D. Measured Week Profile",
            "",
            f"`{self.risk_regime.replace(' · ', '` · `')}`",
            "",
            str(self.risk_reason),
            "",
            "---",
            "",
            f"_{self.caveat}_",
            "",
        ]
        # Collapse any run of blank lines to one, so the document has rhythm
        # without gaps that look like missing content.
        text = "\n".join(body)
        while "\n\n\n" in text:
            text = text.replace("\n\n\n", "\n\n")
        return text.strip() + "\n"


def build_weekly_outlook(week, macro_analyses: list[MacroAnalysis],
                         unlock_analyses: list[UnlockAnalysis],
                         macro_events: list[MacroEvent],
                         unlock_events: list[UnlockEvent]) -> WeeklyOutlook:
    from .timezone_handler import format_wib_time
    from datetime import date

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

    # Section A is built as rows, not sentences. Each row is one macro group:
    # what it covers, and the one thing that changes how its prints should be
    # read. The previous version wrote the same content as seven paragraphs,
    # which reads as a wall and prevents the comparison the section exists for.
    macro_groups: list[tuple[str, str, str]] = []
    if inflation:
        macro_groups.append((
            "Inflation",
            " · ".join(a.event.short_name for a in inflation),
            "Core is the slower-moving half; the core print moves the rate path more",
        ))
    if employment:
        macro_groups.append((
            "Labour",
            " · ".join(a.event.short_name for a in employment),
            "Thinner holiday book widens the reaction to the same surprise",
        ))
    if activity:
        macro_groups.append((
            "Growth",
            " · ".join(a.event.short_name for a in activity),
            "2nd estimate: the composition revision carries the news",
        ))
    if policy:
        macro_groups.append((
            "Policy",
            " · ".join(a.event.short_name for a in policy),
            "Qualitative — moves December FOMC expectations, not the rate",
        ))

    # The transmission sentence is the only genuine conclusion in section A, so
    # it stays prose rather than becoming a cell nobody reads.
    macro_channel = (
        "USD and front-end Treasury yields are the transmission channel: a "
        "rate-expectations shift matters more for BTC than the raw growth numbers."
    )

    weight_parts: list[str] = []
    if highs:
        weight_parts.append(f"{len(highs)} high-relevance")
    if no_consensus:
        weight_parts.append(f"{len(no_consensus)} of {len(macro_analyses)} without consensus")
    macro_weight = " · ".join(weight_parts)

    macro_bits: list[str] = []
    if highs:
        listed = "; ".join(f"{a.event.short_name} ({a.event.time_wib} WIB, {day_name(a.event.date_wib)})"
                           for a in highs)
        macro_bits.append(
            f"The week's macro weight sits in {len(highs)} high-relevance "
            f"{'release' if len(highs) == 1 else 'releases'}: {listed}.")

    # ---- B. supply -----------------------------------------------------
    supply_bits: list[str] = []
    total_usd = sum(u.usd_value or 0 for u in unlock_events)
    if unlock_events:
        supply_bits.append(
            f"{len(unlock_events)} scheduled unlock "
            f"{'event lands' if len(unlock_events) == 1 else 'events land'} in the week, worth roughly "
            f"${total_usd/1e6:.1f}m at retrieval-date marks.")
        # Largest events, one per line, so the three numbers can be compared.
        # A semicolon-spliced sentence made the reader parse three values out of
        # prose before any of them could be compared with each other.
        by_value = sorted([u for u in unlock_events if u.usd_value],
                          key=lambda u: u.usd_value or 0, reverse=True)[:3]
        if by_value:
            supply_bits.append("Largest by USD value:")
            supply_bits.extend(
                f"- {u.token_symbol} — {u.usd_display} · {day_name(u.unlock_date_wib)}"
                for u in by_value)
        by_pct = sorted([u for u in unlock_events if u.pct_circulating is not None],
                        key=lambda u: u.pct_circulating or 0, reverse=True)[:3]
        if by_pct:
            supply_bits.append("Largest by relative dilution:")
            supply_bits.extend(
                f"- {u.token_symbol} — {u.pct_circulating:.2f}% of circulating supply"
                for u in by_pct)
        high = [u for u in unlock_events if u.supply_impact == "HIGH"]
        if high:
            supply_bits.append(
                f"{', '.join(u.token_symbol for u in high)} have the largest scheduled increase in tradable "
                f"float this week. That figure applies to those tokens only; it says nothing about BTC.")
    else:
        supply_bits.append("No material token unlock falls inside this reporting week.")
    supply_bits.append(
        "Unlock schedules increase potential supply; they do not prove recipients sell. Treat them as "
        "token-level risk, not as a BTC-level signal.")

    # ---- C. BTC --------------------------------------------------------
    bearish = [a for a in macro_analyses if a.impact == BIAS_BEARISH]
    vol = [a for a in macro_analyses if a.impact == BIAS_VOL]
    bullish_q = [a for a in macro_analyses if a.impact == BIAS_BULLISH]
    conditional = [a for a in macro_analyses if a.impact == BIAS_CONDITIONAL]

    n_hi = len(highs)
    if n_hi == 0:
        btc_bias = f"No high-relevance release this week · {len(macro_analyses)} scheduled in total"
    else:
        btc_bias = (f"{n_hi} high-relevance "
                    f"{'release' if n_hi == 1 else 'releases'} · "
                    f"{len(macro_analyses)} total · "
                    f"{len(no_consensus)} without a published consensus")

    upside: list[str] = []
    downside: list[str] = []
    windows: list[str] = []

    for a in macro_analyses:
        if a.klass == "INFLATION":
            ref = f" vs {a.event.forecast} consensus" if a.event.forecast else " (no consensus published)"
            use = (f" on {day_name(a.event.date_wib)}" if a.event.date_wib else "")
            upside.append(f"{a.event.short_name}{use} prints below{ref} — the gap itself moves "
                          f"the expected policy path; crypto trades it through USD and front-end yields.")
            downside.append(f"{a.event.short_name}{use} prints above{ref} — same channel, "
                            f"opposite sign on the rate path.")
        if a.klass == "EMPLOYMENT" and a.event.forecast:
            downside.append(f"{a.event.short_name} above {a.event.forecast} — pushes out the implied "
                            f"easing date.")
            upside.append(f"{a.event.short_name} below {a.event.forecast} — pulls the implied easing "
                          f"date forward, unless the miss is large enough to read as contraction.")
        if a.klass == "POLICY":
            upside.append(f"{a.event.short_name} on {day_name(a.event.date_wib)} reads dovish — "
                          f"lowers real yields; crypto's channel is liquidity, not the level itself.")
            downside.append(f"{a.event.short_name} reads hawkish — raises real yields and USD through "
                            f"the same channel.")
    if not upside:
        upside.append("No release in this window carries a published consensus; "
                      "flow and positioning are the remaining variables.")
    if not downside:
        downside.append("No release in this window carries a published consensus; "
                        "flow and positioning are the remaining variables.")

    for a in macro_analyses:
        if a.event.importance == "HIGH":
            when = (f"{day_name(a.event.date_wib)} {a.event.time_wib} WIB"
                    if a.event.time_known else f"{day_name(a.event.date_wib)} (time TBA)")
            windows.append(f"{a.event.short_name} — {when}")

    invalidation: list[str] = []
    invalidation.append("Any release above prints outside its published range; the branches above "
                        "name the channel, not the size of the move.")
    invalidation.append("A repricing of the December FOMC path outside the calendar window "
                        "changes the rate channel this note is keyed to.")
    invalidation.append("Large, sustained spot ETF flows or an idiosyncratic crypto event can "
                        "dominate the macro calendar for a full session.")
    if no_consensus:
        invalidation.append(f"{len(no_consensus)} "
                            f"{'release carries' if len(no_consensus) == 1 else 'releases carry'} "
                            f"no publishable consensus, so "
                            f"their outcome is not bounded by the table above.")

    # ---- D. measured week profile (counts, not verdicts) ----------------
    n_hi_events = len(highs)
    n_no_cons = len(no_consensus)
    top_unlock = max((u for u in unlock_events if u.pct_circulating is not None),
                     key=lambda u: u.pct_circulating or 0, default=None)
    holidays = [d for d in ("2026-11-26",) if week.contains(date.fromisoformat(d))]

    parts = [f"{n_hi_events} high-relevance "
             f"{'release' if n_hi_events == 1 else 'releases'}",
             f"{n_no_cons} without a published consensus",
             f"{len(unlock_events)} {'unlock' if len(unlock_events) == 1 else 'unlocks'}"]
    if top_unlock:
        parts.append(f"largest {top_unlock.token_symbol} at {top_unlock.pct_circulating:.2f}% of float")
    if holidays:
        parts.append("US session shortened by the Thanksgiving holiday")
    regime = " · ".join(parts)
    reason = ("These are counts of scheduled items, not a market state. Where the macro prints land "
              "relative to consensus, and whether unlock recipients transfer or hold, are the two "
              "variables this note cannot resolve in advance.")

    caveat = ("This is a schedule description, not a trading signal. It does not produce price targets, and "
              "a macro calendar alone cannot predict BTC price. Confidence labels reflect data completeness, "
              "not probability.")

    return WeeklyOutlook(
        week_label=week.label,
        # One statement per line, not one blob: the renderer puts a blank line
        # between them, which is the whole difference between a paragraph and a
        # wall. Joining with " " here silently undid that.
        macro_groups=macro_groups,
        macro_channel=macro_channel,
        macro_weight=macro_weight,
        macro_environment="\n".join(macro_bits),
        supply_events="\n".join(supply_bits),
        btc_bias=btc_bias,
        btc_upside=upside,
        btc_downside=downside,
        volatility_windows=windows,
        invalidation=invalidation,
        risk_regime=regime,
        risk_reason=reason,
        caveat=caveat,
    )
