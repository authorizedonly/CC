"""Source coverage must not be confused with a verified empty calendar."""
import json
from datetime import datetime, timezone

import pytest

from src.config import Config
from src.digest import build_schedule_message
from src.discord_publisher import DiscordPublisher
from src.economic_calendar import collect_macro_events
from src.providers import FetchResult, resolve_dataset, _week_bounds_from_label
from src.timezone_handler import resolve_week

WEEK = resolve_week("2026-12-01")


def config(tmp_path):
    return Config({"paths": {"data": str(tmp_path / "data"), "outputs": str(tmp_path / "outputs")},
                   "providers": {"cache_ttl_hours": 12, "macro": "auto", "unlocks": "auto"},
                   "discord": {"auto_post": True, "post_digest": True, "post_image": True,
                               "webhook_url_env": "TEST_WEEKLY_WEBHOOK", "inter_message_delay_seconds": 0}})


def test_old_snapshot_does_not_become_verified_zero(tmp_path):
    cfg = config(tmp_path)
    for kind in ("macro", "unlocks"):
        result = resolve_dataset(cfg, kind, WEEK.label, allow_live=False)
        assert not result.available
        assert result.origin == "unavailable"
    message = build_schedule_message(WEEK, [], [], {"macro": False, "unlocks": False})
    assert "unlocks unavailable · macro unavailable" in message
    assert "Data incomplete" in message and "not zero" in message
    assert "0 unlocks" not in message and "0 macro" not in message
    assert "no est =" not in message


def test_unavailable_one_source_keeps_other_without_fake_image(tmp_path, monkeypatch):
    import run_calendar
    from src.providers import FetchResult
    from src.digest import build_digest
    cfg = config(tmp_path)
    available = FetchResult({"events": []}, "test", available=True)
    unavailable = FetchResult({"unlocks": []}, "unavailable", available=False)
    monkeypatch.setattr(run_calendar, "resolve_dataset", lambda cfg, kind, *a, **kw:
                        available if kind == "macro" else unavailable)
    assets = run_calendar.build_assets_for_week(cfg, WEEK, offline=True)
    outputs = run_calendar.write_outputs(cfg, WEEK, assets)
    assert assets["availability"] == {"macro": True, "unlocks": False}
    assert "unlocks unavailable · 0 macro" in outputs["digest"][0]
    assert outputs["png"] is None and outputs["paths"]["png"] is None
    assert outputs["manifest"]["dataset_availability"] == assets["availability"]
    assert "Outlook withheld" in outputs["outlook"]
    data = json.loads(outputs["paths"]["normalized"].read_text())
    assert data["dataset_availability"] == assets["availability"]


def test_invalid_live_and_corrupt_cache_fall_back_to_exact_snapshot(tmp_path, monkeypatch):
    import src.providers as p
    cfg = config(tmp_path)
    week = resolve_week("2026-11-23")
    cache = cfg.path_for("data") / "cache" / f"macro_{week.label}.json"
    cache.parent.mkdir(parents=True)
    cache.write_text("not json")
    monkeypatch.setattr(p, "fetch_macro_finnhub", lambda *a: FetchResult({"error": "unauthorized"}, "http:finnhub"))
    result = resolve_dataset(cfg, "macro", week.label)
    assert result.available and result.origin == "snapshot"
    assert cache.read_text() == "not json"  # error response did not poison cache


def test_valid_empty_response_is_distinct_from_unavailable(tmp_path, monkeypatch):
    import src.providers as p
    cfg = config(tmp_path)
    monkeypatch.setattr(p, "fetch_macro_finnhub", lambda *a: FetchResult({"economicCalendar": []}, "http:finnhub", is_live=True))
    result = resolve_dataset(cfg, "macro", WEEK.label)
    assert result.available and result.is_live
    text = build_schedule_message(WEEK, [], [], {"macro": True, "unlocks": True})
    assert "No matching releases or unlocks returned" in text


def test_finnhub_country_codes_and_wib_boundary():
    start, end = _week_bounds_from_label(WEEK.label)
    assert start == datetime(2026, 11, 29, 17, tzinfo=timezone.utc)
    assert end.date().isoformat() == "2026-12-06"
    payload = {"economicCalendar": [
        {"event": "US - CPI", "country": "US", "time": "2026-11-29 18:00:00", "prev": 2, "estimate": 3, "impact": "high", "unit": "%"},
        {"event": "UK - GDP", "country": "GB", "time": "2026-12-01 06:00:00", "impact": "low"},
        {"event": "US - CPI", "country": "US", "time": "2026-11-29 16:59:00"},
    ]}
    events = collect_macro_events(FetchResult(payload, "http:finnhub"), WEEK)
    assert len(events) == 2
    assert (events[0].country, events[0].country_code, events[0].date_wib, events[0].importance) == ("United States", "US", "2026-11-30", "HIGH")
    assert (events[1].country, events[1].country_code, events[1].importance) == ("United Kingdom", "UK", "LOW")


