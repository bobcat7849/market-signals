"""Acceptance tests for ticket #4 (QA design TC-4.01..TC-4.12).

Every fetcher runs behind an injected fake transport; snapshot directories live
under ``tmp_path``. No test touches the network and none asserts the contents of
the shipped ``data/raw`` (DoR). Two halves of TC-4.06 stay non-automatable and
are named in comments: the CLI exit code for a missing key is wired with the
live CLI in #6, and the Actions-log hygiene half needs a real dispatch.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest

from market_signals import config
from market_signals.__main__ import _refresh_all
from market_signals.fetch_fred import (
    ConfigError,
    HttpResponse,
    SourceUnavailable,
    fetch_fred_series,
    parse_fred_observations,
)
from market_signals.fetch_prices import (
    FRESH,
    MISSING,
    STALE,
    FetchReport,
    PriceBar,
    StooqRequest,
    StooqResponse,
    StooqTransport,
    chart_history_url,
    fetch_chart_history,
    fetch_price_history,
    fetch_stooq_history,
    parse_chart_history,
    parse_stooq_challenge,
    refresh_snapshot,
    solve_stooq_pow,
    yfinance_loader,
)
from market_signals.indicators import MISSING as INDICATOR_MISSING
from market_signals.indicators import _usable
from market_signals.snapshot import Observation, read_datenstand

REPO_ROOT = Path(__file__).resolve().parents[1]
FRED_FIXTURE = REPO_ROOT / "tests" / "fixtures" / "fred" / "observations.json"
FRED_PAYLOAD = FRED_FIXTURE.read_text(encoding="utf-8")
SOURCES_DIR = REPO_ROOT / "tests" / "fixtures" / "sources"
CHART_DAILY_BODY = (SOURCES_DIR / "chart_gc_daily_2024.json").read_text(encoding="utf-8")
CHART_DOWNSAMPLED_BODY = (SOURCES_DIR / "chart_gc_downsampled.json").read_text(encoding="utf-8")
CHART_TRUNCATED_BODY = (SOURCES_DIR / "chart_gc_truncated.json").read_text(encoding="utf-8")
STOOQ_CHALLENGE_BODY = (SOURCES_DIR / "stooq_challenge.html").read_text(encoding="utf-8")
STOOQ_CSV_BODY = (SOURCES_DIR / "stooq_gold.csv").read_text(encoding="utf-8")
API_KEY = "test-fred-key-123"
STOOQ_KEY = "test-stooq-key-987"
RUN_DATE = date(2025, 6, 1)
BITCOIN_PRICE_ID = config.PRICE_BY_TICKER["BTC-USD"].id

RunCli = Callable[..., tuple[int, Path]]
Transport = Callable[[str, float], HttpResponse]
PriceLoader = Callable[..., Sequence[PriceBar]]


# --- helpers ----------------------------------------------------------------


def _query_series_id(url: str) -> str:
    return parse_qs(urlparse(url).query)["series_id"][0]


def _fred_transport(
    *,
    failures: Mapping[str, HttpResponse | BaseException] | None = None,
    calls: list[str] | None = None,
    payload: str = FRED_PAYLOAD,
) -> Transport:
    def transport(url: str, timeout: float) -> HttpResponse:
        if calls is not None:
            calls.append(url)
        failure = (failures or {}).get(_query_series_id(url))
        if isinstance(failure, HttpResponse):
            return failure
        if isinstance(failure, BaseException):
            raise failure
        return HttpResponse(200, payload)

    return transport


def _price_bars() -> list[PriceBar]:
    return [
        PriceBar(date(2025, 5, 29), 200.0, 210.0, 190.0, 205.0),
        PriceBar(date(2025, 5, 28), 190.0, 200.0, 180.0, 195.0),
    ]


def _price_loader(
    *,
    calls: list[tuple[str, bool]] | None = None,
    failures: frozenset[str] = frozenset(),
) -> PriceLoader:
    def loader(ticker: str, *, auto_adjust: bool) -> Sequence[PriceBar]:
        if calls is not None:
            calls.append((ticker, auto_adjust))
        if ticker in failures:
            raise RuntimeError(f"{ticker} unavailable")
        return _price_bars()

    return loader


def _blocked_chart(url: str, timeout: float) -> HttpResponse:
    """Default chart fake: the primary rung fails so the older tests keep their rung."""

    raise SourceUnavailable("HTTP 429")


def _chart_transport(
    *,
    body: str = CHART_DAILY_BODY,
    status: int = 200,
    calls: list[str] | None = None,
) -> Transport:
    def transport(url: str, timeout: float) -> HttpResponse:
        if calls is not None:
            calls.append(url)
        return HttpResponse(status, body if status == 200 else "Too Many Requests")

    return transport


def _forbidden_stooq(request: StooqRequest, timeout: float) -> StooqResponse:
    raise AssertionError("the Stooq rung must not run without a key")


def _coingecko_transport(
    calls: list[str],
    *,
    status: int = 200,
    body: str = '{"bitcoin":{"usd":90000}}',
) -> Transport:
    def transport(url: str, timeout: float) -> HttpResponse:
        calls.append(url)
        return HttpResponse(status, body)

    return transport


def _refresh(
    snapshot_dir: Path,
    *,
    fred_transport: Transport,
    price_loader: PriceLoader | None = None,
    chart_transport: Transport | None = None,
    stooq_transport: StooqTransport | None = None,
    coingecko_transport: Transport | None = None,
    environ: Mapping[str, str] | None = None,
    run_date: date = RUN_DATE,
) -> FetchReport:
    return refresh_snapshot(
        snapshot_dir,
        run_date=run_date,
        environ={"FRED_API_KEY": API_KEY} if environ is None else environ,
        fred_transport=fred_transport,
        chart_transport=_blocked_chart if chart_transport is None else chart_transport,
        stooq_transport=_forbidden_stooq if stooq_transport is None else stooq_transport,
        price_loader=_price_loader() if price_loader is None else price_loader,
        coingecko_transport=(
            _coingecko_transport([]) if coingecko_transport is None else coingecko_transport
        ),
    )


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


def _install_live_refreshes(
    monkeypatch: pytest.MonkeyPatch,
    *,
    snapshot_refresh: Callable[..., None] | None = None,
) -> None:
    """Replace every live refresh with a fake; the stamp test drives only D-28."""

    def no_op(directory: Path, *, run_date: date) -> None:
        return None

    monkeypatch.setattr(
        "market_signals.__main__.refresh_snapshot",
        snapshot_refresh or no_op,
    )
    for name in ("refresh_wgc", "refresh_cape", "refresh_binance"):
        monkeypatch.setattr(f"market_signals.__main__.{name}", no_op)


# --- TC-4.01 ----------------------------------------------------------------


def test_tc_4_01_fred_payload_normalizes_to_sorted_float_frame() -> None:
    expected = [
        Observation(date(2024, 11, 30), 0.10),
        Observation(date(2024, 12, 31), 0.25),
        Observation(date(2025, 2, 28), 0.50),
        Observation(date(2025, 3, 31), 0.75),
    ]
    # The hand-checked fixture lists dates descending and contains one "." row;
    # the frame is sorted ascending with only real observations (D-19).
    for series_id in config.FRED_SERIES_IDS:
        assert parse_fred_observations(FRED_PAYLOAD, series_id) == expected

    calls: list[str] = []
    frame = fetch_fred_series("DFII10", API_KEY, transport=_fred_transport(calls=calls))
    assert frame == expected
    assert len(calls) == 1
    query = parse_qs(urlparse(calls[0]).query)
    assert query["series_id"] == ["DFII10"]
    assert query["file_type"] == ["json"]
    assert query["api_key"] == [API_KEY]


# --- TC-4.02 ----------------------------------------------------------------


@pytest.mark.parametrize(
    "failure",
    [HttpResponse(500, ""), TimeoutError("timed out")],
    ids=["http-500", "timeout"],
)
def test_tc_4_02_outage_reuses_committed_series_and_run_exits_0(
    tmp_path: Path,
    run_cli: RunCli,
    failure: HttpResponse | BaseException,
) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    committed = "date,value\n2024-12-31,0.5\n"
    csv_path = raw / "DFII10.csv"
    csv_path.write_text(committed, encoding="utf-8")

    report = _refresh(raw, fred_transport=_fred_transport(failures={"DFII10": failure}))
    stale = report.get("DFII10")
    assert stale.status == STALE
    assert stale.observation_date == date(2024, 12, 31)
    assert stale.note_de == "Quelle seit 2024-12-31 nicht aktualisiert"
    assert csv_path.read_text(encoding="utf-8") == committed

    meta: Any = json.loads((raw / "meta.json").read_text(encoding="utf-8"))
    assert meta["series"]["DFII10"]["status"] == "stale"

    code, out = run_cli(raw, run_date="2025-06-01")
    assert code == 0
    real_yield = _indicators(out, "gold")["real_yield"]
    assert real_yield["observation_date"] == "2024-12-31"
    assert real_yield["status"] == "ok"
    assert "2024-12-31" in (out / "index.html").read_text(encoding="utf-8")


# --- TC-4.03 ----------------------------------------------------------------


def test_tc_4_03_missing_source_is_unavailable_and_excluded(
    tmp_path: Path,
    run_cli: RunCli,
) -> None:
    raw = tmp_path / "raw"
    report = _refresh(
        raw,
        fred_transport=_fred_transport(failures={"DFII10": TimeoutError("down")}),
    )
    assert report.get("DFII10").status == MISSING
    assert not (raw / "DFII10.csv").exists()

    code, out = run_cli(raw, run_date="2025-06-01")
    assert code == 0
    indicators = _indicators(out, "gold")
    assert indicators["real_yield"]["status"] == INDICATOR_MISSING
    assert indicators["real_yield"]["value"] is None
    assert indicators["real_yield"]["score"] is None
    assert indicators["dollar_index"]["status"] == "ok"

    gold = _asset(out, "gold")
    assert gold["available_indicators"] == 1
    # D-24: the two missing indicators' weights idle; the sum is not renormalized.
    expected = indicators["dollar_index"]["score"] / 3.0
    assert gold["combined_score"] == pytest.approx(expected, abs=1e-6)
    index_html = (out / "index.html").read_text(encoding="utf-8")
    assert "nicht verfügbar" in index_html
    assert "1 von 3 Indikatoren" in index_html


# --- TC-4.04 ----------------------------------------------------------------


def test_tc_4_04_total_blackout_exits_1_without_site(
    tmp_path: Path,
    run_cli: RunCli,
) -> None:
    raw = tmp_path / "raw"
    failing_fred = _fred_transport(
        failures={series_id: TimeoutError("down") for series_id in config.FRED_SERIES_IDS}
    )

    def failing_prices(ticker: str, *, auto_adjust: bool) -> Sequence[PriceBar]:
        raise RuntimeError(f"{ticker} down")

    coingecko_calls: list[str] = []
    report = _refresh(
        raw,
        fred_transport=failing_fred,
        price_loader=failing_prices,
        coingecko_transport=_coingecko_transport(coingecko_calls, status=503, body=""),
    )
    assert report.all_missing
    assert coingecko_calls

    code, out = run_cli(raw, run_date="2012-01-01")
    # Before the first halving constant the computed halving indicator is also
    # unavailable, so every Asset really has zero usable indicators (design §8 step 4).
    assert code == 1
    assert not out.exists()


# --- TC-4.05 ----------------------------------------------------------------


def test_tc_4_05_one_request_per_fred_series(tmp_path: Path) -> None:
    calls: list[str] = []
    _refresh(tmp_path / "raw", fred_transport=_fred_transport(calls=calls))

    assert len(calls) == 6
    series_ids = [_query_series_id(url) for url in calls]
    assert series_ids == list(config.FRED_SERIES_IDS)
    assert len(set(series_ids)) == 6


# --- TC-4.06 ----------------------------------------------------------------


def test_tc_4_06_key_is_sent_and_never_logged(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("DEBUG")
    calls: list[str] = []
    _refresh(tmp_path / "raw", fred_transport=_fred_transport(calls=calls))

    assert calls
    assert all(f"api_key={API_KEY}" in url for url in calls)
    captured = capsys.readouterr()
    assert API_KEY not in captured.out + captured.err
    assert API_KEY not in caplog.text
    # The Actions-log half of this criterion is verified on the first dispatch (#6).


def test_tc_4_06_missing_key_is_hard_config_error_before_fetch(tmp_path: Path) -> None:
    calls: list[str] = []
    raw = tmp_path / "raw"
    with pytest.raises(ConfigError) as error:
        _refresh(raw, fred_transport=_fred_transport(calls=calls), environ={})

    assert config.FRED_API_KEY_ENV in str(error.value)
    assert calls == []
    assert not raw.exists()
    # The non-zero CLI exit is wired with the live CLI in #6; the ladder must
    # never swallow this error into the stale fallback (D-02).


# --- TC-4.07 ----------------------------------------------------------------


def test_tc_4_07_same_fetch_is_byte_identical(tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    for directory in (first, second):
        _refresh(
            directory,
            fred_transport=_fred_transport(failures={"DTWEXBGS": HttpResponse(500, "")}),
        )

    names = sorted(path.name for path in first.iterdir())
    assert names == sorted(path.name for path in second.iterdir())
    for name in names:
        assert (first / name).read_bytes() == (second / name).read_bytes()


# --- TC-4.08 ----------------------------------------------------------------


def test_tc_4_08_buffett_ratio_harmonizes_millions_and_billions() -> None:
    assert config.buffett_ratio(500_000, 25_000) == pytest.approx(2.0)
    assert config.buffett_ratio(500_000, 25_000) * 100 == pytest.approx(200.0)
    # Mismatched reading: forgetting the million/billion conversion yields 2000.
    assert config.buffett_ratio(500_000_000, 25_000) == pytest.approx(2000.0)
    with pytest.raises(ValueError):
        config.buffett_ratio(1.0, 0.0)


# --- TC-4.09 ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("series_id", "lag"),
    [
        ("DFII10", 2),
        ("DTWEXBGS", 2),
        ("T10Y3M", 2),
        ("M2SL", 30),
        ("GDP", 35),
        ("NCBEILQ027S", 75),
    ],
)
def test_tc_4_09_series_release_lag_boundary(series_id: str, lag: int) -> None:
    assert config.SERIES_BY_ID[series_id].release_lag_days == lag
    as_of = date(2026, 6, 1)
    inside = Observation(as_of - timedelta(days=lag), 1.0)
    outside = Observation(as_of - timedelta(days=lag - 1), 2.0)
    assert _usable([outside, inside], as_of, lag) == [inside]


@pytest.mark.parametrize("ticker", ["GC=F", "BTC-USD", "^GSPC"])
def test_tc_4_09_price_release_lag_boundary(ticker: str) -> None:
    price = config.PRICE_BY_TICKER[ticker]
    assert price.release_lag_days == config.PRICE_RELEASE_LAG_DAYS == 2
    as_of = date(2026, 6, 1)
    inside = Observation(as_of - timedelta(days=2), 1.0)
    outside = Observation(as_of - timedelta(days=1), 2.0)
    assert _usable([outside, inside], as_of, price.release_lag_days) == [inside]


# --- TC-4.10 ----------------------------------------------------------------


def test_tc_4_10_yfinance_close_normalization_and_pinned_version() -> None:
    calls: list[tuple[str, bool]] = []

    def loader(ticker: str, *, auto_adjust: bool) -> Sequence[PriceBar]:
        calls.append((ticker, auto_adjust))
        return _price_bars()

    observations = fetch_price_history("GC=F", loader=loader)
    assert [(item.date.isoformat(), item.value) for item in observations] == [
        ("2025-05-28", 195.0),
        ("2025-05-29", 205.0),
    ]
    assert calls == [("GC=F", False)]

    requirements = (REPO_ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert re.search(r"^yfinance==\d+\.\d+\.\d+$", requirements, re.MULTILINE)


# --- TC-4.11 ----------------------------------------------------------------


def test_tc_4_11_coingecko_fallback_writes_bitcoin_spot(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    coingecko_calls: list[str] = []
    report = _refresh(
        raw,
        fred_transport=_fred_transport(),
        price_loader=_price_loader(failures=frozenset({"BTC-USD"})),
        coingecko_transport=_coingecko_transport(coingecko_calls),
    )

    assert len(coingecko_calls) == 1
    assert coingecko_calls[0] == config.COINGECKO_SPOT_URL
    rows = (raw / f"{BITCOIN_PRICE_ID}.csv").read_text(encoding="utf-8").splitlines()
    assert rows == ["date,value", "2025-06-01,90000"]
    meta: Any = json.loads((raw / "meta.json").read_text(encoding="utf-8"))
    assert meta["series"][BITCOIN_PRICE_ID]["source"] == "CoinGecko"
    assert meta["series"][BITCOIN_PRICE_ID]["url"] == config.COINGECKO_SPOT_URL
    assert report.get(BITCOIN_PRICE_ID).status == FRESH


def test_tc_4_11_coingecko_not_called_when_yfinance_succeeds(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    coingecko_calls: list[str] = []

    def forbidden(url: str, timeout: float) -> HttpResponse:
        coingecko_calls.append(url)
        raise AssertionError("CoinGecko must stay a fallback only")

    _refresh(
        raw,
        fred_transport=_fred_transport(),
        coingecko_transport=forbidden,
    )

    assert coingecko_calls == []
    meta: Any = json.loads((raw / "meta.json").read_text(encoding="utf-8"))
    assert meta["series"][BITCOIN_PRICE_ID]["source"] == "yfinance"


@pytest.mark.parametrize("seeded", [False, True], ids=["no-snapshot", "stale-snapshot"])
def test_tc_4_11_both_fallbacks_fail_follows_ladder(
    tmp_path: Path,
    run_cli: RunCli,
    seeded: bool,
) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    if seeded:
        (raw / f"{BITCOIN_PRICE_ID}.csv").write_text(
            "date,value\n2025-05-01,80000\n", encoding="utf-8"
        )

    report = _refresh(
        raw,
        fred_transport=_fred_transport(),
        price_loader=_price_loader(failures=frozenset({"BTC-USD"})),
        coingecko_transport=_coingecko_transport([], status=503, body=""),
    )

    bitcoin = report.get(BITCOIN_PRICE_ID)
    if seeded:
        assert bitcoin.status == STALE
        assert bitcoin.observation_date == date(2025, 5, 1)
        assert bitcoin.note_de == "Quelle seit 2025-05-01 nicht aktualisiert"
        assert (raw / f"{BITCOIN_PRICE_ID}.csv").read_text(encoding="utf-8") == (
            "date,value\n2025-05-01,80000\n"
        )
        meta: Any = json.loads((raw / "meta.json").read_text(encoding="utf-8"))
        # The entry describes committed data, so it names the snapshot rung —
        # not the chart-API rung whose fetch failed.
        assert meta["series"][BITCOIN_PRICE_ID]["source"] == config.SNAPSHOT_SOURCE
    else:
        assert bitcoin.status == MISSING
        assert not (raw / f"{BITCOIN_PRICE_ID}.csv").exists()

    code, _ = run_cli(raw, run_date="2025-06-01")
    assert code == 0


@pytest.mark.parametrize(
    ("ticker", "price_id"),
    [
        ("GC=F", config.PRICE_BY_TICKER["GC=F"].id),
        ("^GSPC", config.PRICE_BY_TICKER["^GSPC"].id),
    ],
)
@pytest.mark.parametrize("seeded", [False, True], ids=["no-snapshot", "stale-snapshot"])
def test_tc_4_11_gold_and_sp500_outage_never_uses_coingecko(
    tmp_path: Path,
    ticker: str,
    price_id: str,
    seeded: bool,
) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    committed = "date,value\n2025-05-01,123.0\n"
    if seeded:
        (raw / f"{price_id}.csv").write_text(committed, encoding="utf-8")

    coingecko_calls: list[str] = []
    report = _refresh(
        raw,
        fred_transport=_fred_transport(),
        price_loader=_price_loader(failures=frozenset({ticker})),
        coingecko_transport=_coingecko_transport(coingecko_calls),
    )

    # A-5: CoinGecko is the bitcoin spot fallback only, so a gold or S&P outage
    # never reaches it and never writes a bitcoin value into that price series.
    assert coingecko_calls == []
    price_report = report.get(price_id)
    if seeded:
        assert price_report.status == STALE
        assert (raw / f"{price_id}.csv").read_text(encoding="utf-8") == committed
        meta: Any = json.loads((raw / "meta.json").read_text(encoding="utf-8"))
        assert meta["series"][price_id]["source"] == config.SNAPSHOT_SOURCE
    else:
        assert price_report.status == MISSING
        assert not (raw / f"{price_id}.csv").exists()


# --- TC-4.12 ----------------------------------------------------------------


def test_tc_4_12_snapshot_shape_and_meta(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    # The FRED payload ends 2025-03-31, so a 2025-04-01 Datenstand is the
    # fresh-fetch case under the D-22 max-age gate (daily bound is 12 days).
    _refresh(raw, fred_transport=_fred_transport(), run_date=date(2025, 4, 1))

    expected_files = sorted(
        [f"{series_id}.csv" for series_id in config.FRED_SERIES_IDS]
        + [f"{price.id}.csv" for price in config.PRICE_SERIES]
        + ["meta.json"]
    )
    assert sorted(path.name for path in raw.iterdir()) == expected_files

    meta: Any = json.loads((raw / "meta.json").read_text(encoding="utf-8"))
    expected_ids = set(config.FRED_SERIES_IDS) | {price.id for price in config.PRICE_SERIES}
    assert set(meta["series"]) == expected_ids

    fred_entry = meta["series"]["DFII10"]
    assert fred_entry["source"] == "FRED"
    assert fred_entry["url"] == config.SERIES_BY_ID["DFII10"].url
    assert fred_entry["status"] == FRESH
    assert fred_entry["rows"] == 4
    assert fred_entry["observation_date"] == "2025-03-31"

    price_entry = meta["series"][BITCOIN_PRICE_ID]
    assert price_entry["source"] == "yfinance"
    assert price_entry["rows"] == 2

    csv_text = (raw / "DFII10.csv").read_text(encoding="utf-8")
    assert csv_text.splitlines() == [
        "date,value",
        "2024-11-30,0.1",
        "2024-12-31,0.25",
        "2025-02-28,0.5",
        "2025-03-31,0.75",
    ]


# --- Ticket #21 (D-28, FR-002): the Datenstand stamp in meta.json -----------


def test_tc_4_13_live_refresh_stamps_run_date_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = tmp_path / "raw"

    def refresh_fred_and_prices(directory: Path, *, run_date: date) -> None:
        _refresh(directory, fred_transport=_fred_transport(), run_date=run_date)

    _install_live_refreshes(monkeypatch, snapshot_refresh=refresh_fred_and_prices)

    assert _refresh_all(raw, RUN_DATE) is None

    text = (raw / config.SNAPSHOT_META_FILE).read_text(encoding="utf-8")
    meta: Any = json.loads(text)
    assert meta["run_date"] == RUN_DATE.isoformat()
    assert meta["run_date"] == "2025-06-01"
    # Extends TC-4.12's meta shape pin: the stamp is the only addition, top-level.
    assert set(meta) == {"schema", "description", "series", "run_date"}
    assert text.count('"run_date"') == 1
    assert all("run_date" not in entry for entry in meta["series"].values())


def test_tc_4_14_pipeline_reads_stamp_before_overwriting(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    committed = {"schema": 1, "series": {}, "run_date": "2026-11-01"}
    (raw / config.SNAPSHOT_META_FILE).write_text(
        json.dumps(committed, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )
    _install_live_refreshes(monkeypatch)

    previous = _refresh_all(raw, date(2026, 12, 1))

    # The discriminator: the pipeline saw the committed stamp, while the file
    # afterwards carries the refresh's own run date.
    assert previous == date(2026, 11, 1)
    meta: Any = json.loads((raw / config.SNAPSHOT_META_FILE).read_text(encoding="utf-8"))
    assert meta["run_date"] == "2026-12-01"


def test_tc_4_15_from_snapshot_reads_its_stamp(
    snapshot_dir: Path,
    run_cli: RunCli,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    meta_path = snapshot_dir / config.SNAPSHOT_META_FILE
    document: Any = json.loads(meta_path.read_text(encoding="utf-8"))
    document["run_date"] = "2026-11-01"
    meta_path.write_text(json.dumps(document, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    committed = meta_path.read_bytes()

    seen: list[date | None] = []
    original = read_datenstand

    def spy(directory: Path) -> date | None:
        value = original(directory)
        seen.append(value)
        return value

    monkeypatch.setattr("market_signals.__main__.read_datenstand", spy)

    assert read_datenstand(snapshot_dir) == date(2026, 11, 1)
    code, _ = run_cli(snapshot_dir)
    assert code == 0
    assert seen == [date(2026, 11, 1)]
    # An offline run reads the stamp; it never overwrites the given snapshot.
    assert meta_path.read_bytes() == committed


def test_tc_4_16_snapshot_without_stamp_has_no_previous(
    snapshot_dir: Path,
    run_cli: RunCli,
) -> None:
    meta_path = snapshot_dir / config.SNAPSHOT_META_FILE
    committed = meta_path.read_bytes()
    assert "run_date" not in json.loads(committed)

    assert read_datenstand(snapshot_dir) is None
    code, out = run_cli(snapshot_dir)
    assert code == 0
    assert (out / "index.html").is_file()
    # Old snapshots stay valid: no stamp is invented and the file is untouched.
    assert meta_path.read_bytes() == committed


# --- Ticket #8 (D-21 v2): chart API primary, keyed Stooq, yfinance max -------
# Captured payloads drive the parser and the density guard behind fake
# transports; no test touches the network (design §12).


def test_chart_parse_sorts_dates_and_skips_null_closes() -> None:
    observations = parse_chart_history(CHART_DAILY_BODY, "GC=F")
    assert observations == sorted(observations, key=lambda item: item.date)
    assert len(observations) == 252
    assert observations[0].date == date(2024, 1, 2)
    assert observations[-1].date == date(2024, 12, 31)

    payload = json.dumps(
        {
            "chart": {
                "result": [
                    {
                        "timestamp": [1704326400, 1704240000, 1704153600],
                        "indicators": {"quote": [{"close": [12.25, None, 10.5]}]},
                    }
                ],
                "error": None,
            }
        }
    )
    assert parse_chart_history(payload, "GC=F") == [
        Observation(date(2024, 1, 2), 10.5),
        Observation(date(2024, 1, 4), 12.25),
    ]


def test_chart_full_daily_payload_passes_density_guard() -> None:
    observations = fetch_chart_history(
        "GC=F",
        period1=date(2024, 1, 1),
        period2=date(2025, 1, 1),
        transport=_chart_transport(),
    )
    assert len(observations) == 252


@pytest.mark.parametrize(
    "body",
    [CHART_DOWNSAMPLED_BODY, CHART_TRUNCATED_BODY],
    ids=["downsampled", "truncated"],
)
def test_chart_density_guard_fails_downsampled_or_truncated(body: str) -> None:
    with pytest.raises(SourceUnavailable) as error:
        fetch_chart_history(
            "GC=F",
            period1=date(2024, 1, 1),
            period2=date(2025, 1, 1),
            transport=_chart_transport(body=body),
        )
    assert "GC=F" in str(error.value)


def test_chart_429_is_named_and_falls_through_to_yfinance(tmp_path: Path) -> None:
    with pytest.raises(SourceUnavailable) as error:
        fetch_chart_history(
            "^GSPC",
            period1=date(2024, 1, 1),
            period2=date(2025, 1, 1),
            transport=_chart_transport(status=429),
        )
    assert "429" in str(error.value)
    assert "^GSPC" in str(error.value)

    report = _refresh(
        tmp_path / "raw",
        fred_transport=_fred_transport(),
        chart_transport=_chart_transport(status=429),
    )
    assert report.get(config.PRICE_BY_TICKER["^GSPC"].id).status == FRESH


def test_chart_200_html_body_fails_the_rung() -> None:
    with pytest.raises(SourceUnavailable) as error:
        fetch_chart_history(
            "GC=F",
            period1=date(2024, 1, 1),
            period2=date(2025, 1, 1),
            transport=_chart_transport(body="<html><body>blocked</body></html>"),
        )
    assert "GC=F" in str(error.value)
    assert str(error.value).startswith("Yahoo chart GC=F:")


def test_stooq_keyed_round_trip_solves_challenge() -> None:
    calls: list[StooqRequest] = []
    challenge, difficulty = parse_stooq_challenge(STOOQ_CHALLENGE_BODY) or ("", 0)
    assert challenge and difficulty == 1

    def transport(request: StooqRequest, timeout: float) -> StooqResponse:
        calls.append(request)
        if request.method == "POST":
            return StooqResponse(200, "ok", "auth=token")
        if request.cookie is None:
            return StooqResponse(200, STOOQ_CHALLENGE_BODY)
        return StooqResponse(200, STOOQ_CSV_BODY)

    observations = fetch_stooq_history("xauusd", STOOQ_KEY, transport=transport)

    assert [(item.date.isoformat(), item.value) for item in observations] == [
        ("2024-12-30", 2615.0),
        ("2024-12-31", 2620.0),
        ("2025-01-02", 2628.0),
    ]
    assert [request.method for request in calls] == ["GET", "POST", "GET"]
    assert calls[0].url == calls[2].url
    assert f"apikey={STOOQ_KEY}" in calls[0].url
    assert calls[1].url == "https://stooq.com/__verify"
    form = parse_qs(calls[1].body or "")
    assert form["c"] == [challenge]
    nonce = int(form["n"][0])
    assert hashlib.sha256(f"{challenge}{nonce}".encode()).hexdigest().startswith("0")
    assert calls[2].cookie == "auth=token"


def test_solve_stooq_pow_matches_the_challenge() -> None:
    challenge, difficulty = parse_stooq_challenge(STOOQ_CHALLENGE_BODY) or ("", 0)
    nonce = solve_stooq_pow(challenge, difficulty)
    digest = hashlib.sha256(f"{challenge}{nonce}".encode()).hexdigest()
    assert digest.startswith("0" * difficulty)


def test_stooq_missing_key_skips_rung_with_named_note(tmp_path: Path) -> None:
    stooq_calls: list[StooqRequest] = []

    def transport(request: StooqRequest, timeout: float) -> StooqResponse:
        stooq_calls.append(request)
        raise AssertionError("no Stooq request without a key")

    report = _refresh(
        tmp_path / "raw",
        fred_transport=_fred_transport(),
        chart_transport=_chart_transport(status=429),
        stooq_transport=transport,
        price_loader=_price_loader(failures=frozenset({"GC=F"})),
        coingecko_transport=_coingecko_transport([], status=503, body=""),
        environ={"FRED_API_KEY": API_KEY},
    )

    gold = report.get(config.PRICE_BY_TICKER["GC=F"].id)
    assert gold.status == MISSING
    assert gold.note_de is not None
    assert config.STOOQ_API_KEY_ENV in gold.note_de
    assert stooq_calls == []


def test_stooq_key_is_sent_and_never_logged(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("DEBUG")
    calls: list[StooqRequest] = []

    def transport(request: StooqRequest, timeout: float) -> StooqResponse:
        calls.append(request)
        return StooqResponse(200, STOOQ_CSV_BODY)

    raw = tmp_path / "raw"
    _refresh(
        raw,
        fred_transport=_fred_transport(),
        chart_transport=_chart_transport(status=429),
        stooq_transport=transport,
        environ={"FRED_API_KEY": API_KEY, "STOOQ_API_KEY": STOOQ_KEY},
        run_date=date(2025, 1, 2),
    )

    assert len(calls) == len(config.PRICE_SERIES)
    assert all(f"apikey={STOOQ_KEY}" in request.url for request in calls)
    captured = capsys.readouterr()
    assert STOOQ_KEY not in captured.out + captured.err
    assert STOOQ_KEY not in caplog.text
    assert STOOQ_KEY not in (raw / "meta.json").read_text(encoding="utf-8")
    meta: Any = json.loads((raw / "meta.json").read_text(encoding="utf-8"))
    gold_entry = meta["series"][config.PRICE_BY_TICKER["GC=F"].id]
    assert gold_entry["source"] == config.PRICE_SOURCE_STOOQ
    assert "s=xauusd" in gold_entry["url"]
    assert "apikey" not in gold_entry["url"]


def test_price_ladder_ordering_chart_stooq_yfinance_coingecko(tmp_path: Path) -> None:
    order: list[str] = []

    def chart(url: str, timeout: float) -> HttpResponse:
        order.append("chart")
        raise SourceUnavailable("HTTP 429")

    def stooq(request: StooqRequest, timeout: float) -> StooqResponse:
        order.append("stooq")
        return StooqResponse(503, "")

    def loader(ticker: str, *, auto_adjust: bool) -> Sequence[PriceBar]:
        order.append("yfinance")
        raise RuntimeError(f"{ticker} down")

    def coingecko(url: str, timeout: float) -> HttpResponse:
        order.append("coingecko")
        return HttpResponse(200, '{"bitcoin":{"usd":90000}}')

    report = _refresh(
        tmp_path / "raw",
        fred_transport=_fred_transport(),
        chart_transport=chart,
        stooq_transport=stooq,
        price_loader=loader,
        coingecko_transport=coingecko,
        environ={"FRED_API_KEY": API_KEY, "STOOQ_API_KEY": STOOQ_KEY},
    )

    # PRICE_SERIES order is gold, bitcoin, S&P 500; only bitcoin reaches the
    # CoinGecko spot rung (A-5).
    assert order == [
        "chart",
        "stooq",
        "yfinance",
        "chart",
        "stooq",
        "yfinance",
        "coingecko",
        "chart",
        "stooq",
        "yfinance",
    ]
    assert report.get(config.PRICE_BY_TICKER["GC=F"].id).status == MISSING
    assert report.get(config.PRICE_BY_TICKER["^GSPC"].id).status == MISSING
    bitcoin = report.get(BITCOIN_PRICE_ID)
    assert bitcoin.status == FRESH
    rows = (tmp_path / "raw" / f"{BITCOIN_PRICE_ID}.csv").read_text(encoding="utf-8")
    assert rows.splitlines()[-1] == f"{RUN_DATE.isoformat()},90000"


def test_price_request_budget_all_rungs_fail(tmp_path: Path) -> None:
    chart_calls: list[str] = []
    stooq_calls: list[StooqRequest] = []
    loader_calls: list[tuple[str, bool]] = []
    coingecko_calls: list[str] = []

    def chart(url: str, timeout: float) -> HttpResponse:
        chart_calls.append(url)
        raise SourceUnavailable("HTTP 429")

    def stooq(request: StooqRequest, timeout: float) -> StooqResponse:
        stooq_calls.append(request)
        if request.method == "POST":
            return StooqResponse(200, "ok", "auth=token")
        if request.cookie is None:
            return StooqResponse(200, STOOQ_CHALLENGE_BODY)
        return StooqResponse(503, "")

    report = _refresh(
        tmp_path / "raw",
        fred_transport=_fred_transport(),
        chart_transport=chart,
        stooq_transport=stooq,
        price_loader=_price_loader(
            calls=loader_calls, failures=frozenset({"GC=F", "BTC-USD", "^GSPC"})
        ),
        coingecko_transport=_coingecko_transport(coingecko_calls, status=503, body=""),
        environ={"FRED_API_KEY": API_KEY, "STOOQ_API_KEY": STOOQ_KEY},
    )

    price_ids = [price.id for price in config.PRICE_SERIES]
    assert all(report.get(price_id).status == MISSING for price_id in price_ids)
    assert len(chart_calls) == 3
    assert len(stooq_calls) == 9
    assert len(loader_calls) == 3
    assert len(coingecko_calls) == 1


def test_yfinance_loader_requests_max_history(monkeypatch: pytest.MonkeyPatch) -> None:
    recorded: dict[str, Any] = {}

    class Frame:
        def iterrows(self) -> Any:
            return iter(())

    class FakeYfinance:
        def download(self, ticker: str, **kwargs: Any) -> Frame:
            recorded.update(ticker=ticker, **kwargs)
            return Frame()

    monkeypatch.setitem(sys.modules, "yfinance", FakeYfinance())

    assert list(yfinance_loader("GC=F", auto_adjust=False)) == []
    assert recorded["ticker"] == "GC=F"
    assert recorded["period"] == "max"
    assert recorded["auto_adjust"] is False


def test_snapshot_records_chart_rung_with_its_url(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    short_spans = tuple(
        replace(price, chart_period1=date(2024, 1, 1)) for price in config.PRICE_SERIES
    )
    monkeypatch.setattr(config, "PRICE_SERIES", short_spans)
    calls: list[str] = []
    run_date = date(2025, 1, 2)

    raw = tmp_path / "raw"
    _refresh(
        raw,
        fred_transport=_fred_transport(),
        chart_transport=_chart_transport(calls=calls),
        run_date=run_date,
    )

    assert len(calls) == len(short_spans)
    meta: Any = json.loads((raw / "meta.json").read_text(encoding="utf-8"))
    for price in short_spans:
        entry = meta["series"][price.id]
        assert entry["source"] == config.PRICE_SOURCE_CHART
        assert entry["url"] == chart_history_url(price.ticker, date(2024, 1, 1), run_date)
        assert entry["status"] == FRESH
        assert entry["rows"] == 252
