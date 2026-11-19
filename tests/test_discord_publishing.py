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
    result = pub.publish(None, "schedule body", "analysis body", "outlook body", enabled=True)
    assert result.ok and result.transport == "webhook"
    assert result.messages_sent == 3
    assert any("WEEKLY SCHEDULE" in m for m in sent)
    assert any("FUNDAMENTAL ANALYSIS" in m for m in sent)
    assert any("WEEKLY OUTLOOK" in m for m in sent)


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
    assert len(sent) > 3
    assert all(len(m) <= 1900 for m in sent)
