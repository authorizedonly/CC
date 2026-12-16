# MAINFRAME Crypto Calendar

Weekly fundamental intelligence for a quantitative crypto Discord community:
macroeconomic events, token unlocks, per-event interpretation, and a
publication-ready calendar image — in Jakarta time, every week.

The pipeline is deliberately small. Python does collection, normalization,
validation and rendering. Interpretation is a **deterministic rules engine**,
not an LLM call: every sentence it emits is derived from a specific event's
structured fields, so output is reproducible and auditable, and nothing can be
hallucinated.

---

## Quick start

```bash
pip install -r requirements.txt          # Pillow only

python run_calendar.py --week next        # generate the next Mon–Sun week
python run_calendar.py --week 2026-11-23  # generate the week containing that date
python run_calendar.py --week next --show  # print every Discord message + its size
python run_calendar.py --status            # show provider + Discord configuration
python tools/make_previews.py --all        # render every output to images
python -m pytest tests -q                  # 133 tests
```

Everything is written to `outputs/`. Nothing is sent to Discord unless you
explicitly ask for it.

### Checking the result without Discord

Two commands, no credentials, no network:

| Command | What it gives you |
|---|---|
| `run_calendar.py --show` | Every message the bot would send, printed in full with its byte size, ending in `OK` or `FAIL` against the limit. |
| `tools/make_previews.py --all` | Calendar message previews plus local report previews and an index at `outputs/preview/PREVIEW.md`. |

Discord receives medium-sized date-first event headings for selected macro and unlock
events, then the calendar PNG as the final message without a caption. Coverage
and attribution are shown on the image; if no image is sent, essential coverage
and source notices stay in the text. Uncertain
CoinMarketCal matches, if any, remain a separately labelled list. The detailed schedule, analysis and
outlook stay local. Text previews use the same chunking as the publisher.

```
outputs/preview/
  discord_digest_<week>_1.png          calendar message
  discord_digest_<week>_2.png          optional additional source results
  discord_preview_schedule_<week>_N.png local schedule card, page N
  discord_preview_analysis_<week>_N.png analysis, page N
  discord_preview_outlook_<week>_N.png  outlook, page N
  PREVIEW.md                            sizes and pass/fail
```

### CLI options

| Flag | Meaning |
|---|---|
| `--week next\|current\|YYYY-MM-DD` | Reporting week. Default `next` = the next Monday-to-Sunday not yet started, evaluated in WIB. |
| `--dry-run` | Validate and analyse, print outputs to stdout, write nothing. |
| `--refresh-data` | Bypass the local cache and re-fetch live data (falls back to an exact-week snapshot if unreachable). |
| `--offline` | Never touch the network; use the cache or verified snapshot only. |
| `--preview` | Generate files, then print schedule + analysis + outlook. |
| `--show` | Print every Discord message in full, with its serialised size. Exits without sending. |
| `--publish` | Send the calendar, optional source results, then the PNG to Discord. Requires `discord.auto_post = true` **and** credentials in the environment. |
| `--status` | Print provider/Discord status as JSON and exit. |
| `--config PATH` | Use an alternative `config.json`. |

Exit codes: `0` success · `1` validation error or unavailable dataset · `2` publish failure.

---

## Readability

The calendar targets WCAG AA for all text. Two rules are enforced by tests, not
by eyeball:

* **Contrast ≥ 4.5:1** for every text colour against both the page background
  and the card background (`test_all_text_colours_meet_wcag_aa`).
* **Glyph fallback**: Inter ships as a latin subset and has no `→` or `≈`, so
  `src/fonts.py` resolves coverage per character and pulls those glyphs from
  DejaVu. Rendering Inter alone produces tofu boxes.

| token | vs bg | vs card | use |
|---|---|---|---|
| `TEXT` | 16.6 | 14.6 | event names |
| `TEXT_MUTED` | 9.1 | 8.0 | Prev/Est values |
| `TEXT_DIM` | 6.5 | 5.6 | meta, footer |
| `TEXT_FAINT` | 5.8 | 5.1 | micro labels |

