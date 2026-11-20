# Preview set — 2026-11-23_to_2026-11-29

Generated from the same code path the bot runs. Nothing here was drawn by hand: every image is the serialised message, rendered.

## Sizes

| Output | Check |
| --- | --- |
| digest 1 | 1024 chars · under limit 1800 |
| digest 2 | 680 chars · under limit 1800 |
| schedule card | 4 messages · largest 1647 bytes · OK |

`discord_light_check_*` is the same message on Discord's light theme. It exists because colour contrast is theme-dependent: a hue that reads well on dark can vanish on white, and the payload is byte-identical either way.

## Files

- `discord_digest_2026-11-23_2026-11-29_1.png` — 131 KB
- `discord_digest_2026-11-23_2026-11-29_2.png` — 63 KB
- `discord_light_check_2026-11-23_2026-11-29_1.png` — 130 KB
- `discord_light_check_2026-11-23_2026-11-29_2.png` — 34 KB
- `discord_preview_analysis_2026-11-23_2026-11-29_1.png` — 201 KB
- `discord_preview_analysis_2026-11-23_2026-11-29_2.png` — 216 KB
- `discord_preview_analysis_2026-11-23_2026-11-29_3.png` — 195 KB
- `discord_preview_analysis_2026-11-23_2026-11-29_4.png` — 175 KB
- `discord_preview_schedule_2026-11-23_2026-11-29_1.png` — 130 KB
- `discord_preview_schedule_2026-11-23_2026-11-29_2.png` — 96 KB

## Regenerate

```bash
python3 tools/make_previews.py --all
```

## See the raw payloads

```bash
python3 run_calendar.py --week next --show --quiet
```

That prints every message with its byte size and the exact text, which is the fastest way to check a change without a webhook.
