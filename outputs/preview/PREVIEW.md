# Preview set — 2026-11-23_to_2026-11-29

Calendar, analysis and outlook previews use Discord payloads. The full schedule card is a local report preview and is not posted.

## Sizes

| Output | Check |
| --- | --- |
| digest 1 | 975 chars · under limit 1800 |
| schedule card | 4 messages · largest 1647 bytes · OK |
| outlook | 1 messages · largest 1744 bytes · OK |

`discord_light_check_*` is the same message on Discord's light theme. It exists because colour contrast is theme-dependent: a hue that reads well on dark can vanish on white, and the payload is byte-identical either way.

## Files

- `discord_digest_2026-11-23_2026-11-29_1.png` — 136 KB
- `discord_light_check_2026-11-23_2026-11-29.png` — 140 KB
- `discord_preview_analysis_2026-11-23_2026-11-29_1.png` — 209 KB
- `discord_preview_analysis_2026-11-23_2026-11-29_2.png` — 120 KB
- `discord_preview_outlook_2026-11-23_2026-11-29.png` — 179 KB
- `discord_preview_schedule_2026-11-23_2026-11-29_1.png` — 129 KB
- `discord_preview_schedule_2026-11-23_2026-11-29_2.png` — 95 KB

## Regenerate

```bash
python3 tools/make_previews.py --all
```

## See the raw payloads

```bash
python3 run_calendar.py --week next --show --quiet
```

That prints every message with its byte size and the exact text, which is the fastest way to check a change without a webhook.
