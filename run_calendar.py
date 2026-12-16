#!/usr/bin/env python3
"""MAINFRAME Crypto Calendar — command line entry point.

Usage:
    python run_calendar.py --week next
    python run_calendar.py --week 2026-11-23
    python run_calendar.py --dry-run
    python run_calendar.py --refresh-data
    python run_calendar.py --preview
    python run_calendar.py --publish

Exit codes: 0 = success, 1 = validation error, 2 = publish failure.
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.alphagrowth import (UnlockFeed, fetch_unlock_feed, format_unlock_feed,
                             format_unlock_feed_messages)
from src.featured_calendar import render_featured
from src.calendar_selection import select_highlights, MIN_CIRCULATING_PCT, MIN_UNLOCK_USD
from src.config import Config
from src.coinmarketcal import EventSearch, fetch_unlock_mentions, format_mentions
from src.discord_publisher import DiscordPublisher
from src.economic_calendar import (collect_macro_events, biquote_unplaced_count,
                                   group_by_day as macro_by_day)
from src.event_normalizer import MacroEvent, UnlockEvent
from src.fundamental_analysis import (
    analyze_macro_events,
    analyze_unlock_events,
    build_weekly_outlook,
)
from src.providers import provider_status_report, resolve_dataset
from src.source_validation import (
    build_source_manifest,
    validate_events,
    write_json,
)
from src.digest import build_digest
from src.market_holidays import collect_us_holidays, is_duplicate_holiday_release
from src.text_report import (
    build_analysis_markdown,
    build_schedule_ansi,
    build_schedule_markdown,
    week_display,
)
from src.timezone_handler import now_wib, resolve_week, wib_iso, to_utc
from src.token_unlocks import collect_unlocks, group_by_day as unlock_by_day


def _log(msg: str) -> None:
    print(f"[mainframe] {msg}")


def _fail(msg: str, code: int = 1) -> None:
    print(f"[mainframe] ERROR: {msg}", file=sys.stderr)
    raise SystemExit(code)


def build_assets_for_week(cfg: Config, week, refresh: bool = False,
                          offline: bool = False, remaining_from: datetime | None = None) -> dict:
    """Resolve, normalize, validate and analyse one week.

    `refresh` bypasses the local cache but still prefers live data; `offline`
    forbids the network entirely.
    """
    macro_res = resolve_dataset(cfg, "macro", week.label,
                                allow_live=not offline, bypass_cache=refresh)
    unlock_res = resolve_dataset(cfg, "unlocks", week.label,
                                 allow_live=not offline, bypass_cache=refresh)

    mentions = fetch_unlock_mentions(cfg, week.label) if not offline and remaining_from is None else EventSearch()
    if remaining_from is not None:
        # A remaining-only view cannot be advertised as the complete weekly dataset.
        unlock_res.available = False
        unlock_res.note = "Remaining-only view; complete week not represented."
        partial_unlocks = (fetch_unlock_feed(cfg, week.label, now=remaining_from, remaining=True)
                           if not offline and cfg.get("providers.alphagrowth_partial", False) else UnlockFeed())
    else:
        partial_unlocks = (fetch_unlock_feed(cfg, week.label) if not offline and not unlock_res.available
                           and cfg.get("providers.alphagrowth_partial", False) else UnlockFeed())

    # A malformed source is unavailable, not a verified empty week. Keep the
    # other dataset independently useful and never publish partial rows.
    unplaced = 0
    macro_renderable = macro_res.available
    try:
        macro_events: list[MacroEvent] = collect_macro_events(macro_res, week)
        unplaced = biquote_unplaced_count(macro_res)
        if unplaced:
            macro_res.available = False
            macro_res.note += f" {unplaced} relevant event(s) have no exact time; WIB date cannot be confirmed."
    except (ValueError, TypeError, KeyError, OverflowError, AttributeError):
        macro_events = []
        macro_res.available = False
        macro_renderable = False
        macro_res.note = "Provider data could not be normalized."
    try:
        unlock_events: list[UnlockEvent] = collect_unlocks(unlock_res, week)
    except (ValueError, TypeError, KeyError, OverflowError, AttributeError):
        unlock_events = []
        unlock_res.available = False
        unlock_res.note = "Provider data could not be normalized."
    if remaining_from is not None:
        cutoff = to_utc(remaining_from)
        macro_events = [e for e in macro_events if e.timestamp_utc and to_utc(e.timestamp_utc) >= cutoff]
        unlock_events = []
    holidays, holiday_coverage = collect_us_holidays(week)
    macro_events = [e for e in macro_events if not is_duplicate_holiday_release(e, holidays)]

    findings = validate_events(macro_events, unlock_events)

    macro_analyses = analyze_macro_events(macro_events)
    # `variant` only rotates the closing Scope sentence so repeated tranches of the
    # same token do not print an identical line; the blast radius is unchanged.
    unlock_analyses = analyze_unlock_events(unlock_events)
    outlook = build_weekly_outlook(week, macro_analyses, unlock_analyses,
                                   macro_events, unlock_events)

    return {
        "remaining_from": remaining_from,
        "macro_events": macro_events,
        "macro_unplaced_count": unplaced,
        "macro_renderable": macro_renderable,
        "holidays": holidays,
        "holiday_coverage": holiday_coverage,
        "availability": {"macro": macro_res.available, "unlocks": unlock_res.available},
        "unlock_events": unlock_events,
        "coinmarketcal": mentions,
        "alphagrowth": partial_unlocks,
        "macro_analyses": macro_analyses,
        "unlock_analyses": unlock_analyses,
        "outlook": outlook,
        "findings": findings,
        "origins": {"macro": macro_res.origin + (" | " + macro_res.note if macro_res.note else ""),
                    "unlocks": unlock_res.origin + (" | " + unlock_res.note if unlock_res.note else "")},
    }


def write_outputs(cfg: Config, week, assets: dict, dry_run: bool = False) -> dict:
    """Write PNG, markdown trio, manifest, and the normalized JSON snapshot."""
    stem = f"MAINFRAME_Crypto_Calendar_{week.label}"
    out_dirs = {k: cfg.path_for("outputs") / k for k in
                ("calendar_png", "text_schedule", "fundamental_analysis", "weekly_outlook")}
    if not dry_run:
        for d in out_dirs.values():
            d.mkdir(parents=True, exist_ok=True)

    png_path = out_dirs["calendar_png"] / f"{stem}.png"
    schedule_path = out_dirs["text_schedule"] / f"{stem}.md"
    analysis_path = out_dirs["fundamental_analysis"] / f"MAINFRAME_Fundamental_Analysis_{week.label}.md"
    outlook_path = out_dirs["weekly_outlook"] / f"MAINFRAME_Weekly_Outlook_{week.label}.md"
    manifest_path = cfg.path_for("data") / "source_manifest" / f"MAINFRAME_Source_Manifest_{week.label}.json"
    normalized_path = cfg.path_for("data") / "normalized" / f"normalized_events_{week.label}.json"

    availability = assets.get("availability", {"macro": True, "unlocks": True})
    complete = all(availability.get(k, False) for k in ("macro", "unlocks"))
    partial_unlocks = assets.get("alphagrowth", UnlockFeed())
    partial_image = (assets.get("macro_renderable", availability.get("macro", False)) and not availability.get("unlocks", False)
                     and partial_unlocks.attempted and partial_unlocks.ok)
    macro_partial_image = (assets.get("macro_renderable", False) and not availability.get("macro", False)
                           and availability.get("unlocks", False))
    image_available = complete or partial_image or macro_partial_image
    highlights = select_highlights(assets["macro_events"], assets["unlock_events"], partial_unlocks)
    schedule_md = build_schedule_markdown(week, assets["macro_events"], assets["unlock_events"],
                                          availability=availability)
    # Coloured variant for Discord only; the .md file stays escape-free.
    schedule_ansi = build_schedule_ansi(week, assets["macro_events"], assets["unlock_events"],
                                        availability=availability)
    analysis_md = build_analysis_markdown(week, assets["macro_analyses"],
                                          assets["unlock_analyses"], assets["findings"])
    # Discord gets the calendar and, only when useful, a short contextual note.
    digest = build_digest(week, highlights.macro, highlights.unlocks,
                          assets["macro_analyses"], assets["unlock_analyses"], availability,
                          remaining_day=assets["remaining_from"].date().isoformat() if assets.get("remaining_from") else None,
                          show_impact=True)
    digest[0] += ("\n\nSelected highlights · US headline releases and tracked cliff unlocks "
                  "≥1% of circulating supply or ≥$10M. Full available data remains local.")
    if assets.get("remaining_from"):
        cutoff_text = assets["remaining_from"].strftime("%d %b %Y %H:%M WIB")
        digest[0] = digest[0].replace("\n", f"\n**Remaining events from {cutoff_text}** · earlier events not included.\n", 1)
        schedule_md = f"Remaining events from {cutoff_text}; earlier events not included.\n\n" + schedule_md
    if any(event.provenance.source_name == "biquote economic calendar" for event in assets["macro_events"]):
        digest[0] += "\n\nMacro data: biquote · coverage may be incomplete."
    if assets.get("macro_unplaced_count"):
        digest[0] += (f"\n{assets['macro_unplaced_count']} relevant macro event(s) omitted: "
                      "source timing is not precise enough to confirm a WIB date.")
    if partial_image or macro_partial_image:
        digest[0] = digest[0].replace(
            "Calendar image withheld until both sources are available.",
            "Calendar image uses available events; coverage is partial.")
        if assets.get("macro_unplaced_count"):
            digest[0] = digest[0].replace("macro unavailable", "macro partial")
        if partial_image:
            digest[0] += "\nCalendar image: tracked projects only; unlock coverage is partial."
    partial_text = format_unlock_feed(partial_unlocks)
    if partial_text:
        digest.extend(format_unlock_feed_messages(
            highlights.partial, int(cfg.get("discord.max_message_chars", 1900)), highlights=True))
        schedule_md += "\n\n" + partial_text + "\n"
    mentions = assets.get("coinmarketcal", EventSearch())
    mentions_text = format_mentions(mentions)
    if mentions_text:
        digest.append(mentions_text)
        schedule_md += "\n\n" + mentions_text + "\n"
    outlook_md = assets["outlook"].to_markdown(week_display(week))

    if not complete:
        missing = ", ".join(k for k in ("macro", "unlocks") if not availability.get(k, False))
        analysis_md = f"Data incomplete ({missing} unavailable). Available-source analysis only.\n\n" + analysis_md
        outlook_md = ("WEEKLY MARKET OUTLOOK\n\n"
                      f"• Outlook withheld: {missing} data unavailable for this week.\n\n"
                      "Not a Financial Advice, Do Your Own Research\n")

    manifest = build_source_manifest(
        assets["macro_events"], assets["unlock_events"], week.label,
        snapshot_notes={"origins": assets["origins"]},
    )
    holiday_events, holiday_coverage = collect_us_holidays(week)
    manifest["alphagrowth_partial"] = {"attempted": partial_unlocks.attempted, "ok": partial_unlocks.ok,
                                    "note": partial_unlocks.note, "as_of": partial_unlocks.as_of,
                                    "omitted_mixed": partial_unlocks.omitted_mixed,
                                    "source": "Data: AlphaGrowth (alphagrowth.io)"}
    highlights_info = {
        "policy": "US headline releases, medium/high impact; cliff unlocks at or above either threshold",
        "min_circulating_pct": MIN_CIRCULATING_PCT,
        "min_usd": MIN_UNLOCK_USD,
        "macro_count": len(highlights.macro),
        "unlock_count": len(highlights.unlocks) + len(highlights.partial.events),
    }
    manifest["calendar_highlights"] = highlights_info
    manifest["holiday_coverage"] = holiday_coverage
    manifest["remaining_from_wib"] = wib_iso(assets["remaining_from"]) if assets.get("remaining_from") else None
    manifest["dataset_availability"] = availability
    for holiday in holiday_events:
        manifest["records"].append({
            "event_id": holiday.event_id, "kind": "HOLIDAY", "event": holiday.name,
            "market_date": holiday.market_date, "date_wib": holiday.date_wib,
            "scope": holiday.scope, "nyse_closed": holiday.nyse_closed,
            "source_name": "OPM federal holidays" if holiday.scope == "federal" else "NYSE hours and calendars",
            "source_url": holiday.source_url, "nyse_source_url": holiday.nyse_source_url,
            "snapshot_checked_at": holiday.checked_at,
            "fields_obtained": ["name", "market_date", "scope", "nyse_closed"],
        })
    manifest["sources"] = sorted({row["source_name"] for row in manifest["records"]})
    manifest["source_count"] = len(manifest["sources"])
    normalized = {
        "week": week.label,
        "remaining_from_wib": wib_iso(assets["remaining_from"]) if assets.get("remaining_from") else None,
        "dataset_availability": availability,
        "calendar_highlights": highlights_info,
        "alphagrowth_partial": {"attempted": partial_unlocks.attempted, "ok": partial_unlocks.ok,
                                 "note": partial_unlocks.note, "as_of": partial_unlocks.as_of,
                                 "omitted_mixed": partial_unlocks.omitted_mixed,
                                 "events": partial_unlocks.events, "source": "Data: AlphaGrowth (alphagrowth.io)"},
        "coinmarketcal_mentions": {"attempted": mentions.attempted, "ok": mentions.ok,
                                   "note": mentions.note, "events": mentions.events},
        "week_display": week.display_title,
        "generated_at_wib": wib_iso(now_wib()),
        "macro_events": [e.to_dict() for e in assets["macro_events"]],
        "holidays": [h.to_dict() for h in holiday_events],
        "holiday_coverage": holiday_coverage,
        "unlock_events": [u.to_dict() for u in assets["unlock_events"]],
        "macro_analysis": [a.to_dict() for a in assets["macro_analyses"]],
        "unlock_analysis": [a.to_dict() for a in assets["unlock_analyses"]],
        "outlook": assets["outlook"].__dict__,
        "validation_findings": assets["findings"],
    }

    generated_note = f"Generated {now_wib():%d %b %Y %H:%M} WIB"

    if dry_run:
        _log("dry-run: skipping file writes (rendering kept in memory is not supported by Pillow save)")
        return {"png": None, "image_available": image_available, "schedule": schedule_md, "schedule_ansi": schedule_ansi,
                "digest": digest,
                "analysis": analysis_md, "outlook": outlook_md, "manifest": manifest,
                "paths": {}}

    if image_available:
        render_featured(week, highlights.macro, highlights.unlocks, png_path,
                    cfg=cfg,
                    partial_events=highlights.partial.events if partial_image else None,
                    remaining_from=assets.get("remaining_from"),
                    macro_unplaced=assets.get("macro_unplaced_count", 0),
                    unlock_omitted=partial_unlocks.omitted_mixed if partial_image else 0)

    schedule_path.write_text(schedule_md, encoding="utf-8")
    analysis_path.write_text(analysis_md, encoding="utf-8")
    outlook_path.write_text(outlook_md, encoding="utf-8")
    write_json(manifest_path, manifest)
    write_json(normalized_path, normalized)

    return {
        "png": png_path if image_available else None, "image_available": image_available, "schedule": schedule_md, "schedule_ansi": schedule_ansi,
        "digest": digest,
        "analysis": analysis_md,
        "outlook": outlook_md, "manifest": manifest,
        "paths": {
            "png": png_path if image_available else None, "schedule": schedule_path, "analysis": analysis_path,
            "outlook": outlook_path, "manifest": manifest_path, "normalized": normalized_path,
        },
    }


def completion_report(cfg: Config, week, assets: dict, outputs: dict,
                      publish_result, discord_status: dict) -> str:
    macro_events = assets["macro_events"]
    unlock_events = assets["unlock_events"]
    missing = sum(1 for e in macro_events if not e.forecast)
    availability = assets.get("availability", {"macro": True, "unlocks": True})
    quality_counts: dict[str, int] = {}
    for e in macro_events:
        quality_counts[e.provenance.data_quality] = quality_counts.get(e.provenance.data_quality, 0) + 1
    for u in unlock_events:
        quality_counts[u.provenance.data_quality] = quality_counts.get(u.provenance.data_quality, 0) + 1

    lines = [
        "=" * 68,
        "MAINFRAME CRYPTO CALENDAR — COMPLETION SUMMARY",
        "=" * 68,
        f"Reporting period    : {week.monday:%Y-%m-%d} .. {week.sunday:%Y-%m-%d} "
        f"({week.display_title}, {week_display(week)})",
        f"Timezone            : Asia/Jakarta (WIB, UTC+7)",
        f"Macro events        : {len(macro_events) if availability.get('macro') else str(len(macro_events)) + ' (partial / unavailable)'} "
        f"(HIGH {sum(1 for e in macro_events if e.importance == 'HIGH')}, "
        f"MEDIUM {sum(1 for e in macro_events if e.importance == 'MEDIUM')}, "
        f"LOW {sum(1 for e in macro_events if e.importance == 'LOW')})",
        f"Token unlock events : {len(unlock_events) if availability.get('unlocks') else 'unavailable'}",
        f"Distinct sources    : {outputs['manifest']['source_count']}",
        f"No consensus published: {missing} (rendered as 'Est: not published', never estimated)",
        f"Data quality        : {', '.join(f'{k}={v}' for k, v in sorted(quality_counts.items()))}",
        f"Data origins        : macro={assets['origins']['macro']}",
        f"                      unlocks={assets['origins']['unlocks']}",
        "",
        "Files generated:",
    ]
    for key, path in outputs["paths"].items():
        lines.append(f"  - {path}")

    lines += [
        "",
        f"Calendar highlights : {outputs['manifest']['calendar_highlights']['macro_count']} macro, "
        f"{outputs['manifest']['calendar_highlights']['unlock_count']} unlock(s)",
        f"Image available     : {outputs['image_available']}",
        f"Discord publishing  : {publish_result['status']}",
        f"Discord transport   : {discord_status['transport']} "
        f"(bot_token={discord_status['bot_token_configured']}, "
        f"channel_id={discord_status['channel_id_configured']}, "
        f"webhook={discord_status['webhook_configured']})",
    ]
    if publish_result.get("detail"):
        lines.append(f"                      {publish_result['detail']}")
    feed = assets.get("alphagrowth", UnlockFeed())
    if feed.attempted:
        lines.append(f"AlphaGrowth partial : {len(feed.events)} tracked event(s)" if feed.ok
                     else f"AlphaGrowth partial : unavailable | {feed.note}")

    findings = assets["findings"]
    lines.append("")
    if findings:
        lines.append("Validation findings:")
        for f in findings:
            lines.append(f"  - [{f['severity'].upper()}] {f['message']}")
    else:
        if macro_events or unlock_events:
            lines.append("Validation findings : none (available events structurally valid)")
        else:
            lines.append("Validation findings : none (no events were available for validation)")

    lines += [
        "",
        "Known limitations:",
        "  - Macro consensus values come from the provider cited in the manifest; where no",
        "    consensus was published the field is null and displayed as 'Est: not published'.",
        "  - Only an exact-week snapshot or a usable live/cache response counts as available.",
        "  - Token-unlock USD values are aggregator marks at retrieval time, not contractual.",
        "  - The fundamental analysis engine is deterministic and rule-based by design;",
        "    it explains transmission channels and does not output price predictions.",
        "=" * 68,
    ]
    return "\n".join(lines)


def print_discord_payload(outputs: dict, cfg) -> None:
    """Show the exact messages the publisher would send, and their sizes.

    Print the same text payloads sent to Discord and flag oversized messages.
    An uncaptioned calendar PNG follows the text when image posting is enabled.
    Analysis and outlook are local outputs.
    """
    from src.text_report import chunk_analysis_for_discord, discord_payload_size

    limit = int(cfg.get("discord.max_message_chars", 1900))
    messages: list[tuple[str, str]] = []
    digest = outputs.get("digest") or []
    if digest and cfg.get("discord.post_digest", True):
        for index, text in enumerate(digest):
            for msg in chunk_analysis_for_discord(text, limit):
                messages.append(("calendar" if index == 0 else "notes", msg))

    print()
    print("=" * 78)
    image_planned = bool(digest and cfg.get("discord.post_digest", True)
                         and cfg.get("discord.post_image", True)
                         and outputs.get("image_available", True))
    total = len(messages) + int(image_planned)
    print(f"DISCORD PAYLOAD — {total} message(s). Nothing was sent.")
    print("=" * 78)
    worst = 0
    for n, (kind, msg) in enumerate(messages, 1):
        size = discord_payload_size(msg)
        worst = max(worst, size)
        flag = "  <-- TOO LARGE" if size > limit else ""
        print(f"\n----- [{n}/{total}] {kind} · {size} bytes{flag} -----")
        print(msg)
    if image_planned:
        print(f"\n----- [{total}/{total}] image · PNG attachment -----")
        print("Calendar image, without a caption (not rendered in this text preview).")
    print()
    print("=" * 78)
    print(f"largest payload: {worst} bytes · limit {limit} · "
          f"{'OK' if worst <= limit else 'FAIL'}")
    print("=" * 78)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="MAINFRAME weekly crypto calendar generator",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__)
    parser.add_argument("--week", default="next",
                        help="'next' (default), 'current', or YYYY-MM-DD (any day in the target week)")
    parser.add_argument("--image-only", action="store_true",
                        help="send only the generated PNG; requires --publish")
    parser.add_argument("--remaining", action="store_true",
                        help="show only upcoming events in the current week")
    parser.add_argument("--dry-run", action="store_true",
                        help="validate and analyse without writing files")
    parser.add_argument("--refresh-data", action="store_true",
                        help="bypass the local cache and re-fetch live data (falls back if unreachable)")
    parser.add_argument("--offline", action="store_true",
                        help="never touch the network; use cache or the verified snapshot only")
    parser.add_argument("--preview", action="store_true",
                        help="print the text schedule and analysis to stdout after generating")
    parser.add_argument("--show", action="store_true",
                        help="print every Discord message exactly as it would be sent, "
                             "with its size, then exit (no webhook, no network)")
    parser.add_argument("--publish", action="store_true",
                        help="send calendar, optional notes and image to Discord (requires auto_post=true and credentials)")
    parser.add_argument("--config", default=None, help="path to an alternative config.json")
    parser.add_argument("--status", action="store_true",
                        help="print provider/discord configuration status and exit")
    parser.add_argument("--quiet", action="store_true", help="suppress the summary block")
    args = parser.parse_args(argv)

    try:
        cfg = Config.load(args.config)
    except Exception as exc:  # noqa: BLE001
        _fail(f"Could not load config: {exc}")

    publisher = DiscordPublisher(cfg)

    if args.status:
        print(json.dumps({
            "providers": provider_status_report(cfg),
            "discord": publisher.describe(),
            "discord_transport": publisher.transport(),
            "auto_post": cfg.get("discord.auto_post", False),
        }, indent=2))
        return 0

    try:
        week = resolve_week(args.week)
    except ValueError as exc:
        _fail(str(exc))

    if args.image_only and (not args.publish or args.show or args.dry_run):
        _fail("--image-only requires --publish, without preview modes.")
    if args.remaining and (args.week != "current" or args.offline or args.show or args.dry_run):
        _fail("--remaining requires --week current and live data; use a non-publishing run to preview.")
    remaining_from = now_wib() if args.remaining else None
    _log(f"reporting week {week.label} ({week.display_title})")

    try:
        assets = build_assets_for_week(cfg, week, refresh=args.refresh_data,
                                      offline=args.offline or args.show or args.dry_run,
                                      remaining_from=remaining_from)
    except Exception as exc:  # noqa: BLE001
        if args.verbose if hasattr(args, "verbose") else False:
            traceback.print_exc()
        _fail(f"data collection failed: {exc}")

    unavailable = [k for k, available in assets["availability"].items() if not available]
    if unavailable:
        for kind in unavailable:
            _log(f"{kind} data unavailable: {assets['origins'][kind]}")
    hard_errors = [f for f in assets["findings"] if f["severity"] == "error"]
    if hard_errors:
        for f in hard_errors:
            _log(f"validation error: {f['message']}")

    outputs = write_outputs(cfg, week, assets, dry_run=args.dry_run)

    publish_result = {"status": "not attempted", "detail": None}
    if args.publish and (args.dry_run or args.show):
        # Preview modes must never send a message, even if --publish is present.
        publish_result = {"status": "skipped",
                          "detail": "--dry-run or --show given, so nothing was sent to Discord"}
    elif args.publish and args.remaining and not outputs["image_available"]:
        publish_result = {"status": "blocked", "detail": "Remaining-week sources unavailable; nothing was sent"}
    elif args.publish and hard_errors:
        # Refuse to publish a calendar that failed validation rather than posting
        # numbers we already know are inconsistent.
        publish_result = {"status": "blocked",
                          "detail": f"{len(hard_errors)} validation error(s); fix before publishing"}
    elif args.publish:
        enabled = bool(cfg.get("discord.auto_post", False))
        res = publisher.publish(outputs["paths"].get("png"),
                                outputs["schedule"], outputs["analysis"], outputs["outlook"],
                                enabled=enabled,
                                schedule_ansi=outputs.get("schedule_ansi"),
                                digest=outputs.get("digest"),
                                include_image=outputs["image_available"],
                                image_only=args.image_only)
        if not enabled:
            publish_result = {"status": "skipped",
                              "detail": "discord.auto_post is false in config/config.json"}
        elif res.ok and not res.attempted:
            publish_result = {"status": "skipped", "detail": res.skipped_reason}
        elif res.ok:
            publish_result = {"status": "published",
                              "detail": f"{res.messages_sent} message(s), image={res.image_uploaded}"}
        else:
            publish_result = {"status": "failed",
                              "detail": "; ".join(res.errors) or (res.skipped_reason or "unknown")}
    else:
        publish_result = {"status": "disabled (local only)",
                          "detail": "run again with --publish to send to Discord"}

    if not args.quiet and not args.dry_run:
        print(completion_report(cfg, week, assets, outputs, publish_result,
                                publisher.describe()))

    if args.show:
        print_discord_payload(outputs, cfg)

    if args.preview or (args.dry_run and not args.show):
        print()
        print(outputs["schedule"])
        print(outputs["analysis"])
        print(outputs["outlook"])

    if publish_result["status"] == "failed":
        return 2
    if hard_errors or unavailable:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
