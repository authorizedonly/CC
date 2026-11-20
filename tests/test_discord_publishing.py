"""Discord delivery: gating, transport selection, secret hygiene, chunking."""

import json

import pytest

from src.config import Config
from src.discord_publisher import DiscordPublisher, _scrub
from src.text_report import chunk_for_discord


def _cfg(tmp_path, **discord):
    base = {
        "discord": {
            "auto_post": False,
            "webhook_url_env": "TEST_WEBHOOK",
            "bot_token_env": "TEST_TOKEN",
            "channel_id_env": "TEST_CHANNEL",
            "channel_id": None,
            "post_image": True,
            "post_schedule": True,
            "post_analysis": True,
            "post_outlook": True,
            "max_message_chars": 1900,
            "inter_message_delay_seconds": 0,
            **discord,
        }
    }
    path = tmp_path / "config.json"
    path.write_text(json.dumps(base))
    return Config.load(path)


def test_no_credentials_means_no_transport(tmp_path, monkeypatch):
    for env in ("TEST_WEBHOOK", "TEST_TOKEN", "TEST_CHANNEL"):
        monkeypatch.delenv(env, raising=False)
    pub = DiscordPublisher(_cfg(tmp_path))
    assert pub.transport() == "none"
    result = pub.publish(None, "s", "a", "o", enabled=True)
    assert result.attempted is False
    assert "No Discord transport configured" in result.skipped_reason


def test_publish_is_gated_off_by_default(tmp_path, monkeypatch):
    for env in ("TEST_WEBHOOK", "TEST_TOKEN", "TEST_CHANNEL"):
        monkeypatch.delenv(env, raising=False)
    pub = DiscordPublisher(_cfg(tmp_path))
    result = pub.publish(None, "s", "a", "o", enabled=False)
    assert result.attempted is False
    assert result.ok is True
    assert "disabled" in result.skipped_reason.lower()


