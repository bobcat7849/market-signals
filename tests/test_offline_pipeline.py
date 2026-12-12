"""Acceptance tests for ticket #2 (QA design TC-2.01..TC-2.16).

TC-2.14..TC-2.16 land with the weighted Combined score (ticket #17); TC-2.20..
TC-2.27 cover the signal change block (ticket #22, FR-011); TC-2.30..TC-2.35
cover the comparison tables and interval strings (ticket #23, FR-009/FR-010).
Every test drives the offline entry point or a pure scoring unit with a
synthetic snapshot copied into ``tmp_path``. Nothing asserts the contents of
the shipped ``data/raw`` snapshot (DoR: no shipped-data assertions).
"""

from __future__ import annotations

import hashlib
import json
import math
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
from market_signals.backtest import month_ends, run_backtests
from market_signals.indicators import (
    MISSING,
    OK,
    IndicatorReading,
    compute_indicator,
    compute_readings,
    score_from_bands,
)
from market_signals.score import asset_outlook, combined_score, horizon_outlook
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


def _one_decimal(value: float) -> str:
    return f"{value:.1f}".replace(".", ",")


def _interval_suffix(band: dict[str, Any]) -> str:
    low, high = band["interval_low"], band["interval_high"]
    assert low is not None and high is not None
    return f" (95 %-KI {_one_decimal(low)}–{_one_decimal(high)} %)"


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
    assert gold["combined_score"] == pytest.approx(2 / 3, abs=1e-6)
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
    assert bitcoin["combined_score"] == pytest.approx(1.0, abs=1e-6)
    bitcoin_indicators = _indicator_map(bitcoin)
    assert bitcoin_indicators["halving_position"]["value"] == pytest.approx(12.0)
    assert bitcoin_indicators["halving_position"]["score"] == 2
    assert bitcoin_indicators["m2"]["value"] == pytest.approx(6.0)
    assert bitcoin_indicators["m2"]["score"] == 1
    assert bitcoin_indicators["funding_rate"]["value"] == pytest.approx(0.008)
    assert bitcoin_indicators["funding_rate"]["score"] == 0

    sp500 = assets["sp500"]
    assert sp500["combined_score"] == pytest.approx(1 / 3, abs=1e-6)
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


GOLD_INDICATOR_IDS = config.ASSET_BY_ID["gold"].indicator_ids


