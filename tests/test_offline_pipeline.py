"""Acceptance tests for ticket #2 (QA design TC-2.01..TC-2.13).

Every test drives the offline entry point or a pure scoring unit with a
synthetic snapshot copied into ``tmp_path``. Nothing asserts the contents of
the shipped ``data/raw`` snapshot (DoR: no shipped-data assertions).
"""

from __future__ import annotations

import hashlib
import itertools
import json
import re
import shutil
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from market_signals import config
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

    expected_horizons = {
        "gold": {"1m": ("steigend", 60), "12m": ("steigend", 65)},
        "bitcoin": {"1m": ("steigend", 65), "12m": ("steigend", 75)},
        "sp500": {"1m": ("steigend", 55), "12m": ("steigend", 55)},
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


def test_tc_2_07_probability_table_exactness() -> None:
    expected_1m = {
        -6: 25,
        -5: 25,
        -4: 30,
        -3: 35,
        -2: 40,
        -1: 45,
        0: 50,
        1: 55,
        2: 60,
        3: 65,
        4: 70,
        5: 75,
        6: 75,
    }
    expected_12m = {
        -6: 10,
        -5: 10,
        -4: 15,
        -3: 25,
        -2: 35,
        -1: 45,
        0: 50,
        1: 55,
        2: 65,
        3: 75,
        4: 85,
        5: 90,
        6: 90,
    }
    for score in range(config.SCORE_MIN, config.SCORE_MAX + 1):
        assert config.probability(score, "1m") == expected_1m[score]
        assert config.probability(score, "12m") == expected_12m[score]
    for horizon in config.HORIZONS:
        values = [config.probability(score, horizon.id) for score in range(-5, 6)]
        assert all(left < right for left, right in itertools.pairwise(values))
        assert all(config.PROBABILITY_MIN <= value <= config.PROBABILITY_MAX for value in values)
    falling = horizon_outlook(-2, config.HORIZON_BY_ID["12m"])
    assert falling.direction == "fallend"
    assert falling.probability == 65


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
    assert [horizon["probability"] for horizon in gold["horizons"]] == [55, 55]

    index_html = (out / "index.html").read_text(encoding="utf-8")
    assert "nicht verfügbar" in index_html
    assert "2 von 3 Indikatoren" in index_html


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
_PROBABILITY_ROW = re.compile(
    r'<tr data-horizon="([^"]+)" data-score="(-?\d+)" data-probability="(\d+)">'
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

    expected_probabilities = {
        (horizon.id, score, probability)
        for horizon in config.HORIZONS
        for score, probability in config.probability_rows(horizon.id)
    }
    actual_probabilities = {
        (match.group(1), int(match.group(2)), int(match.group(3)))
        for match in _PROBABILITY_ROW.finditer(methodik_html)
    }
    assert actual_probabilities == expected_probabilities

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
