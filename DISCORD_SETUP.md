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

1. A chronological list of medium-sized Discord headings: `### • 10 Dec — Event · time WIB · Impact`.
2. A separately labelled CoinMarketCal list if there are possible matches or a search failure. Its source-displayed dates are not converted to WIB.
3. The calendar PNG, without a caption, when required source data is available.

Source attribution, partial coverage and omitted uncertain events appear on the
calendar image. When no image is sent, essential source and coverage notices
remain in the text. Detailed schedule and analysis stay local. An empty
highlight list does not imply no events.

## Message splitting

Discord payloads are split without dropping event lines, within the configured
limit. Each highlight retains its date even when the list spans several messages.
No ANSI colours are needed for the public message; local `.md` files are free of
escape bytes.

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
