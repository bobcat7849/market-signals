"""Binance BTCUSDT funding-rate fetch layer (JSON, one paged call).

Design §3 row 6: 8-hourly rates, one request with ``limit=1000`` covering the
90-day mean window. The snapshot CSV stores one row per calendar day, so the
three 8-hourly rates of a UTC day are averaged into that day's value; over
complete days the mean of daily values equals the mean of all 8-hourly rates
(the 90-day mean the glossary defines).

A transport or parse failure becomes ``SourceUnavailable`` so the FR-008 ladder
falls back to the committed series or to „nicht verfügbar" (D-18).
"""

from __future__ import annotations

import json
import math
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from . import config
from .fetch_fred import HttpResponse, SourceUnavailable, Transport, http_get
from .snapshot import Observation
from .source_ladder import FetchedSeries, SeriesReport, run_source_ladder


def funding_rate_url(run_date: date) -> str:
    """Build the one funding-rate URL covering the 90-day window before a date."""

    window_start = datetime.combine(run_date, time.min, tzinfo=UTC) - timedelta(
        days=config.BINANCE_FUNDING_WINDOW_DAYS
    )
    query = urlencode(
        {
            "symbol": config.BINANCE_FUNDING_SYMBOL,
            "startTime": str(int(window_start.timestamp() * 1000)),
            "limit": str(config.BINANCE_FUNDING_LIMIT),
        }
    )
    return f"{config.BINANCE_FUNDING_BASE}?{query}"


def _funding_day(row: Any, run_date: date) -> tuple[date, float] | None:
    if not isinstance(row, dict):
        return None
    try:
        timestamp = int(row["fundingTime"])
        rate = float(row["fundingRate"])
    except (KeyError, TypeError, ValueError):
        return None
    if not math.isfinite(rate):
        return None
    try:
        moment = datetime.fromtimestamp(timestamp / 1000.0, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None
    day = moment.date()
    if day > run_date:
        return None
    return day, rate * 100.0


def parse_binance_funding(payload: str, *, run_date: date) -> list[Observation]:
    """Normalize an 8-hourly funding payload to daily means in % per 8 h."""

    try:
        rows: Any = json.loads(payload)
    except json.JSONDecodeError as error:
        raise SourceUnavailable("Binance: invalid JSON") from error
    if not isinstance(rows, list):
        raise SourceUnavailable("Binance: payload is not a funding-rate list")

    by_day: dict[date, list[float]] = {}
    for row in rows:
        parsed = _funding_day(row, run_date)
        if parsed is None:
            continue
        day, value = parsed
        by_day.setdefault(day, []).append(value)

    observations = [Observation(day, sum(by_day[day]) / len(by_day[day])) for day in sorted(by_day)]
    if not observations:
        raise SourceUnavailable("Binance: no usable funding-rate rows")
    return observations


def fetch_binance_funding(
    run_date: date,
    *,
    transport: Transport = http_get,
    timeout: float = config.FETCH_TIMEOUT_SECONDS,
) -> list[Observation]:
    """Fetch one page of 8-hourly funding rates (C-003, design §3 row 6)."""

    url = funding_rate_url(run_date)
    try:
        response: HttpResponse = transport(url, timeout)
    except SourceUnavailable:
        raise
    except (OSError, TimeoutError) as error:
        raise SourceUnavailable(f"Binance: request failed ({error.__class__.__name__})") from error
    if response.status != 200:
        raise SourceUnavailable(f"Binance: HTTP {response.status}")
    return parse_binance_funding(response.body, run_date=run_date)


def refresh_binance(
    snapshot_dir: Path,
    *,
    run_date: date,
    transport: Transport = http_get,
    timeout: float = config.FETCH_TIMEOUT_SECONDS,
) -> SeriesReport:
    """Refresh the funding series through the FR-008 ladder."""

    return run_source_ladder(
        snapshot_dir,
        series_id="BINANCE_FUNDING",
        url=config.SERIES_BY_ID["BINANCE_FUNDING"].url,
        as_of=run_date,
        fetcher=lambda: FetchedSeries(
            fetch_binance_funding(
                run_date,
                transport=transport,
                timeout=timeout,
            )
        ),
    )


__all__ = [
    "fetch_binance_funding",
    "funding_rate_url",
    "parse_binance_funding",
    "refresh_binance",
]
