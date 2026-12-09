"""Outcome-price fetchers and the FR-008 snapshot refresh ladder.

The price ladder is D-21 v2: the direct Yahoo v8 chart endpoint (pinned epoch
spans, browser User-Agent, density guard) is primary; the keyed Stooq CSV
boundary with its proof-of-work handshake is second; yfinance (``period="max"``)
third; the CoinGecko free endpoint is the bitcoin *spot* fallback only (A-5).
Every boundary is injected so no CI test touches the network. ``refresh_snapshot``
wires FRED and prices through the per-source ladder: fresh fetch → committed
snapshot (``stale``) → missing. The run-level blackout exit stays the CLI's
decision (design §8).
"""

from __future__ import annotations

import hashlib
import importlib
import json
import math
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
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
)
from .snapshot import Observation, read_series_csv
from .source_ladder import (
    FRESH,
    MISSING,
    STALE,
    FetchedSeries,
    SeriesReport,
    run_source_ladder,
)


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
class StooqRequest:
    """One Stooq HTTP request: GET/POST with an optional challenge cookie."""

    method: str
    url: str
    body: str | None = None
    cookie: str | None = None


@dataclass(frozen=True)
class StooqResponse:
    """The minimal Stooq response; ``cookie`` carries a ``Set-Cookie`` pair."""

    status: int
    body: str
    cookie: str | None = None


StooqTransport = Callable[[StooqRequest, float], StooqResponse]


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
        period="max",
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
        bars.append(PriceBar(observation_date, open_value, high_value, low_value, close_value))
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
        raise SourceUnavailable(f"price history {ticker}: {error.__class__.__name__}") from error
    by_date = {bar.date: bar.close for bar in bars if math.isfinite(bar.close)}
    observations = [
        Observation(observation_date, by_date[observation_date])
        for observation_date in sorted(by_date)
    ]
    if not observations:
        raise SourceUnavailable(f"price history {ticker}: no usable closes")
    return observations


# --- Chart API rung (D-21 v2 primary) ---------------------------------------


def _epoch(day: date) -> int:
    return int(datetime.combine(day, time.min, tzinfo=UTC).timestamp())


def chart_history_url(ticker: str, period1: date, period2: date) -> str:
    """The one v8 chart URL for a symbol with pinned epoch spans (C-003)."""

    query = urllib.parse.urlencode(
        {
            "period1": str(_epoch(period1)),
            "period2": str(_epoch(period2)),
            "interval": "1d",
        }
    )
    symbol = urllib.parse.quote(ticker, safe="")
    return f"{config.YAHOO_CHART_BASE}/{symbol}?{query}"


def chart_http_get(url: str, timeout: float) -> HttpResponse:
    """Default chart transport: pinned browser UA, one GET, no retries, no logging."""

    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": config.YAHOO_CHART_USER_AGENT,
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
            return HttpResponse(int(response.status), body)
    except urllib.error.HTTPError as error:
        raise SourceUnavailable(f"HTTP {error.code}") from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise SourceUnavailable(f"HTTP request failed ({error.__class__.__name__})") from error


def parse_chart_history(payload: str, ticker: str) -> list[Observation]:
    """Normalize a v8 ``chart`` JSON payload to sorted unadjusted closes.

    ``indicators.quote[0].close`` is the unadjusted close (the
    ``auto_adjust=False`` semantic); null closes are skipped, never invented.
    """

    try:
        document: Any = json.loads(payload)
    except json.JSONDecodeError as error:
        raise SourceUnavailable(f"Yahoo chart {ticker}: invalid JSON") from error
    result: Any = document.get("chart", {}).get("result") if isinstance(document, dict) else None
    if not isinstance(result, list) or not result or not isinstance(result[0], dict):
        raise SourceUnavailable(f"Yahoo chart {ticker}: payload has no chart result")
    chart_result: dict[str, Any] = result[0]
    timestamps: Any = chart_result.get("timestamp")
    indicators: Any = chart_result.get("indicators")
    quote: Any = indicators.get("quote") if isinstance(indicators, dict) else None
    closes: Any = quote[0].get("close") if isinstance(quote, list) and quote else None
    if not isinstance(timestamps, list) or not isinstance(closes, list):
        raise SourceUnavailable(f"Yahoo chart {ticker}: payload has no timestamps/closes")

    by_date: dict[date, float] = {}
    for timestamp, raw_close in zip(timestamps, closes, strict=False):
        close = _as_float(raw_close)
        if close is None:
            continue
        try:
            moment = datetime.fromtimestamp(int(timestamp), tz=UTC)
        except (TypeError, ValueError, OverflowError, OSError):
            continue
        by_date[moment.date()] = close
    if not by_date:
        raise SourceUnavailable(f"Yahoo chart {ticker}: no usable closes")
    return [
        Observation(observation_date, by_date[observation_date])
        for observation_date in sorted(by_date)
    ]


