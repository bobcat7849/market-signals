"""Acceptance tests for ticket #4 (QA design TC-4.01..TC-4.12).

Every fetcher runs behind an injected fake transport; snapshot directories live
under ``tmp_path``. No test touches the network and none asserts the contents of
the shipped ``data/raw`` (DoR). Two halves of TC-4.06 stay non-automatable and
are named in comments: the CLI exit code for a missing key is wired with the
live CLI in #6, and the Actions-log hygiene half needs a real dispatch.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest

from market_signals import config
from market_signals.fetch_fred import (
    ConfigError,
    HttpResponse,
    fetch_fred_series,
    parse_fred_observations,
)
from market_signals.fetch_prices import (
    FRESH,
    MISSING,
    STALE,
    FetchReport,
    PriceBar,
    fetch_price_history,
    refresh_snapshot,
)
from market_signals.indicators import MISSING as INDICATOR_MISSING
from market_signals.indicators import _usable
from market_signals.snapshot import Observation

REPO_ROOT = Path(__file__).resolve().parents[1]
FRED_FIXTURE = REPO_ROOT / "tests" / "fixtures" / "fred" / "observations.json"
FRED_PAYLOAD = FRED_FIXTURE.read_text(encoding="utf-8")
API_KEY = "test-fred-key-123"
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
    coingecko_transport: Transport | None = None,
    environ: Mapping[str, str] | None = None,
    run_date: date = RUN_DATE,
) -> FetchReport:
    return refresh_snapshot(
        snapshot_dir,
        run_date=run_date,
        environ={"FRED_API_KEY": API_KEY} if environ is None else environ,
        fred_transport=fred_transport,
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
    assert gold["combined_score"] == indicators["dollar_index"]["score"]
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
    else:
        assert price_report.status == MISSING
        assert not (raw / f"{price_id}.csv").exists()


# --- TC-4.12 ----------------------------------------------------------------


def test_tc_4_12_snapshot_shape_and_meta(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    _refresh(raw, fred_transport=_fred_transport())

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
