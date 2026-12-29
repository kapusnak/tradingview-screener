from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from src.morning_run import morning_send_hour, should_send_morning_charts

UTC = ZoneInfo("UTC")


def _utc(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def test_morning_send_hour_defaults_to_nine(monkeypatch) -> None:
    monkeypatch.delenv("MORNING_SEND_HOUR", raising=False)
    assert morning_send_hour() == 9


def test_morning_send_hour_reads_env(monkeypatch) -> None:
    monkeypatch.setenv("MORNING_SEND_HOUR", "7")
    assert morning_send_hour() == 7
    monkeypatch.setenv("MORNING_SEND_HOUR", " 15 ")
    assert morning_send_hour() == 15


def test_morning_send_hour_rejects_invalid(monkeypatch) -> None:
    monkeypatch.setenv("MORNING_SEND_HOUR", "24")
    with pytest.raises(ValueError, match="0-23"):
        morning_send_hour()
    with pytest.raises(ValueError, match="0-23"):
        morning_send_hour("noon")


def test_cest_slot_sends_at_0700_utc() -> None:
    # 2026-07-15 Wednesday; CEST = UTC+2 → 07:00 UTC = 09:00 Prague
    ok, reason = should_send_morning_charts(_utc(2026, 7, 15, 7, 0), send_hour=9)
    assert ok, reason
    assert "Wednesday" in reason
    assert "MORNING_SEND_HOUR=9" in reason


def test_cest_off_slot_at_0800_utc_is_skipped() -> None:
    ok, reason = should_send_morning_charts(_utc(2026, 7, 15, 8, 0), send_hour=9)
    assert not ok
    assert "outside 09:00–09:59" in reason


def test_cest_old_0700_prague_slot_is_skipped() -> None:
    # 05:00 UTC = 07:00 CEST — previous hard-coded hour must not send
    ok, reason = should_send_morning_charts(_utc(2026, 7, 15, 5, 0), send_hour=9)
    assert not ok
    assert "outside 09:00–09:59" in reason


def test_cet_slot_sends_at_0800_utc() -> None:
    # 2026-01-16 Friday; CET = UTC+1 → 08:00 UTC = 09:00 Prague
    ok, reason = should_send_morning_charts(_utc(2026, 1, 16, 8, 0), send_hour=9)
    assert ok, reason
    assert "Friday" in reason


def test_cet_off_slot_at_0700_utc_is_skipped() -> None:
    ok, reason = should_send_morning_charts(_utc(2026, 1, 16, 7, 0), send_hour=9)
    assert not ok
    assert "outside 09:00–09:59" in reason


def test_cet_old_0700_prague_slot_is_skipped() -> None:
    # 06:00 UTC = 07:00 CET
    ok, reason = should_send_morning_charts(_utc(2026, 1, 16, 6, 0), send_hour=9)
    assert not ok
    assert "outside 09:00–09:59" in reason


def test_custom_hour_seven_still_hits_cest_0500_utc() -> None:
    ok, reason = should_send_morning_charts(_utc(2026, 7, 15, 5, 0), send_hour=7)
    assert ok, reason
    assert "MORNING_SEND_HOUR=7" in reason


def test_env_hour_overrides_default(monkeypatch) -> None:
    monkeypatch.setenv("MORNING_SEND_HOUR", "15")
    # 2026-07-15 13:00 UTC = 15:00 CEST
    ok, reason = should_send_morning_charts(_utc(2026, 7, 15, 13, 0))
    assert ok, reason
    assert "MORNING_SEND_HOUR=15" in reason
    ok, reason = should_send_morning_charts(_utc(2026, 7, 15, 7, 0))
    assert not ok
    assert "outside 15:00–15:59" in reason


def test_saturday_is_skipped_even_at_pragues_send_hour() -> None:
    # 2026-01-17 Saturday 08:00 UTC = 09:00 CET
    ok, reason = should_send_morning_charts(_utc(2026, 1, 17, 8, 0), send_hour=9)
    assert not ok
    assert "weekend" in reason
    assert "Saturday" in reason


def test_sunday_cest_is_skipped() -> None:
    # 2026-07-12 Sunday 07:00 UTC = 09:00 CEST
    ok, reason = should_send_morning_charts(_utc(2026, 7, 12, 7, 0), send_hour=9)
    assert not ok
    assert "weekend" in reason
    assert "Sunday" in reason


def test_friday_utc_late_slot_skipped_when_saturday_in_prague() -> None:
    # 2026-01-16 Friday 23:00 UTC = Saturday 00:00 CET (Railway weekday cron still fires)
    ok, reason = should_send_morning_charts(_utc(2026, 1, 16, 23, 0), send_hour=0)
    assert not ok
    assert "weekend" in reason
    assert "Saturday" in reason


def test_force_overrides_weekend_and_hour() -> None:
    ok, reason = should_send_morning_charts(_utc(2026, 1, 17, 12, 0), force=True)
    assert ok
    assert reason.startswith("forced send")


def test_naive_datetime_treated_as_utc() -> None:
    ok, reason = should_send_morning_charts(datetime(2026, 1, 16, 8, 0), send_hour=9)
    assert ok, reason


def test_main_skips_without_telegram_env_when_outside_window(monkeypatch) -> None:
    from src import morning_run

    monkeypatch.setattr(
        morning_run,
        "should_send_morning_charts",
        lambda now, force=False: (False, "weekend in Europe/Prague"),
    )
    assert morning_run.main([]) == 0