Type is Inter Regular / Medium / SemiBold so hierarchy comes from weight as
well as colour. Labels are sentence case; only weekday abbreviations and
tickers stay uppercase.

## Outputs

| File | Content |
|---|---|
| `outputs/calendar_png/MAINFRAME_Crypto_Calendar_<week>.png` | 2800×2100 calendar image |
| `outputs/text_schedule/MAINFRAME_Crypto_Calendar_<week>.md` | Chronological WIB schedule |
| `outputs/fundamental_analysis/MAINFRAME_Fundamental_Analysis_<week>.md` | Per-event bias, mechanism, uncertainty |
| `outputs/weekly_outlook/MAINFRAME_Weekly_Outlook_<week>.md` | Macro, supply, BTC bias, risk regime |
| `data/source_manifest/MAINFRAME_Source_Manifest_<week>.json` | Provenance for every field |
| `data/normalized/normalized_events_<week>.json` | Reproducible input dataset |

`<week>` is always `YYYY-MM-DD_to_YYYY-MM-DD`.

---

## Architecture

```
run_calendar.py                 CLI, orchestration, completion report
config/config.json              non-secret configuration
data/verified/*.json            verified data snapshots (see "Data origins")
src/
  timezone_handler.py           week math + WIB conversion (no naive datetimes)
  event_normalizer.py           MacroEvent / UnlockEvent schemas, % math
  providers.py                  http -> cache -> snapshot resolution
  economic_calendar.py          macro collection, relevance filter, short names
  token_unlocks.py              unlock collection, supply-impact classifier
  source_validation.py          provenance roll-up, findings, source manifest
  fundamental_analysis.py       bias/mechanism/scenario engine + weekly outlook
  text_report.py                schedule, analysis doc, Discord chunking
  fonts.py                      Inter loading + per-glyph fallback to DejaVu
  calendar_renderer.py          PNG renderer (Pillow)
  discord_publisher.py          REST delivery, secret redaction
assets/fonts/                   Inter 400/500/600 (OFL-1.1) + DejaVu fallback
tests/                          85 tests
```

### Data origins

`data/verified/*.json` are **verified snapshots**, not fixtures. Every value in
them was read from the cited provider and carries a `source_url`, a
`retrieved_at`, a data-quality label, and a `discrepancy` note where providers
disagree. The manifest labels these as `snapshot` and never presents them as a
live fetch.

Resolution order per dataset:

1. **Live HTTP** — the configured macro provider is [biquote's free economic
   calendar](https://biquote.io/guides/economic-calendar-api.html), without an
   API key. Seven WIB-day windows are requested, checked for truncation, and
   relevant exact timestamps are converted to WIB. Relevant records with no
   exact time remain unplaced, marking macro coverage incomplete; a partial
   image can show the remaining exact events with the omissions labelled. A successful
   response is not a guarantee that the upstream calendar includes every event.
   Terms permit use in bots subject to upstream rights; the free service has no
   uptime guarantee. `providers.macro=finnhub` retains the optional Finnhub
   adapter, which requires an entitled key; offset-free Finnhub timestamps are
   assumed UTC and should be confirmed with the provider.
2. **Local cache** — valid data in `data/cache/`, fresh within
   `providers.cache_ttl_hours` for the requested week.
3. **Verified snapshot** — an exact-week file under `data/verified/`.

The previous unlock endpoint/adapter was not compatible with DefiLlama's
[documented Pro emissions API](https://github.com/DefiLlama/api-docs/blob/main/llms-pro.txt).
It is disabled until its response is properly supported and verified. There is
currently no working live unlock adapter: an exact-week verified unlock
snapshot or a compatible fresh cache is needed. A Finnhub key by itself does
not provide unlock data. The bundled macro and unlock snapshots cover only
23–29 November 2026; they cannot supply other weeks.

CoinMarketCal Free can additionally search for **possible unlock event titles**.
Set `COINMARKETCAL_API_KEY` as an environment variable or GitHub Actions secret.
The provider is queried with the requested week and the `unlock` keyword; it
returns a separate, labelled list with source links and source-displayed dates.
Free covers the next 7 days and top 100 coins with a 24-hour delay. It does not
provide unlock categories, amounts, or a complete calendar. Search matches can
be unrelated or incomplete and cannot establish that no unlocks exist. Estimated
or range dates remain exactly as displayed by the source rather than being
converted to a precise WIB date. The list never marks the structured unlock
source available or supplies the image/outlook. API failures and missing keys are
reported without exposing credentials. Offline previews do not query the API.
Check CoinMarketCal's current usage terms for your intended Discord use.

When either source is missing, invalid or unavailable, Discord gets an explicit
**data incomplete** message and any available events, not a fabricated zero.
The local outlook is withheld in this case. A labelled partial image is allowed
only when macro and AlphaGrowth both succeed; otherwise the image is withheld
and the run exits nonzero. Check the action log for source errors. `--show` and
`--dry-run` are offline previews, so they cannot verify live provider access.
A zero is shown only for an available dataset that returned no matching events.
This is a fail-safe, not a guarantee that third-party calendars are complete.

### Data-quality labels

`VERIFIED` (confirmed against the originating publisher) · `CROSS-CHECKED`
(two independent providers agree) · `SINGLE-SOURCE` · `UNVERIFIED` ·
`DATA_UNAVAILABLE`.

An event rolls up to its weakest present field. `DATA_UNAVAILABLE` is used
rather than `LOW` wherever a denominator is missing, because "unknown" and
"small" are different claims.

### Handling of missing forecasts

A missing consensus is `null` in the data and renders as `Est N/A` /
`Est. N/A`. It is never filled with an estimate, a proxy, or a previous value.
This week, 8 of 10 macro releases had no published consensus at the cited
providers — they are marked `CONDITIONAL` bias and excluded from anchoring the
weekly view.

### Unlock percentages

```
% of circulating = unlock_amount / circulating_supply × 100
% of total       = unlock_amount / total_supply       × 100
```

The denominator is always stated on the label (`circulating` vs `total`) and
the denominator source is named in the manifest. When providers report a
different denominator, the value is kept with **their** label and the conflict
is recorded.

**Monad is a live example.** DefiLlama reports 17.105B MON as 144.65% of its
11.825B float. Coin Edition reports ~32.8% of circulating. Both are "true"
against different float definitions — which is why the calendar prints the
percentage *and* the denominator, and why `validate_events` raises a warning
whenever a percentage exceeds 100%.

### Supply-impact classification

`LOW` / `MODERATE` / `HIGH` / `DATA_UNAVAILABLE`, from an explicit score:

| Signal | Effect |
|---|---|
| ≥5% of circulating | +2 |
| ≥1% of circulating | +1 |
| Unlock value ≥5× 24h volume | +2 |
| Unlock value ≥1× 24h volume | +1 |
| Insider recipients (team/investors/treasury) | +1 |
| Ecosystem/community recipients | −1 |
| Linear schedule | −1 |

`≥4 → HIGH`, `≥2 → MODERATE`, else `LOW`. The reason string is stored on the
event and echoed into the analysis, so every label is auditable. Unlocks are
never assumed bearish: the classification describes *supply overhang*, and the
analysis states explicitly that a schedule does not prove selling.

---

## Discord delivery

The bot that was supposed to exist **did not** — this repository contained only
an empty `README.md`. So delivery is implemented as a self-contained publisher
that integrates with whatever MAINFRAME already runs, without duplicating it.

Two transports, auto-selected:

1. **Bot** — `DISCORD_BOT_TOKEN` + `DISCORD_CHANNEL_ID`
2. **Webhook** — `MAINFRAME_DISCORD_WEBHOOK`

```bash
export DISCORD_BOT_TOKEN="..."     # or MAINFRAME_DISCORD_WEBHOOK
export DISCORD_CHANNEL_ID="..."    # from your existing server config
```

Then set `"auto_post": true` in `config/config.json` and run `--publish`.

**Safety properties**

* Nothing posts unless `auto_post` is `true` **and** `--publish` is passed.
* All secrets come from the environment. None are written to disk, the
  manifest, or any output file.
* No channel ID is invented — if `DISCORD_CHANNEL_ID` is unset, delivery is
  skipped with an explicit message.
* Error strings pass through `_scrub()`, which redacts webhook URLs, `token=`
  query values, `Authorization` headers and `Bot` tokens before logging.
* Long calendar and source results are split without dropping events, under the configured
  Discord payload limit.

**Message order:** calendar → optional source results → calendar PNG without
a caption. Set `discord.post_image` to `false` to omit the image. Fundamental
analysis and weekly outlook remain local; legacy `post_analysis` and
`post_outlook` settings do not send them.

---

## Automation

No scheduler is bundled, because the repository had none and a cron entry is
less surprising than a daemon. Weekly run:

```cron
# Every Sunday 09:00 WIB (02:00 UTC) — generates the week starting the next day
0 2 * * 0 cd /path/to/CC && /usr/bin/python3 run_calendar.py --week next --refresh-data --publish >> logs/cron.log 2>&1
```

`config.scheduling.preferred_publish_weekday` / `preferred_publish_time_wib`
record the intended cadence; the cron line is what actually enforces it.

---

## Verification

```bash
python -m pytest tests -q
```

Coverage highlights — these are the failure modes that actually bite:

* **DST** — a summer 08:30 ET release lands at 19:30 WIB, a winter one at
  20:30. Proves zone conversion, not a fixed +7 offset.
* **Day boundaries** — the 25 Nov 14:00 ET Beige Book correctly appears on
  *Thursday* 26 Nov in WIB.
* **Missing data** — forecasts stay `null` and render as `Est N/A`.
* **Denominators** — circulating vs total percentages never conflated; missing
  denominators yield `None`, never `0`.
* **Rendering** — 2800×2100, dark background, not blank, survives an empty
  week, text measured and truncated rather than overlapped.
* **Secrets** — `describe()` and `_scrub()` are asserted not to leak tokens.
* **Refresh semantics** — `--refresh-data` must *attempt* the live provider;
  a regression test pins the bug where `allow_live=not refresh` silently
  guaranteed stale data.
* **Contrast + glyphs** — palette ratios and Inter/DejaVu fallback are tested,
  including that a line containing `→` shares the baseline of one that doesn't.

---

## Weekly QA checklist

1. `python run_calendar.py --week next` — check the summary block.
2. Open the PNG and confirm: seven days present, dates/weekday/W-number match,
   no clipped labels, `Est N/A` where consensus is missing.
3. Read `MAINFRAME_Fundamental_Analysis_*` — bias present for every event, no
   duplicated boilerplate, no price targets.
4. Confirm `MAINFRAME_Source_Manifest_*.json` has a URL for every event.
5. Only then `--publish`.

---

## Known limitations

* **Live data is not guaranteed.** Finnhub requires an entitled key, while the
  unlock adapter is not yet implemented for DefiLlama's Pro API. Missing data is
  reported; the outlook is withheld and the image is limited to available, clearly
  labelled tracked events rather than filled with guesses.
* **Consensus coverage is thin.** Where providers publish no consensus, the
  calendar says so instead of guessing — which means several cards read
  `Est N/A`.
* **Unlock USD values** are aggregator marks at retrieval time, not contractual
  amounts.
* **The analysis engine is rule-based.** It explains transmission channels and
  uncertainty honestly, but it does not reason about narrative, positioning, or
  cross-asset context the way a human desk would.
* **Single-week scope.** Each run is independent. No historical archive or
  week-over-week comparison is kept.

---

*Fundamental research, not a trading signal. No price targets are produced.*

## Discord

See [DISCORD_SETUP.md](DISCORD_SETUP.md) for webhook/bot setup, the exact
message layout and Discord payload splitting.

### US holidays

The calendar includes US federal observed holidays and NYSE full-day closures as
separate, date-only entries, not economic releases. The bundled
`data/verified/us_holidays_2026_2028.json` snapshot is based on the
[OPM federal schedule](https://www.opm.gov/policy-data-oversight/pay-leave/federal-holidays/)
and [NYSE holiday schedule](https://www.nyse.com/trade/hours-calendars), and
covers 2026–2028. It is not a live feed and needs periodic review for changes or
exceptional closures; outside its coverage the calendar displays a warning.
Early closes, regional-only federal holidays and other countries are not covered.
Federal holidays do not imply that every market is closed; NYSE and FX schedules
can differ. Crypto markets remain open.

A holiday is labelled with its observed **US local date**, not an all-day WIB
interval or release time. For grouping in the WIB calendar, the corresponding
09:30 New York session date is converted to WIB; this anchor is never displayed
as a release time. The normalized data and source manifest retain holiday scope,
source and snapshot date separately from macro releases.

### Partial AlphaGrowth unlock feed

When full unlock data is unavailable, the scheduled job also requests the free,
keyless AlphaGrowth unlock API. Its selected unlocks appear alongside macro
releases in the calendar; coverage is explicitly partial, never a complete market calendar. The output keeps AlphaGrowth's source
attribution, displays provider project names rather than unverified tickers, and
keeps cliff events distinct from linear vesting-rate changes. Discord uses one
date-first bullet per selected event and chronological WIB order. Missing or stale USD prices
are not shown as zero. Impact tiers use the provider's circulating-supply share;
without that share, impact is not computable. Times are source-reported WIB, not
independently verified. Incomplete, stale, or inconsistent API pages fail closed.
A mixed cliff/linear aggregate is omitted rather than misclassified; its count is
shown in both the text and image.

This feed does not change complete-data availability. When macro data and this
feed succeed, a labelled partial PNG is sent last; its cards use project names,
show selected cliffs, and mark overflow. Linear rate changes remain in the full local report. It is
not a complete market calendar. The full outlook remains withheld. If either
source fails, the image is withheld. Even when a partial image is sent, the job
exits nonzero because complete unlock data remains unavailable; the manifest
records the same incomplete status.
An Actions manual run can set `publish` to false to test without posting. Set
`remaining_current_week` to true for a current-week view of upcoming events only;
the cutoff is labelled in WIB and elapsed unlocks are not reconstructed. This
manual mode will not post if the required sources fail. An optional `image_only`
manual input sends just the uncaptioned image without repeating the text. Scheduled
runs still use the next complete week. For the CLI use `--week current --remaining`.


### Calendar highlights policy

The sample calendars inspire an editorial selection, not a verified list of
market-wide events or a known selection algorithm. Discord and the PNG highlight
medium/high-impact US headline releases (CPI, PPI, PCE, retail sales, employment,
GDP and Fed rate decisions) and cliff unlocks whose reported circulating share
is at least 1% or whose available USD mark is at least $10 million. These are
explicit editorial thresholds, not trading signals or a market-cap ranking.
The highlight view excludes linear rate changes, smaller or unquantified unlocks,
and other releases. The full available normalized events, schedule and analysis
remain local, including the filtered-out entries. Coverage and omitted-source
labels remain visible; an empty highlight day does not mean no events occurred.
The source data does not provide verified logos or tickers for every project, so
the calendar uses provider project names and does not invent logos. On dense
days, the image directs readers to the Discord text for remaining highlights.
