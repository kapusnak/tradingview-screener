from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

from src import screeners
from src.tv_query import Query


class _FakeResponse:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def read(self) -> bytes:
        return json.dumps(self._payload).encode("utf-8")

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


def _capture_post(monkeypatch) -> dict[str, Any]:
    captured: dict[str, Any] = {}

    def fake_urlopen(request, timeout=None):
        captured["url"] = request.full_url
        captured["body"] = json.loads(request.data.decode("utf-8"))
        n_fields = len(captured["body"].get("columns") or [])
        return _FakeResponse(
            {
                "totalCount": 1,
                "data": [{"s": "NASDAQ:TEST", "d": ["Test Co"] + [0] * max(n_fields - 1, 0)}],
            }
        )

    monkeypatch.setattr("src.tv_query.urllib.request.urlopen", fake_urlopen)
    return captured


def test_big_volume_posts_america_filters(monkeypatch) -> None:
    captured = _capture_post(monkeypatch)
    name, df = screeners.run_big_volume_screener()
    assert name == "big_volume"
    assert captured["url"] == "https://scanner.tradingview.com/america/scan"
    body = captured["body"]
    assert body["markets"] == ["america"]
    assert body["columns"] == list(screeners.STANDARD_SCANNER_OUTPUT_FIELDS)
    assert body["sort"]["sortBy"] == "relative_volume"
    assert body["sort"]["sortOrder"] == "desc"
    assert body["range"] == [0, screeners.BIG_VOLUME_RESULT_LIMIT]
    ops = {
        (
            f["left"],
            f["operation"],
            f["right"] if not isinstance(f["right"], list) else tuple(f["right"]),
        )
        for f in body["filter"]
    }
    assert ("close", "greater", 5) in ops
    assert ("change", "greater", 0) in ops
    assert ("market_cap_basic", "greater", 300_000_000) in ops
    assert ("total_revenue_yoy_growth_fq", "greater", 15) in ops
    assert ("AvgValue.Traded_30d", "greater", 100_000_000) in ops
    assert ("relative_volume", "greater", 2.5) in ops
    assert ("volume_change", "greater", 30) in ops
    sector = next(f for f in body["filter"] if f["left"] == "sector")
    assert sector["operation"] == "in_range"
    assert sector["right"] == list(screeners.BIG_VOLUME_SECTORS)
    assert not df.empty
    assert "ticker" in df.columns


def test_ten_percent_up_compares_ema_columns(monkeypatch) -> None:
    captured = _capture_post(monkeypatch)
    name, _df = screeners.run_ten_percent_up_screener()
    assert name == "10pct_up"
    body = captured["body"]
    assert body["sort"]["sortBy"] == "change"
    filters = body["filter"]
    assert {"left": "change", "operation": "greater", "right": 10} in filters
    assert {"left": "EMA10", "operation": "greater", "right": "EMA20"} in filters
    assert {"left": "Value.Traded", "operation": "greater", "right": 50_000_000} in filters
    assert body["range"] == [0, 150]


def test_strong_fresh_names_uses_ipo_and_sma_filters(monkeypatch) -> None:
    captured = _capture_post(monkeypatch)
    name, _df = screeners.run_strong_fresh_names_screener()
    assert name == "strong_fresh_names"
    body = captured["body"]
    filters = body["filter"]
    assert {"left": "change_from_open", "operation": "greater", "right": 0} in filters
    assert {"left": "close", "operation": "greater", "right": 10} in filters
    assert {"left": "SMA50", "operation": "less", "right": "close"} in filters
    assert {"left": "SMA20", "operation": "less", "right": "close"} in filters
    assert {"left": "SMA20", "operation": "greater", "right": "SMA50"} in filters
    assert {"left": "EMA10", "operation": "less", "right": "close"} in filters
    ipo = next(f for f in filters if f["left"] == "ipo_offer_date")
    assert ipo["operation"] == "egreater"
    # Same pattern as Weekly Gainer (sort by the displayed change metric, desc).
    assert body["sort"]["sortBy"] == "change_from_open"
    assert body["sort"]["sortOrder"] == "desc"
    assert body["columns"] == list(screeners.STRONG_FRESH_NAMES_OUTPUT_FIELDS)
    assert "change_from_open" in body["columns"]
    assert "change" in body["columns"]


def test_other_screeners_keep_original_sort(monkeypatch) -> None:
    captured = _capture_post(monkeypatch)
    screeners.run_big_volume_screener()
    assert captured["body"]["sort"]["sortBy"] == "relative_volume"
    captured = _capture_post(monkeypatch)
    screeners.run_ten_percent_up_screener()
    assert captured["body"]["sort"]["sortBy"] == "change"
    assert captured["body"]["columns"] == list(screeners.STANDARD_SCANNER_OUTPUT_FIELDS)


def test_weekly_screener_skips_when_not_friday(monkeypatch) -> None:
    monkeypatch.setattr(screeners, "_is_weekly_20pct_screener_active_day", lambda: False)
    called = {"n": 0}

    def boom(*_a, **_k):
        called["n"] += 1
        raise AssertionError("scanner should not be called")

    monkeypatch.setattr(Query, "get_scanner_data", boom)
    name, df = screeners.run_weekly_20pct_gainers_screener()
    assert name == "weekly_20pct_gainers"
    assert df.empty
    assert called["n"] == 0


def test_weekly_screener_runs_on_friday(monkeypatch) -> None:
    monkeypatch.setattr(screeners, "_is_weekly_20pct_screener_active_day", lambda: True)
    captured = _capture_post(monkeypatch)
    name, df = screeners.run_weekly_20pct_gainers_screener()
    assert name == "weekly_20pct_gainers"
    body = captured["body"]
    assert "Perf.W" in body["columns"]
    assert {"left": "Perf.W", "operation": "greater", "right": 30} in body["filter"]
    assert body["sort"]["sortBy"] == "Perf.W"
    assert not df.empty


def test_include_screener_in_text_summary_hides_empty_weekly_off_friday(
    monkeypatch,
) -> None:
    monkeypatch.setattr(screeners, "_is_weekly_20pct_screener_active_day", lambda: False)
    assert screeners.include_screener_in_text_summary("big_volume", pd.DataFrame()) is True
    assert (
        screeners.include_screener_in_text_summary(
            "weekly_20pct_gainers", pd.DataFrame()
        )
        is False
    )
    monkeypatch.setattr(screeners, "_is_weekly_20pct_screener_active_day", lambda: True)
    assert (
        screeners.include_screener_in_text_summary(
            "weekly_20pct_gainers", pd.DataFrame()
        )
        is True
    )


def test_is_weekday_in_prague_uses_calendar_tz(monkeypatch) -> None:
    class _FrozenDateTime:
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 21, 8, 0, tzinfo=tz or ZoneInfo("UTC"))

    monkeypatch.setattr(screeners, "datetime", _FrozenDateTime)
    # 2026-12-21 is Monday
    assert screeners.is_weekday_in_prague() is True
