"""Outcome-price fetchers and the FR-008 snapshot refresh ladder.

yfinance is the primary boundary (``auto_adjust=False`` explicitly, A-5); the
CoinGecko free endpoint is the bitcoin *spot* fallback only. Both are injected
so no CI test touches the network. ``refresh_snapshot`` wires FRED and prices
through the per-source ladder: fresh fetch → committed snapshot (``stale``) →
missing. The run-level blackout exit stays the CLI's decision (design §8).
"""

from __future__ import annotations

import importlib
import json
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from . import config
from .fetch_fred import (
    ConfigError,
    HttpResponse,
    SourceUnavailable,
    Transport,
    fetch_fred_series,
    http_get,
    load_api_key,
    read_series_csv,
    write_meta,
    write_series_csv,
)
from .snapshot import Observation, load_snapshot

FRESH = "fresh"
STALE = "stale"
MISSING = "missing"


@dataclass(frozen=True)
class PriceBar:
    """One OHLC bar at the yfinance boundary; normalization keeps ``close``."""

    date: date
    open: float
    high: float
    low: float
    close: float


PriceLoader = Callable[..., Sequence[PriceBar]]


@dataclass(frozen=True)
class SeriesReport:
    """What the ladder did for one series in this run."""

    series_id: str
    status: str
    observation_date: date | None = None
    note_de: str | None = None


@dataclass(frozen=True)
class FetchReport:
    """Per-series outcome of one snapshot refresh, in configured order."""

    series: tuple[SeriesReport, ...]

    def get(self, series_id: str) -> SeriesReport:
        """Return the report for one series id."""

        for report in self.series:
            if report.series_id == series_id:
                return report
        raise KeyError(series_id)

    @property
    def all_missing(self) -> bool:
        """True when no source produced or preserved a single series (step 4)."""

        return all(report.status == MISSING for report in self.series)


def _as_float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _index_date(index: Any) -> date | None:
    if isinstance(index, datetime):
        return index.date()
    if isinstance(index, date):
        return index
    if isinstance(index, str):
        try:
            return date.fromisoformat(index[:10])
        except ValueError:
            return None
    return None


def yfinance_loader(ticker: str, *, auto_adjust: bool) -> Sequence[PriceBar]:
    """Default yfinance boundary; imported lazily so CI never needs it."""

    yfinance: Any = importlib.import_module("yfinance")
    frame: Any = yfinance.download(
        ticker,
        auto_adjust=auto_adjust,
        progress=False,
        threads=False,
    )
    bars: list[PriceBar] = []
    for index, row in frame.iterrows():
        observation_date = _index_date(index)
        open_value = _as_float(row.get("Open"))
        high_value = _as_float(row.get("High"))
        low_value = _as_float(row.get("Low"))
        close_value = _as_float(row.get("Close"))
        if (
            observation_date is None
            or open_value is None
            or high_value is None
            or low_value is None
            or close_value is None
        ):
            continue
        bars.append(
            PriceBar(observation_date, open_value, high_value, low_value, close_value)
        )
    return bars


def fetch_price_history(
    ticker: str,
    *,
    loader: PriceLoader = yfinance_loader,
    auto_adjust: bool = False,
) -> list[Observation]:
    """Fetch one history and normalize its close column to ``(date, value)``."""

    try:
        bars = loader(ticker, auto_adjust=auto_adjust)
    except SourceUnavailable:
        raise
    except Exception as error:  # yfinance raises assorted errors at its boundary
        raise SourceUnavailable(
            f"price history {ticker}: {error.__class__.__name__}"
        ) from error
    by_date = {bar.date: bar.close for bar in bars if math.isfinite(bar.close)}
    observations = [
        Observation(observation_date, by_date[observation_date])
        for observation_date in sorted(by_date)
    ]
    if not observations:
        raise SourceUnavailable(f"price history {ticker}: no usable closes")
    return observations


def fetch_coingecko_spot(
    *,
    transport: Transport = http_get,
    timeout: float = config.FETCH_TIMEOUT_SECONDS,
) -> float:
    """One CoinGecko request for the bitcoin spot price (A-5 fallback only)."""

    try:
        response: HttpResponse = transport(config.COINGECKO_SPOT_URL, timeout)
    except SourceUnavailable:
        raise
    except (OSError, TimeoutError) as error:
        raise SourceUnavailable(
            f"CoinGecko: request failed ({error.__class__.__name__})"
        ) from error
    if response.status != 200:
        raise SourceUnavailable(f"CoinGecko: HTTP {response.status}")
    try:
        document: Any = json.loads(response.body)
        value = float(document["bitcoin"]["usd"])
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
        raise SourceUnavailable("CoinGecko: payload has no bitcoin USD spot") from error
    if not math.isfinite(value) or value <= 0:
        raise SourceUnavailable("CoinGecko: non-positive bitcoin USD spot")
    return value


def _stale_note(observation_date: date) -> str:
    return f"Quelle seit {observation_date.isoformat()} nicht aktualisiert"