def _guard_chart_density(
    observations: Sequence[Observation],
    ticker: str,
    period1: date,
    period2: date,
) -> None:
    """Fail the rung when Yahoo silently downsampled or truncated the span."""

    years = (period2 - period1).days / 365.25
    minimum = config.YAHOO_CHART_MIN_BARS_PER_YEAR * years
    if len(observations) < minimum:
        raise SourceUnavailable(
            f"Yahoo chart {ticker}: {len(observations)} bars for {years:.1f} requested years "
            "is below the daily-density guard"
        )
    lag = (observations[0].date - period1).days
    if lag > config.YAHOO_CHART_FIRST_BAR_TOLERANCE_DAYS:
        raise SourceUnavailable(
            f"Yahoo chart {ticker}: first bar {observations[0].date.isoformat()} is "
            f"{lag} days after the requested start {period1.isoformat()}"
        )


def fetch_chart_history(
    ticker: str,
    *,
    period1: date,
    period2: date,
    transport: Transport = chart_http_get,
    timeout: float = config.FETCH_TIMEOUT_SECONDS,
) -> list[Observation]:
    """Fetch one full-daily chart span with exactly one request (C-003)."""

    if period2 <= period1:
        raise SourceUnavailable(f"Yahoo chart {ticker}: empty requested span")
    url = chart_history_url(ticker, period1, period2)
    try:
        response: HttpResponse = transport(url, timeout)
    except SourceUnavailable as error:
        raise SourceUnavailable(f"Yahoo chart {ticker}: {error}") from error
    except (OSError, TimeoutError) as error:
        raise SourceUnavailable(
            f"Yahoo chart {ticker}: request failed ({error.__class__.__name__})"
        ) from error
    if response.status != 200:
        raise SourceUnavailable(f"Yahoo chart {ticker}: HTTP {response.status}")
    observations = parse_chart_history(response.body, ticker)
    _guard_chart_density(observations, ticker, period1, period2)
    return observations


# --- Keyed Stooq CSV rung (D-21 v2 second) ----------------------------------


def load_stooq_api_key(environ: Mapping[str, str] | None = None) -> str | None:
    """Read ``STOOQ_API_KEY``; a missing key skips the rung, never a hard error."""

    source = os.environ if environ is None else environ
    api_key = source.get(config.STOOQ_API_KEY_ENV, "").strip()
    return api_key or None


def stooq_csv_url(symbol: str, api_key: str | None = None) -> str:
    """The Stooq daily CSV URL; the key rides in the query and never in notes."""

    query = {"s": symbol, "i": "d"}
    if api_key is not None:
        query["apikey"] = api_key
    return f"{config.STOOQ_CSV_URL}?{urllib.parse.urlencode(query)}"


def _cookie_pair(set_cookie: str | None) -> str | None:
    if not set_cookie:
        return None
    pair = set_cookie.split(";", 1)[0].strip()
    return pair or None


def stooq_http_transport(request: StooqRequest, timeout: float) -> StooqResponse:
    """Default Stooq transport: one request, cookie echoed, no logging of the URL."""

    headers = {"User-Agent": config.YAHOO_CHART_USER_AGENT}
    if request.cookie is not None:
        headers["Cookie"] = request.cookie
    data = request.body.encode("utf-8") if request.body is not None else None
    if data is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    http_request = urllib.request.Request(
        request.url,
        data=data,
        headers=headers,
        method=request.method,
    )
    try:
        with urllib.request.urlopen(http_request, timeout=timeout) as response:
            return StooqResponse(
                int(response.status),
                response.read().decode("utf-8", errors="replace"),
                _cookie_pair(response.headers.get("Set-Cookie")),
            )
    except urllib.error.HTTPError as error:
        raise SourceUnavailable(f"HTTP {error.code}") from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise SourceUnavailable(f"HTTP request failed ({error.__class__.__name__})") from error


_CHALLENGE_PATTERN = re.compile(r'c="([^"]+)"\s*,\s*d=(\d+)')


def parse_stooq_challenge(body: str) -> tuple[str, int] | None:
    """Read Stooq's SHA-256 challenge ``(c, difficulty)`` from its HTML page."""

    match = _CHALLENGE_PATTERN.search(body)
    if match is None:
        return None
    return match.group(1), int(match.group(2))


