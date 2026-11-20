"""Discord delivery.

Two paths, in order of preference:
  1. Channel send via bot token (DISCORD_BOT_TOKEN + DISCORD_CHANNEL_ID)
  2. Channel webhook (MAINFRAME_DISCORD_WEBHOOK)

Both use Discord's REST API v10 with multipart upload for the PNG. Credentials
are read from the environment only. They are never written to disk, never
included in the manifest, and never logged — error messages are scrubbed of
URLs and tokens before they are surfaced.

Publishing is gated: `discord.auto_post` must be true and the CLI must be run
with --publish. Nothing is ever posted implicitly.
"""

from __future__ import annotations

import json
import re
import mimetypes
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Sequence

from .config import Config
from .text_report import chunk_for_discord, split_schedule_for_discord

API_BASE = "https://discord.com/api/v10"


_SECRET_PATTERNS = (
    # Discord webhook URLs embed a token in the path: .../webhooks/<id>/<token>
    (re.compile(r"(https?://\S*?/webhooks/)[\w-]+/[\w-]+"), r"\1<redacted>"),
    (re.compile(r"(token=)[^&\s\"']+"), r"\1<redacted>"),
    (re.compile(r"(Authorization\"?\s*[:=]\s*)\S+"), r"\1<redacted>"),
    (re.compile(r"(Bot\s+)[\w.\-]{10,}"), r"\1<redacted>"),
)


def _scrub(text: str) -> str:
    """Redact anything credential-shaped so errors can be logged safely."""
    out = str(text)
    for pattern, repl in _SECRET_PATTERNS:
        out = pattern.sub(repl, out)
    return out[:400]


@dataclass
class PublishResult:
    attempted: bool
    ok: bool
    transport: str = "none"
    messages_sent: int = 0
    image_uploaded: bool = False
    errors: list[str] = field(default_factory=list)
    skipped_reason: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "attempted": self.attempted,
            "ok": self.ok,
            "transport": self.transport,
            "messages_sent": self.messages_sent,
            "image_uploaded": self.image_uploaded,
            "errors": self.errors,
            "skipped_reason": self.skipped_reason,
        }


def _multipart(fields: dict[str, str], file_field: str,
               file_path: Path) -> tuple[bytes, str]:
    boundary = f"----MAINFRAME{uuid.uuid4().hex}"
    crlf = b"\r\n"
    body = bytearray()
    for name, value in fields.items():
        body += f"--{boundary}".encode() + crlf
        body += f'Content-Disposition: form-data; name="{name}"'.encode() + crlf + crlf
        body += str(value).encode() + crlf
    mime = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
    body += f"--{boundary}".encode() + crlf
    body += (f'Content-Disposition: form-data; name="{file_field}"; '
             f'filename="{file_path.name}"').encode() + crlf
    body += f"Content-Type: {mime}".encode() + crlf + crlf
    body += file_path.read_bytes() + crlf
    body += f"--{boundary}--".encode() + crlf
    return bytes(body), f"multipart/form-data; boundary={boundary}"


def _post(url: str, payload: dict, headers: dict[str, str], timeout: int = 30) -> tuple[int, dict]:
    data = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": "application/json",
                                          "User-Agent": "MAINFRAME-CryptoCalendar/1.0",
                                          **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(_scrub(f"HTTP {exc.code}: {detail}")) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(_scrub(f"Network error: {exc.reason}")) from exc


def _post_multipart(url: str, fields: dict[str, str], file_path: Path,
                    headers: dict[str, str], timeout: int = 60) -> tuple[int, dict]:
    body, ctype = _multipart(fields, "files[0]", file_path)
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": ctype,
                                          "User-Agent": "MAINFRAME-CryptoCalendar/1.0",
                                          **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(_scrub(f"HTTP {exc.code}: {detail}")) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(_scrub(f"Network error: {exc.reason}")) from exc


