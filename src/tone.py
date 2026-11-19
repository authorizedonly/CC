"""Neutral voice: the single source of interpretive language.

The brief forbids directional calls and price targets. A previous version
shipped `Bias: BEARISH` and verbs like "supports easing" / "pressures risk
assets", which are directional claims dressed as analysis. This module replaces
them with **descriptive mechanism**:

    Banned idea            Neutral replacement
    ---------------------  ------------------------------------------------
    BEARISH / BULLISH      impact size, measured against float and volume
    "supports easing"      which input the release feeds (dot plot, front end)
    "pressures BTC"        which transmission channel is at stake
    a prediction           a condition the reader can check after the print

Two rules keep this honest:

1. **Every claim is arithmetic or documented.** "value ~14x daily volume" is a
   division. "first insider cliff, delayed from May" is a dated fact from the
   source. Nothing here estimates a price direction.
2. **No sentence is reused verbatim across events.** `assert_distinct_wording`
   is wired into the test suite so boilerplate cannot creep back in.
"""

from __future__ import annotations

from typing import Optional

#: Words that assert or imply a price direction. Guarded by tests.
BANNED_WORDS = (
    "bearish", "bullish", "bear", "bull", "rally", "dump", "moon",
    "supports", "supportive", "pressure", "pressures", "headwind",
    "tailwind", "upside catalyst", "downside catalyst", "will rise",
    "will fall", "target price", "price target", "overweight", "underweight",
    "buy", "sell signal", "guaranteed",
    # weekly-outlook verdict language (descriptive only: measure, don't classify)
    "tilted defensive", "tilted offensive", "cautious", "cautionary",
    "elevated volatility", "risk-off", "risk-on", "one-directional signal",
    "directional edge",
)

#: Impact tiers describe SUPPLY SIZE, never price direction.
IMPACT_TIERS = ("Extreme", "High", "Moderate", "Low", "Not computable")


# ---------------------------------------------------------------------------
# Token unlocks
# ---------------------------------------------------------------------------

def unlock_impact(
    pct_circulating: Optional[float],
    usd_value: Optional[float],
    daily_volume_usd: Optional[float],
    recipient: Optional[str],
    unlock_type: str = "CLIFF",
) -> tuple[str, str]:
    """Return (tier, one-line reason). The reason is arithmetic, not opinion."""
    if pct_circulating is None:
        return ("Not computable",
                "no consistent circulating-supply denominator published")

    ratio = None
    if usd_value and daily_volume_usd:
        ratio = usd_value / daily_volume_usd

    insider = any(
        k in (recipient or "").lower()
        for k in ("team", "investor", "contributor", "advisor", "treasury")
    )

    if pct_circulating >= 100:
        tier = "Extreme"
    elif pct_circulating >= 10 or (ratio and ratio >= 5):
        tier = "High"
    elif pct_circulating >= 2 or (ratio and ratio >= 1):
        tier = "Moderate"
    else:
        tier = "Low"

    bits: list[str] = []
    if pct_circulating >= 100:
        bits.append(f"tranche is {pct_circulating / 100:.1f}x current float")
    else:
        bits.append(f"{pct_circulating:.2f}% of float")
    if ratio:
        bits.append(f"value ≈{ratio:.1f}x daily volume")
    if insider:
        bits.append("insider recipients")
    elif recipient:
        bits.append("ecosystem recipients")
    if unlock_type == "LINEAR":
        bits.append("linear schedule")

    return tier, "; ".join(bits)


