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


@pytest.mark.parametrize("transport", ["webhook", "bot"])
def test_image_is_sent_last_after_calendar_and_notes(tmp_path, monkeypatch, transport):
    import src.discord_publisher as dp

    monkeypatch.setenv("TEST_WEBHOOK", "https://discord.com/api/webhooks/1/abc")
    if transport == "bot":
        monkeypatch.setenv("TEST_TOKEN", "test-token")
        monkeypatch.setenv("TEST_CHANNEL", "123")
    else:
        monkeypatch.delenv("TEST_TOKEN", raising=False)
        monkeypatch.delenv("TEST_CHANNEL", raising=False)
    sent = []
    monkeypatch.setattr(dp, "_post", lambda url, payload, headers, **kw:
                        (sent.append(("text", payload["content"])), (200, {}))[1])
    monkeypatch.setattr(dp, "_post_multipart", lambda url, fields, path, headers, **kw:
                        (sent.append(("image", fields, path)), (200, {}))[1])
    image = tmp_path / "calendar.png"
    image.write_bytes(b"image")
    # Even legacy configurations requesting all reports don't override the new contract.
    pub = DiscordPublisher(_cfg(tmp_path, post_image=True, post_schedule=True,
                                post_analysis=True, post_outlook=True))
    result = pub.publish(image, "old schedule", "old analysis", "old outlook", enabled=True,
                         digest=["grouped calendar", "weekly notes"])
    assert result.ok and result.transport == transport
    assert result.messages_sent == 3 and result.image_uploaded
    assert sent == [("text", "grouped calendar"), ("text", "weekly notes"),
                    ("image", {"content": ""}, image)]


def test_long_calendar_is_split_without_losing_events(tmp_path, monkeypatch):
    from src.text_report import discord_payload_size
    import src.discord_publisher as dp

    monkeypatch.setenv("TEST_WEBHOOK", "https://discord.com/api/webhooks/1/abc")
    monkeypatch.delenv("TEST_TOKEN", raising=False)
    sent = []
    monkeypatch.setattr(dp, "_post", lambda url, payload, headers, **kw:
                        (sent.append(payload["content"]), (200, {}))[1])
    calendar = "**Calendar**\n\n" + "\n\n".join(
        f"**Day {i}**\n• Event {i} " + "detail " * 45 for i in range(12))
    result = DiscordPublisher(_cfg(tmp_path, post_image=False)).publish(None, "s", "a", "o", enabled=True,
                                                                        digest=[calendar])
    assert result.ok and len(sent) > 2
    assert all(discord_payload_size(m) <= 1900 for m in sent)
    for i in range(12):
        assert sum(f"• Event {i} " in m for m in sent) == 1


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
        result = pub.publish(png, card, "analysis " * 400, "outlook " * 50,
                             enabled=True, digest=["Calendar", "Weekly notes"])

        assert result.ok, result.errors
        assert result.image_uploaded is True
        assert result.messages_sent == 3
        assert len(sink.requests) == 3
        assert [json.loads(r["body"])["content"] for r in sink.requests[:2]] == ["Calendar", "Weekly notes"]
        assert all("multipart" not in r["ctype"] for r in sink.requests[:2])
        assert "multipart" in sink.requests[-1]["ctype"]
        assert b'name="files[0]"' in sink.requests[-1]["body"]
        assert b"\x89PNG" in sink.requests[-1]["body"]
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

        pub = DiscordPublisher(_cfg(tmp_path, auto_post=True, post_image=False))
        from src.digest import build_digest
        digest = build_digest(WEEK, macro, unlocks, macro_an, unlock_an)
        res = pub.publish(None, sched, anal, outl, enabled=True, digest=digest)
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
    assert "outlook details" not in printed
    assert "limit 150" in printed


def test_real_digest_publisher_and_show_use_same_chunks(tmp_path, monkeypatch, capsys):
    from datetime import date
    import run_calendar
    import src.discord_publisher as dp
    from src.text_report import chunk_analysis_for_discord
    from src.timezone_handler import week_from_monday

    week = week_from_monday(date(2026, 11, 23))
    assets = run_calendar.build_assets_for_week(Config.load(), week, offline=True)
    outputs = run_calendar.write_outputs(Config.load(), week, assets, dry_run=True)
    cfg = _cfg(tmp_path, post_image=False, post_digest=True, post_analysis=True, post_outlook=True)
    monkeypatch.setenv("TEST_WEBHOOK", "https://discord.com/api/webhooks/1/abc")
    monkeypatch.delenv("TEST_TOKEN", raising=False)
    monkeypatch.delenv("TEST_CHANNEL", raising=False)
    sent = []
    monkeypatch.setattr(dp, "_post", lambda url, payload, headers, **kw:
                        (sent.append(payload["content"]), (200, {}))[1])
    result = DiscordPublisher(cfg).publish(None, outputs["schedule"], outputs["analysis"],
                                           outputs["outlook"], enabled=True,
                                           digest=outputs["digest"])
    expected = [c for msg in outputs["digest"] for c in chunk_analysis_for_discord(msg, 1900)]
    assert result.ok and sent == expected
    assert len(sent) == 1 and "CRYPTO CALENDAR" in sent[0]
    assert "FUNDAMENTAL ANALYSIS" not in "\n".join(sent)
    assert "WEEKLY MARKET OUTLOOK" not in "\n".join(sent)
    run_calendar.print_discord_payload(outputs, cfg)
    shown = capsys.readouterr().out
    assert all(msg in shown for msg in expected)


