# Discord delivery — setup

MAINFRAME publishes to one Discord channel. Nothing is sent unless **both**
`discord.auto_post` is `true` **and** you pass `--publish`.

## 1. Pick a transport

**Webhook (recommended — no bot account, 2 minutes)**

1. Discord → your server → the target channel → ⚙️ *Edit Channel* → *Integrations* → *Webhooks*
2. *New Webhook* → copy the URL
3. Export it for the run only:

```bash
export MAINFRAME_DISCORD_WEBHOOK='https://discord.com/api/webhooks/…'
```

**Bot token (only if you already have a bot in this server)**

```bash
export DISCORD_BOT_TOKEN='…'
export DISCORD_CHANNEL_ID='123456789012345678'   # right-click channel → Copy Channel ID
```

The bot needs `Send Messages` + `Attach Files` in that channel.

> `channel_id` is never guessed. If it is empty, the publisher falls back to the webhook.

## 2. Turn publishing on

In `config/config.json`:

```json
"discord": { "auto_post": true }
```

## 3. Send

```bash
python run_calendar.py --week next --publish
```

Add `--dry-run` to rehearse without touching the network — a dry run **never**
posts, even with `--publish`.

## What lands in the channel

| # | Message |
|---|---|
| 1 | Calendar PNG (attachment) |
| 2 | `WEEKLY SCHEDULE (WIB)` header |
| 3–11 | The schedule card, split on **day boundaries**, each message its own ```ansi block so colour and columns survive |
| 7+ | Fundamental analysis, then the weekly outlook, split at paragraph boundaries |

## Colour

The schedule is posted inside a ```ansi block, which is the only way Discord renders
colour. The palette is deliberately small and semantic:

| Colour | Meaning |
|---|---|
| cyan | `UNLOCK` — supply events |
| magenta | `FED` — policy |
| red | `INFL` — inflation |
| yellow | `JOBS` — employment |
| green | `GROWTH` — activity |
| blue | `HOUSING` |
| cyan (dim) | `SURVEY` |

Token-unlock tiers use **one** hue only — bold red for `Extreme`, red for `High`,
default for everything else. A second full red/yellow/green ramp would have
collided with the category palette and made one hue mean two things.

Disable it with `"use_ansi": false` in `config/config.json`; the plain card is
posted instead. The `.md` files written to `outputs/` never contain escape bytes.

## Why the splitting looks fussy

Discord rejects any message over 2000 characters, and it counts the
**serialised** payload. `·`, `—` and `≈` become `\u00b7` (6 bytes each), so a
3,430-character card is ~6,600 bytes on the wire. Every size check in
`discord_payload_size()` measures the escaped payload, not `len(text)`.

The card is also a monospace table: splitting it anywhere except a day boundary
shears the columns, and a message that inherits an open ```` ``` ```` fence
without closing it renders as proportional text. Hence
`split_schedule_for_discord()` — it closes every fence it opens (tests enforce
this).

## Safety

- Credentials are read from the environment only. They are never written to disk,
  never enter the manifest, and never appear in logs or error output
  (`_scrub()` redacts webhook paths and `Bot` tokens).
- Publishing is **blocked** when `validate_events()` reports a hard error, so a
  calendar with an inconsistent number is never posted.
- Exit code `2` means publishing failed.

## Scheduled posts

`.github/workflows/weekly.yml` runs Sundays 02:00 UTC (09:00 WIB). Add the
webhook URL as a repository secret and reference it in the workflow:

```yaml
env:
  MAINFRAME_DISCORD_WEBHOOK: ${{ secrets.MAINFRAME_DISCORD_WEBHOOK }}
```

Keep `auto_post: false` in the committed config and flip it only in the CI
environment, so a local run can never post by accident.

## Troubleshooting

| Symptom | Cause |
|---|---|
| `No Discord transport configured` | env var not exported in this shell, or `auto_post` false |
| `skipped — discord.auto_post is false` | flip it in `config/config.json` |
| `HTTP 401` | webhook deleted, or wrong bot token |
| `HTTP 404` | wrong channel ID, or the bot is not in that channel |
| `HTTP 403` | bot lacks *Attach Files* (image upload) |
| `HTTP 400 (50035)` | payload too large — check `discord.max_message_chars` |
