"""Acceptance tests for ticket #2 (QA design TC-2.01..TC-2.13).

Every test drives the offline entry point or a pure scoring unit with a
synthetic snapshot copied into ``tmp_path``. Nothing asserts the contents of
the shipped ``data/raw`` snapshot (DoR: no shipped-data assertions).
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from collections.abc import Callable
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

from market_signals import __main__ as cli
from market_signals import config
from market_signals.backtest import month_ends
from market_signals.indicators import (
    MISSING,
    OK,
    IndicatorReading,
    compute_indicator,
    score_from_bands,
)
from market_signals.score import asset_outlook, horizon_outlook
from market_signals.snapshot import Observation, load_snapshot

RunCli = Callable[..., tuple[int, Path]]

BACKTEST_FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "backtest"


def _asset_section(html: str, asset_id: str) -> str:
    match = re.search(rf'<section class="asset" id="{asset_id}">.*?</section>', html, re.DOTALL)
    assert match is not None, asset_id
    return match.group(0)


def _band_rows(asset: dict[str, Any], horizon_id: str) -> dict[int, dict[str, Any]]:
    backtest = asset["backtest"]
    assert backtest["available"] is True
    horizon = next(item for item in backtest["horizons"] if item["id"] == horizon_id)
    return {row["band"]: row for row in horizon["bands"]}


def _indicator_map(asset: dict[str, Any]) -> dict[str, dict[str, Any]]:
    indicators = asset["indicators"]
    assert isinstance(indicators, list)
    return {indicator["id"]: indicator for indicator in indicators}


def _asset_map(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    assets = data["assets"]
    assert isinstance(assets, list)
    return {asset["id"]: asset for asset in assets}


def _observations(values: dict[date, float]) -> list[Observation]:
    return [Observation(day, value) for day, value in sorted(values.items())]


def _add_months(start: date, months: int) -> date:
    month_index = start.month - 1 + months
    year = start.year + month_index // 12
    month = month_index % 12 + 1
    return date(year, month, start.day)


def _months_later(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 + months
    year, month0 = divmod(index, 12)
    next_month = date(year + (month0 + 1) // 12, (month0 + 1) % 12 + 1, 1)
    return next_month - timedelta(days=1)


def _write_series(path: Path, values: list[tuple[date, float]]) -> None:
    rows = ["date,value", *(f"{day.isoformat()},{value:.6f}" for day, value in values)]
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")


def _write_fallend_snapshot(snapshot_dir: Path, months: int = 20) -> date:
    """Gold-only snapshot with a constant fallend Score and a falling price.

    ``DFII10`` 2.25 scores -1, the dollar 115 and WGC demand 20 score 0, so
    every simulated month is band -1; falling prices make all outcomes hits.
    """

    snapshot_dir.mkdir(parents=True, exist_ok=True)
    run_date = _months_later(date(2023, 5, 31), months - 1)
    monthly = month_ends(date(2023, 1, 31), run_date)
    _write_series(snapshot_dir / "DFII10.csv", [(day, 2.25) for day in monthly])
    _write_series(snapshot_dir / "DTWEXBGS.csv", [(day, 115.0) for day in monthly])
    _write_series(
        snapshot_dir / "WGC_CB_DEMAND.csv",
        [(date(day.year, day.month, 1), 20.0) for day in monthly],
    )
    prices = []
    day = date(2023, 1, 1)
    step = 0
    while day <= run_date + timedelta(days=31):
        prices.append((day, 10000.0 - step))
        day += timedelta(days=1)
        step += 1
    _write_series(snapshot_dir / "PRICE_GOLD.csv", prices)
    return run_date


def _read_data(out_dir: Path) -> dict[str, Any]:
    return json.loads((out_dir / "data.json").read_text(encoding="utf-8"))


# --- TC-2.01 ----------------------------------------------------------------


def test_tc_2_01_full_pipeline_anchor(snapshot_dir: Path, run_cli: RunCli) -> None:
    code, out = run_cli(snapshot_dir)
    assert code == 0
    for name in ("index.html", "methodik.html", "data.json", "styles.css"):
        assert (out / name).is_file(), name

    data = _read_data(out)
    assert data["datenstand"] == "2025-04-19"
    assets = _asset_map(data)

    gold = assets["gold"]
    assert gold["combined_score"] == 2
    gold_indicators = _indicator_map(gold)
    assert gold_indicators["real_yield"]["value"] == pytest.approx(0.50)
    assert gold_indicators["real_yield"]["score"] == 1
    assert gold_indicators["real_yield"]["observation_date"] == "2025-03-31"
    assert gold_indicators["dollar_index"]["value"] == pytest.approx(115.0)
    assert gold_indicators["dollar_index"]["score"] == 0
    assert gold_indicators["central_bank_demand"]["value"] == pytest.approx(50.0)
    assert gold_indicators["central_bank_demand"]["score"] == 1
    assert gold_indicators["central_bank_demand"]["observation_date"] == "2025-01-31"

    bitcoin = assets["bitcoin"]
    assert bitcoin["combined_score"] == 3
    bitcoin_indicators = _indicator_map(bitcoin)
    assert bitcoin_indicators["halving_position"]["value"] == pytest.approx(12.0)
    assert bitcoin_indicators["halving_position"]["score"] == 2
    assert bitcoin_indicators["m2"]["value"] == pytest.approx(6.0)
    assert bitcoin_indicators["m2"]["score"] == 1
    assert bitcoin_indicators["funding_rate"]["value"] == pytest.approx(0.008)
    assert bitcoin_indicators["funding_rate"]["score"] == 0

    sp500 = assets["sp500"]
    assert sp500["combined_score"] == 1
    sp500_indicators = _indicator_map(sp500)
    assert sp500_indicators["buffett_indicator"]["value"] == pytest.approx(100.0)
    assert sp500_indicators["buffett_indicator"]["score"] == -2
    assert sp500_indicators["yield_curve"]["value"] == pytest.approx(0.50)
    assert sp500_indicators["yield_curve"]["score"] == 1
    assert sp500_indicators["cape"]["value"] == pytest.approx(28.571429, abs=1e-5)
    assert sp500_indicators["cape"]["score"] == 2

    # The core fixture has no price series, so there is no replay: D-23
    # publishes no frequency and the direction alone stands. The calibrated,
    # non-null probability is pinned on the price-bearing fixture by TC-2.07.
    expected_horizons = {
        "gold": {"1m": ("steigend", None), "12m": ("steigend", None)},
        "bitcoin": {"1m": ("steigend", None), "12m": ("steigend", None)},
        "sp500": {"1m": ("steigend", None), "12m": ("steigend", None)},
    }
    for asset_id, horizons in expected_horizons.items():
        actual = {
            horizon["id"]: (horizon["direction"], horizon["probability"])
            for horizon in assets[asset_id]["horizons"]
        }
        assert actual == horizons


# --- TC-2.02 ----------------------------------------------------------------

BAND_EDGE_CASES: list[tuple[str, float, int]] = [
    # Real yield: the pinned half-open owners of every edge.
    ("real_yield", -0.50, 2),
    ("real_yield", 0.00, 1),
    ("real_yield", 0.50, 1),
    ("real_yield", 1.00, 0),
    ("real_yield", 1.50, 0),
    ("real_yield", 2.00, -1),
    ("real_yield", 2.25, -1),
    ("real_yield", 2.50, -2),
    ("real_yield", 3.00, -2),
    # Dollar index.
    ("dollar_index", 95.0, 2),
    ("dollar_index", 100.0, 1),
    ("dollar_index", 105.0, 1),
    ("dollar_index", 110.0, 0),
    ("dollar_index", 115.0, 0),
    ("dollar_index", 120.0, -1),
    ("dollar_index", 125.0, -1),
    ("dollar_index", 128.0, -2),
    ("dollar_index", 130.0, -2),
    # Central-bank demand.
    ("central_bank_demand", 120.0, 2),
    ("central_bank_demand", 100.0, 2),
    ("central_bank_demand", 50.0, 1),
    ("central_bank_demand", 40.0, 1),
    ("central_bank_demand", 20.0, 0),
    ("central_bank_demand", 0.0, 0),
    ("central_bank_demand", -10.0, -1),
    ("central_bank_demand", -25.0, -1),
    ("central_bank_demand", -30.0, -2),
    # M2 year over year.
    ("m2", 12.0, 2),
    ("m2", 10.0, 2),
    ("m2", 7.0, 1),
    ("m2", 5.0, 1),
    ("m2", 2.0, 0),
    ("m2", 0.0, 0),
    ("m2", -1.0, -1),
    ("m2", -2.0, -1),
    ("m2", -3.0, -2),
    # Funding rate.
    ("funding_rate", -0.01, 2),
    ("funding_rate", 0.0, 1),
    ("funding_rate", 0.002, 1),
    ("funding_rate", 0.005, 0),
    ("funding_rate", 0.010, 0),
    ("funding_rate", 0.015, -1),
    ("funding_rate", 0.030, -1),
    ("funding_rate", 0.050, -2),
    ("funding_rate", 0.060, -2),
    # Yield curve.
    ("yield_curve", -1.00, -2),
    ("yield_curve", -0.75, -1),
    ("yield_curve", -0.50, -1),
    ("yield_curve", -0.25, 0),
    ("yield_curve", 0.00, 0),
    ("yield_curve", 0.25, 1),
    ("yield_curve", 0.50, 1),
    ("yield_curve", 1.00, 2),
    ("yield_curve", 1.50, 2),
    # Percentile cuts (Buffett and CAPE share them).
    ("buffett_indicator", 20.0, 2),
    ("buffett_indicator", 30.0, 1),
    ("buffett_indicator", 40.0, 1),
    ("buffett_indicator", 45.0, 0),
    ("buffett_indicator", 60.0, 0),
    ("buffett_indicator", 70.0, -1),
    ("buffett_indicator", 80.0, -1),
    ("buffett_indicator", 88.0, -2),
    ("buffett_indicator", 95.0, -2),
    ("cape", 20.0, 2),
    ("cape", 30.0, 1),
    ("cape", 45.0, 0),
    ("cape", 70.0, -1),
    ("cape", 88.0, -2),
]


@pytest.mark.parametrize(("indicator_id", "value", "expected"), BAND_EDGE_CASES)
def test_tc_2_02_band_scoring_and_pinned_edges(
    indicator_id: str,
    value: float,
    expected: int,
) -> None:
    assert score_from_bands(value, config.bands_for(indicator_id)) == expected


# --- TC-2.03 ----------------------------------------------------------------


def test_tc_2_03_trend_notch_steps_and_clamps() -> None:
    as_of = date(2025, 4, 19)
    real_yield = config.INDICATORS["real_yield"]

    def real_yield_reading(reference: float, latest: float) -> IndicatorReading:
        observations = _observations({date(2024, 12, 31): reference, date(2025, 3, 31): latest})
        return compute_indicator(real_yield, {"DFII10": observations}, as_of)

    # Level +1 plus a fall of 0.30 pp and exactly 0.25 pp -> +2.
    assert real_yield_reading(0.80, 0.50).score == 2
    assert real_yield_reading(0.75, 0.50).score == 2
    # Level +1 plus a rise of exactly 0.25 pp -> 0.
    assert real_yield_reading(0.25, 0.50).score == 0
    # Clamp: level +2 with a down-notch -> +1; level -2 with an up-notch -> -1.
    assert real_yield_reading(-0.40, -0.10).score == 1
    assert real_yield_reading(2.90, 2.60).score == -1

    dollar = config.INDICATORS["dollar_index"]

    def dollar_reading(reference: float, latest: float) -> IndicatorReading:
        observations = _observations({date(2024, 12, 31): reference, date(2025, 3, 31): latest})
        return compute_indicator(dollar, {"DTWEXBGS": observations}, as_of)

    # Level 0 plus a rise of 3.5 % -> -1.
    assert dollar_reading(110.0, 113.85).score == -1
    # Exact +3 % from level +1 -> 0; exact -3 % from level +1 -> +2.
    assert dollar_reading(100.0, 103.0).score == 0
    assert dollar_reading(106.0, 102.82).score == 2


# --- TC-2.04 ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("months", "expected_score", "expected_value"),
    [
        (0, 0, 0.0),
        (6, 2, 6.0),
        (12, 2, 12.0),
        (18, 1, 18.0),
        (24, 1, 24.0),
        (30, -1, 30.0),
        (36, -1, 36.0),
        (42, 0, 42.0),
        (47, 0, 47.0),
        (48, 0, 0.0),
    ],
)
def test_tc_2_04_halving_seams(
    months: int,
    expected_score: int,
    expected_value: float,
) -> None:
    as_of = _add_months(date(2024, 4, 19), months)
    reading = compute_indicator(config.INDICATORS["halving_position"], {}, as_of)
    assert reading.score == expected_score
    assert reading.value == expected_value
    assert reading.observation_date == as_of


# --- TC-2.05 ----------------------------------------------------------------


def test_tc_2_05_expanding_percentile_never_peeks_ahead() -> None:
    cape = config.INDICATORS["cape"]
    base = {
        date(2024, 1, 31): 10.0,
        date(2024, 2, 29): 12.0,
        date(2024, 3, 31): 14.0,
        date(2024, 4, 30): 30.0,
        date(2024, 5, 31): 31.0,
        date(2024, 6, 30): 32.0,
        date(2024, 7, 31): 33.0,
        date(2024, 8, 31): 34.0,
        date(2024, 9, 30): 35.0,
        date(2024, 10, 31): 36.0,
        date(2024, 11, 30): 37.0,
        date(2024, 12, 31): 38.0,
        date(2025, 1, 31): 39.0,
        date(2025, 2, 28): 20.0,
    }
    d1 = date(2025, 3, 31)
    d2 = date(2025, 6, 30)
    before = compute_indicator(cape, {"SHILLER_CAPE": _observations(base)}, d1)
    with_future = dict(base)
    with_future[date(2025, 4, 30)] = 1000.0
    after = compute_indicator(cape, {"SHILLER_CAPE": _observations(with_future)}, d1)
    assert before.value == pytest.approx(4 / 14 * 100)
    assert after.value == pytest.approx(4 / 14 * 100)
    assert before.score == after.score == 2
    later = compute_indicator(cape, {"SHILLER_CAPE": _observations(with_future)}, d2)
    assert later.value == pytest.approx(100.0)
    assert later.score == -2


# --- TC-2.06 ----------------------------------------------------------------


def _readings(scores: tuple[int, ...]) -> tuple[IndicatorReading, ...]:
    return tuple(
        IndicatorReading(f"synthetic-{index}", 1.0, date(2025, 1, 1), score, OK)
        for index, score in enumerate(scores)
    )


def test_tc_2_06_direction_rule() -> None:
    gold = config.ASSET_BY_ID["gold"]
    balanced = asset_outlook(gold, _readings((1, -1, 0)))
    assert [horizon.direction for horizon in balanced.horizons] == [
        "ausgewogen",
        "ausgewogen",
    ]
    rising = asset_outlook(gold, _readings((1, 1, 0)))
    assert [horizon.direction for horizon in rising.horizons] == [
        "steigend",
        "steigend",
    ]
    falling = asset_outlook(gold, _readings((-1, -1, 0)))
    assert [horizon.direction for horizon in falling.horizons] == [
        "fallend",
        "fallend",
    ]


# --- TC-2.07 ----------------------------------------------------------------


def test_tc_2_07_probability_is_the_same_pass_band_hit_rate(
    tmp_path: Path,
    run_cli: RunCli,
) -> None:
    """D-23: the headline Probability is the replay's own band Hit rate.

    The price-bearing backtest fixture is run at 2025-06-30, where gold's
    current band (+2) has n = 30 / 28 — above the n >= 20 gate — so at least
    one headline carries a measured frequency. Every Asset x Horizon is
    checked against the BandResult the same pass produced.
    """

    snapshot_dir = tmp_path / "backtest-snapshot"
    shutil.copytree(BACKTEST_FIXTURE_DIR, snapshot_dir)
    code, out = run_cli(snapshot_dir, run_date="2025-06-30")
    assert code == 0

    data = _read_data(out)
    index_html = (out / "index.html").read_text(encoding="utf-8")
    measured = 0
    for asset_id, asset in _asset_map(data).items():
        section = _asset_section(index_html, asset_id)
        for horizon in asset["horizons"]:
            assert "probability_steigend" not in horizon
            probability = horizon["probability"]
            hit_rate = horizon["hit_rate"]
            sample_size = horizon["sample_size"]
            assert probability == hit_rate

            band = _band_rows(asset, horizon["id"])[horizon["band"]]
            assert band["sample_size"] == sample_size
            assert band["hit_rate"] == hit_rate

            if horizon["direction_key"] == "flat":
                assert probability is None
                assert "ausgewogen" in section
                assert "ausgewogen ·" not in section
            elif sample_size >= config.MIN_BAND_SAMPLE_SIZE:
                measured += 1
                assert probability is not None
                display = f"{probability:.1f}".replace(".", ",") + " %"
                assert f"{horizon['direction']} · {display}" in section
                assert f"Trefferquote {display} · n = {sample_size}" in section
            else:
                assert probability is None
                assert f"{horizon['direction']} · –" in section
                assert f"Trefferquote – · n = {sample_size}" in section

    assert measured >= 2  # gold's 1m and 12m at this Datenstand
    assert not hasattr(config, "PROBABILITIES")
    assert not hasattr(config, "probability")
    assert not hasattr(config, "probability_rows")


def test_fallend_headline_with_a_measured_number(
    tmp_path: Path,
    run_cli: RunCli,
) -> None:
    """The fallend template branch prints the measured number, not only „–"."""

    snapshot_dir = tmp_path / "fallend-snapshot"
    run_date = _write_fallend_snapshot(snapshot_dir)
    code, out = run_cli(snapshot_dir, run_date=run_date.isoformat())
    assert code == 0

    gold = _asset_map(_read_data(out))["gold"]
    one_month = next(horizon for horizon in gold["horizons"] if horizon["id"] == "1m")
    assert one_month["direction"] == "fallend"
    assert one_month["direction_key"] == "down"
    assert one_month["sample_size"] == 20
    assert one_month["probability"] == pytest.approx(95.0)

    section = _asset_section((out / "index.html").read_text(encoding="utf-8"), "gold")
    assert "fallend · 95,0 %" in section
    assert "Trefferquote 95,0 % · n = 20" in section