class DiscordPublisher:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.token = cfg.secret("discord.bot_token_env")
        env_channel = cfg.secret("discord.channel_id_env")
        self.channel_id = env_channel or cfg.get("discord.channel_id")
        self.webhook = cfg.secret("discord.webhook_url_env")
        self.max_chars = int(cfg.get("discord.max_message_chars", 1900))
        self.delay = float(cfg.get("discord.inter_message_delay_seconds", 1.2))

    # -- capability --------------------------------------------------------
    def transport(self) -> str:
        if self.token and self.channel_id:
            return "bot"
        if self.webhook:
            return "webhook"
        return "none"

    def describe(self) -> dict:
        """Safe status for the completion report (no secrets)."""
        return {
            "transport": self.transport(),
            "bot_token_configured": bool(self.token),
            "channel_id_configured": bool(self.channel_id),
            "webhook_configured": bool(self.webhook),
            "auto_post": bool(self.cfg.get("discord.auto_post", False)),
            "note": ("Channel ID must come from the existing MAINFRAME server config; "
                     "this project never invents one."),
        }

    # -- low level ---------------------------------------------------------
    def _send_text(self, content: str) -> None:
        transport = self.transport()
        if transport == "bot":
            url = f"{API_BASE}/channels/{self.channel_id}/messages"
            _post(url, {"content": content},
                  {"Authorization": f"Bot {self.token}"})
        elif transport == "webhook":
            _post(self.webhook, {"content": content}, {})  # type: ignore[arg-type]
        else:
            raise RuntimeError("No Discord transport configured")

    def _send_image(self, file_path: Path, caption: str) -> None:
        transport = self.transport()
        if transport == "bot":
            url = f"{API_BASE}/channels/{self.channel_id}/messages"
            _post_multipart(url, {"content": caption[: self.max_chars]}, file_path,
                            {"Authorization": f"Bot {self.token}"})
        elif transport == "webhook":
            _post_multipart(self.webhook, {"content": caption[: self.max_chars]},  # type: ignore[arg-type]
                            file_path, {})
        else:
            raise RuntimeError("No Discord transport configured")

    # -- public ------------------------------------------------------------
    def publish(self, image_path: Optional[Path],
                schedule_md: str,
                analysis_md: str,
                outlook_md: str,
                enabled: bool,
                schedule_ansi: Optional[str] = None,
                digest: Optional[Sequence[str]] = None) -> PublishResult:
        if not enabled:
            return PublishResult(attempted=False, ok=True,
                                 skipped_reason="Publishing disabled (--publish not passed or auto_post=false)")
        if self.transport() == "none":
            return PublishResult(
                attempted=False, ok=False, skipped_reason=(
                    "No Discord transport configured. Set DISCORD_BOT_TOKEN + DISCORD_CHANNEL_ID "
                    "(or MAINFRAME_DISCORD_WEBHOOK) in the environment, and set discord.auto_post=true.")
            )

        result = PublishResult(attempted=True, ok=False, transport=self.transport())
        try:
            if image_path and self.cfg.get("discord.post_image", True) and image_path.exists():
                self._send_image(image_path, "MAINFRAME | CRYPTO CALENDAR — weekly calendar")
                result.image_uploaded = True
                result.messages_sent += 1
                time.sleep(self.delay)

            # Two-message digest first: it is what a phone reader actually opens.
            # The full card (image, ANSI schedule, analysis, outlook) follows as the
            # record. Both are built from the same events, so they cannot disagree.
            if digest and self.cfg.get("discord.post_digest", True):
                for message in digest:
                    self._send_text(message)
                    result.messages_sent += 1
                    time.sleep(self.delay)

            # The schedule is a monospace table; splitting it anywhere but on a
            # day boundary would shear its columns, so it uses its own splitter
            # and is posted as one or more fenced, self-contained messages.
            if self.cfg.get("discord.post_schedule", True):
                self._send_text("**MAINFRAME · WEEKLY SCHEDULE**  ·  `WIB (UTC+7)`")
                result.messages_sent += 1
                time.sleep(self.delay)
                # Prefer the ANSI-coloured render; Discord only shows colour inside
                # an ```ansi block. Falls back to the plain card if unavailable.
                use_ansi = bool(schedule_ansi) and self.cfg.get("discord.use_ansi", True)
                card = schedule_ansi if use_ansi else schedule_md
                for chunk in split_schedule_for_discord(
                        card, self.max_chars, fence_lang="ansi" if use_ansi else ""):
                    self._send_text(chunk)
                    result.messages_sent += 1
                    time.sleep(self.delay)

            sections = []
            if self.cfg.get("discord.post_analysis", True):
                sections.append(("**MAINFRAME | FUNDAMENTAL ANALYSIS**\n" + analysis_md))
            if self.cfg.get("discord.post_outlook", True):
                sections.append(("**MAINFRAME | WEEKLY OUTLOOK**\n" + outlook_md))

            for section in sections:
                for chunk in chunk_for_discord(section, self.max_chars):
                    self._send_text(chunk)
                    result.messages_sent += 1
                    time.sleep(self.delay)

            result.ok = True
        except Exception as exc:  # noqa: BLE001 - surfaced, not swallowed
            result.errors.append(_scrub(str(exc)))
        return result