def solve_stooq_pow(challenge: str, difficulty: int) -> int:
    """Find the nonce whose SHA-256 starts with ``difficulty`` zero hex digits."""

    prefix = "0" * difficulty
    nonce = 0
    while not hashlib.sha256(f"{challenge}{nonce}".encode()).hexdigest().startswith(prefix):
        nonce += 1
    return nonce


def _looks_like_csv(body: str) -> bool:
    for line in body.splitlines():
        if line.strip():
            return line.strip().lower().startswith("date,")
    return False


def parse_stooq_csv(payload: str, symbol: str) -> list[Observation]:
    """Normalize a Stooq ``Date,Open,High,Low,Close,Volume`` CSV to closes."""

    lines = [line for line in payload.splitlines() if line.strip()]
    if not lines:
        raise SourceUnavailable(f"Stooq {symbol}: empty response")
    header = [column.strip().lower() for column in lines[0].split(",")]
    if "date" not in header or "close" not in header:
        raise SourceUnavailable(f"Stooq {symbol}: non-CSV response")
    date_column = header.index("date")
    close_column = header.index("close")

    by_date: dict[date, float] = {}
    for line in lines[1:]:
        fields = [field.strip() for field in line.split(",")]
        if len(fields) <= max(date_column, close_column):
            continue
        try:
            observation_date = date.fromisoformat(fields[date_column])
            value = float(fields[close_column])
        except ValueError:
            continue
        if not math.isfinite(value):
            continue
        by_date[observation_date] = value
    if not by_date:
        raise SourceUnavailable(f"Stooq {symbol}: no usable closes")
    return [
        Observation(observation_date, by_date[observation_date])
        for observation_date in sorted(by_date)
    ]


def _stooq_response(
    transport: StooqTransport,
    request: StooqRequest,
    symbol: str,
    timeout: float,
) -> StooqResponse:
    try:
        response = transport(request, timeout)
    except SourceUnavailable as error:
        raise SourceUnavailable(f"Stooq {symbol}: {error}") from error
    except (OSError, TimeoutError) as error:
        raise SourceUnavailable(
            f"Stooq {symbol}: request failed ({error.__class__.__name__})"
        ) from error
    if response.status != 200:
        raise SourceUnavailable(f"Stooq {symbol}: HTTP {response.status}")
    return response


def _same_origin(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}"


def fetch_stooq_history(
    symbol: str,
    api_key: str,
    *,
    transport: StooqTransport = stooq_http_transport,
    timeout: float = config.FETCH_TIMEOUT_SECONDS,
) -> list[Observation]:
    """Fetch one keyed Stooq CSV series, solving its PoW challenge when asked."""

    url = stooq_csv_url(symbol, api_key)
    response = _stooq_response(transport, StooqRequest("GET", url), symbol, timeout)
    if not _looks_like_csv(response.body):
        challenge = parse_stooq_challenge(response.body)
        if challenge is None:
            raise SourceUnavailable(f"Stooq {symbol}: non-CSV response")
        challenge_value, difficulty = challenge
        nonce = solve_stooq_pow(challenge_value, difficulty)
        verify_request = StooqRequest(
            "POST",
            f"{_same_origin(url)}/__verify",
            body=urllib.parse.urlencode({"c": challenge_value, "n": nonce}),
            cookie=response.cookie,
        )
        verified = _stooq_response(transport, verify_request, symbol, timeout)
        retry = StooqRequest("GET", url, cookie=verified.cookie or response.cookie)
        response = _stooq_response(transport, retry, symbol, timeout)
        if not _looks_like_csv(response.body):
            raise SourceUnavailable(f"Stooq {symbol}: non-CSV response")
    return parse_stooq_csv(response.body, symbol)


# --- CoinGecko bitcoin spot rung (A-5, unchanged) ---------------------------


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


