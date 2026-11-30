#!/usr/bin/env python3
"""Render every output for one week and build the readable preview set.

    python3 tools/make_previews.py            # next week
    python3 tools/make_previews.py --all      # + the full card and analysis pages
    python3 tools/make_previews.py --open     # also try to open the folder

Everything lands in `outputs/preview/`:

    discord_digest_<week>_1.png        Discord calendar message
    discord_digest_<week>_2.png        optional weekly notes
    discord_preview_schedule_<week>.png the full ANSI card, page n of N
    discord_preview_analysis_<week>.png the analysis document, page n of N
    discord_preview_outlook_<week>.png  the outlook, page n of N
    MAINFRAME_*.png                     the real uploadable card
    PREVIEW.md                          an index with sizes and checks

Calendar and notes previews use the publisher’s payload strings; the generated
calendar PNG is uploaded last. Full schedule, analysis and outlook are local-only.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--week", default="next",
                    help="'next', 'current', or any YYYY-MM-DD in the target week")
    ap.add_argument("--offline", action="store_true", help="use only local cache or exact-week snapshots")
    ap.add_argument("--all", action="store_true",
                    help="also render the full card and the analysis document")
    ap.add_argument("--open", action="store_true", help="open the preview folder")
    args = ap.parse_args()

    import run_calendar
    from src.config import Config
    from src.text_report import (chunk_analysis_for_discord, discord_payload_size,
                                 split_schedule_for_discord)
    from src.timezone_handler import resolve_week
    from tools.preview_discord import render, render_light

    cfg = Config.load()
    week = resolve_week(args.week)
    assets = run_calendar.build_assets_for_week(cfg, week, offline=args.offline)
    out_dir = ROOT / "outputs" / "preview"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = f"{week.monday}_{week.sunday}"

    # Regenerate the real artifacts too, so the images in outputs/ match the
    # previews sitting next to them.
    outputs = run_calendar.write_outputs(cfg, week, assets)

    digest = outputs["digest"]

    made: list[Path] = []
    checks: list[tuple[str, str]] = []

    # Calendar and optional notes, chunked exactly as the publisher sends them.
    limit = int(cfg.get("discord.max_message_chars", 1900))
    for i, msg in enumerate(digest, 1):
        chunks = chunk_analysis_for_discord(msg, limit)
        largest = max((discord_payload_size(chunk) for chunk in chunks), default=0)
        pages = render(chunks, "DISCORD PREVIEW · " + ("CALENDAR" if i == 1 else "WEEKLY NOTES"),
                       out_dir / f"discord_digest_{stamp}_{i}.png",
                       f"{len(chunks)} message(s) · largest {largest} bytes · limit {limit}")
        made += pages
        checks.append((f"digest {i}", f"{len(msg)} chars · {len(chunks)} message(s) · "
                                      f"{'under' if largest <= limit else 'OVER'} limit {limit}"))

    # 2 — the full card is a local report, no longer posted to Discord.
    ansi = outputs["schedule_ansi"]
    chunks = split_schedule_for_discord(ansi, 1900, fence_lang="ansi")
    made += render(chunks, "MAINFRAME · CRYPTO CALENDAR",
                   out_dir / f"discord_preview_schedule_{stamp}.png",
                   f"{week.week_profile_label} · local report only")
    worst = max(discord_payload_size(c) for c in chunks)
    checks.append(("schedule card", f"{len(chunks)} messages · "
                                    f"largest {worst} bytes · {'OK' if worst <= 1900 else 'OVER'}"))

    # The same payload on the light theme. A colour that fails there fails for
    # every reader on a light client, and no assertion in the test suite would
    # notice, because the payload is byte-identical either way.
    made += render_light(chunk_analysis_for_discord(digest[0], limit), "MAINFRAME · LIGHT THEME CHECK",
                         out_dir / f"discord_light_check_{stamp}.png",
                         "the same payload, drawn on Discord's light theme")

    if args.all:
        made += render(chunk_analysis_for_discord(outputs["analysis"], 1900),
                       "DISCORD PREVIEW · ANALYSIS",
                       out_dir / f"discord_preview_analysis_{stamp}.png",
                       f"{week.week_profile_label} · local report only")
        outlook_chunks = chunk_analysis_for_discord(outputs["outlook"], 1900)
        made += render(outlook_chunks, "DISCORD PREVIEW · OUTLOOK",
                       out_dir / f"discord_preview_outlook_{stamp}.png",
                       f"{week.week_profile_label} · local report only", max_lines=100)
        worst_outlook = max((discord_payload_size(c) for c in outlook_chunks), default=0)
        checks.append(("outlook", f"{len(outlook_chunks)} messages · largest "
                                  f"{worst_outlook} bytes · {'OK' if worst_outlook <= 1900 else 'OVER'}"))

    # 3 — the index.
    index = [
        f"# Preview set — {week.label}",
        "",
        ("Calendar and notes previews use Discord payloads. " +
         ("The generated calendar PNG is uploaded last without a caption. "
          if outputs["image_available"] else "The calendar PNG is withheld because data is incomplete. ") +
         "Analysis, outlook and the full schedule card are local report previews and are not posted."),
        "",
        "## Sizes",
        "",
        "| Output | Check |",
        "| --- | --- |",
    ]
    index += [f"| {name} | {detail} |" for name, detail in checks]
    index += [
        "",
        "`discord_light_check_*` is the same message on Discord's light theme. It "
        "exists because colour contrast is theme-dependent: a hue that reads well "
        "on dark can vanish on white, and the payload is byte-identical either way.",
        "",
        "## Files",
        "",
    ]
    for p in sorted(made):
        index.append(f"- `{p.name}` — {p.stat().st_size // 1024} KB")
    index += [
        "",
        "## Regenerate",
        "",
        "```bash",
        "python3 tools/make_previews.py --all",
        "```",
        "",
        "## See the raw payloads",
        "",
        "```bash",
        "python3 run_calendar.py --week next --show --quiet",
        "```",
        "",
        "That prints every message with its byte size and the exact text, which "
        "is the fastest way to check a change without a webhook.",
        "",
    ]
    (out_dir / "PREVIEW.md").write_text("\n".join(index), encoding="utf-8")

    print(f"week {week.label}: {len(made)} image(s) + PREVIEW.md -> {out_dir}")
    for name, detail in checks:
        print(f"  {name:14s} {detail}")
    if args.open:
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        try:
            subprocess.run([opener, str(out_dir)], check=False)
        except FileNotFoundError:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