def test_missing_calendar_is_not_reported_as_success(tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_WEBHOOK", "https://discord.com/api/webhooks/1/abc")
    monkeypatch.delenv("TEST_TOKEN", raising=False)
    result = DiscordPublisher(_cfg(tmp_path)).publish(None, "s", "a", "o", enabled=True)
    assert not result.ok and not result.attempted
    assert "missing" in result.skipped_reason


def test_show_and_dry_run_never_publish_or_show_local_reports(monkeypatch, capsys):
    import run_calendar

    def forbidden(*args, **kwargs):
        raise AssertionError("preview must not publish")

    monkeypatch.setattr(DiscordPublisher, "publish", forbidden)
    code = run_calendar.main(["--week", "2026-11-23", "--dry-run", "--show",
                              "--publish", "--quiet"])
    output = capsys.readouterr().out
    assert code == 0
    assert "WEEKLY NOTES" not in output and "CRYPTO CALENDAR" in output
    assert "FUNDAMENTAL ANALYSIS" not in output
    assert "WEEKLY MARKET OUTLOOK" not in output


def test_image_follows_calendar_when_no_notes(tmp_path, monkeypatch):
    import src.discord_publisher as dp

    monkeypatch.setenv("TEST_WEBHOOK", "https://discord.com/api/webhooks/1/abc")
    monkeypatch.delenv("TEST_TOKEN", raising=False)
    monkeypatch.delenv("TEST_CHANNEL", raising=False)
    sent = []
    monkeypatch.setattr(dp, "_post", lambda u, p, h, **kw:
                        (sent.append(("text", p["content"])), (200, {}))[1])
    monkeypatch.setattr(dp, "_post_multipart", lambda u, fields, path, h, **kw:
                        (sent.append(("image", fields)), (200, {}))[1])
    image = tmp_path / "calendar.png"
    image.write_bytes(b"PNG")
    result = DiscordPublisher(_cfg(tmp_path)).publish(image, "s", "a", "o", enabled=True,
                                                      digest=["calendar"])
    assert result.ok and result.messages_sent == 2 and result.image_uploaded
    assert sent == [("text", "calendar"), ("image", {"content": ""})]


def test_missing_image_fails_before_any_message(tmp_path, monkeypatch):
    import src.discord_publisher as dp
    monkeypatch.setenv("TEST_WEBHOOK", "https://discord.com/api/webhooks/1/abc")
    monkeypatch.delenv("TEST_TOKEN", raising=False)
    sent = []
    monkeypatch.setattr(dp, "_post", lambda *args, **kw: sent.append(args))
    result = DiscordPublisher(_cfg(tmp_path)).publish(tmp_path / "missing.png", "s", "a", "o",
                                                      enabled=True, digest=["calendar", "notes"])
    assert not result.ok and not result.attempted and not result.image_uploaded
    assert "image is missing" in result.skipped_reason and not sent


def test_image_upload_failure_reports_partial_success(tmp_path, monkeypatch):
    import src.discord_publisher as dp
    monkeypatch.setenv("TEST_WEBHOOK", "https://discord.com/api/webhooks/1/abc")
    monkeypatch.delenv("TEST_TOKEN", raising=False)
    monkeypatch.setattr(dp, "_post", lambda *args, **kw: (200, {}))
    def fail(*args, **kwargs):
        raise RuntimeError("upload failed")
    monkeypatch.setattr(dp, "_post_multipart", fail)
    image = tmp_path / "calendar.png"
    image.write_bytes(b"PNG")
    result = DiscordPublisher(_cfg(tmp_path)).publish(image, "s", "a", "o", enabled=True,
                                                      digest=["calendar", "notes"])
    assert not result.ok and result.messages_sent == 2 and not result.image_uploaded
    assert result.errors == ["upload failed"]


def test_show_lists_image_last_and_respects_image_switch(tmp_path, capsys):
    import run_calendar
    outputs = {"digest": ["calendar", "notes"]}
    run_calendar.print_discord_payload(outputs, _cfg(tmp_path, post_image=True))
    shown = capsys.readouterr().out
    assert shown.index("calendar ·") < shown.index("notes ·") < shown.index("image · PNG attachment")
    assert "without a caption" in shown
    run_calendar.print_discord_payload(outputs, _cfg(tmp_path, post_image=False))
    assert "image · PNG attachment" not in capsys.readouterr().out


def test_image_only_sends_one_uncaptioned_attachment(tmp_path, monkeypatch):
    import src.discord_publisher as dp
    from src.config import Config
    image = tmp_path / 'calendar.png'
    image.write_bytes(b'png data')
    cfg = Config({'discord': {'webhook_url_env': 'TEST_IMAGE_ONLY_WEBHOOK',
                              'post_digest': True, 'post_image': True,
                              'inter_message_delay_seconds': 0}})
    monkeypatch.setenv('TEST_IMAGE_ONLY_WEBHOOK', 'https://discord.com/api/webhooks/1/test')
    monkeypatch.setattr(dp, '_post', lambda *a, **kw: pytest.fail('text should not be sent'))
    sent = []
    monkeypatch.setattr(dp, '_post_multipart', lambda url, fields, path, headers:
                        (sent.append((fields, path)), (200, {}))[1])
    publisher = dp.DiscordPublisher(cfg)
    result = publisher.publish(image, '', '', '', enabled=True, image_only=True)
    assert result.ok and result.image_uploaded and result.messages_sent == 1
    assert sent == [({'content': ''}, image)]
    result = publisher.publish(None, '', '', '', enabled=True, image_only=True, include_image=False)
    assert not result.ok and not result.attempted and len(sent) == 1
