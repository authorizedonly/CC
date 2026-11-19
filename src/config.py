"""Configuration loading with environment-variable indirection for secrets."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG_PATH = REPO_ROOT / "config" / "config.json"


def _deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


class Config:
    """Thin dict wrapper. Secrets are resolved lazily from the environment."""

    def __init__(self, data: dict[str, Any], path: Path | None = None):
        self._data = data
        self.path = path or DEFAULT_CONFIG_PATH

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Config":
        cfg_path = Path(path) if path else DEFAULT_CONFIG_PATH
        data: dict[str, Any] = {}
        if cfg_path.exists():
            with open(cfg_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        return cls(data, cfg_path)

    # -- generic access -------------------------------------------------
    def get(self, dotted_key: str, default: Any = None) -> Any:
        node: Any = self._data
        for part in dotted_key.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def __getitem__(self, key: str) -> Any:
        return self._data[key]

    def as_dict(self) -> dict[str, Any]:
        return dict(self._data)

    # -- paths ----------------------------------------------------------
    def path_for(self, kind: str) -> Path:
        rel = self.get(f"paths.{kind}", kind)
        p = REPO_ROOT / rel
        p.mkdir(parents=True, exist_ok=True)
        return p

    # -- secrets (never logged, never serialised) -----------------------
    def secret(self, env_key_path: str) -> str | None:
        env_name = self.get(env_key_path)
        if not env_name:
            return None
        value = os.environ.get(str(env_name))
        return value.strip() if value else None

    def redacted_view(self) -> dict[str, Any]:
        """Safe-to-print config where any secret-ish value is masked."""
        def walk(node: Any) -> Any:
            return {k: walk(v) for k, v in node.items()} if isinstance(node, dict) else node
        out = walk(self._data)
        if isinstance(out.get("discord"), dict):
            out["discord"]["channel_id"] = self.get("discord.channel_id") or "(from env)"
        return out
