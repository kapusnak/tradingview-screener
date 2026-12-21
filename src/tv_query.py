"""Minimal TradingView scanner client (Query / col).

Replaces the removed PyPI package ``tradingview-screener``. Only the Query
builder methods this project uses are implemented; they POST JSON to
``https://scanner.tradingview.com/{market}/scan`` and return a DataFrame
with a leading ``ticker`` column, matching the old library's
``get_scanner_data()`` shape.
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from typing import Any, Mapping, Optional, Sequence, Union

import pandas as pd

logger = logging.getLogger(__name__)

DEFAULT_RANGE = [0, 50]
SCANNER_URL = "https://scanner.tradingview.com/{market}/scan"

# Browser-like headers; TradingView rejects some non-browser clients.
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Content-Type": "application/json; charset=utf-8",
    "Origin": "https://www.tradingview.com",
    "Referer": "https://www.tradingview.com/",
}

FilterDict = dict[str, Any]
RightValue = Union["Column", str, int, float, bool, Sequence[Any], None]


def _right(value: RightValue) -> Any:
    if isinstance(value, Column):
        return value.name
    return value


class Column:
    """Named scanner field. Comparison operators build filter dicts for ``Query.where``."""

    def __init__(self, name: str) -> None:
        self.name = name

    def _op(self, operation: str, right: RightValue) -> FilterDict:
        return {"left": self.name, "operation": operation, "right": _right(right)}

    def __gt__(self, other: RightValue) -> FilterDict:
        return self._op("greater", other)

    def __ge__(self, other: RightValue) -> FilterDict:
        return self._op("egreater", other)

    def __lt__(self, other: RightValue) -> FilterDict:
        return self._op("less", other)

    def __le__(self, other: RightValue) -> FilterDict:
        return self._op("eless", other)

    def __eq__(self, other: object) -> FilterDict:  # type: ignore[override]
        return self._op("equal", other)  # type: ignore[arg-type]

    def __ne__(self, other: object) -> FilterDict:  # type: ignore[override]
        return self._op("nequal", other)  # type: ignore[arg-type]

    def isin(self, values: Sequence[Any]) -> FilterDict:
        """Match any of ``values`` (TradingView ``in_range`` on enums)."""
        return self._op("in_range", list(values))

    def between(self, left: RightValue, right: RightValue) -> FilterDict:
        return self._op("in_range", [_right(left), _right(right)])

    def __repr__(self) -> str:
        return f"Column({self.name!r})"


col = Column


class Query:
    """Fluent builder for one TradingView scanner POST."""

    def __init__(self) -> None:
        self.url = SCANNER_URL.format(market="america")
        self.query: dict[str, Any] = {
            "markets": ["america"],
            "symbols": {"query": {"types": []}, "tickers": []},
            "options": {"lang": "en"},
            "columns": ["name", "close", "volume", "market_cap_basic"],
            "sort": {"sortBy": "Value.Traded", "sortOrder": "desc"},
            "range": DEFAULT_RANGE.copy(),
        }

    def select(self, *columns: Union[Column, str]) -> Query:
        self.query["columns"] = [
            column.name if isinstance(column, Column) else column for column in columns
        ]
        return self

    def where(self, *expressions: FilterDict) -> Query:
        """AND together filter dicts produced by ``col(...)`` comparisons."""
        self.query["filter"] = list(expressions)
        return self

    def order_by(
        self,
        column: Union[Column, str],
        ascending: bool = True,
        nulls_first: bool = False,
    ) -> Query:
        name = column.name if isinstance(column, Column) else column
        self.query["sort"] = {
            "sortBy": name,
            "sortOrder": "asc" if ascending else "desc",
            "nullsFirst": nulls_first,
        }
        return self

    def limit(self, limit: int) -> Query:
        self.query.setdefault("range", DEFAULT_RANGE.copy())[1] = limit
        return self

    def offset(self, offset: int) -> Query:
        self.query.setdefault("range", DEFAULT_RANGE.copy())[0] = offset
        return self

    def set_markets(self, *markets: str) -> Query:
        if len(markets) == 1:
            market = markets[0]
            self.url = SCANNER_URL.format(market=market)
            self.query["markets"] = [market]
        else:
            self.url = SCANNER_URL.format(market="global")
            self.query["markets"] = list(markets)
        return self

    def set_tickers(self, *tickers: str) -> Query:
        self.query.setdefault("symbols", {})["tickers"] = list(tickers)
        self.set_markets()
        return self

    def get_scanner_data_raw(
        self,
        *,
        timeout: int = 60,
        headers: Optional[Mapping[str, str]] = None,
    ) -> dict[str, Any]:
        """POST the query; return the parsed JSON body."""
        self.query.setdefault("range", DEFAULT_RANGE.copy())
        body = json.dumps(self.query).encode("utf-8")
        req_headers = dict(_HEADERS)
        if headers:
            req_headers.update(headers)
        request = urllib.request.Request(
            self.url,
            data=body,
            headers=req_headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(
                f"TradingView scanner HTTP {exc.code} at {self.url}: {err_body}"
            ) from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"TradingView scanner request failed: {exc}") from exc

        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            preview = raw[:200].decode("utf-8", errors="replace")
            raise RuntimeError(
                f"TradingView scanner returned non-JSON ({len(raw)} bytes): {preview!r}"
            ) from exc
        if not isinstance(parsed, dict):
            raise RuntimeError(f"TradingView scanner returned unexpected JSON: {type(parsed)}")
        return parsed

    def get_scanner_data(self, **kwargs: Any) -> tuple[int, pd.DataFrame]:
        """Return ``(totalCount, DataFrame)`` with a leading ``ticker`` column."""
        json_obj = self.get_scanner_data_raw(**kwargs)
        rows_count = int(json_obj.get("totalCount") or 0)
        data = json_obj.get("data") or []
        columns = ["ticker", *self.query.get("columns", ())]
        rows = ([row.get("s"), *row.get("d", [])] for row in data)
        df = pd.DataFrame(data=rows, columns=columns)
        logger.debug(
            "Scanner %s: totalCount=%s rows=%s",
            self.url,
            rows_count,
            len(df),
        )
        return rows_count, df