#: Per-token context that the arithmetic alone cannot express. Keyed by symbol.
#: Each entry must be a documented fact about that specific event.
UNLOCK_CONTEXT: dict[str, str] = {
    "MON": ("The tranche is 1.4x the entire float that exists today, so there is "
            "no absorption path that leaves the cap table unchanged. Every "
            "recipient is an insider. The one variable that changes this is a new "
            "lock-up commitment before Tuesday; nothing on the public schedule "
            "shows one."),
    "HUMA": ("First insider cliff, already postponed once from May. Six months of "
             "anticipation means positioning had time to build. Daily volume is "
             "roughly $6M against a $13.8M tranche, so clearing it takes more than "
             "one session at current liquidity."),
    "H": ("Large as a share of float, small in dollars. Daily volume already runs "
          "near $3.8M, roughly the size of the tranche, so liquidity alone can "
          "clear it inside a session. The ecosystem allocation is not the part "
          "that typically distributes first."),
    # Two tranches in the same minute: each note keeps its own arithmetic and
    # defers the combined figure to the second one, so neither reads as a repeat.
    "XPL": [("Team and investor portion of a same-minute pair. This tranche alone is "
             "1.39% of supply (2.92% of float); the last change this addressable "
             "group produced was the public sale allocation."),
            ("Ecosystem side of the same-minute pair; combined dilution across both "
             "tranches is about 4.8% of float rather than either headline figure. "
             "Daily volume is roughly $24M against $10.7M combined — mechanically "
             "clearable, but the concentration into one timestamp is what stands out.")],
    "KNTQ": ("A recurring monthly step rather than a one-off cliff: the same 12.9M "
             "released before and releases again in December. Predictable cadence "
             "reduces surprise, not supply."),
    "FF": ("Smallest supply impact of the week by recipient type. The allocation is "
           "ecosystem, and the team/investor portion is staked for three months, "
           "so most of it does not reach tradeable float on day one."),
}


#: Scope phrasing varies by unlock type so stacked tranches of one token do not
#: print the same closing line twice. All of them state the same blast radius.
_SCOPE_VARIANTS = (
    "Scope: {sym} only. This changes {sym}'s own float; it is not a BTC input.",
    "Scope: the {sym} float alone. Nothing here transmits to BTC or to other tokens.",
    "Scope: {sym} holders. The supply arithmetic is confined to this one cap table.",
)


def unlock_tranche_key(symbol: str, date_wib: Optional[str], amount: Optional[float],
                       variant: int = 0) -> str:
    """A display label for one tranche, e.g. `XPL 25 Nov tranche`.

    Two unlocks of the same token in the same week need distinct labels, or their
    notes read as duplicates even when the underlying numbers differ.
    """
    if date_wib:
        from datetime import date
        try:
            day = date.fromisoformat(date_wib).strftime("%-d %b")
        except ValueError:  # pragma: no cover - defensive
            day = ""
        if day:
            return f"{symbol} {day} tranche"
    return symbol


def unlock_scope(symbol: str, variant: int = 0) -> str:
    """Every unlock analysis closes with an explicit blast radius.

    `symbol` may be a tranche label; only its first token is used in the
    possessive so the sentence stays grammatical.
    """
    sym = symbol.split()[0]
    return _SCOPE_VARIANTS[variant % len(_SCOPE_VARIANTS)].format(sym=sym)


def unlock_narrative(symbol: str, tier: str, reason: str,
                     pct_circulating: Optional[float], variant: int = 0) -> str:
    """Compose the descriptive body for one unlock.

    UNLOCK_CONTEXT supplies token-specific colour; when a symbol is unknown we
    fall back to pure arithmetic so we never invent a story.
    """
    context = UNLOCK_CONTEXT.get(symbol.upper())
    if isinstance(context, (list, tuple)):
        context = context[variant % len(context)] if context else None
    if context:
        body = context
    else:
        body = (f"Supply increase measured at {reason}. No token-specific schedule "
                f"note is stored for {symbol}, so this entry is limited to the "
                f"arithmetic above.")
    return body


def concise(context: str, limit: int = 2) -> str:
    """First `limit` sentences of a body.

    The desk-card outputs show a two-sentence summary; the full note is reserved
    for the analysis document so a skim of the calendar does not require reading
    eight paragraphs.
    """
    parts = [p.strip() for p in context.replace("\n", " ").split(". ") if p.strip()]
    if not parts:
        return context
    out = ". ".join(parts[:limit]).rstrip(".")
    return out + "."


# ---------------------------------------------------------------------------
# Macro releases
# ---------------------------------------------------------------------------

