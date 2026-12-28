from __future__ import annotations

import pandas as pd

from src.telegram_client import (
    TelegramDocument,
    _multipart_body,
    format_results_telegram_html,
    send_chart_documents,
)


def test_multipart_includes_png_filename_and_fields() -> None:
    body, content_type = _multipart_body(
        {"chat_id": "123", "caption": "$NASI"},
        [("document", "nasi.png", b"\x89PNG", "image/png")],
    )
    assert "multipart/form-data; boundary=" in content_type
    text = body.decode("latin-1")
    assert 'name="chat_id"' in text
    assert "123" in text
    assert 'filename="nasi.png"' in text
    assert "image/png" in text
    assert "\x89PNG" in text


def test_send_chart_documents_uses_document_media_group(monkeypatch) -> None:
    calls: list[tuple[str, dict[str, str]]] = []

    def fake_post(*, bot_token, method, fields, files, timeout=90):
        calls.append((method, fields))
        assert bot_token == "tok"
        assert [f[1] for f in files] == ["NASI.png", "VIX.png", "QQQ.png"]

    monkeypatch.setattr("src.telegram_client._post_telegram_form", fake_post)

    class T:
        bot_token = "tok"
        chat_id = "42"

    send_chart_documents(
        telegram=T(),  # type: ignore[arg-type]
        documents=(
            TelegramDocument("NASI.png", b"aaa", "$NASI"),
            TelegramDocument("VIX.png", b"bbb", "$VIX"),
            TelegramDocument("QQQ.png", b"ccc", "QQQ"),
        ),
    )
    assert calls[0][0] == "sendMediaGroup"
    media = calls[0][1]["media"]
    assert '"type": "document"' in media
    assert media.index("$NASI") < media.index("$VIX") < media.index("QQQ")
    assert "sendPhoto" not in calls[0][0]


def _row(
    ticker: str,
    *,
    change: float,
    change_from_open: float,
    relative_volume: float,
    perf_w: float = 0.0,
) -> dict:
    return {
        "ticker": ticker,
        "change": change,
        "change_from_open": change_from_open,
        "relative_volume": relative_volume,
        "Perf.W": perf_w,
    }


def test_strong_fresh_names_telegram_uses_open_to_close_pct() -> None:
    """Chg % is open-to-close, not close vs previous close; order is as given."""
    df = pd.DataFrame(
        [
            _row("NASDAQ:BTSG", change=3.1, change_from_open=7.3, relative_volume=0.8),
            _row("NASDAQ:HNGE", change=1.5, change_from_open=4.2, relative_volume=0.8),
            _row("NASDAQ:AVEX", change=9.9, change_from_open=1.9, relative_volume=0.5),
        ]
    )
    html = format_results_telegram_html(
        "28.12.2026",
        [("strong_fresh_names", df)],
    )
    assert "Strong Fresh Names (3)" in html
    assert "Chg %" in html
    assert "+7.3%" in html
    assert "+4.2%" in html
    assert "+1.9%" in html
    # Close-vs-yesterday values must not appear as the displayed Chg %.
    assert "+3.1%" not in html
    assert "+1.5%" not in html
    # Row order follows the DataFrame (sorted by change_from_open in the query).
    pos_btsg = html.index("BTSG")
    pos_hnge = html.index("HNGE")
    pos_avex = html.index("AVEX")
    assert pos_btsg < pos_hnge < pos_avex
    # Rel vol is still shown but is not the sort key (0.8, 0.8, 0.5 with 7.3 > 4.2 > 1.9).
    assert "0.8" in html


def test_other_screeners_telegram_still_use_close_vs_yesterday() -> None:
    df = pd.DataFrame(
        [
            _row("NASDAQ:SAIL", change=11.2, change_from_open=4.0, relative_volume=2.6),
        ]
    )
    html_big = format_results_telegram_html("28.12.2026", [("big_volume", df.copy())])
    html_up = format_results_telegram_html("28.12.2026", [("10pct_up", df.copy())])
    assert "+11.2%" in html_big
    assert "+4.0%" not in html_big
    assert "+11.2%" in html_up
    assert "+4.0%" not in html_up


def test_weekly_gainer_telegram_still_uses_perf_w() -> None:
    df = pd.DataFrame(
        [
            _row(
                "NASDAQ:ABCD",
                change=5.0,
                change_from_open=2.0,
                relative_volume=1.1,
                perf_w=42.5,
            ),
        ]
    )
    html = format_results_telegram_html(
        "28.12.2026",
        [("weekly_20pct_gainers", df)],
    )
    assert "W Chg %" in html
    assert "+42.5%" in html
    assert "+5.0%" not in html
    assert "+2.0%" not in html
