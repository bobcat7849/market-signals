"""Acceptance tests for ticket #5 (QA design TC-5.01..TC-5.08).

Every fetcher runs behind an injected fake transport; snapshot directories live
under ``tmp_path``. No test touches the network and none asserts the contents of
the shipped ``data/raw`` (DoR). The WGC excerpt is a small workbook in the real
``Monthly`` layout (sheet, ``Country``/``Comments`` header, country rows, month
columns); the Shiller excerpt is a legacy-BIFF ``.xls`` with sheet „Data" and
header row 8; the Binance excerpt is the endpoint's 8-hourly JSON shape.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest

from market_signals import config
from market_signals.fetch_binance import (
    fetch_binance_funding,
    funding_rate_url,
    parse_binance_funding,
    refresh_binance,
)
from market_signals.fetch_cape import (
    fetch_shiller_cape,
    parse_shiller_cape,
    refresh_cape,
)
from market_signals.fetch_fred import HttpResponse
from market_signals.fetch_prices import FRESH, MISSING, STALE, SeriesReport
from market_signals.fetch_wgc import (
    BinaryHttpResponse,
    fetch_wgc_changes,
    parse_wgc_changes,
    refresh_wgc,
)
from market_signals.indicators import MISSING as INDICATOR_MISSING
from market_signals.indicators import _usable, compute_indicator
from market_signals.snapshot import Observation

REPO_ROOT = Path(__file__).resolve().parents[1]
SOURCES_DIR = REPO_ROOT / "tests" / "fixtures" / "sources"
CORE_DIR = REPO_ROOT / "tests" / "fixtures" / "core"
WGC_BODY = (SOURCES_DIR / "wgc_changes_excerpt.xlsx").read_bytes()
CAPE_BODY = (SOURCES_DIR / "ie_data_excerpt.xls").read_bytes()
BINANCE_BODY = (SOURCES_DIR / "binance_funding.json").read_text(encoding="utf-8")
RUN_DATE = date(2026, 8, 20)
BINANCE_RUN_DATE = date(2026, 7, 3)
FRAGILE_INDICATORS = {
    "WGC_CB_DEMAND": ("gold", "central_bank_demand", date(2026, 4, 1)),
    "SHILLER_CAPE": ("sp500", "cape", date(2022, 12, 31)),
    "BINANCE_FUNDING": ("bitcoin", "funding_rate", date(2026, 7, 3)),
}

RunCli = Callable[..., tuple[int, Path]]
BinaryTransport = Callable[[str, float], BinaryHttpResponse]
TextTransport = Callable[[str, float], HttpResponse]


# --- helpers ----------------------------------------------------------------


def _binary_transport(
    *,
    body: bytes = b"",
    status: int = 200,
    failure: BaseException | None = None,
    calls: list[str] | None = None,
) -> BinaryTransport:
    def transport(url: str, timeout: float) -> BinaryHttpResponse:
        if calls is not None:
            calls.append(url)
        if failure is not None:
            raise failure
        return BinaryHttpResponse(status, body)

    return transport


def _text_transport(
    *,
    body: str = "",
    status: int = 200,
    failure: BaseException | None = None,
    calls: list[str] | None = None,
) -> TextTransport:
    def transport(url: str, timeout: float) -> HttpResponse:
        if calls is not None:
            calls.append(url)
        if failure is not None:
            raise failure
        return HttpResponse(status, body)

    return transport


def _data(out_dir: Path) -> dict[str, Any]:
    document: Any = json.loads((out_dir / "data.json").read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


def _asset(out_dir: Path, asset_id: str) -> dict[str, Any]:
    for asset in _data(out_dir)["assets"]:
        if asset["id"] == asset_id:
            assert isinstance(asset, dict)
            return asset
    raise AssertionError(asset_id)


def _indicators(out_dir: Path, asset_id: str) -> dict[str, dict[str, Any]]:
    return {indicator["id"]: indicator for indicator in _asset(out_dir, asset_id)["indicators"]}


def _refresh_fragile(
    snapshot_dir: Path,
    *,
    failure: str | None = None,
) -> dict[str, SeriesReport]:
    """Refresh the three ticket-#5 sources, failing at most one on purpose.

    Each synthetic fixture sits at its own pinned date, so each refresh gets the
    as-of date its data is current for (D-22); the CLI below still renders at
    ``RUN_DATE`` because freshness never blocks scoring.
    """

    reports = {
        "WGC_CB_DEMAND": refresh_wgc(
            snapshot_dir,
            run_date=date(2026, 6, 30),
            transport=_binary_transport(
                body=WGC_BODY,
                failure=TimeoutError("wgc down") if failure == "WGC_CB_DEMAND" else None,
            ),
        ),
        "SHILLER_CAPE": refresh_cape(
            snapshot_dir,
            run_date=date(2023, 2, 1),
            transport=_binary_transport(
                body=CAPE_BODY,
                failure=TimeoutError("cape down") if failure == "SHILLER_CAPE" else None,
            ),
        ),
        "BINANCE_FUNDING": refresh_binance(
            snapshot_dir,
            run_date=BINANCE_RUN_DATE,
            transport=_text_transport(
                body=BINANCE_BODY,
                failure=(TimeoutError("binance down") if failure == "BINANCE_FUNDING" else None),
            ),
        ),
    }
    return reports


# --- TC-5.01 ----------------------------------------------------------------


def test_tc_5_01_wgc_monthly_world_tonnes_from_recorded_excerpt() -> None:
    frame = parse_wgc_changes(WGC_BODY)

    assert [(observation.date, observation.value) for observation in frame] == [
        (date(2026, 2, 1), pytest.approx(6.8)),
        (date(2026, 3, 1), pytest.approx(-0.2)),
        (date(2026, 4, 1), pytest.approx(5.5)),
    ]
    # The blank Turkey cell in 2026-03 is no data, not a zero: the month sums
    # only the two reported changes (0.4 and -0.6).
    assert frame[1].value == pytest.approx(0.4 - 0.6)

    calls: list[str] = []
    fetched = fetch_wgc_changes(transport=_binary_transport(body=WGC_BODY, calls=calls))
    assert fetched == frame
    assert calls == [config.WGC_CHANGES_XLSX_URL]


# --- TC-5.02 ----------------------------------------------------------------


def test_tc_5_02_shiller_cape_month_end_from_recorded_excerpt() -> None:
    frame = parse_shiller_cape(CAPE_BODY)

    assert [observation.date for observation in frame] == [
        date(2022, 1, 31),
        date(2022, 2, 28),
        date(2022, 3, 31),
        date(2022, 4, 30),
        date(2022, 5, 31),
        date(2022, 6, 30),
        date(2022, 7, 31),
        date(2022, 8, 31),
        date(2022, 9, 30),
        date(2022, 10, 31),
        date(2022, 11, 30),
        date(2022, 12, 31),
    ]
    # D-20: YYYY.MM maps to month-end. The fixture's decimal 2022.1 is October,
    # not January (2022.01), so this list also pins the decimal reading.
    assert [observation.value for observation in frame] == pytest.approx(
        [
            36.936758070297444,
            35.28714922569486,
            34.270798693291724,
            33.88916475591384,
            30.67315507954513,
            29.047721395103835,
            29.00461831720893,
            30.69876336517529,
            28.22988465582196,
            27.08076692540069,
            28.378949016273314,
            28.316901284527283,
        ]
    )

    calls: list[str] = []
    fetched = fetch_shiller_cape(transport=_binary_transport(body=CAPE_BODY, calls=calls))
    assert fetched == frame
    assert calls == [config.SERIES_BY_ID["SHILLER_CAPE"].url]


# --- TC-5.03 ----------------------------------------------------------------


def test_tc_5_03_binance_funding_parses_and_pages_once() -> None:
    frame = parse_binance_funding(BINANCE_BODY, run_date=BINANCE_RUN_DATE)

    assert [(observation.date.isoformat(), observation.value) for observation in frame] == [
        ("2026-07-01", pytest.approx(0.02)),
        ("2026-07-02", pytest.approx(0.01)),
        ("2026-07-03", pytest.approx(0.01)),
    ]

    calls: list[str] = []
    fetched = fetch_binance_funding(
        BINANCE_RUN_DATE,
        transport=_text_transport(body=BINANCE_BODY, calls=calls),
    )
    assert fetched == frame
    assert len(calls) == 1

    parsed = urlparse(calls[0])
    assert parsed.path == "/fapi/v1/fundingRate"
    query = parse_qs(parsed.query)
    assert query["symbol"] == ["BTCUSDT"]
    assert query["limit"] == ["1000"]
    window_start = datetime(2026, 7, 3, tzinfo=UTC) - timedelta(
        days=config.BINANCE_FUNDING_WINDOW_DAYS
    )
    assert query["startTime"] == [str(int(window_start.timestamp() * 1000))]
    assert funding_rate_url(BINANCE_RUN_DATE) == calls[0]


# --- TC-5.04 ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("as_of", "month", "score"),
    [
        (date(2024, 5, 19), 1, 0),
        (date(2024, 10, 19), 6, 2),
        (date(2025, 4, 19), 12, 2),
        (date(2025, 10, 19), 18, 1),
        (date(2026, 4, 19), 24, 1),
        (date(2026, 10, 19), 30, -1),
        (date(2027, 4, 19), 36, -1),
        (date(2027, 10, 19), 42, 0),
        (date(2028, 3, 19), 47, 0),
        (date(2028, 4, 19), 0, 0),
    ],
)
def test_tc_5_04_halving_cycle_month_seams(as_of: date, month: int, score: int) -> None:
    assert config.halving_cycle_month(as_of) == month
    assert config.halving_score(month) == score

    # The displayed indicator must read the same cycle month and band.
    reading = compute_indicator(config.INDICATORS["halving_position"], {}, as_of)
    assert reading.value == month
    assert reading.score == score


# --- TC-5.05 ----------------------------------------------------------------


def test_tc_5_05_wgc_70_day_release_lag() -> None:
    observation = Observation(date(2026, 4, 1), 50.0)
    assert config.SERIES_BY_ID["WGC_CB_DEMAND"].release_lag_days == 70
    assert _usable([observation], date(2026, 5, 31), 70) == []
    assert _usable([observation], date(2026, 6, 10), 70) == [observation]
    assert _usable([observation], date(2026, 6, 30), 70) == [observation]


def test_tc_5_05_cape_month_end_plus_25_day_release_lag() -> None:
    # D-20 month-end mapping: 2026.04 becomes 2026-04-30, so 25 days later is
    # 2026-05-25 — not 2026-04-26 from a first-of-month reading.
    observation = Observation(date(2026, 4, 30), 30.0)
    assert config.SERIES_BY_ID["SHILLER_CAPE"].release_lag_days == 25
    assert _usable([observation], date(2026, 5, 24), 25) == []
    assert _usable([observation], date(2026, 5, 25), 25) == [observation]

    # The recorded excerpt exercises the same mapping on a real row.
    april = [item for item in parse_shiller_cape(CAPE_BODY) if item.date == date(2022, 4, 30)]
    assert len(april) == 1
    assert _usable(april, date(2022, 5, 25), 25) == april


# --- TC-5.06 ----------------------------------------------------------------


def test_tc_5_06_wgc_three_month_average_excludes_older_month() -> None:
    observations = [
        Observation(date(2025, 12, 1), 30.0),
        Observation(date(2026, 1, 1), 40.0),
        Observation(date(2026, 2, 1), 50.0),
        Observation(date(2026, 3, 1), 60.0),
    ]
    reading = compute_indicator(
        config.INDICATORS["central_bank_demand"],
        {"WGC_CB_DEMAND": observations},
        date(2026, 6, 30),
    )
    assert reading.value == pytest.approx(50.0)
    assert reading.observation_date == date(2026, 3, 1)


def test_tc_5_06_wgc_three_month_average_needs_three_usable_observations() -> None:
    spec = config.INDICATORS["central_bank_demand"]
    two = [
        Observation(date(2026, 2, 1), 40.0),
        Observation(date(2026, 3, 1), 50.0),
    ]
    reading = compute_indicator(spec, {"WGC_CB_DEMAND": two}, date(2026, 6, 30))
    assert reading.status == INDICATOR_MISSING
    assert reading.value is None

    three = [Observation(date(2026, 1, 1), 30.0), *two]
    reading = compute_indicator(spec, {"WGC_CB_DEMAND": three}, date(2026, 6, 30))
    assert reading.status == "ok"
    assert reading.value == pytest.approx(40.0)


def test_tc_5_06_funding_ninety_day_mean() -> None:
    observations = [
        Observation(date(2026, 5, 1), 0.01),
        Observation(date(2026, 5, 1), 0.01),
        Observation(date(2026, 5, 2), 0.02),
        Observation(date(2026, 5, 2), 0.02),
        Observation(date(2026, 5, 2), 0.02),
        Observation(date(2026, 5, 2), 0.10),
    ]
    reading = compute_indicator(
        config.INDICATORS["funding_rate"],
        {"BINANCE_FUNDING": observations},
        date(2026, 6, 30),
    )
    # Mean 0.03, not the sum 0.18 or the median 0.02.
    assert reading.value == pytest.approx(0.03)
    assert reading.score == -1


# --- TC-5.07 ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("series_id", "asset_id", "indicator_id"),
    [
        ("WGC_CB_DEMAND", "gold", "central_bank_demand"),
        ("SHILLER_CAPE", "sp500", "cape"),
        ("BINANCE_FUNDING", "bitcoin", "funding_rate"),
    ],
)
def test_tc_5_07_failed_source_falls_back_to_committed_and_run_exits_0(
    snapshot_dir: Path,
    run_cli: RunCli,
    series_id: str,
    asset_id: str,
    indicator_id: str,
) -> None:
    reports = _refresh_fragile(snapshot_dir, failure=series_id)
    failed = reports[series_id]
    assert failed.status == STALE
    assert failed.observation_date is not None
    assert failed.note_de == (
        f"Quelle seit {failed.observation_date.isoformat()} nicht aktualisiert"
    )
    for other_id, report in reports.items():
        if other_id != series_id:
            assert report.status == FRESH

    meta: Any = json.loads((snapshot_dir / "meta.json").read_text(encoding="utf-8"))
    assert meta["series"][series_id]["status"] == "stale"
    assert meta["series"][series_id]["note_de"] == failed.note_de

    code, out = run_cli(snapshot_dir, run_date=RUN_DATE.isoformat())
    assert code == 0
    indicator = _indicators(out, asset_id)[indicator_id]
    assert indicator["status"] == "ok"
    assert indicator["observation_date"] == failed.observation_date.isoformat()

    for other_id, (other_asset, other_indicator, fresh_date) in FRAGILE_INDICATORS.items():
        if other_id == series_id:
            continue
        fresh = _indicators(out, other_asset)[other_indicator]
        assert fresh["status"] == "ok"
        assert fresh["observation_date"] == fresh_date.isoformat()


@pytest.mark.parametrize(
    ("series_id", "asset_id", "indicator_id"),
    [
        ("WGC_CB_DEMAND", "gold", "central_bank_demand"),
        ("SHILLER_CAPE", "sp500", "cape"),
        ("BINANCE_FUNDING", "bitcoin", "funding_rate"),
    ],
)
def test_tc_5_07_failed_source_without_snapshot_is_unavailable(
    tmp_path: Path,
    run_cli: RunCli,
    series_id: str,
    asset_id: str,
    indicator_id: str,
) -> None:
    raw = tmp_path / "raw"
    shutil.copytree(CORE_DIR, raw)
    (raw / f"{series_id}.csv").unlink()

    reports = _refresh_fragile(raw, failure=series_id)
    assert reports[series_id].status == MISSING

    code, out = run_cli(raw, run_date=RUN_DATE.isoformat())
    assert code == 0
    indicators = _indicators(out, asset_id)
    assert indicators[indicator_id]["status"] == INDICATOR_MISSING
    assert indicators[indicator_id]["value"] is None
    assert indicators[indicator_id]["score"] is None

    asset = _asset(out, asset_id)
    assert asset["available_indicators"] == 2
    expected = sum(
        indicator["score"] * config.INDICATOR_WEIGHTS[indicator["id"]]
        for indicator in asset["indicators"]
        if indicator["status"] == "ok"
    )
    assert asset["combined_score"] == pytest.approx(expected, abs=1e-6)


# --- TC-5.08 ----------------------------------------------------------------


def test_tc_5_08_wgc_url_is_a_config_constant(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(
        config,
        "WGC_CHANGES_XLSX_URL",
        "https://example.test/Changes_changes.xlsx",
    )
    fetch_wgc_changes(transport=_binary_transport(body=WGC_BODY, calls=calls))

    assert calls == ["https://example.test/Changes_changes.xlsx"]
    assert config.WGC_LANDING_PAGE_URL == config.SERIES_BY_ID["WGC_CB_DEMAND"].url
    assert config.WGC_LANDING_PAGE_URL != config.WGC_CHANGES_XLSX_URL


def test_cape_url_is_a_config_constant(monkeypatch: pytest.MonkeyPatch) -> None:
    pinned = (
        "https://img1.wsimg.com/blobby/go/e5e77e0b-59d1-44d9-ab25-4763ac982e53/"
        "downloads/0d0587e6-7cac-4f90-aca1-314aab25f4ae/ie_data.xls"
    )
    assert config.SHILLER_CAPE_URL == pinned
    assert config.SERIES_BY_ID["SHILLER_CAPE"].url == pinned
    assert config.SHILLER_LANDING_PAGE_URL == "https://shillerdata.com/"
    assert config.SHILLER_LANDING_PAGE_URL != config.SHILLER_CAPE_URL

    calls: list[str] = []
    monkeypatch.setattr(
        config,
        "SHILLER_CAPE_URL",
        "https://example.test/ie_data.xls",
    )
    fetch_shiller_cape(transport=_binary_transport(body=CAPE_BODY, calls=calls))

    assert calls == ["https://example.test/ie_data.xls"]