def _entry(
    *,
    source: str,
    url: str,
    file_name: str | None,
    observations: Sequence[Observation],
    status: str,
    note_de: str | None,
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "source": source,
        "url": url,
        "rows": len(observations),
        "status": status,
        "note_de": note_de,
    }
    if file_name is not None:
        entry["file"] = file_name
    entry["observation_date"] = (
        observations[-1].date.isoformat() if observations else None
    )
    return entry


def _merge_spot(
    previous: Sequence[Observation],
    run_date: date,
    spot: float,
) -> list[Observation]:
    by_date = {observation.date: observation.value for observation in previous}
    by_date[run_date] = spot
    return [
        Observation(observation_date, by_date[observation_date])
        for observation_date in sorted(by_date)
    ]


def refresh_snapshot(
    snapshot_dir: Path,
    *,
    run_date: date,
    environ: Mapping[str, str] | None = None,
    fred_transport: Transport = http_get,
    price_loader: PriceLoader = yfinance_loader,
    coingecko_transport: Transport = http_get,
    timeout: float = config.FETCH_TIMEOUT_SECONDS,
) -> FetchReport:
    """Refresh one snapshot directory through the per-source FR-008 ladder.

    A missing ``FRED_API_KEY`` raises ``ConfigError`` before any request and
    before the directory is touched (D-02); every source outage is softened to
    the committed series (``stale``) or to ``missing`` instead.
    """

    api_key = load_api_key(environ)
    committed = load_snapshot(snapshot_dir) if snapshot_dir.is_dir() else {}
    committed_prices = {
        price.id: read_series_csv(snapshot_dir / f"{price.id}.csv")
        for price in config.PRICE_SERIES
    }
    snapshot_dir.mkdir(parents=True, exist_ok=True)

    entries: dict[str, dict[str, Any]] = {}
    reports: list[SeriesReport] = []

    for series_id in config.FRED_SERIES_IDS:
        source = config.SERIES_BY_ID[series_id]
        file_name = f"{series_id}.csv"
        try:
            observations = fetch_fred_series(
                series_id,
                api_key,
                transport=fred_transport,
                timeout=timeout,
            )
        except SourceUnavailable:
            previous = committed.get(series_id, [])
            if previous:
                note = _stale_note(previous[-1].date)
                entries[series_id] = _entry(
                    source=source.source,
                    url=source.url,
                    file_name=file_name,
                    observations=previous,
                    status=STALE,
                    note_de=note,
                )
                reports.append(
                    SeriesReport(series_id, STALE, previous[-1].date, note)
                )
            else:
                entries[series_id] = _entry(
                    source=source.source,
                    url=source.url,
                    file_name=None,
                    observations=(),
                    status=MISSING,
                    note_de=None,
                )
                reports.append(SeriesReport(series_id, MISSING))
        else:
            write_series_csv(snapshot_dir / file_name, observations)
            entries[series_id] = _entry(
                source=source.source,
                url=source.url,
                file_name=file_name,
                observations=observations,
                status=FRESH,
                note_de=None,
            )
            reports.append(SeriesReport(series_id, FRESH, observations[-1].date))

    for price in config.PRICE_SERIES:
        file_name = f"{price.id}.csv"
        try:
            observations = fetch_price_history(price.ticker, loader=price_loader)
        except SourceUnavailable:
            previous = committed_prices.get(price.id, [])
            try:
                spot = fetch_coingecko_spot(
                    transport=coingecko_transport,
                    timeout=timeout,
                )
            except SourceUnavailable:
                if previous:
                    note = _stale_note(previous[-1].date)
                    entries[price.id] = _entry(
                        source="yfinance",
                        url=price.url,
                        file_name=file_name,
                        observations=previous,
                        status=STALE,
                        note_de=note,
                    )
                    reports.append(
                        SeriesReport(price.id, STALE, previous[-1].date, note)
                    )
                else:
                    entries[price.id] = _entry(
                        source="yfinance",
                        url=price.url,
                        file_name=None,
                        observations=(),
                        status=MISSING,
                        note_de=None,
                    )
                    reports.append(SeriesReport(price.id, MISSING))
            else:
                observations = _merge_spot(previous, run_date, spot)
                write_series_csv(snapshot_dir / file_name, observations)
                entries[price.id] = _entry(
                    source="CoinGecko",
                    url=config.COINGECKO_SPOT_URL,
                    file_name=file_name,
                    observations=observations,
                    status=FRESH,
                    note_de=None,
                )
                reports.append(SeriesReport(price.id, FRESH, run_date))
        else:
            write_series_csv(snapshot_dir / file_name, observations)
            entries[price.id] = _entry(
                source="yfinance",
                url=price.url,
                file_name=file_name,
                observations=observations,
                status=FRESH,
                note_de=None,
            )
            reports.append(SeriesReport(price.id, FRESH, observations[-1].date))

    write_meta(snapshot_dir / config.SNAPSHOT_META_FILE, entries)
    return FetchReport(tuple(reports))


__all__ = [
    "FRESH",
    "MISSING",
    "STALE",
    "ConfigError",
    "FetchReport",
    "PriceBar",
    "SeriesReport",
    "fetch_coingecko_spot",
    "fetch_price_history",
    "refresh_snapshot",
    "yfinance_loader",
]