#: What each release actually feeds. Methodological facts, not forecasts.
READ_NOTES: dict[str, str] = {
    "US Core PCE": "Fed's preferred gauge — core services is the sticky component",
    "US PCE": "Headline only; the Fed targets core",
    "US GDP Q3": "Second estimate — revisions move it, not the level",
    "Jobless Claims": "Thursday release pulled forward a day for Thanksgiving",
    "Fed Beige Book": "Qualitative — no consensus number exists",
    "EA Composite PMI": "50 is the expansion line; both prints sit above",
    "EA Mfg. PMI": "Leads the goods cycle; no consensus was published",
    "CB Confidence": "Expectations sub-index is the forward-looking half",
    "Durable Goods": "Aircraft-distorted headline; core capex is the signal",
    "New Home Sales": "Small sample, heavily revised",
    "US CPI": "Front-end yields are the transmission channel, not the headline level",
    "Core CPI": "Core drives the dot plot more than the headline does",
    "Nonfarm Payrolls": "Pair with the unemployment rate; the headline alone is noisy",
    "ADP Nonfarm Emp.": "Not the same survey as the official payrolls print",
    "JOLTS Openings": "One month behind claims; use it to confirm, not to lead",
    "FOMC Decision": "The statement and dot plot carry more than the rate itself",
    "Retail Sales": "Control group matters more than the headline number",
    "PPI": "Upstream signal; only meaningful when it diverges from CPI",
    "US Unemployment": "Comes with payrolls in the same release",
}

#: What each release feeds into, stated as a channel rather than a direction.
MECHANISM: dict[str, str] = {
    "INFLATION": "It feeds the front end of the curve and the expected policy path.",
    "EMPLOYMENT": "It feeds the expected policy path through wages and the unemployment rate.",
    "ACTIVITY": "It feeds the growth-versus-rates trade-off.",
    "POLICY": "It feeds the expected liquidity path rather than any single data point.",
    "HOUSING": "It feeds rate sensitivity through the housing channel.",
    "SENTIMENT": "It feeds the inflation-expectations component of surveys.",
}


#: The one-line "so what" for each release, shown inline in the analysis header.
#: Distinct from READ_NOTES (mechanics) and NAME_MECHANISM (transmission channel).
MEANING: dict[str, str] = {
    "US Core PCE": "Fed's target inflation measure; core services is the sticky part",
    "US PCE": "Broader inflation print; matters through its gap to core",
    "US GDP Q3": "Second estimate; the composition revision carries the news",
    "Jobless Claims": "Highest-frequency labour read; one week is noise",
    "Fed Beige Book": "Qualitative survey; no consensus number exists",
    "EA Composite PMI": "50 is the expansion line; both prints sit above it",
    "EA Mfg. PMI": "Leads the goods cycle; no consensus published",
    "CB Confidence": "Expectations sub-index is the forward-looking half",
    "Durable Goods": "Aircraft-distorted headline; core capex is the real read",
    "New Home Sales": "Rate-sensitivity read; small sample, heavily revised",
}


#: Trader shorthand, used as the left-hand label in the compact card so a long
#: official title ("Euro Area HCOB Manufacturing PMI (Flash)") fits on one line.
SHORT_LABEL: dict[str, str] = {
    "US Core PCE": "Core PCE",
    "US PCE": "PCE",
    "US GDP Q3": "GDP Q3",
    "Jobless Claims": "Claims",
    "Fed Beige Book": "Beige Book",
    "EA Composite PMI": "EA Comp PMI",
    "EA Mfg. PMI": "EA Mfg PMI",
    "CB Confidence": "CB Conf",
    "Durable Goods": "Durables",
    "New Home Sales": "New Home",
}

#: The bracketed aside, kept under ~20 characters so the whole row stays one line.
#: These are the "so what", not the definition — the analysis document expands.
SHORT_GLOSS: dict[str, str] = {
    "US Core PCE": "Fed's target gauge",
    "US PCE": "headline only",
    "US GDP Q3": "2nd estimate",
    "Jobless Claims": "moved to Wed",
    "Fed Beige Book": "qualitative",
    "EA Composite PMI": "50 = expansion",
    "EA Mfg. PMI": "goods cycle",
    "CB Confidence": "expectations half",
    "Durable Goods": "aircraft-distorted",
    "New Home Sales": "small sample",
}


#: Deliberately terser than SHORT_GLOSS. The PNG row is one line inside a quarter
#: of the canvas, so anything past ~14 characters is truncated to an ellipsis and
#: an ellipsis mid-word ("aircraft…") reads as a bug. The text outputs keep the
#: longer gloss, where horizontal space is not the constraint.
PNG_GLOSS: dict[str, str] = {
    "US Core PCE": "Fed target",
    "US PCE": "headline",
    "US GDP Q3": "2nd est",
    "Jobless Claims": "weekly",
    "Fed Beige Book": "survey",
    "EA Composite PMI": "50 = expand",
    "EA Mfg. PMI": "goods",
    "CB Confidence": "expectations",
    "Durable Goods": "aircraft",
    "New Home Sales": "small sample",
}