def _readings(
    scores: tuple[int, ...],
    indicator_ids: tuple[str, ...] = GOLD_INDICATOR_IDS,
) -> tuple[IndicatorReading, ...]:
    return tuple(
        IndicatorReading(indicator_id, 1.0, date(2025, 1, 1), score, OK)
        for indicator_id, score in zip(indicator_ids, scores, strict=True)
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

            if horizon["direction_key"] == "flat":
                assert horizon["band"] is None
                assert probability is None
                assert "ausgewogen" in section
                assert "ausgewogen ·" not in section
                continue

            band = _band_rows(asset, horizon["id"])[horizon["band"]]
            assert band["sample_size"] == sample_size
            assert band["hit_rate"] == hit_rate

            if sample_size >= config.MIN_BAND_SAMPLE_SIZE:
                measured += 1
                assert probability is not None
                display = f"{probability:.1f}".replace(".", ",") + " %"
                interval = _interval_suffix(band)
                assert f"{horizon['direction']} · {display}{interval}" in section
                assert f"Trefferquote {display}{interval} · n = {sample_size}" in section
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
    band = _band_rows(gold, "1m")[one_month["band"]]
    interval = _interval_suffix(band)
    assert f"fallend · 95,0 %{interval}" in section
    assert f"Trefferquote 95,0 %{interval} · n = 20" in section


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
    band = _band_rows(gold, "1m")[one_month["band"]]
    interval = _interval_suffix(band)
    assert f"steigend · 42,0 %{interval}" in section
    assert f"Trefferquote 42,0 %{interval} · n = 40" in section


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
    # D-24: the missing real-yield weight idles instead of being renormalized.
    assert gold["combined_score"] == pytest.approx(1 / 3, abs=1e-6)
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


_FEEDBACK_SCRIPT = b'<script src="/feedback.js" data-bob-page="'


def _assert_only_the_feedback_script(out: Path) -> None:
    """D-06/A-4: no JavaScript except the fleet's one feedback embed per page.

    The single ``/feedback.js`` line is the user's fleet-wide feedback standard,
    never a chart mechanism; any other ``<script`` and any chart/plotting code
    fails, so A-4's no-charts rendering stays pinned while the embed stays.
    """

    for path in out.rglob("*"):
        if not path.is_file():
            continue
        payload = path.read_bytes().lower()
        if path.suffix == ".html":
            # A-4: the only script is the feedback embed, so no chart or
            # plotting mechanism exists on the page.
            assert b"<canvas" not in payload, path
            assert b"plotly" not in payload, path
            assert payload.count(b"<script") == 1, path
            assert payload.count(_FEEDBACK_SCRIPT) == 1, path
            assert payload.count(b"feedback.js") == 1, path
        else:
            assert b"<script" not in payload, path


def test_tc_2_12_page_weight_and_no_javascript(
    snapshot_dir: Path,
    run_cli: RunCli,
) -> None:
    code, out = run_cli(snapshot_dir)
    assert code == 0
    first_load = (out / "index.html").stat().st_size + (out / "styles.css").stat().st_size
    assert first_load <= 500 * 1024
    _assert_only_the_feedback_script(out)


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


# --- TC-2.14 ----------------------------------------------------------------


def _scores_summing_to(total: int) -> tuple[int, int, int]:
    """Spread ``total`` over three indicator Scores, each within −2…+2."""

    sign = 1 if total >= 0 else -1
    remaining = abs(total)
    scores: list[int] = []
    for _ in range(3):
        step = min(2, remaining)
        scores.append(sign * step)
        remaining -= step
    assert remaining == 0
    return scores[0], scores[1], scores[2]


def _band_for_k(k: int) -> int | None:
    magnitude = abs(k)
    if magnitude == 0:
        return None
    if magnitude == 1:
        return k
    if magnitude <= 4:
        return 2 if k > 0 else -2
    return 3 if k > 0 else -3


@pytest.mark.parametrize("k", range(-6, 7))
def test_tc_2_14_weighted_band_map(k: int) -> None:
    gold = config.ASSET_BY_ID["gold"]
    readings = _readings(_scores_summing_to(k))
    # D-24's rounding pin: the producer returns the round-6 grid value, not the
    # raw sum, so the pin re-derives from the recorded serialization.
    assert combined_score(readings) == round(k / 3, 6)

    outlook = asset_outlook(gold, readings)
    expected_band = _band_for_k(k)
    for horizon in outlook.horizons:
        assert horizon.band == expected_band
        if k == 0:
            assert horizon.direction == "ausgewogen"
            assert horizon.direction_key == "flat"
            assert horizon.probability is None
        else:
            assert horizon.direction == ("steigend" if k > 0 else "fallend")
            assert horizon.direction_key == ("up" if k > 0 else "down")

    # Equal thirds are the recorded default; each Asset's weights sum to 1.0.
    for asset in config.ASSETS:
        assert sum(config.INDICATOR_WEIGHTS[i] for i in asset.indicator_ids) == pytest.approx(1.0)


# --- TC-2.15 ----------------------------------------------------------------


def _set_weights(
    monkeypatch: pytest.MonkeyPatch,
    weights: tuple[float, float, float],
) -> None:
    gold = config.ASSET_BY_ID["gold"]
    monkeypatch.setattr(
        config,
        "INDICATOR_WEIGHTS",
        {
            indicator_id: weight
            for indicator_id, weight in zip(gold.indicator_ids, weights, strict=True)
        },
    )


@pytest.mark.parametrize(
    ("weights", "scores", "expected_score", "expected_band"),
    [
        # D-25 half-open [lower, upper): a band owns its left edge.
        ((0.5, 0.5, 0.0), (1, 0, 0), 0.5, 2),
        ((0.5, 0.5, 0.0), (-1, 0, 0), -0.5, -1),
        ((0.5, 0.5, 0.0), (2, 1, 0), 1.5, 3),
        ((0.5, 0.5, 0.0), (-2, -1, 0), -1.5, -2),
        ((0.4999, 0.5001, 0.0), (1, 0, 0), 0.4999, 1),
        ((0.4999, 0.5001, 0.0), (-1, 0, 0), -0.4999, -1),
    ],
)
def test_tc_2_15_half_open_band_edges(
    monkeypatch: pytest.MonkeyPatch,
    weights: tuple[float, float, float],
    scores: tuple[int, int, int],
    expected_score: float,
    expected_band: int,
) -> None:
    _set_weights(monkeypatch, weights)
    readings = _readings(scores)
    assert combined_score(readings) == pytest.approx(expected_score, abs=1e-12)

    outlook = asset_outlook(config.ASSET_BY_ID["gold"], readings)
    for horizon in outlook.horizons:
        assert horizon.band == expected_band


def test_tc_2_15_weighted_sum_and_missing_weight_idles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_weights(monkeypatch, (0.6, 0.3, 0.1))
    gold = config.ASSET_BY_ID["gold"]
    available = _readings((2, -1, 1))
    assert combined_score(available) == pytest.approx(2 * 0.6 - 1 * 0.3 + 1 * 0.1)

    missing = (
        IndicatorReading("real_yield", 1.0, date(2025, 1, 1), 2, OK),
        IndicatorReading("dollar_index", None, None, None, MISSING),
        IndicatorReading("central_bank_demand", 1.0, date(2025, 1, 1), 1, OK),
    )
    # The absent indicator's 0.3 weight idles; the sum is not renormalized.
    assert combined_score(missing) == pytest.approx(2 * 0.6 + 1 * 0.1)
    outlook = asset_outlook(gold, missing)
    assert outlook.combined_score == pytest.approx(1.3)
    assert outlook.horizons[0].band == 2


# --- TC-2.16 ----------------------------------------------------------------

BAND_LABELS = (
    "unter -1,50",
    "ab -1,50 bis unter -0,50",
    "ab -0,50 bis unter 0,00",
    "ab 0,00 bis unter +0,50",
    "ab +0,50 bis unter +1,50",
    "ab +1,50",
)


def test_tc_2_16_schema_two_and_six_band_labels(
    snapshot_dir: Path,
    run_cli: RunCli,
) -> None:
    code, out = run_cli(snapshot_dir)
    assert code == 0

    data = _read_data(out)
    assert data["schema"] == 2

    index_html = (out / "index.html").read_text(encoding="utf-8")
    methodik_html = (out / "methodik.html").read_text(encoding="utf-8")
    for label in BAND_LABELS:
        assert index_html.count(label) == 1
        assert methodik_html.count(label) == 1

    # German comma decimals and fixed precision on the displayed score (D-16).
    assert "Kombinierter Score: +0,67" in _asset_section(index_html, "gold")

    # The integer-grid symbols are gone (D-25).
    assert not hasattr(config, "SCORE_BANDS")
    assert not hasattr(config, "band_score")


# --- Rounding pin (D-24 follow-up, design §12) -------------------------------


@pytest.mark.parametrize(
    ("k", "recorded"),
    [
        (-6, -2.0),
        (-5, -1.666667),
        (-4, -1.333333),
        (-3, -1.0),
        (-2, -0.666667),
        (-1, -0.333333),
        (0, 0.0),
        (1, 0.333333),
        (2, 0.666667),
        (3, 1.0),
        (4, 1.333333),
        (5, 1.666667),
        (6, 2.0),
    ],
)
def test_rounding_pin_thirds_match_the_round_six_serialization(k: int, recorded: float) -> None:
    """Under equal thirds the producer returns exactly the recorded round-6 value."""

    score = combined_score(_readings(_scores_summing_to(k)))
    assert score == recorded
    if k == 0:
        assert math.copysign(1.0, score) == 1.0  # no signed zero


def test_rounding_pin_zero_fitted_sum_records_ausgewogen(
    tmp_path: Path,
    run_cli: RunCli,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A fitted-weights combination that is mathematically zero sums to a ulp.

    D-24: the producer rounds that ulp away, so „ausgewogen", the null band, and
    the recorded ``0.0`` (never ``-0.0``) are exact for fitted weights too.
    """

    gold = config.ASSET_BY_ID["gold"]
    # The CLI scores every Asset: keep the other weights, fit only gold's.
    monkeypatch.setattr(
        config,
        "INDICATOR_WEIGHTS",
        {
            **config.INDICATOR_WEIGHTS,
            **dict(zip(gold.indicator_ids, (0.1, 0.4, 0.5), strict=True)),
        },
    )
    snapshot = tmp_path / "rounding-zero"
    snapshot.mkdir()
    _write_series(snapshot / "DFII10.csv", [(date(2025, 5, 1), -0.1)])
    _write_series(snapshot / "DTWEXBGS.csv", [(date(2025, 5, 1), 95.0)])
    _write_series(
        snapshot / "WGC_CB_DEMAND.csv",
        [
            (date(2024, 12, 1), -30.0),
            (date(2025, 1, 1), -30.0),
            (date(2025, 2, 1), -30.0),
        ],
    )
    run_date = date(2025, 6, 30)
    readings = compute_readings(config.ASSET_BY_ID["gold"], load_snapshot(snapshot), run_date)
    assert [reading.score for reading in readings] == [2, 2, -2]
    raw = sum(
        config.INDICATOR_WEIGHTS[reading.id] * reading.score
        for reading in readings
        if reading.score is not None
    )
    assert raw != 0.0  # the fixture's float64 sum is a nonzero ulp ...
    assert combined_score(readings) == 0.0  # ... which the producer snaps to zero.

    code, out = run_cli(snapshot, run_date=run_date.isoformat())
    assert code == 0
    gold = _asset_map(_read_data(out))["gold"]
    assert gold["combined_score"] == 0.0
    for horizon in gold["horizons"]:
        assert horizon["direction"] == "ausgewogen"
        assert horizon["band"] is None
        assert horizon["probability"] is None
        assert horizon["combined_score"] == 0.0
    payload = (out / "data.json").read_text(encoding="utf-8")
    assert '"combined_score": 0.0' in payload
    assert "-0.0" not in payload


@pytest.mark.parametrize(
    ("weights", "scores", "expected_score", "expected_band"),
    [
        # D-25's cuts are 6-decimal grid points: an edge keeps its half-open owner.
        ((0.25, 0.25, 0.50), (1, 1, 0), 0.50, 2),
        ((0.25, 0.25, 0.50), (-1, -1, 0), -0.50, -1),
        ((0.50, 0.50, 0.00), (2, 1, 0), 1.50, 3),
        ((0.50, 0.50, 0.00), (-2, -1, 0), -1.50, -2),
        # One grid step off (0,01, the two-decimal fitted grid) stays clear.
        ((0.24, 0.25, 0.51), (1, 1, 0), 0.49, 1),
        ((0.26, 0.25, 0.49), (1, 1, 0), 0.51, 2),
        ((0.24, 0.25, 0.51), (-1, -1, 0), -0.49, -1),
        ((0.26, 0.25, 0.49), (-1, -1, 0), -0.51, -2),
        ((0.49, 0.51, 0.00), (2, 1, 0), 1.49, 2),
        ((0.49, 0.51, 0.00), (1, 2, 0), 1.51, 3),
        ((0.49, 0.51, 0.00), (-2, -1, 0), -1.49, -2),
        ((0.49, 0.51, 0.00), (-1, -2, 0), -1.51, -3),
    ],
)
def test_rounding_pin_band_edges_on_the_two_decimal_grid(
    monkeypatch: pytest.MonkeyPatch,
    weights: tuple[float, float, float],
    scores: tuple[int, int, int],
    expected_score: float,
    expected_band: int,
) -> None:
    """Rounding never moves a value across a D-25 edge; the owner stays put."""

    _set_weights(monkeypatch, weights)
    readings = _readings(scores)
    assert combined_score(readings) == pytest.approx(expected_score, abs=1e-9)
    outlook = asset_outlook(config.ASSET_BY_ID["gold"], readings)
    for horizon in outlook.horizons:
        assert horizon.band == expected_band


def test_rounding_pin_change_delta_is_the_difference_of_rounded_endpoints(
    tmp_path: Path,
    run_cli: RunCli,
) -> None:
    """D-24: under thirds a +1/3 move records 0,333334, not the raw 0,333333."""

    snapshot = tmp_path / "rounding-delta"
    snapshot.mkdir()
    # 0,99 scores +1 at P and −0,01 scores +2 at R: the asset moves +1/3 -> +2/3.
    _write_series(
        snapshot / "DFII10.csv",
        [(date(2025, 5, 1), 0.99), (date(2025, 6, 1), -0.01)],
    )
    (snapshot / "meta.json").write_text(
        json.dumps({"schema": 1, "run_date": "2025-05-31"}) + "\n", encoding="utf-8"
    )

    code, out = run_cli(snapshot, run_date="2025-06-30")
    assert code == 0
    gold = _asset_map(_read_data(out))["gold"]
    assert gold["combined_score"] == 0.666667
    change = gold["change"]
    assert change["previous_combined_score"] == 0.333333
    assert change["delta"] == 0.333334

    section = _asset_section((out / "index.html").read_text(encoding="utf-8"), "gold")
    # The displayed two-decimal delta is unchanged („+0,33").
    assert "Kombinierter Score +0,33 (vorher +0,33)" in section


# --- TC-2.20 .. TC-2.27 (ticket #22, FR-011 / D-28) -------------------------


def _stamped_snapshot(tmp_path: Path, name: str, run_date: str) -> Path:
    """Copy the price-bearing fixture into ``tmp_path`` and stamp ``P``."""

    destination = tmp_path / name
    shutil.copytree(BACKTEST_FIXTURE_DIR, destination)
    meta_path = destination / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["run_date"] = run_date
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return destination


def _change_rows(asset: dict[str, Any]) -> dict[str, dict[str, Any]]:
    change = asset["change"]
    assert isinstance(change, dict)
    indicators = change["indicators"]
    assert isinstance(indicators, list)
    return {row["id"]: row for row in indicators}


def test_tc_2_20_flip_marker_shows_previous_score(
    tmp_path: Path,
    run_cli: RunCli,
) -> None:
    snapshot = _stamped_snapshot(tmp_path, "changes-2-20", "2025-05-31")
    code, out = run_cli(snapshot, run_date="2025-08-31")
    assert code == 0

    gold = _asset_map(_read_data(out))["gold"]
    assert _indicator_map(gold)["real_yield"]["score"] == -2
    rows = _change_rows(gold)
    assert rows["real_yield"]["changed"] is True
    assert rows["real_yield"]["previous_score"] == 1
    assert rows["dollar_index"]["changed"] is False
    assert rows["central_bank_demand"]["changed"] is False

    section = _asset_section((out / "index.html").read_text(encoding="utf-8"), "gold")
    assert section.count('class="change-marker"') == 1
    assert "vorher +1" in section


def test_tc_2_21_status_change_is_a_flip(
    tmp_path: Path,
    run_cli: RunCli,
) -> None:
    snapshot = _stamped_snapshot(tmp_path, "changes-2-21", "2025-05-31")
    # real_yield has no usable observation at P but scores now: a status flip.
    _write_series(snapshot / "DFII10.csv", [(date(2025, 8, 1), 2.6)])

    code, out = run_cli(snapshot, run_date="2025-08-31")
    assert code == 0

    gold = _asset_map(_read_data(out))["gold"]
    assert _indicator_map(gold)["real_yield"]["status"] == OK
    rows = _change_rows(gold)
    assert rows["real_yield"]["changed"] is True
    assert rows["real_yield"]["previous_score"] is None
    assert rows["real_yield"]["previous_status"] == MISSING

    section = _asset_section((out / "index.html").read_text(encoding="utf-8"), "gold")
    assert "vorher nicht verfügbar" in section


def test_tc_2_22_signed_combined_score_delta(
    tmp_path: Path,
    run_cli: RunCli,
) -> None:
    snapshot = _stamped_snapshot(tmp_path, "changes-2-22", "2025-05-31")
    code, out = run_cli(snapshot, run_date="2025-08-31")
    assert code == 0

    gold = _asset_map(_read_data(out))["gold"]
    change = gold["change"]
    assert change["previous_combined_score"] == pytest.approx(2 / 3, abs=1e-6)
    assert change["delta"] == pytest.approx(-1.0, abs=1e-6)

    section = _asset_section((out / "index.html").read_text(encoding="utf-8"), "gold")
    # One asset line, shared by both Horizons: S_now (-0,33) minus S_prev (+0,67).
    assert section.count("Kombinierter Score -1,00") == 1
    assert "vorher +0,67" in section


def test_tc_2_23_direction_streak_counts_month_ends(
    tmp_path: Path,
    run_cli: RunCli,
) -> None:
    snapshot = _stamped_snapshot(tmp_path, "changes-2-23", "2025-05-31")
    code, out = run_cli(snapshot, run_date="2025-08-31")
    assert code == 0

    gold = _asset_map(_read_data(out))["gold"]
    # The fallend call starts at the 2025-07-31 month-end (the 2-day lag hides
    # the 2.60 real yield at the June month-end), so 07-31 and 08-31 agree.
    assert gold["change"]["streak_months"] == 2
    section = _asset_section((out / "index.html").read_text(encoding="utf-8"), "gold")
    assert '<span class="streak">2 Monate</span>' in section


def test_tc_2_24_direction_change_after_month_end_shows_neu(
    tmp_path: Path,
    run_cli: RunCli,
) -> None:
    snapshot = _stamped_snapshot(tmp_path, "changes-2-24", "2025-05-31")
    code, out = run_cli(snapshot, run_date="2025-07-15")
    assert code == 0

    gold = _asset_map(_read_data(out))["gold"]
    # The direction flipped after the 2025-06-30 month-end: N = 0 -> „neu".
    assert gold["change"]["streak_months"] == 0
    section = _asset_section((out / "index.html").read_text(encoding="utf-8"), "gold")
    assert '<span class="streak">neu</span>' in section


def test_tc_2_25_no_stamp_omits_the_change_block(
    snapshot_dir: Path,
    run_cli: RunCli,
) -> None:
    code, out = run_cli(snapshot_dir)
    assert code == 0

    data = _read_data(out)
    assert "previous_datenstand" not in data
    assert all("change" not in asset for asset in _asset_map(data).values())
    page = (out / "index.html").read_text(encoding="utf-8")
    assert 'class="change"' not in page
    assert 'class="change-marker"' not in page
    assert "Seit dem letzten Datenstand" not in page


def test_tc_2_25_previous_not_before_datenstand_omits_the_change_block(
    tmp_path: Path,
    run_cli: RunCli,
) -> None:
    snapshot = _stamped_snapshot(tmp_path, "changes-2-25", "2025-08-31")
    code, out = run_cli(snapshot, run_date="2025-08-31")
    assert code == 0

    data = _read_data(out)
    assert "previous_datenstand" not in data
    assert all("change" not in asset for asset in _asset_map(data).values())
    page = (out / "index.html").read_text(encoding="utf-8")
    assert "Seit dem letzten Datenstand" not in page


def test_tc_2_26_recompute_purity_and_identical_reruns(
    tmp_path: Path,
    run_cli: RunCli,
) -> None:
    snapshot = _stamped_snapshot(tmp_path, "changes-2-26", "2025-05-31")
    code, before = run_cli(snapshot, out_name="before", run_date="2025-08-31")
    assert code == 0
    before_rows = _change_rows(_asset_map(_read_data(before))["gold"])
    assert before_rows["dollar_index"]["changed"] is False

    # A revised observation dated before P changes the recomputed P reading,
    # while the later observations still define the current reading.
    revised = [*load_snapshot(snapshot)["DTWEXBGS"], Observation(date(2025, 5, 15), 130.0)]
    _write_series(
        snapshot / "DTWEXBGS.csv",
        [(observation.date, observation.value) for observation in sorted(revised)],
    )

    code, after = run_cli(snapshot, out_name="after", run_date="2025-08-31")
    assert code == 0
    after_gold = _asset_map(_read_data(after))["gold"]
    assert _indicator_map(after_gold)["dollar_index"]["score"] == 0
    after_rows = _change_rows(after_gold)
    assert after_rows["dollar_index"]["changed"] is True
    assert after_rows["dollar_index"]["previous_score"] == -2
    section = _asset_section((after / "index.html").read_text(encoding="utf-8"), "gold")
    assert "vorher -2" in section

    code_a, out_a = run_cli(snapshot, out_name="after-a", run_date="2025-08-31")
    code_b, out_b = run_cli(snapshot, out_name="after-b", run_date="2025-08-31")
    assert code_a == code_b == 0
    files_a = sorted(path.relative_to(out_a) for path in out_a.rglob("*") if path.is_file())
    files_b = sorted(path.relative_to(out_b) for path in out_b.rglob("*") if path.is_file())
    assert files_a == files_b
    for relative in files_a:
        assert (out_a / relative).read_bytes() == (out_b / relative).read_bytes(), str(relative)


def test_tc_2_27_data_json_records_p(
    tmp_path: Path,
    run_cli: RunCli,
) -> None:
    snapshot = _stamped_snapshot(tmp_path, "changes-2-27", "2025-05-31")
    code, out = run_cli(snapshot, run_date="2025-08-31")
    assert code == 0

    data = _read_data(out)
    assert data["previous_datenstand"] == "2025-05-31"
    for asset in _asset_map(data).values():
        change = asset["change"]
        assert change["previous_datenstand"] == "2025-05-31"
        assert {row["id"] for row in change["indicators"]} == set(
            config.ASSET_BY_ID[asset["id"]].indicator_ids
        )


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


# --- TC-2.30 .. TC-2.35 (ticket #23, FR-009/FR-010, D-26/D-27) -------------

_FOLLOWER_TABLE = re.compile(
    r'<table class="follower" data-asset="([^"]+)" data-horizon="([^"]+)">(.*?)</table>',
    re.DOTALL,
)
_FOLLOWER_ROW = re.compile(r'<tr data-strategy="([^"]+)">(.*?)</tr>', re.DOTALL)
_TABLE_CELL = re.compile(r"<td>(.*?)</td>", re.DOTALL)


def _follower_tables(html: str) -> dict[tuple[str, str], dict[str, list[str]]]:
    tables: dict[tuple[str, str], dict[str, list[str]]] = {}
    for table in _FOLLOWER_TABLE.finditer(html):
        rows = {
            row.group(1): _TABLE_CELL.findall(row.group(2))
            for row in _FOLLOWER_ROW.finditer(table.group(3))
        }
        tables[(table.group(1), table.group(2))] = rows
    return tables


def _follower_data(asset: dict[str, Any], horizon_id: str) -> dict[str, Any]:
    followers = asset["backtest"]["followers"]
    assert isinstance(followers, list)
    return next(item for item in followers if item["horizon_id"] == horizon_id)


def _percent_from_fraction(value: float) -> str:
    return _one_decimal(100.0 * value) + " %"


def test_tc_2_30_comparison_tables_match_data_json(
    tmp_path: Path,
    run_cli: RunCli,
) -> None:
    """D-26: every Asset and Horizon renders Signal-Folge vs Buy&Hold from data.json."""

    snapshot_dir = tmp_path / "backtest-snapshot"
    shutil.copytree(BACKTEST_FIXTURE_DIR, snapshot_dir)
    code, out = run_cli(snapshot_dir, run_date="2025-06-30")
    assert code == 0

    data = _read_data(out)
    index_html = (out / "index.html").read_text(encoding="utf-8")
    tables = _follower_tables(index_html)
    assert tables

    for asset_id, asset in _asset_map(data).items():
        section = _asset_section(index_html, asset_id)
        for marker in ("Endwert", "CAGR", "max. Drawdown"):
            assert marker in section
        for horizon in asset["horizons"]:
            follower = _follower_data(asset, horizon["id"])
            assert follower["available"] is True
            assert follower["signal"] is not None
            assert follower["buy_and_hold"] is not None

            rows = tables[(asset_id, horizon["id"])]
            assert rows["signal"][0] == "Signal-Folge"
            assert rows["buy-and-hold"][0] == "Buy&amp;Hold"
            for strategy, metrics in (
                ("signal", follower["signal"]),
                ("buy-and-hold", follower["buy_and_hold"]),
            ):
                cells = rows[strategy][1:]
                assert cells[0] == _one_decimal(metrics["endwert"])
                assert cells[1] == _percent_from_fraction(metrics["cagr"])
                assert cells[2] == _percent_from_fraction(metrics["max_drawdown"])
                # German comma decimals with fixed precision (D-16).
                for cell in cells:
                    assert re.fullmatch(r"-?\d+,\d( %)?", cell), cell


def test_tc_2_30_no_prices_renders_not_available(
    snapshot_dir: Path,
    run_cli: RunCli,
) -> None:
    """D-26's honesty rule: no price series blanks the comparison block."""

    code, out = run_cli(snapshot_dir)
    assert code == 0

    data = _read_data(out)
    index_html = (out / "index.html").read_text(encoding="utf-8")
    for asset_id, asset in _asset_map(data).items():
        assert asset["backtest"]["followers"] == []
        section = _asset_section(index_html, asset_id)
        for horizon in asset["horizons"]:
            assert f"Signal-Folge/Buy&amp;Hold ({horizon['label']}): nicht verfügbar" in section


def test_tc_2_31_interval_string_beside_every_percentage(
    tmp_path: Path,
    run_cli: RunCli,
) -> None:
    """D-27: one BandResult feeds headline, Trefferquote, and the Methodik row."""

    snapshot_dir = tmp_path / "backtest-snapshot"
    shutil.copytree(BACKTEST_FIXTURE_DIR, snapshot_dir)
    code, out = run_cli(snapshot_dir, run_date="2025-06-30")
    assert code == 0

    data = _read_data(out)
    index_html = (out / "index.html").read_text(encoding="utf-8")
    methodik_html = (out / "methodik.html").read_text(encoding="utf-8")
    above_gate = 0

    for asset_id, asset in _asset_map(data).items():
        section = _asset_section(index_html, asset_id)
        for horizon in asset["horizons"]:
            if horizon["band"] is None:
                continue
            band = _band_rows(asset, horizon["id"])[horizon["band"]]
            if band["sample_size"] < config.MIN_BAND_SAMPLE_SIZE:
                assert band["hit_rate"] is None
                assert band["interval_low"] is None
                assert band["interval_high"] is None
                continue
            above_gate += 1
            interval = (
                f"{_one_decimal(band['hit_rate'])} % "
                f"(95 %-KI {_one_decimal(band['interval_low'])}–"
                f"{_one_decimal(band['interval_high'])} %)"
            )
            # Headline Probability and Trefferquote line carry the same string.
            assert f"{horizon['direction']} · {interval}" in section
            assert f"Trefferquote {interval} · n = {band['sample_size']}" in section
            assert section.count(interval) == 2

            row = re.search(
                rf'<tr data-asset="{asset_id}" data-horizon="{horizon["id"]}" '
                rf'data-band="{horizon["band"]}" data-n="{band["sample_size"]}"[^>]*>'
                r".*?</tr>",
                methodik_html,
                re.DOTALL,
            )
            assert row is not None
            bounds = f"{_one_decimal(band['interval_low'])}–{_one_decimal(band['interval_high'])} %"
            assert f"<td>{bounds}</td>" in row.group(0)

    assert above_gate >= 2  # gold's 1m and 12m at this Datenstand

    # Below the gate: no percentage and no interval, but the Sample size stays.
    bitcoin_section = _asset_section(index_html, "bitcoin")
    assert "95 %-KI" not in bitcoin_section
    bitcoin = _asset_map(data)["bitcoin"]
    for horizon in bitcoin["horizons"]:
        band = _band_rows(bitcoin, horizon["id"])[horizon["band"]]
        assert band["sample_size"] < config.MIN_BAND_SAMPLE_SIZE
        assert f"{horizon['direction']} · –" in bitcoin_section
        assert f"Trefferquote – · n = {band['sample_size']}" in bitcoin_section

    # The Methodik band tables gained the interval column.
    assert "95 %-KI" in methodik_html


def test_tc_2_32_change_block_with_the_new_blocks(
    tmp_path: Path,
    run_cli: RunCli,
) -> None:
    """FR-011 stays #22's block: marker only on the flip, delta, and streak."""

    snapshot = _stamped_snapshot(tmp_path, "changes-2-32", "2025-05-31")
    code, out = run_cli(snapshot, run_date="2025-08-31")
    assert code == 0

    gold = _asset_map(_read_data(out))["gold"]
    change = gold["change"]
    assert change["delta"] == pytest.approx(-1.0, abs=1e-6)
    assert change["streak_months"] == 2

    section = _asset_section((out / "index.html").read_text(encoding="utf-8"), "gold")
    assert section.count('class="change-marker"') == 1
    assert "vorher +1" in section
    assert "Kombinierter Score -1,00" in section
    assert "vorher +0,67" in section
    assert '<span class="streak">2 Monate</span>' in section
    assert 'class="follower"' in section


def test_tc_2_33_german_labels_extend_tc_2_13(
    tmp_path: Path,
    run_cli: RunCli,
) -> None:
    """C-002: the new blocks speak the Visitor's language."""

    snapshot_dir = tmp_path / "backtest-snapshot"
    shutil.copytree(BACKTEST_FIXTURE_DIR, snapshot_dir)
    code, out = run_cli(snapshot_dir, run_date="2025-06-30")
    assert code == 0

    index_html = (out / "index.html").read_text(encoding="utf-8")
    methodik_html = (out / "methodik.html").read_text(encoding="utf-8")
    for marker in ("Signal-Folge", "Buy&amp;Hold", "Endwert", "CAGR", "max. Drawdown"):
        assert marker in index_html
    assert "95 %-KI" in index_html
    assert "95 %-KI" in methodik_html
    for forbidden in ("Buy and Hold", "Signal Following", "End value", "Maximum Drawdown"):
        assert forbidden not in index_html


def test_tc_2_34_page_weight_and_no_javascript_with_comparisons(
    tmp_path: Path,
    run_cli: RunCli,
) -> None:
    """NFR-002 extends TC-2.12: the new tables keep the first load under 500 KB."""

    snapshot_dir = tmp_path / "backtest-snapshot"
    shutil.copytree(BACKTEST_FIXTURE_DIR, snapshot_dir)
    code, out = run_cli(snapshot_dir, run_date="2025-06-30")
    assert code == 0

    first_load = (out / "index.html").stat().st_size + (out / "styles.css").stat().st_size
    assert first_load <= 500 * 1024
    _assert_only_the_feedback_script(out)


def test_tc_2_35_byte_identical_reruns_with_all_new_blocks(
    tmp_path: Path,
    run_cli: RunCli,
) -> None:
    """NFR-003 extends TC-2.11: comparison tables and interval strings are stable."""

    snapshot = _stamped_snapshot(tmp_path, "rerun-2-35", "2025-05-31")
    code_a, out_a = run_cli(snapshot, out_name="site-a", run_date="2025-08-31")
    code_b, out_b = run_cli(snapshot, out_name="site-b", run_date="2025-08-31")
    assert code_a == code_b == 0

    files_a = sorted(path.relative_to(out_a) for path in out_a.rglob("*") if path.is_file())
    files_b = sorted(path.relative_to(out_b) for path in out_b.rglob("*") if path.is_file())
    assert files_a == files_b
    for relative in files_a:
        digest_a = hashlib.sha256((out_a / relative).read_bytes()).hexdigest()
        digest_b = hashlib.sha256((out_b / relative).read_bytes()).hexdigest()
        assert digest_a == digest_b, str(relative)


# --- TC-2.40 .. TC-2.44 (ticket #24, NFR-005, D-24/D-26/D-27/D-28) ---------

_WEIGHT_TABLE = re.compile(
    r'<table class="weights" data-asset="([^"]+)">(.*?)</table>',
    re.DOTALL,
)
_WEIGHT_ROW = re.compile(
    r'<tr data-indicator="([^"]+)" data-weight="([^"]+)">(.*?)</tr>',
    re.DOTALL,
)


def _methodik_section(html: str, section_id: str) -> str:
    match = re.search(rf'<section id="{section_id}">.*?</section>', html, re.DOTALL)
    assert match is not None, section_id
    return match.group(0)


def _weight_rows(html: str) -> dict[str, dict[str, tuple[list[str], str]]]:
    """Parse the D-24 weight tables into ``asset -> indicator -> (cells, weight)``."""

    tables: dict[str, dict[str, tuple[list[str], str]]] = {}
    for table in _WEIGHT_TABLE.finditer(html):
        rows = {
            row.group(1): (_TABLE_CELL.findall(row.group(3)), row.group(2))
            for row in _WEIGHT_ROW.finditer(table.group(2))
        }
        tables[table.group(1)] = rows
    return tables


def _weight_display(value: float) -> str:
    return f"{value:.3f}".replace(".", ",")


def _derivation_cell(hit_rate: float | None, sample_size: int) -> str:
    if hit_rate is None:
        return f"– (n = {sample_size})"
    return f"{_one_decimal(hit_rate)} % (n = {sample_size})"


def _contribution_cell(contribution: Any, horizon_id: str) -> str:
    item = contribution.horizon(horizon_id)
    assert item is not None
    return _derivation_cell(item.hit_rate, item.sample_size)


def test_tc_2_40_weights_render_from_config_with_derivation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_cli: RunCli,
) -> None:
    """D-24: weights from config, derivation from this run, in-sample stated."""

    snapshot_dir = tmp_path / "backtest-snapshot"
    shutil.copytree(BACKTEST_FIXTURE_DIR, snapshot_dir)
    run_date = date(2026, 5, 31)
    code, out = run_cli(snapshot_dir, run_date="2026-05-31")
    assert code == 0

    html = (out / "methodik.html").read_text(encoding="utf-8")
    section = _methodik_section(html, "gewichte")
    assert "In-Sample" in section
    assert "ein Horizont ohne Stichprobe bleibt außer Ansatz" in section
    assert "auf demselben Fenster gefittet, auf dem auch die angezeigten Trefferquoten" in section
    assert "nur durch eine vom Maintainer freigegebene Anpassung, nie durch einen Lauf" in section

    results = run_backtests(load_snapshot(snapshot_dir), run_date)
    tables = _weight_rows(html)
    assert set(tables) == {asset.id for asset in config.ASSETS}
    for asset in config.ASSETS:
        rows = tables[asset.id]
        assert set(rows) == set(asset.indicator_ids)
        contributions = {item.indicator_id: item for item in results[asset.id].contributions}
        for indicator_id in asset.indicator_ids:
            cells, weight = rows[indicator_id]
            contribution = contributions[indicator_id]
            expected = [
                config.INDICATORS[indicator_id].name_de,
                _contribution_cell(contribution, "1m"),
                _contribution_cell(contribution, "12m"),
                _one_decimal(contribution.raw),
                _weight_display(config.INDICATOR_WEIGHTS[indicator_id]),
            ]
            assert cells == expected
            assert float(weight) == pytest.approx(config.INDICATOR_WEIGHTS[indicator_id])

    # D-06 pattern: the table reads the config constant, so a Maintainer edit
    # changes the page without touching the template.
    monkeypatch.setitem(config.INDICATOR_WEIGHTS, "real_yield", 0.6)
    monkeypatch.setitem(config.INDICATOR_WEIGHTS, "dollar_index", 0.3)
    monkeypatch.setitem(config.INDICATOR_WEIGHTS, "central_bank_demand", 0.1)
    changed_code, changed_out = run_cli(snapshot_dir, out_name="changed", run_date="2026-05-31")
    assert changed_code == 0
    changed_rows = _weight_rows((changed_out / "methodik.html").read_text(encoding="utf-8"))
    assert changed_rows["gold"]["real_yield"][0][-1] == "0,600"
    assert changed_rows["gold"]["dollar_index"][0][-1] == "0,300"
    assert changed_rows["gold"]["central_bank_demand"][0][-1] == "0,100"
    assert float(changed_rows["gold"]["real_yield"][1]) == pytest.approx(0.6)
    # The other Assets' weights did not move.
    assert changed_rows["bitcoin"]["halving_position"][0][-1] == "0,333"


def test_tc_2_41_follower_rules_documented(snapshot_dir: Path, run_cli: RunCli) -> None:
    """A-7/D-26: the replay rules are stated on the Methodik page."""

    code, out = run_cli(snapshot_dir)
    assert code == 0
    section = _methodik_section((out / "methodik.html").read_text(encoding="utf-8"), "signal-folge")

    assert 'Bei jedem Monatsultimo mit „steigend"' in section
    assert "30 Tage (1 Monat) bzw. 365 Tage (12 Monate)" in section
    assert "letzten Preis am oder vor dem jeweiligen Datum" in section
    assert "Signale innerhalb einer laufenden Haltedauer werden übersprungen" in section
    assert "Ohne Signal bleibt das Kapital in Bargeld" in section
    assert "nie leerverkauft" in section
    assert "nie vorzeitig beendet" in section
    assert "Transaktionskosten und Zinsen auf Bargeld werden ignoriert" in section
    assert "Buy&amp;Hold kauft am Fensterbeginn" in section
    assert "Beide Kurven starten bei 100" in section
    assert "zum letzten verfügbaren Preis markiert" in section
    assert "dieser Endwert ist unrealisiert" in section
    assert "365,25 Tagen je Jahr" in section


def test_tc_2_42_wilson_explanation_and_config_constants(
    snapshot_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_cli: RunCli,
) -> None:
    """A-8/D-27: raw hits/n basis, z = 1,96, unclamped bounds, n >= 20 gate."""

    code, out = run_cli(snapshot_dir)
    assert code == 0
    section = _methodik_section(
        (out / "methodik.html").read_text(encoding="utf-8"), "konfidenzintervall"
    )
    assert "95-%-Konfidenzintervall nach Wilson" in section
    assert "aus den rohen Treffern und der Stichprobe n" in section
    assert "Punktquote wird dafür nicht begrenzt" in section
    assert "z = 1,96" in section
    assert f"nie auf {config.PROBABILITY_MIN}–{config.PROBABILITY_MAX} % gestutzt" in section
    assert (
        f"Unter n ≥ {config.MIN_BAND_SAMPLE_SIZE} zeigt die Seite weder Trefferquote noch Intervall"
        in section
    )

    # The displayed z follows the config constant (D-06), like the gate above.
    monkeypatch.setattr(config, "WILSON_Z", 2.5)
    changed_code, changed_out = run_cli(snapshot_dir, out_name="changed")
    assert changed_code == 0
    changed = (changed_out / "methodik.html").read_text(encoding="utf-8")
    assert "z = 2,50" in changed
    assert "z = 1,96" not in changed


def test_tc_2_43_recompute_caveat_stays(snapshot_dir: Path, run_cli: RunCli) -> None:
    """D-28: recomputed-not-as-published and revisions can shift a marker."""

    code, out = run_cli(snapshot_dir)
    assert code == 0
    section = _methodik_section((out / "methodik.html").read_text(encoding="utf-8"), "veraenderung")
    assert (
        "aus dem aktuellen Rohdaten-Schnappschuss zum damaligen Datenstand neu berechnet" in section
    )
    assert "nicht aus der damaligen Veröffentlichung übernommen" in section
    assert (
        "Quellenrevisionen können den rückwirkend berechneten Stand deshalb vom damals "
        "veröffentlichten unterscheiden." in section
    )


def test_tc_2_44_band_tables_carry_interval_column_no_fixed_probability(
    tmp_path: Path,
    run_cli: RunCli,
) -> None:
    """FR-010/D-27: band tables keep Sample size, Hit rate, interval; no fixed table."""

    snapshot_dir = tmp_path / "backtest-snapshot"
    shutil.copytree(BACKTEST_FIXTURE_DIR, snapshot_dir)
    code, out = run_cli(snapshot_dir, run_date="2026-05-31")
    assert code == 0

    html = (out / "methodik.html").read_text(encoding="utf-8")
    tables = re.findall(r'<table class="backtest"[^>]*>(.*?)</table>', html, re.DOTALL)
    assert len(tables) == len(config.ASSETS) * len(config.HORIZONS)
    header = "<th>Score-Band</th><th>Stichprobe n</th><th>Trefferquote</th><th>95 %-KI</th>"
    for table in tables:
        assert header in table
        rows = re.findall(r"<tr [^>]*>(.*?)</tr>", table, re.DOTALL)
        assert rows
        for row in rows:
            assert len(_TABLE_CELL.findall(row)) == 4

    # The fixed Probability table is gone: no mapping table, no data rows.
    assert _PROBABILITY_ROW.search(html) is None
    assert "data-probability" not in html
    assert re.search(r'<table class="probability"', html) is None
    assert "Wahrscheinlichkeitstabelle" not in html