def _fetch_price(
    price: config.PriceSource,
    previous: Sequence[Observation],
    run_date: date,
    *,
    stooq_api_key: str | None,
    chart_transport: Transport,
    stooq_transport: StooqTransport,
    loader: PriceLoader,
    coingecko_transport: Transport,
    timeout: float,
) -> FetchedSeries:
    """Run the D-21 v2 rungs in order; CoinGecko stays the bitcoin spot last."""

    failures: list[str] = []

    try:
        chart_observations = fetch_chart_history(
            price.ticker,
            period1=price.chart_period1,
            period2=run_date,
            transport=chart_transport,
            timeout=timeout,
        )
    except SourceUnavailable as error:
        failures.append(str(error))
    else:
        return FetchedSeries(
            chart_observations,
            source=config.PRICE_SOURCE_CHART,
            url=chart_history_url(price.ticker, price.chart_period1, run_date),
        )

    if stooq_api_key is not None:
        try:
            stooq_observations = fetch_stooq_history(
                price.stooq_symbol,
                stooq_api_key,
                transport=stooq_transport,
                timeout=timeout,
            )
        except SourceUnavailable as error:
            failures.append(str(error))
        else:
            return FetchedSeries(
                stooq_observations,
                source=config.PRICE_SOURCE_STOOQ,
                url=stooq_csv_url(price.stooq_symbol),
            )
    else:
        failures.append(f"Stooq übersprungen: {config.STOOQ_API_KEY_ENV} nicht gesetzt")

    try:
        observations = fetch_price_history(price.ticker, loader=loader)
    except SourceUnavailable as error:
        failures.append(str(error))
    else:
        return FetchedSeries(observations, source=config.PRICE_SOURCE_YFINANCE, url=price.url)

    if price.id == config.PRICE_BY_TICKER["BTC-USD"].id:
        try:
            spot = fetch_coingecko_spot(transport=coingecko_transport, timeout=timeout)
        except SourceUnavailable as error:
            failures.append(str(error))
        else:
            return FetchedSeries(
                _merge_spot(previous, run_date, spot),
                source="CoinGecko",
                url=config.COINGECKO_SPOT_URL,
            )

    raise SourceUnavailable("; ".join(failures))


def refresh_snapshot(
    snapshot_dir: Path,
    *,
    run_date: date,
    environ: Mapping[str, str] | None = None,
    fred_transport: Transport = http_get,
    chart_transport: Transport = chart_http_get,
    stooq_transport: StooqTransport = stooq_http_transport,
    price_loader: PriceLoader = yfinance_loader,
    coingecko_transport: Transport = http_get,
    timeout: float = config.FETCH_TIMEOUT_SECONDS,
) -> FetchReport:
    """Refresh one snapshot directory through the per-source FR-008 ladder.

    A missing ``FRED_API_KEY`` raises ``ConfigError`` before any request and
    before the directory is touched (D-02); every source outage is softened to
    the committed series (``stale``) or to ``missing`` instead. A missing
    ``STOOQ_API_KEY`` only skips the Stooq rung with a named note.
    """

    api_key = load_api_key(environ)
    stooq_api_key = load_stooq_api_key(environ)
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    reports: list[SeriesReport] = []

    for series_id in config.FRED_SERIES_IDS:
        source = config.SERIES_BY_ID[series_id]
        reports.append(
            run_source_ladder(
                snapshot_dir,
                series_id=series_id,
                url=source.url,
                as_of=run_date,
                fetcher=lambda series_id=series_id: FetchedSeries(
                    fetch_fred_series(
                        series_id,
                        api_key,
                        transport=fred_transport,
                        timeout=timeout,
                    )
                ),
            )
        )

    for price in config.PRICE_SERIES:
        previous = read_series_csv(snapshot_dir / f"{price.id}.csv")
        reports.append(
            run_source_ladder(
                snapshot_dir,
                series_id=price.id,
                url=price.url,
                as_of=run_date,
                source=config.PRICE_SOURCE_CHART,
                fetcher=lambda price=price, previous=previous: _fetch_price(
                    price,
                    previous,
                    run_date,
                    stooq_api_key=stooq_api_key,
                    chart_transport=chart_transport,
                    stooq_transport=stooq_transport,
                    loader=price_loader,
                    coingecko_transport=coingecko_transport,
                    timeout=timeout,
                ),
            )
        )

    return FetchReport(tuple(reports))


__all__ = [
    "FRESH",
    "MISSING",
    "STALE",
    "ConfigError",
    "FetchReport",
    "PriceBar",
    "SeriesReport",
    "StooqRequest",
    "StooqResponse",
    "chart_history_url",
    "chart_http_get",
    "fetch_chart_history",
    "fetch_coingecko_spot",
    "fetch_price_history",
    "fetch_stooq_history",
    "load_stooq_api_key",
    "parse_chart_history",
    "parse_stooq_challenge",
    "parse_stooq_csv",
    "refresh_snapshot",
    "solve_stooq_pow",
    "stooq_csv_url",
    "stooq_http_transport",
    "yfinance_loader",
]