def png_gloss(short_name: str) -> str:
    return PNG_GLOSS.get(short_name, short_gloss(short_name))


def short_label(short_name: str) -> str:
    return SHORT_LABEL.get(short_name, short_name)


def short_gloss(short_name: str) -> str:
    return SHORT_GLOSS.get(short_name, "")


def meaning(short_name: str) -> str:
    """Short inline gloss for the analysis header, or empty if unknown."""
    return MEANING.get(short_name, "")


def read_note(short_name: str, event_name: str = "") -> str:
    """A short factual gloss, or a neutral fallback (never an invented one)."""
    for key, note in READ_NOTES.items():
        if key.lower() == short_name.lower() or key.lower() in event_name.lower():
            return note
    return ""


#: Per-release channel notes. Keyed by a substring, checked before the class
#: fallback, so four activity releases in one week do not read identically.
NAME_MECHANISM: dict[str, str] = {
    "composite pmi": "Composite PMIs price euro-area growth expectations, a second-order "
                     "input for BTC relative to US rates.",
    "mfg. pmi": "Manufacturing PMIs lead the goods cycle; they move growth expectations "
                "without touching the policy path directly.",
    "gdp": "GDP releases move the growth estimate itself; only the composition revision "
           "changes what the market expects from the Fed.",
    "durable goods": "Durable goods is a capex proxy; the headline is aircraft-distorted, "
                     "so the core series carries the information.",
    "new home sales": "New home sales is the rate-sensitivity read; a small sample means "
                      "the series is revised heavily.",
    "confidence": "Survey confidence is an expectations input, not a realised activity "
                  "measure, so its own sub-indices matter more than the headline.",
    "claims": "Jobless claims are the highest-frequency labour read, so a single week is "
              "noise unless it breaks the four-week average.",
    "core pce": "Core PCE is the Fed's stated target measure; it strips food and energy, so "
                "it moves the policy path more than the headline does.",
    "pce": "Headline PCE is the broader print; the Fed targets the core cut, so this release "
           "matters mainly through the gap to core.",
    "beige book": "The Beige Book is qualitative; the information is in the tone words "
                  "across districts, not in a number.",
}


def mechanism(klass: str, label: str = "") -> str:
    """Channel note for one release, preferring a per-release entry over the class."""
    low = (label or "").lower()
    for key, note in NAME_MECHANISM.items():
        if key in low:
            return note
    return MECHANISM.get(klass, "The transmission channel is indirect.")


#: Phrasings for a release with no published consensus. Chosen by a rotating
#: counter (not a hash) so that a week with many such releases does not repeat one.
NO_CONSENSUS_OPENERS = (
    "{label} goes to print with no published consensus; the {prev} prior reading is "
    "the only bar to measure it against.",
    "Nothing to beat here: {label} has no consensus, so the {prev} prior reading does "
    "the work of one.",
    "The {prev} prior reading is the sole reference for {label} — no consensus was "
    "published for this print.",
    "{label} arrives unmeasured against expectations; {prev} is the last published "
    "reading.",
    "No bar was published for {label}; treat {prev} as the reference point and the "
    "print as a surprise.",
)


def macro_narrative(klass: str, previous: Optional[str], forecast: Optional[str],
                    has_consensus: bool, name: str = "", variant: int = 0) -> str:
    """Describe what is being compared, without saying which way is good.

    `name` is threaded in so the no-consensus sentence names its own release
    instead of repeating verbatim across every event that lacks a forecast.
    """
    label = name or "this release"
    parts: list[str] = []
    if has_consensus and previous and forecast.strip() == previous.strip():
        parts.append(f"Consensus repeats the {previous} prior reading, so only a departure "
                     f"from that level is new information.")
    elif has_consensus and previous:
        parts.append(f"The comparison that matters is the print against the "
                     f"{forecast} consensus, not against the {previous} prior reading.")
    elif previous:
        # Several releases in one week often share the no-consensus state. Opening
        # all of them with one sentence made the document read as generated filler,
        # so the phrasing is chosen per event rather than repeated verbatim.
        opener = NO_CONSENSUS_OPENERS[variant % len(NO_CONSENSUS_OPENERS)]
        parts.append(opener.format(label=label, prev=previous))
    else:
        parts.append(f"{label} has neither a prior reading nor a consensus, so it "
                     f"cannot be measured against expectations at all.")
    parts.append(mechanism(klass, label))
    return " ".join(parts)