def test_same_band_result_feeds_both_displays(
    tmp_path: Path,
    run_cli: RunCli,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One pass: mutating the shared BandResult moves both numbers together."""

    snapshot_dir = tmp_path / "backtest-snapshot"
    shutil.copytree(BACKTEST_FIXTURE_DIR, snapshot_dir)
    original_run_backtests = cli.run_backtests

    def mutated_run_backtests(snapshot: dict[str, Any], run_date: date) -> dict[str, Any]:
        results = original_run_backtests(snapshot, run_date)
        gold = results["gold"]
        horizons = []
        for horizon in gold.horizons:
            if horizon.horizon_id == "1m":
                bands = tuple(
                    replace(band, sample_size=40, hit_rate=42.0) if band.band == 2 else band
                    for band in horizon.bands
                )
                horizon = replace(horizon, bands=bands)
            horizons.append(horizon)
        results["gold"] = replace(gold, horizons=tuple(horizons))
        return results

    monkeypatch.setattr(cli, "run_backtests", mutated_run_backtests)
    code, out = run_cli(snapshot_dir, run_date="2025-06-30")
    assert code == 0

    gold = _asset_map(_read_data(out))["gold"]
    one_month = next(horizon for horizon in gold["horizons"] if horizon["id"] == "1m")
    assert one_month["probability"] == pytest.approx(42.0)
    assert one_month["hit_rate"] == pytest.approx(42.0)
    section = _asset_section((out / "index.html").read_text(encoding="utf-8"), "gold")
    assert "steigend · 42,0 %" in section
    assert "Trefferquote 42,0 % · n = 40" in section


# --- TC-2.08 ----------------------------------------------------------------


def test_tc_2_08_missing_series_renders_unavailable(
    snapshot_dir: Path,
    run_cli: RunCli,
) -> None:
    (snapshot_dir / "DFII10.csv").unlink()
    code, out = run_cli(snapshot_dir)
    assert code == 0

    data = _read_data(out)
    gold = _asset_map(data)["gold"]
    indicators = _indicator_map(gold)
    assert indicators["real_yield"]["status"] == MISSING
    assert indicators["real_yield"]["value"] is None
    assert indicators["real_yield"]["score"] is None
    assert gold["available_indicators"] == 2
    assert gold["combined_score"] == 1
    assert [horizon["probability"] for horizon in gold["horizons"]] == [None, None]

    index_html = (out / "index.html").read_text(encoding="utf-8")
    assert "nicht verfügbar" in index_html
    assert "2 von 3 Indikatoren" in index_html
    assert "Backtest nicht verfügbar" in index_html
    assert "steigend · –" in _asset_section(index_html, "gold")


def test_no_price_history_publishes_direction_without_probability(
    snapshot_dir: Path,
    run_cli: RunCli,
) -> None:
    """D-23 supersedes FR-008 step 3's score-based Probability.

    The core fixture carries no outcome price series, so there is no replay.
    The direction still publishes; the Probability and the confidence block
    show the no-Backtest state.
    """

    code, out = run_cli(snapshot_dir)
    assert code == 0
    data = _read_data(out)
    index_html = (out / "index.html").read_text(encoding="utf-8")
    for asset_id, asset in _asset_map(data).items():
        assert asset["backtest"]["available"] is False
        assert all(horizon["probability"] is None for horizon in asset["horizons"])
        assert all(horizon["hit_rate"] is None for horizon in asset["horizons"])
        section = _asset_section(index_html, asset_id)
        assert "Backtest nicht verfügbar" in section
        assert f"{asset['horizons'][0]['direction']} · –" in section
    assert "probability_steigend" not in (out / "data.json").read_text(encoding="utf-8")


def test_flat_combined_score_has_no_probability(
    snapshot_dir: Path,
    run_cli: RunCli,
) -> None:
    """A-2/D-23: s = 0 shows „ausgewogen" and `probability` is null."""

    assert horizon_outlook(0, config.HORIZON_BY_ID["1m"], 50.0).probability is None
    assert horizon_outlook(0, config.HORIZON_BY_ID["12m"], 50.0).probability is None

    # At this Datenstand bitcoin's halving Score is 0 and M2 is not yet usable,
    # so the funding Score 0 makes the Combined score exactly 0.
    code, out = run_cli(snapshot_dir, run_date="2024-04-19")
    assert code == 0
    bitcoin = _asset_map(_read_data(out))["bitcoin"]
    assert bitcoin["combined_score"] == 0
    assert [horizon["direction_key"] for horizon in bitcoin["horizons"]] == ["flat", "flat"]
    assert [horizon["probability"] for horizon in bitcoin["horizons"]] == [None, None]

    section = _asset_section((out / "index.html").read_text(encoding="utf-8"), "bitcoin")
    assert "ausgewogen" in section
    assert "ausgewogen ·" not in section
    assert "ausgewogen %" not in section


# --- TC-2.09 ----------------------------------------------------------------


def test_tc_2_09_iso_dates_and_observation_dates(
    snapshot_dir: Path,
    run_cli: RunCli,
) -> None:
    code, out = run_cli(snapshot_dir, run_date="2026-06-01")
    assert code == 0
    data = _read_data(out)
    assert data["datenstand"] == "2026-06-01"

    indicators = {asset_id: _indicator_map(asset) for asset_id, asset in _asset_map(data).items()}
    expected_dates = {
        ("gold", "real_yield"): "2026-04-30",
        ("gold", "dollar_index"): "2026-04-30",
        ("gold", "central_bank_demand"): "2026-02-28",
        ("bitcoin", "halving_position"): "2026-06-01",
        ("bitcoin", "m2"): "2026-04-30",
        ("bitcoin", "funding_rate"): "2026-04-30",
        ("sp500", "buffett_indicator"): "2026-02-28",
        ("sp500", "yield_curve"): "2026-04-30",
        ("sp500", "cape"): "2026-04-30",
    }
    for (asset_id, indicator_id), expected in expected_dates.items():
        assert indicators[asset_id][indicator_id]["observation_date"] == expected

    index_html = (out / "index.html").read_text(encoding="utf-8")
    methodik_html = (out / "methodik.html").read_text(encoding="utf-8")
    for page in (index_html, methodik_html):
        assert "Datenstand" in page
        assert "2026-06-01" in page
        for iso_date in re.findall(r'<time datetime="([^"]+)">', page):
            assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", iso_date)
        assert not re.search(r"\b\d{1,2}\.\d{1,2}\.\d{4}\b", page)


# --- TC-2.10 ----------------------------------------------------------------

_THRESHOLD_ROW = re.compile(
    r'<tr data-indicator="([^"]+)" data-score="(-?\d+)" '
    r'data-lower="([^"]*)" data-upper="([^"]*)">'
)


def test_tc_2_10_methodik_renders_from_config(
    monkeypatch: pytest.MonkeyPatch,
    snapshot_dir: Path,
    run_cli: RunCli,
) -> None:
    code, out = run_cli(snapshot_dir)
    assert code == 0
    methodik_html = (out / "methodik.html").read_text(encoding="utf-8")

    expected_bands = set()
    for table in config.threshold_tables():
        bands = table["bands"]
        assert isinstance(bands, tuple)
        for band in bands:
            expected_bands.add(
                (
                    table["id"],
                    band.score,
                    "" if band.lower is None else str(band.lower),
                    "" if band.upper is None else str(band.upper),
                )
            )
    actual_bands = {
        (match.group(1), int(match.group(2)), match.group(3), match.group(4))
        for match in _THRESHOLD_ROW.finditer(methodik_html)
    }
    assert actual_bands == expected_bands

    # D-23: the pinned Probability tables are gone; Methodik names the
    # measured-Hit-rate rule, the n >= 20 gate, and the 5-95 % clamp.
    assert "data-probability" not in methodik_html
    assert (
        "Die angezeigte Wahrscheinlichkeit ist die gemessene Trefferquote des Score-Bands im "
        "Backtest." in methodik_html
    )
    assert f"n ≥ {config.MIN_BAND_SAMPLE_SIZE}" in methodik_html
    assert f"{config.PROBABILITY_MIN}–{config.PROBABILITY_MAX} %" in methodik_html

    replacement = (
        config.Band(None, 0.0, 2),
        config.Band(0.0, 2.0, -1),
        config.Band(2.0, None, -2),
    )
    monkeypatch.setitem(config.BANDS, "real_yield", replacement)
    code, changed_out = run_cli(snapshot_dir, out_name="site-changed")
    assert code == 0
    changed_methodik = (changed_out / "methodik.html").read_text(encoding="utf-8")
    assert (
        'data-indicator="real_yield" data-score="-1" data-lower="0.0" data-upper="2.0"'
        in changed_methodik
    )
    changed_data = _read_data(changed_out)
    gold = _asset_map(changed_data)["gold"]
    assert _indicator_map(gold)["real_yield"]["score"] == -1
    assert gold["combined_score"] == 0


# --- #13.2 / D-23: Methodik documents the measured probability --------------

_PROBABILITY_ROW = re.compile(
    r'<tr data-horizon="([^"]+)" data-score="(-?\d+)" data-probability="(\d+)">'
)


def test_d23_methodik_documents_measured_probability(
    snapshot_dir: Path,
    run_cli: RunCli,
) -> None:
    code, out = run_cli(snapshot_dir)
    assert code == 0
    methodik_html = (out / "methodik.html").read_text(encoding="utf-8")
    section = re.search(
        r'<section id="wahrscheinlichkeiten">.*?</section>', methodik_html, re.DOTALL
    )
    assert section is not None
    text = section.group(0)

    # D-23: the Probability is the measured band Hit rate from the same pass.
    assert (
        "Die angezeigte Wahrscheinlichkeit ist die gemessene Trefferquote des "
        "Score-Bands im Backtest." in text
    )
    assert "aktuelle Band des Assets und den jeweiligen Horizont" in text
    assert "aus demselben Lauf, der die Ausblick-Zahlen erzeugt" in text
    assert "identisch mit der Trefferquote der Konfidenzzeile" in text
    # The n >= 20 gate is the config value, not a hard-coded number.
    assert f"n ≥ {config.MIN_BAND_SAMPLE_SIZE}" in text
    assert 'darunter zeigt sie „–"' in text
    # The 5-95 % bounds are stated.
    assert f"{config.PROBABILITY_MIN}–{config.PROBABILITY_MAX} %" in text
    assert "100 % oder 0 % nicht als Gewissheit" in text
    # s = 0 shows „ausgewogen" without a percentage; no replay, no percentage.
    assert 'Score von 0 zeigt „ausgewogen" ohne Prozentangabe' in text
    assert "Ohne Backtest gibt es keine Prozentangabe." in text

    # The fixed Probability tables are gone, with no stale mapping wording.
    assert _PROBABILITY_ROW.search(methodik_html) is None
    assert "data-probability" not in methodik_html
    assert "100 minus" not in methodik_html
    assert "Die folgende Tabelle bildet ihn auf die Wahrscheinlichkeit" not in methodik_html

    # The intro no longer claims the Probability comes from the config.
    assert "Alle Schwellen und Wahrscheinlichkeiten dieser Seite stammen" not in methodik_html
    assert "Alle Schwellen dieser Seite stammen aus derselben Konfiguration" in methodik_html


def test_d23_methodik_minimum_sample_follows_config(
    monkeypatch: pytest.MonkeyPatch,
    snapshot_dir: Path,
    run_cli: RunCli,
) -> None:
    monkeypatch.setattr(config, "MIN_BAND_SAMPLE_SIZE", 37)
    code, out = run_cli(snapshot_dir)
    assert code == 0
    methodik_html = (out / "methodik.html").read_text(encoding="utf-8")

    # The rendered page follows the config value: a threshold change can
    # never drift from the prose (D-06 pattern).
    assert "n ≥ 37" in methodik_html
    assert "n ≥ 20" not in methodik_html


# --- TC-2.11 ----------------------------------------------------------------


def test_tc_2_11_byte_identical_reruns(snapshot_dir: Path, run_cli: RunCli) -> None:
    code_a, out_a = run_cli(snapshot_dir, out_name="site-a")
    code_b, out_b = run_cli(snapshot_dir, out_name="site-b")
    assert code_a == code_b == 0
    files_a = sorted(path.relative_to(out_a) for path in out_a.rglob("*") if path.is_file())
    files_b = sorted(path.relative_to(out_b) for path in out_b.rglob("*") if path.is_file())
    assert files_a == files_b
    for relative in files_a:
        digest_a = hashlib.sha256((out_a / relative).read_bytes()).hexdigest()
        digest_b = hashlib.sha256((out_b / relative).read_bytes()).hexdigest()
        assert digest_a == digest_b, str(relative)


# --- TC-2.12 ----------------------------------------------------------------


def test_tc_2_12_page_weight_and_no_javascript(
    snapshot_dir: Path,
    run_cli: RunCli,
) -> None:
    code, out = run_cli(snapshot_dir)
    assert code == 0
    first_load = (out / "index.html").stat().st_size + (out / "styles.css").stat().st_size
    assert first_load <= 500 * 1024
    for path in out.rglob("*"):
        if path.is_file():
            assert b"<script" not in path.read_bytes().lower(), str(path)


# --- TC-2.13 ----------------------------------------------------------------


def test_tc_2_13_german_visitor_strings(snapshot_dir: Path, run_cli: RunCli) -> None:
    code, out = run_cli(snapshot_dir)
    assert code == 0
    text = (out / "index.html").read_text(encoding="utf-8")
    text += (out / "methodik.html").read_text(encoding="utf-8")
    for marker in ("steigend", "fallend", "ausgewogen", "Beobachtungsdatum", "Methodik"):
        assert marker in text
    for forbidden in ("Methodology", "rising", "falling"):
        assert forbidden not in text
    # C-002's code/comment/commit half is a review-level criterion, not a test.


# --- Review follow-up: D-19 -------------------------------------------------


def test_d19_missing_markers_are_dropped_not_forward_filled(tmp_path: Path) -> None:
    source = Path(__file__).resolve().parent / "fixtures" / "d19"
    snapshot_dir = tmp_path / "snapshot"
    shutil.copytree(source, snapshot_dir)
    snapshot = load_snapshot(snapshot_dir)

    assert [observation.date.isoformat() for observation in snapshot["DFII10"]] == [
        "2024-12-31",
        "2025-01-31",
    ]
    assert all(observation.value == pytest.approx(0.50) for observation in snapshot["DFII10"])

    reading = compute_indicator(
        config.INDICATORS["real_yield"],
        snapshot,
        date(2025, 4, 19),
    )
    assert reading.observation_date == date(2025, 1, 31)
    assert reading.value == pytest.approx(0.50)
    assert reading.status == OK


# --- Ticket #8 review follow-up: Quellen names the chart-API primary ---------


def test_methodik_quellen_names_the_price_chart_api_primary(
    snapshot_dir: Path,
    run_cli: RunCli,
) -> None:
    code, out = run_cli(snapshot_dir)
    assert code == 0

    methodik_html = (out / "methodik.html").read_text(encoding="utf-8")
    quellen = methodik_html.split('<section id="quellen">', 1)[1]
    assert config.PRICE_SOURCE_CHART in quellen
    assert quellen.count(config.PRICE_SOURCE_CHART) == len(config.PRICE_SERIES)
