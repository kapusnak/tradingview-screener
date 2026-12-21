from __future__ import annotations

import io
import json
import urllib.error
from email.message import Message
from typing import Any

import pandas as pd
import pytest

from src.tv_query import Column, Query, col


class _FakeResponse:
    def __init__(self, payload: dict[str, Any] | bytes, status: int = 200) -> None:
        self._payload = payload
        self.status = status

    def read(self) -> bytes:
        if isinstance(self._payload, bytes):
            return self._payload
        return json.dumps(self._payload).encode("utf-8")

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


def test_col_is_column_alias() -> None:
    assert col is Column
    assert col("close").name == "close"


def test_column_comparisons_match_scanner_operations() -> None:
    assert (col("close") > 5) == {"left": "close", "operation": "greater", "right": 5}
    assert (col("ipo_offer_date") >= 1) == {
        "left": "ipo_offer_date",
        "operation": "egreater",
        "right": 1,
    }
    assert (col("SMA50") < col("close")) == {
        "left": "SMA50",
        "operation": "less",
        "right": "close",
    }
    assert (col("EMA10") > col("EMA20")) == {
        "left": "EMA10",
        "operation": "greater",
        "right": "EMA20",
    }
    assert col("sector").isin(["Finance", "Energy Minerals"]) == {
        "left": "sector",
        "operation": "in_range",
        "right": ["Finance", "Energy Minerals"],
    }
    assert col("close").between(10, 20) == {
        "left": "close",
        "operation": "in_range",
        "right": [10, 20],
    }


def test_query_payload_select_where_order_limit() -> None:
    q = (
        Query()
        .set_markets("america")
        .select("name", "change", col("relative_volume"))
        .where(col("close") > 5, col("sector").isin(["Finance"]))
        .order_by("relative_volume", ascending=False)
        .limit(150)
    )
    assert q.url == "https://scanner.tradingview.com/america/scan"
    assert q.query["markets"] == ["america"]
    assert q.query["columns"] == ["name", "change", "relative_volume"]
    assert q.query["filter"] == [
        {"left": "close", "operation": "greater", "right": 5},
        {"left": "sector", "operation": "in_range", "right": ["Finance"]},
    ]
    assert q.query["sort"] == {
        "sortBy": "relative_volume",
        "sortOrder": "desc",
        "nullsFirst": False,
    }
    assert q.query["range"] == [0, 150]


def test_set_markets_multiple_uses_global_url() -> None:
    q = Query().set_markets("america", "italy")
    assert q.url == "https://scanner.tradingview.com/global/scan"
    assert q.query["markets"] == ["america", "italy"]


def test_get_scanner_data_parses_rows(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    def fake_urlopen(request, timeout=None):
        captured["url"] = request.full_url
        captured["method"] = request.get_method()
        captured["body"] = json.loads(request.data.decode("utf-8"))
        captured["timeout"] = timeout
        captured["content_type"] = request.headers.get("Content-type") or request.headers.get(
            "Content-Type"
        )
        return _FakeResponse(
            {
                "totalCount": 2,
                "data": [
                    {"s": "NASDAQ:AAPL", "d": ["Apple", 1.2]},
                    {"s": "NYSE:IBM", "d": ["IBM", -0.4]},
                ],
            }
        )

    monkeypatch.setattr("src.tv_query.urllib.request.urlopen", fake_urlopen)

    total, df = Query().select("name", "change").limit(10).get_scanner_data()
    assert total == 2
    assert list(df.columns) == ["ticker", "name", "change"]
    assert df["ticker"].tolist() == ["NASDAQ:AAPL", "NYSE:IBM"]
    assert df["name"].tolist() == ["Apple", "IBM"]
    assert captured["url"] == "https://scanner.tradingview.com/america/scan"
    assert captured["method"] == "POST"
    assert captured["body"]["columns"] == ["name", "change"]
    assert captured["body"]["range"] == [0, 10]
    assert captured["timeout"] == 60
    assert captured["content_type"] and "json" in captured["content_type"].lower()


def test_get_scanner_data_empty_response(monkeypatch) -> None:
    monkeypatch.setattr(
        "src.tv_query.urllib.request.urlopen",
        lambda request, timeout=None: _FakeResponse({"totalCount": 0, "data": []}),
    )
    total, df = Query().select("name").get_scanner_data()
    assert total == 0
    assert df.empty
    assert list(df.columns) == ["ticker", "name"]


def test_http_error_includes_body(monkeypatch) -> None:
    def fake_urlopen(request, timeout=None):
        raise urllib.error.HTTPError(
            request.full_url,
            400,
            "Bad Request",
            Message(),
            io.BytesIO(b'{"error":"bad field"}'),
        )

    monkeypatch.setattr("src.tv_query.urllib.request.urlopen", fake_urlopen)
    with pytest.raises(RuntimeError, match="HTTP 400") as excinfo:
        Query().get_scanner_data()
    assert "bad field" in str(excinfo.value)


def test_non_json_response_raises(monkeypatch) -> None:
    monkeypatch.setattr(
        "src.tv_query.urllib.request.urlopen",
        lambda request, timeout=None: _FakeResponse(b"<html>blocked</html>"),
    )
    with pytest.raises(RuntimeError, match="non-JSON"):
        Query().get_scanner_data()


def test_dataframe_dtype_is_pandas() -> None:
    # Smoke: constructing from parsed rows does not require a live HTTP call.
    df = pd.DataFrame([["NASDAQ:AAPL", "Apple"]], columns=["ticker", "name"])
    assert "ticker" in df.columns