def test_incomplete_publish_sends_warning_without_png_and_fails_job(tmp_path, monkeypatch):
    import run_calendar
    import src.discord_publisher as dp
    cfg = config(tmp_path)
    monkeypatch.setattr(run_calendar.Config, "load", lambda *a: cfg)
    monkeypatch.setenv("TEST_WEEKLY_WEBHOOK", "https://discord.com/api/webhooks/1/test")
    sent = []
    monkeypatch.setattr(dp, "_post", lambda url, payload, headers: (sent.append(payload["content"]), (200, {}))[1])
    monkeypatch.setattr(dp, "_post_multipart", lambda *a, **k: pytest.fail("misleading image sent"))
    code = run_calendar.main(["--week", "2026-12-01", "--offline", "--publish", "--quiet"])
    assert code == 1
    assert len(sent) == 1 and "unlocks unavailable · macro unavailable" in sent[0]
    assert "0 unlocks" not in sent[0]


def test_normalization_failure_marks_dataset_unavailable(tmp_path, monkeypatch):
    import run_calendar
    cfg = config(tmp_path)
    monkeypatch.setattr(run_calendar, "resolve_dataset", lambda cfg, kind, *a, **k:
                        FetchResult({"events": [{}]} if kind == "macro" else {"unlocks": []}, "test"))
    assets = run_calendar.build_assets_for_week(cfg, WEEK, offline=True)
    assert assets["availability"] == {"macro": False, "unlocks": True}
    assert "could not be normalized" in assets["origins"]["macro"]


def test_finnhub_negative_offset_is_preserved():
    payload = {"economicCalendar": [
        {"event": "CPI", "country": "US", "time": "2026-11-30T08:30:00-05:00"},
    ]}
    event, = collect_macro_events(FetchResult(payload, "http:finnhub"), WEEK)
    assert event.timestamp_utc == "2026-11-30T13:30:00Z"
    assert event.time_wib == "20:30"


def test_unavailable_unlocks_does_not_discard_real_macro_event(tmp_path, monkeypatch):
    import run_calendar
    cfg = config(tmp_path)
    payload = {"economicCalendar": [{"country": "US", "event": "CPI", "time": "2026-12-01 13:30:00", "estimate": 2.1}]}
    monkeypatch.setattr(run_calendar, "resolve_dataset", lambda cfg, kind, *a, **k:
                        FetchResult(payload, "http:finnhub") if kind == "macro"
                        else FetchResult({"unlocks": []}, "unavailable", available=False))
    assets = run_calendar.build_assets_for_week(cfg, WEEK, offline=True)
    output = run_calendar.write_outputs(cfg, WEEK, assets, dry_run=True)
    message = output["digest"][0]
    assert "1 macro" in message and "unlocks unavailable" in message
    assert "CPI" in message and "20:30" in message
    assert not output["image_available"]


def test_unrecognized_live_unlock_payload_never_becomes_success(tmp_path, monkeypatch):
    import src.providers as p
    monkeypatch.setattr(p, "fetch_unlocks_defillama", lambda *a: FetchResult([{"name": "test"}], "http:defillama"))
    result = resolve_dataset(config(tmp_path), "unlocks", WEEK.label)
    assert not result.available and result.origin == "unavailable"


def test_finnhub_missing_key_is_diagnostic_without_disclosing_secret(tmp_path, monkeypatch):
    import src.providers as p
    cfg = config(tmp_path)
    cfg._data["providers"]["finnhub_key_env"] = "TEST_FINNHUB_KEY"
    monkeypatch.delenv("TEST_FINNHUB_KEY", raising=False)
    result = p.resolve_dataset(cfg, "macro", WEEK.label)
    assert not result.available
    assert "Finnhub API key is not configured" in result.note


def test_finnhub_http_failure_reports_only_status_not_credentials(tmp_path, monkeypatch):
    import src.providers as p
    cfg = config(tmp_path)
    cfg._data["providers"]["finnhub_key_env"] = "TEST_FINNHUB_KEY"
    secret = "private-token-should-not-appear"
    monkeypatch.setenv("TEST_FINNHUB_KEY", secret)

    def fail(url, **kwargs):
        assert secret in url
        raise p.ProviderError("http", 403)

    monkeypatch.setattr(p, "_http_json", fail)
    result = p.resolve_dataset(cfg, "macro", WEEK.label)
    assert not result.available
    assert "HTTP 403" in result.note
    assert secret not in result.note and "token=" not in result.note


def test_unlock_diagnostic_explains_unimplemented_live_adapter(tmp_path):
    result = resolve_dataset(config(tmp_path), "unlocks", WEEK.label)
    assert not result.available
    assert "No supported live unlock adapter" in result.note
