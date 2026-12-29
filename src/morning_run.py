"""Weekday morning job: $NASI + $VIX + QQQ chart PNGs → Telegram.

Separate from the evening TradingView scanner (``python -m src.run``). Sends only
three PNG documents, nothing else. Schedule: Monday–Friday at
``MORNING_SEND_HOUR`` (default 9) Europe/Prague. Railway cron is UTC-only, so
the service uses ``0 * * * 1-5`` (every hour, weekdays) plus a local-time
guard. Weekends are a no-op. The process always exits (Railway cron requirement).
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import datetime, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from src.config import dry_run_from_environment, load_morning_settings
from src.stockcharts import CHARTS, fetch_all_charts, png_dimensions
from src.telegram_client import TelegramDocument, send_chart_documents

logger = logging.getLogger(__name__)

PRAGUE_TZ = ZoneInfo("Europe/Prague")
# Prague local hour (0–23). Railway cron fires every weekday hour UTC; this
# guard sends only in this hour. Change MORNING_SEND_HOUR in Railway — no cron
# or DST math.
DEFAULT_SEND_HOUR = 9


def _env_flag(name: str) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return False
    return raw.strip().lower() in ("1", "true", "yes", "on")


def morning_send_hour(raw: Optional[str] = None) -> int:
    """Prague local hour to send charts. Reads ``MORNING_SEND_HOUR`` when ``raw`` is omitted."""
    if raw is None:
        raw = os.environ.get("MORNING_SEND_HOUR")
    if raw is None or not str(raw).strip():
        return DEFAULT_SEND_HOUR
    text = str(raw).strip()
    try:
        hour = int(text, 10)
    except ValueError as e:
        raise ValueError(
            f"MORNING_SEND_HOUR must be an integer 0-23 (Prague local hour), got {text!r}"
        ) from e
    if hour < 0 or hour > 23:
        raise ValueError(
            f"MORNING_SEND_HOUR must be an integer 0-23 (Prague local hour), got {hour}"
        )
    return hour


def should_send_morning_charts(
    now: datetime,
    *,
    force: bool = False,
    send_hour: Optional[int] = None,
) -> tuple[bool, str]:
    """
    Whether this run should send charts.

    Railway cron ``0 * * * 1-5`` fires every hour on UTC weekdays. This guard:
    - skips Saturday and Sunday in Europe/Prague entirely
    - sends only when the Prague local hour equals ``MORNING_SEND_HOUR``
      (default 9), so CET and CEST both hit the configured Prague hour
    ``force`` is for local tests only.
    """
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    local = now.astimezone(PRAGUE_TZ)
    stamp = local.strftime("%A %Y-%m-%d %H:%M %Z")
    if force:
        return True, f"forced send ({stamp})"
    target = morning_send_hour() if send_hour is None else send_hour
    window = f"{target:02d}:00–{target:02d}:59"
    if local.weekday() >= 5:
        return False, f"weekend in Europe/Prague ({stamp}); no morning charts"
    if local.hour != target:
        return False, (
            f"outside {window} Europe/Prague ({stamp}); "
            f"hourly cron slot waiting for MORNING_SEND_HOUR={target}"
        )
    return True, f"weekday morning window ({stamp}); MORNING_SEND_HOUR={target}"


def _configure_logging(level_name: str) -> None:
    level = getattr(logging, level_name, logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
        stream=sys.stdout,
    )


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Send $NASI, $VIX, and QQQ chart PNGs to Telegram (weekday mornings)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch and validate PNGs only; skip Telegram",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Ignore the Mon–Fri MORNING_SEND_HOUR Europe/Prague window (manual tests)",
    )
    args = parser.parse_args(argv)

    dry_run = bool(args.dry_run or dry_run_from_environment())
    force = bool(args.force or _env_flag("MORNING_FORCE"))
    _configure_logging("INFO")

    now = datetime.now(timezone.utc)
    send, reason = should_send_morning_charts(now, force=force)
    if not send:
        logger.info("Morning charts skipped: %s", reason)
        return 0

    settings = load_morning_settings(for_real_run=not dry_run)
    _configure_logging(settings.log_level)
    logger.info("Morning charts starting: %s dry_run=%s", reason, dry_run)

    try:
        fetched = fetch_all_charts(CHARTS)
        documents: list[TelegramDocument] = []
        for spec, data in fetched:
            width, height = png_dimensions(data)
            logger.info(
                "Ready %s: %sx%s px, %s bytes, caption=%s",
                spec.filename,
                width,
                height,
                len(data),
                spec.caption,
            )
            documents.append(
                TelegramDocument(filename=spec.filename, data=data, caption=spec.caption)
            )

        if dry_run:
            logger.info("Dry run: not sending %s PNG document(s) to Telegram", len(documents))
            return 0

        assert settings.telegram is not None
        send_chart_documents(telegram=settings.telegram, documents=documents)
    except Exception:
        logger.exception("Morning charts run failed")
        return 1

    logger.info("Morning charts finished successfully")
    return 0


if __name__ == "__main__":
    sys.exit(main())
