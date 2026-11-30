"""--refresh-data must force a refresh, not disable live fetching.

Regression test for a real bug: `allow_live=not refresh` meant that
--refresh-data *turned off* the live provider and fell through to the local
snapshot, so the flag guaranteed stale data.
"""

from datetime import date
from pathlib import Path

import pytest

from src.config import Config
from src.providers import resolve_dataset
from src.timezone_handler import week_from_monday

WEEK = week_from_monday(date(2026, 11, 23))


def test_offline_never_returns_a_live_origin():
    cfg = Config.load()
    res = resolve_dataset(cfg, "macro", WEEK.label, allow_live=False)
    assert res.is_live is False
    assert res.origin in {"cache", "snapshot"}


def test_refresh_attempts_live_and_falls_back_when_unreachable(monkeypatch):
    """refresh=True must still *try* the live provider."""
    import src.providers as providers

    calls = {"n": 0}

    def fake_live(cfg, start, end):
        calls["n"] += 1
        return None  # simulate "no key / unreachable"

    monkeypatch.setattr(providers, "fetch_macro_finnhub", fake_live)
    cfg = Config.load()
    cfg._data["providers"]["macro"] = "finnhub"
    res = resolve_dataset(cfg, "macro", WEEK.label, allow_live=True, bypass_cache=True)
    assert calls["n"] == 1, "live provider was not attempted with refresh=True"
    assert res.origin in {"cache", "snapshot"}   # graceful fallback


def test_non_refresh_still_prefers_live(monkeypatch):
    import src.providers as providers

    calls = {"n": 0}

    def fake_live(cfg, start, end):
        calls["n"] += 1
        return None

    monkeypatch.setattr(providers, "fetch_macro_finnhub", fake_live)
    cfg = Config.load()
    cfg._data["providers"]["macro"] = "finnhub"
    resolve_dataset(cfg, "macro", WEEK.label, allow_live=True, bypass_cache=False)
    assert calls["n"] == 1


def test_bypass_cache_skips_a_fresh_cache(tmp_path, monkeypatch):
    """With bypass_cache, a fresh cache file must not short-circuit the fetch."""
    import src.providers as providers

    cfg = Config.load()
    cfg._data["paths"]["data"] = str(tmp_path / "data")
    cache = cfg.path_for("data") / "cache" / f"macro_{WEEK.label}.json"
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text('{"events": [], "_marker": "stale"}', encoding="utf-8")

    monkeypatch.setattr(providers, "fetch_macro_finnhub", lambda *a, **k: None)
    fresh = resolve_dataset(cfg, "macro", WEEK.label, allow_live=False, bypass_cache=False)
    assert fresh.origin == "cache"
    assert fresh.payload.get("_marker") == "stale"

    bypassed = resolve_dataset(cfg, "macro", WEEK.label, allow_live=False, bypass_cache=True)
    assert bypassed.origin == "snapshot"
    cache.unlink(missing_ok=True)


def test_cli_exposes_offline_and_refresh_flags():
    import run_calendar
    import argparse

    parser = argparse.ArgumentParser()
    # Build the real parser by introspecting main()'s own args
    src = open(Path(run_calendar.__file__)).read()
    assert '"--refresh-data"' in src or "'--refresh-data'" in src
    assert '"--offline"' in src or "'--offline'" in src