def test_webhook_transport_is_preferred_when_no_channel_id(tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_WEBHOOK", "https://discord.com/api/webhooks/1/abc")
    monkeypatch.delenv("TEST_TOKEN", raising=False)
    monkeypatch.delenv("TEST_CHANNEL", raising=False)
    assert DiscordPublisher(_cfg(tmp_path)).transport() == "webhook"


def test_bot_transport_requires_both_token_and_channel(tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_TOKEN", "bot-token-value")
    monkeypatch.delenv("TEST_CHANNEL", raising=False)
    assert DiscordPublisher(_cfg(tmp_path)).transport() == "none"
    monkeypatch.setenv("TEST_CHANNEL", "1234567890")
    assert DiscordPublisher(_cfg(tmp_path)).transport() == "bot"


def test_describe_never_leaks_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_TOKEN", "supersecret")
    monkeypatch.setenv("TEST_CHANNEL", "123")
    desc = DiscordPublisher(_cfg(tmp_path)).describe()
    blob = json.dumps(desc)
    assert "supersecret" not in blob


def test_scrub_removes_token_fragments():
    assert "abcdef" not in _scrub("https://discord.com/api/webhooks/1/abcdef")
    assert "abcdef" not in _scrub("GET /x?token=abcdef")


def test_configured_webhook_delivers_messages(tmp_path, monkeypatch):
    """Full happy path against a stubbed HTTP layer — no network needed."""
    monkeypatch.setenv("TEST_WEBHOOK", "https://discord.com/api/webhooks/1/abc")
    monkeypatch.delenv("TEST_TOKEN", raising=False)
    sent: list[str] = []

    import src.discord_publisher as dp

    def fake_post(url, payload, headers, timeout=30):
        sent.append(payload["content"])
        return 200, {}

    monkeypatch.setattr(dp, "_post", fake_post)
    pub = DiscordPublisher(_cfg(tmp_path, auto_post=True))
    result = pub.publish(None, "schedule body", "**FUNDAMENTAL ANALYSIS**\n\nanalysis body", "**WEEKLY MARKET OUTLOOK**\n\noutlook body", enabled=True)
    assert result.ok and result.transport == "webhook"
    # Analysis and outlook remain; the old schedule is not posted.
    assert result.messages_sent == 2
    assert all("WEEKLY SCHEDULE" not in m and "schedule body" not in m for m in sent)
    assert any("FUNDAMENTAL ANALYSIS" in m for m in sent)
    assert any("WEEKLY MARKET OUTLOOK" in m for m in sent)


@pytest.mark.parametrize("transport", ["webhook", "bot"])
def test_only_calendar_digest_is_posted_and_image_has_no_caption(tmp_path, monkeypatch, transport):
    import src.discord_publisher as dp

    monkeypatch.setenv("TEST_WEBHOOK", "https://discord.com/api/webhooks/1/abc")
    if transport == "bot":
        monkeypatch.setenv("TEST_TOKEN", "test-token")
        monkeypatch.setenv("TEST_CHANNEL", "123")
    else:
        monkeypatch.delenv("TEST_TOKEN", raising=False)
        monkeypatch.delenv("TEST_CHANNEL", raising=False)
    sent, uploads = [], []
    monkeypatch.setattr(dp, "_post", lambda url, payload, headers, **kw:
                        (sent.append(payload["content"]), (200, {}))[1])
    monkeypatch.setattr(dp, "_post_multipart", lambda url, fields, path, headers, **kw:
                        (uploads.append((fields, path)), (200, {}))[1])
    image = tmp_path / "calendar.png"
    image.write_bytes(b"image")
    pub = DiscordPublisher(_cfg(tmp_path, post_schedule=True))
    result = pub.publish(image, "old schedule", "**FUNDAMENTAL ANALYSIS**\n\nanalysis", "**WEEKLY MARKET OUTLOOK**\n\noutlook", enabled=True,
                         schedule_ansi="old ansi schedule",
                         digest=["grouped calendar", "unwanted brief"])
    assert result.ok and result.transport == transport
    assert result.messages_sent == 4 and result.image_uploaded
    assert uploads == [({"content": ""}, image)]
    assert sent == ["grouped calendar", "**FUNDAMENTAL ANALYSIS**\n\nanalysis",
                    "**WEEKLY MARKET OUTLOOK**\n\noutlook"]


def test_long_analysis_is_split_into_multiple_messages(tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_WEBHOOK", "https://discord.com/api/webhooks/1/abc")
    monkeypatch.delenv("TEST_TOKEN", raising=False)
    sent: list[str] = []

    import src.discord_publisher as dp
    monkeypatch.setattr(dp, "_post",
                        lambda url, payload, headers, timeout=30: (sent.append(payload["content"]), (200, {}))[1])

    pub = DiscordPublisher(_cfg(tmp_path, auto_post=True))
    long_analysis = "\n\n".join(f"### Event {i}\n" + "detail " * 90 for i in range(12))
    pub.publish(None, "s", long_analysis, "o", enabled=True)
    assert len(sent) > 2
    assert all(len(m) <= 1900 for m in sent)


# ---------------------------------------------------------------------------
# End-to-end against a real local HTTP server (no network, no stubs): this is
# what exercises the multipart PNG upload and the on-the-wire chunk sizes.
# ---------------------------------------------------------------------------

class _Sink:
    """Tiny HTTP server that records exactly what the publisher sends."""

    def __init__(self):
        import http.server
        import threading

        sink = self
        self.requests: list[dict] = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(length)
                ctype = self.headers.get("Content-Type", "")
                sink.requests.append({
                    "path": self.path,
                    "ctype": ctype,
                    "len": len(body),
                    "body": body,
                    "auth": self.headers.get("Authorization"),
                })
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"id": "1"}')

            def log_message(self, *a):  # silence the test output
                pass

        self.httpd = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}/api/webhooks/1/abc"

    def stop(self):
        self.httpd.shutdown()


def test_end_to_end_upload_and_message_sizes(tmp_path, monkeypatch):
    sink = _Sink()
    try:
        monkeypatch.setenv("TEST_WEBHOOK", sink.url)
        monkeypatch.delenv("TEST_TOKEN", raising=False)

        # A real PNG and a real card, not placeholders.
        png = tmp_path / "cal.png"
        from PIL import Image
        Image.new("RGB", (80, 60), (17, 19, 21)).save(png)

        card = "```\n" + "\n".join(f"line {i:02d} " + "x" * 45 for i in range(120)) + "\n```"

        pub = DiscordPublisher(_cfg(tmp_path, auto_post=True))
        result = pub.publish(png, card, "analysis " * 400, "outlook " * 50, enabled=True)

        assert result.ok, result.errors
        assert result.image_uploaded is True
        # nothing may exceed Discord's 2000-char hard cap
        for r in sink.requests:
            if "multipart" in r["ctype"]:
                continue
            assert r["len"] < 2000, f"oversized message: {r['len']}"
        # every text message is non-empty json with a content field
        import json as _json
        for r in sink.requests:
            if "multipart" in r["ctype"]:
                assert b'name="files[0]"' in r["body"]
                assert b"\x89PNG" in r["body"]
            else:
                assert _json.loads(r["body"])["content"].strip()
        # the webhook URL must never leak into a log line
        assert all("/webhooks/1/abc" not in e for e in result.errors)
    finally:
        sink.stop()


def test_chunker_keeps_code_fences_balanced():
    """An unbalanced fence renders the aligned card as proportional text."""
    card = "```\n" + "\n".join(f"row {i:03d} " + "x" * 40 for i in range(60)) + "\n```"
    for limit in (300, 500, 1900):
        for chunk in chunk_for_discord(card, limit):
            assert chunk.count("```") % 2 == 0, f"unbalanced fence at limit={limit}"


def test_chunker_keeps_code_fences_balanced():
    """An unbalanced fence renders the aligned card as proportional text."""
    card = "```\n" + "\n".join(f"row {i:03d} " + "x" * 40 for i in range(60)) + "\n```"
    for limit in (300, 500, 1900):
        for chunk in chunk_for_discord(card, limit):
            assert chunk.count("```") % 2 == 0, f"unbalanced fence at limit={limit}"


def test_chunks_never_exceed_the_limit():
    for limit in (300, 500, 1900):
        for chunk in chunk_for_discord("x" * 40 + "\n" * 2 + "```\n" + "y" * 30 + "\n" * 50 + "```", limit):
            assert len(chunk) <= limit, f"{len(chunk)} > {limit}"


def test_ansi_schedule_chunks_stay_balanced():
    """A coloured card must stay inside ```ansi, or Discord prints raw escapes."""
    from datetime import date

    from src.ansi import visible_len
    from src.config import Config
    from src.economic_calendar import collect_macro_events
    from src.providers import resolve_dataset
    from src.text_report import (
        build_schedule_ansi, discord_payload_size, split_schedule_for_discord,
    )
    from src.timezone_handler import week_from_monday
    from src.token_unlocks import collect_unlocks

    week = week_from_monday(date(2026, 11, 23))
    cfg = Config.load()
    macro = collect_macro_events(resolve_dataset(cfg, "macro", week.label, allow_live=False), week)
    unlocks = collect_unlocks(resolve_dataset(cfg, "unlocks", week.label, allow_live=False), week)
    card = build_schedule_ansi(week, macro, unlocks)

    assert "\x1b[" in card
    for msg in split_schedule_for_discord(card, 1900, fence_lang="ansi"):
        assert msg.startswith("```ansi")
        assert msg.count("```") == 2, "nested or unbalanced fence"
        assert discord_payload_size(msg) <= 1900
        # escapes must not eat alignment columns
        assert max(visible_len(l) for l in msg.splitlines()) <= 68


def test_schedule_splits_on_day_boundaries_only():
    """Splitting a monospace table mid-day shears its columns."""
    from src.text_report import split_schedule_for_discord

    card = "\n".join([
        "HDR ONE", "HDR TWO", "",
        "MON, 23 NOV", "─" * 20, "a" * 60,
        "TUE, 24 NOV", "─" * 20, "b" * 60,
        "WED, 25 NOV", "─" * 20, "c" * 60,
    ])
    for limit in (60, 120, 400, 1900):
        for msg in split_schedule_for_discord(card, limit):
            assert msg.count("```") % 2 == 0
            assert len(msg) <= limit
    # The first message carries the title; the rest carry a one-line
    # continuation marker instead of repeating the whole header.
    for limit in (400, 1900):
        msgs = split_schedule_for_discord(card, limit)
        assert "HDR ONE" in msgs[0]
        for msg in msgs[1:]:
            assert "HDR ONE" in msg and "cont." in msg


def test_publisher_never_sends_an_oversized_message(tmp_path, monkeypatch):
    """Discord rejects >2000 chars; check the real artifacts, not a fixture string."""
    from datetime import date

    from src.fundamental_analysis import (
        analyze_macro_event, analyze_unlock_events, build_weekly_outlook,
    )
    from src.providers import resolve_dataset
    from src.economic_calendar import collect_macro_events
    from src.token_unlocks import collect_unlocks
    from src.text_report import build_analysis_markdown, build_schedule_markdown, week_display
    from src.timezone_handler import week_from_monday

    WEEK = week_from_monday(date(2026, 11, 23))
    cfg0 = Config.load()
    macro = collect_macro_events(resolve_dataset(cfg0, "macro", WEEK.label, allow_live=False), WEEK)
    unlocks = collect_unlocks(resolve_dataset(cfg0, "unlocks", WEEK.label, allow_live=False), WEEK)
    macro_an = [analyze_macro_event(e) for e in macro]
    unlock_an = analyze_unlock_events(unlocks)

    sink = _Sink()
    try:
        monkeypatch.setenv("TEST_WEBHOOK", sink.url)
        monkeypatch.delenv("TEST_TOKEN", raising=False)

        sched = build_schedule_markdown(WEEK, macro, unlocks)
        anal = build_analysis_markdown(WEEK, macro_an, unlock_an, [])
        outl = build_weekly_outlook(WEEK, macro_an, unlock_an, macro, unlocks).to_markdown(
            week_display(WEEK))

        pub = DiscordPublisher(_cfg(tmp_path, auto_post=True))
        res = pub.publish(None, sched, anal, outl, enabled=True)
        assert res.ok, res.errors

        import json as _json
        for r in sink.requests:
            if "multipart" in r["ctype"]:
                continue
            content = _json.loads(r["body"])["content"]
            assert content.strip()
            assert len(_json.dumps({"content": content}).encode()) < 2000
            # fences must be balanced or the card renders as proportional text
            assert content.count("```") % 2 == 0
    finally:
        sink.stop()


def test_chunking_loses_nothing():
    """Splitting must not drop or duplicate a single character of content."""
    from src.text_report import discord_payload_size

    card = "```\n" + "\n".join(f"row {i:03d} " + "x" * 40 for i in range(60)) + "\n```"
    strip = lambda t: "".join(t.split())
    for limit in (300, 500, 1900):
        chunks = chunk_for_discord(card, limit)
        assert all(discord_payload_size(c) <= limit for c in chunks)
        assert all(c.count("```") % 2 == 0 for c in chunks)
        assert strip("".join(chunks).replace("```", "")) == strip(card.replace("```", ""))


def test_show_respects_calendar_switch_and_message_limit(tmp_path, capsys):
    import run_calendar

    cfg = _cfg(tmp_path, post_digest=False, post_analysis=False,
               post_outlook=True, max_message_chars=150)
    run_calendar.print_discord_payload({
        "digest": ["grouped calendar", "unwanted brief"],
        "schedule": "old schedule",
        "outlook": "outlook details",
    }, cfg)
    printed = capsys.readouterr().out
    assert "grouped calendar" not in printed
    assert "unwanted brief" not in printed
    assert "old schedule" not in printed
    assert "outlook details" in printed
    assert "limit 150" in printed


def test_real_analysis_publisher_and_show_use_same_chunks(tmp_path, monkeypatch, capsys):
    from datetime import date
    import run_calendar
    import src.discord_publisher as dp
    from src.text_report import chunk_analysis_for_discord
    from src.timezone_handler import week_from_monday

    week = week_from_monday(date(2026, 11, 23))
    assets = run_calendar.build_assets_for_week(Config.load(), week, offline=True)
    outputs = run_calendar.write_outputs(Config.load(), week, assets, dry_run=True)
    cfg = _cfg(tmp_path, post_image=False, post_digest=False,
               post_analysis=True, post_outlook=False)
    monkeypatch.setenv("TEST_WEBHOOK", "https://discord.com/api/webhooks/1/abc")
    monkeypatch.delenv("TEST_TOKEN", raising=False)
    monkeypatch.delenv("TEST_CHANNEL", raising=False)
    sent = []
    monkeypatch.setattr(dp, "_post", lambda url, payload, headers, **kw:
                        (sent.append(payload["content"]), (200, {}))[1])
    result = DiscordPublisher(cfg).publish(None, outputs["schedule"], outputs["analysis"],
                                           outputs["outlook"], enabled=True,
                                           digest=outputs["digest"])
    expected = chunk_analysis_for_discord(outputs["analysis"], 1900)
    assert result.ok and sent == expected
    assert sum(msg.count("FUNDAMENTAL ANALYSIS") for msg in sent) == 1
    assert "MAINFRAME | FUNDAMENTAL ANALYSIS" not in "\n".join(sent)
    run_calendar.print_discord_payload(outputs, cfg)
    shown = capsys.readouterr().out
    assert all(msg in shown for msg in expected)


def test_real_outlook_is_published_once_and_matches_show(tmp_path, monkeypatch, capsys):
    from datetime import date
    import run_calendar
    import src.discord_publisher as dp
    from src.text_report import chunk_analysis_for_discord
    from src.timezone_handler import week_from_monday

    week = week_from_monday(date(2026, 11, 23))
    assets = run_calendar.build_assets_for_week(Config.load(), week, offline=True)
    outputs = run_calendar.write_outputs(Config.load(), week, assets, dry_run=True)
    cfg = _cfg(tmp_path, post_image=False, post_digest=False, post_analysis=False,
               post_outlook=True)
    monkeypatch.setenv("TEST_WEBHOOK", "https://discord.com/api/webhooks/1/abc")
    monkeypatch.delenv("TEST_TOKEN", raising=False)
    monkeypatch.delenv("TEST_CHANNEL", raising=False)
    sent = []
    monkeypatch.setattr(dp, "_post", lambda url, payload, headers, **kw:
                        (sent.append(payload["content"]), (200, {}))[1])
    result = DiscordPublisher(cfg).publish(None, outputs["schedule"], outputs["analysis"],
                                           outputs["outlook"], enabled=True,
                                           digest=outputs["digest"])
    expected = chunk_analysis_for_discord(outputs["outlook"], 1900)
    assert result.ok and sent == expected
    assert sum(msg.count("WEEKLY MARKET OUTLOOK") for msg in sent) == 1
    assert all("MAINFRAME | WEEKLY" not in msg for msg in sent)
    run_calendar.print_discord_payload(outputs, cfg)
    shown = capsys.readouterr().out
    assert all(msg in shown for msg in expected)
