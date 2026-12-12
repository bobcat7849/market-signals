"""Acceptance tests for ticket #3 (QA design TC-3.01..TC-3.08).

Every test drives ``backtest.py`` or the offline CLI with the synthetic
``tests/fixtures/backtest`` snapshot copied into ``tmp_path``. The expected
numbers are hand-computed from that fixture (design §7); nothing asserts the
contents of any shipped ``data/raw`` snapshot (DoR).
"""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

from market_signals import config
from market_signals.__main__ import main
from market_signals.backtest import (
    HorizonContribution,
    IndicatorContribution,
    band_hit_rates,
    buyhold_curve,
    combined_score_at,
    curve_metrics,
    fit_weights,
    follower_curve,
    month_ends,
    price_on_or_before,
    run_backtest,
    run_backtests,
    wilson_bounds,
    window_start,
)
from market_signals.indicators import compute_readings
from market_signals.render import render_site
from market_signals.score import asset_outlook
from market_signals.snapshot import Observation, load_snapshot

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "backtest"

RunCli = Callable[..., tuple[int, Path]]


@pytest.fixture
def backtest_snapshot_dir(tmp_path: Path) -> Path:
    destination = tmp_path / "backtest-snapshot"
    shutil.copytree(FIXTURE_DIR, destination)
    return destination


@pytest.fixture
def backtest_snapshot(backtest_snapshot_dir: Path) -> dict[str, list[Observation]]:
    return load_snapshot(backtest_snapshot_dir)


def _read_data(out_dir: Path) -> dict[str, Any]:
    return json.loads((out_dir / "data.json").read_text(encoding="utf-8"))


def _asset_map(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {asset["id"]: asset for asset in data["assets"]}


def _bands(asset: dict[str, Any], horizon_id: str) -> dict[int, dict[str, Any]]:
    backtest = asset["backtest"]
    assert backtest["available"] is True
    horizon = next(item for item in backtest["horizons"] if item["id"] == horizon_id)
    return {row["band"]: row for row in horizon["bands"]}


def _sample_sizes(assets: dict[str, dict[str, Any]]) -> dict[tuple[str, str, int], int]:
    return {
        (asset_id, horizon_id, band): row["sample_size"]
        for asset_id, asset in assets.items()
        for horizon_id in ("1m", "12m")
        for band, row in _bands(asset, horizon_id).items()
    }


def _append(
    observations: list[Observation],
    observation: Observation,
) -> list[Observation]:
    return sorted([*observations, observation])


def _band_signature(
    results: dict[str, Any],
) -> tuple[tuple[str, str, int, int, float | None], ...]:
    signature = []
    for asset_id, result in results.items():
        for horizon in result.horizons:
            for band in horizon.bands:
                signature.append(
                    (asset_id, horizon.horizon_id, band.band, band.sample_size, band.hit_rate)
                )
    return tuple(signature)


def _follower_signature(
    results: dict[str, Any],
) -> tuple[tuple[str, str, float | None, float | None], ...]:
    signature = []
    for asset_id, result in results.items():
        for follower in result.followers:
            signature.append(
                (
                    asset_id,
                    follower.horizon_id,
                    None if follower.signal is None else round(follower.signal.endwert, 6),
                    None
                    if follower.buy_and_hold is None
                    else round(follower.buy_and_hold.endwert, 6),
                )
            )
    return tuple(signature)


# --- TC-3.01 ----------------------------------------------------------------

# Hand-computed from the fixture: gold's real yield is +1 (0.50) and steps to
# -2 (2.60) on 2025-06-30, so the weighted Combined score is +2/3 through
# 2025-06 and -1/3 from 2025-07 (the 2-day lag hides each month-end observation
# at that month); D-25 maps those to bands +2 and -1. Bitcoin's old sums +2 and
# +3 pool into D-25 band +2; S&P 500's old sums -4 and -2 pool into -2.
# D-23's gate hides the Hit rate below n = 20; the counts stay hand-computed.
GOLD_BANDS = {
    "1m": {-1: (9, None), 2: (30, 76.666667)},
    "12m": {2: (28, 64.285714)},
}
BITCOIN_BANDS = {
    "1m": {1: (9, None), 2: (18, None)},
    "12m": {1: (9, None), 2: (7, None)},
}
SP500_BANDS = {
    "1m": {-2: (18, None), -1: (1, None)},
    "12m": {-2: (7, None), -1: (1, None)},
}
EXPECTED_BANDS = {
    "gold": GOLD_BANDS,
    "bitcoin": BITCOIN_BANDS,
    "sp500": SP500_BANDS,
}


def test_tc_3_01_hand_computed_replay(
    backtest_snapshot_dir: Path,
    run_cli: RunCli,
) -> None:
    code, out = run_cli(backtest_snapshot_dir, run_date="2026-05-31")
    assert code == 0
    assets = _asset_map(_read_data(out))

    for asset_id, horizons in EXPECTED_BANDS.items():
        for horizon_id in ("1m", "12m"):
            rows = _bands(assets[asset_id], horizon_id)
            expected = horizons.get(horizon_id, {})
            for band in (entry.score for entry in config.COMBINED_SCORE_BANDS):
                row = rows[band]
                if band in expected:
                    sample_size, hit_rate = expected[band]
                    assert row["sample_size"] == sample_size, (asset_id, horizon_id, band)
                    if hit_rate is None:
                        assert row["hit_rate"] is None, (asset_id, horizon_id, band)
                    else:
                        assert row["hit_rate"] == pytest.approx(hit_rate)
                else:
                    assert row["sample_size"] == 0, (asset_id, horizon_id, band)
                    assert row["hit_rate"] is None

    # The Asset card shows the current band's n and Hit rate next to each
    # Probability (FR-005, D-23): gold's current weighted Combined score is
    # -1/3 at 2026-05-31 (band -1), and its n = 9 is below the gate, so no
    # frequency shows.
    assert assets["gold"]["combined_score"] == pytest.approx(-1 / 3, abs=1e-6)
    for horizon in assets["gold"]["horizons"]:
        if horizon["id"] == "1m":
            assert horizon["sample_size"] == 9
            assert horizon["hit_rate"] is None
            assert horizon["probability"] is None

    index_html = (out / "index.html").read_text(encoding="utf-8")
    assert "Backtest-Fenster: 2023-01-31 bis 2026-05-31" in index_html
    assert "Trefferquote – · n = 9" in index_html


# --- TC-3.02 ----------------------------------------------------------------


def test_tc_3_02_release_lag_gating(
    backtest_snapshot: dict[str, list[Observation]],
) -> None:
    gold = config.ASSET_BY_ID["gold"]
    may = date(2026, 5, 31)
    june = date(2026, 6, 30)

    # WGC observation dated 2026-04-01 with its 70-day lag is usable from
    # 2026-06-10: invisible at the 2026-05 month-end, visible at 2026-06.
    wgc_snapshot = dict(backtest_snapshot)
    wgc_snapshot["WGC_CB_DEMAND"] = _append(
        backtest_snapshot["WGC_CB_DEMAND"], Observation(date(2026, 4, 1), 500.0)
    )
    assert combined_score_at(gold, wgc_snapshot, may) == pytest.approx(-1 / 3, abs=1e-6)
    assert combined_score_at(gold, wgc_snapshot, june) == pytest.approx(0.0)

    # A 30-day-lag monthly series (M2SL): the 2024-01-15 observation is
    # invisible on 2024-01-31 and visible on 2024-02-29.
    bitcoin = config.ASSET_BY_ID["bitcoin"]
    m2_snapshot = dict(backtest_snapshot)
    m2_snapshot["M2SL"] = _append(backtest_snapshot["M2SL"], Observation(date(2024, 1, 15), 118.0))
    assert combined_score_at(bitcoin, m2_snapshot, date(2024, 1, 31)) == pytest.approx(
        1 / 3, abs=1e-6
    )
    assert combined_score_at(bitcoin, m2_snapshot, date(2024, 2, 29)) == pytest.approx(
        2 / 3, abs=1e-6
    )


# --- TC-3.03 ----------------------------------------------------------------


def test_lookahead_canary_shifted_series_diverges(
    backtest_snapshot: dict[str, list[Observation]],
) -> None:
    """NFR-004 canary: shifted history must not replay like the real history.

    The second run moves one series' values 12 months into the past, leaking
    the future into history. A correct per-month cutoff makes the two replays
    differ; if the cutoff is removed or broken the runs converge and this test
    fails, exactly as NFR-004 demands.
    """

    shifted = dict(backtest_snapshot)
    shifted["DFII10"] = [
        Observation(observation.date - timedelta(days=365), observation.value)
        for observation in backtest_snapshot["DFII10"]
    ]

    original_results = run_backtests(backtest_snapshot, date(2026, 5, 31))
    shifted_results = run_backtests(shifted, date(2026, 5, 31))
    assert _band_signature(original_results) != _band_signature(shifted_results)


# --- TC-3.04 ----------------------------------------------------------------


def test_tc_3_04_score_zero_months_excluded(
    backtest_snapshot: dict[str, list[Observation]],
    backtest_snapshot_dir: Path,
    run_cli: RunCli,
) -> None:
    sp500 = config.ASSET_BY_ID["sp500"]
    # The engineered stretch: CAPE's latest value is its historical minimum
    # (+2), Buffett's ratio its maximum (-2), the yield curve 0 -> S = 0.
    for month in (date(2023, 6, 30), date(2024, 6, 30)):
        assert combined_score_at(sp500, backtest_snapshot, month) == pytest.approx(0.0)

    code, out = run_cli(backtest_snapshot_dir, run_date="2026-05-31")
    assert code == 0
    asset = _asset_map(_read_data(out))["sp500"]
    for horizon_id in ("1m", "12m"):
        rows = _bands(asset, horizon_id)
        # S = 0 is selected before banding and never gets a band row.
        assert 0 not in rows
    # 19 months have a prediction and an outcome; the s=0 months (plus the
    # outcome-less last months) never inflate any band.
    assert sum(row["sample_size"] for row in _bands(asset, "1m").values()) == 19
    assert sum(row["sample_size"] for row in _bands(asset, "12m").values()) == 8

    methodik_html = (out / "methodik.html").read_text(encoding="utf-8")
    assert "Monate mit kombiniertem Score 0 werden ausgeschlossen" in methodik_html
    assert "keine Richtung vorhersagen" in methodik_html


# --- TC-3.05 ----------------------------------------------------------------


def test_tc_3_05_horizon_truncation_is_per_horizon(
    backtest_snapshot_dir: Path,
    run_cli: RunCli,
) -> None:
    code, out = run_cli(backtest_snapshot_dir, run_date="2026-05-31")
    assert code == 0
    assets = _asset_map(_read_data(out))

    # Data end is 2026-05-29: months whose t+365 target lies past it leave the
    # 12-month Sample size while staying in the 1-month one. Exclusion is per
    # Horizon, never global.
    expected = {
        ("gold", 2): (30, 28),
        ("bitcoin", 2): (18, 7),
        ("sp500", -2): (18, 7),
    }
    for (asset_id, band), (one_month, twelve_months) in expected.items():
        rows_1m = _bands(assets[asset_id], "1m")
        rows_12m = _bands(assets[asset_id], "12m")
        assert rows_1m[band]["sample_size"] == one_month
        assert rows_12m[band]["sample_size"] == twelve_months
        assert rows_12m[band]["sample_size"] < rows_1m[band]["sample_size"]
    # A band that only exists in the recent window has no 12-month sample at
    # all, while the same band is measured for 1 month.
    assert _bands(assets["gold"], "12m")[-1]["sample_size"] == 0
    assert _bands(assets["gold"], "1m")[-1]["sample_size"] == 9


# --- TC-3.06 ----------------------------------------------------------------


def test_tc_3_06_windows_rendered_and_computed(
    backtest_snapshot: dict[str, list[Observation]],
    backtest_snapshot_dir: Path,
    run_cli: RunCli,
) -> None:
    code, out = run_cli(backtest_snapshot_dir, run_date="2026-05-31")
    assert code == 0
    assets = _asset_map(_read_data(out))

    expected = {
        "gold": ("2023-01-31", "2026-05-31"),
        "bitcoin": ("2024-01-31", "2026-05-31"),
        "sp500": ("2023-01-31", "2026-05-31"),
    }
    for asset_id, (start, end) in expected.items():
        backtest = assets[asset_id]["backtest"]
        assert backtest["window_start"] == start
        assert backtest["window_end"] == end

    # The window is computed, not hard-coded: it equals the first month-end
    # where the gating indicator is usable (bitcoin's funding needs its
    # 90-day warm-up, so its window starts later than gold's).
    prices_gold = backtest_snapshot["PRICE_GOLD"]
    prices_bitcoin = backtest_snapshot["PRICE_BITCOIN"]
    assert window_start(
        config.ASSET_BY_ID["gold"], backtest_snapshot, prices_gold[-1].date
    ) == date(2023, 1, 31)
    assert window_start(
        config.ASSET_BY_ID["bitcoin"], backtest_snapshot, prices_bitcoin[-1].date
    ) == date(2024, 1, 31)
    assert (
        assets["bitcoin"]["backtest"]["window_start"] != assets["gold"]["backtest"]["window_start"]
    )

    index_html = (out / "index.html").read_text(encoding="utf-8")
    methodik_html = (out / "methodik.html").read_text(encoding="utf-8")
    assert "Backtest-Fenster: 2023-01-31 bis 2026-05-31" in index_html
    assert "Backtest-Fenster: 2024-01-31 bis 2026-05-31" in index_html
    assert "Fenster: 2024-01-31 bis 2026-05-31" in methodik_html
    assert "Fenster: 2023-01-31 bis 2026-05-31" in methodik_html


# --- TC-3.07 ----------------------------------------------------------------


def test_tc_3_07_outcome_price_on_gap_days(
    backtest_snapshot: dict[str, list[Observation]],
) -> None:
    prices = [
        Observation(date(2024, 1, 1), 10.0),
        Observation(date(2024, 1, 8), 12.0),
    ]
    # A target inside the gap uses the last available price on or before it.
    assert price_on_or_before(prices, date(2024, 1, 5)) == Observation(date(2024, 1, 1), 10.0)
    # A target before the first price has nothing to use.
    assert price_on_or_before(prices, date(2023, 12, 31)) is None

    # A month with no price at or before it is excluded from the Sample size.
    gapped = dict(backtest_snapshot)
    gapped["PRICE_GOLD"] = [
        observation
        for observation in backtest_snapshot["PRICE_GOLD"]
        if observation.date > date(2023, 1, 31)
    ]
    result = run_backtest(config.ASSET_BY_ID["gold"], gapped, date(2026, 5, 31))
    one_month = result.horizon("1m")
    assert one_month is not None
    band = one_month.for_band(2)
    assert band is not None
    assert band.sample_size == 29


# --- TC-3.08 ----------------------------------------------------------------

_BACKTEST_ROW = re.compile(
    r'<tr data-asset="([^"]+)" data-horizon="([^"]+)" data-band="(-?\d+)" '
    r'data-n="(\d+)" data-hit-rate="([^"]*)">'
)


def test_tc_3_08_full_band_table_including_empty_bands(
    backtest_snapshot_dir: Path,
    run_cli: RunCli,
) -> None:
    code, out = run_cli(backtest_snapshot_dir, run_date="2026-05-31")
    assert code == 0
    methodik_html = (out / "methodik.html").read_text(encoding="utf-8")
    rows = [
        (match.group(1), match.group(2), int(match.group(3)), int(match.group(4)), match.group(5))
        for match in _BACKTEST_ROW.finditer(methodik_html)
    ]
    # Every Asset and Horizon lists every published Score band, even empty.
    band_ids = tuple(entry.score for entry in config.COMBINED_SCORE_BANDS)
    assert len(rows) == len(config.ASSETS) * len(config.HORIZONS) * len(band_ids)
    seen = {(asset_id, horizon_id, band) for asset_id, horizon_id, band, _, _ in rows}
    expected = {
        (asset.id, horizon.id, band)
        for asset in config.ASSETS
        for horizon in config.HORIZONS
        for band in band_ids
    }
    assert seen == expected

    # Empty bands render honestly instead of being hidden. Non-empty cells:
    # gold 2+1, bitcoin 2+2, sp500 2+2 = 11 of 36.
    assert sum(1 for *_, sample_size, _ in rows if sample_size == 0) == 36 - 11
    # S = 0 is selected before banding and never gets a band row.
    assert all(band != 0 for _, _, band, _, _ in rows)
    assert "Stichprobe n" in methodik_html

    # D-23's gate is visible in the one table: below n = 20 the Hit rate is
    # blank, at or above it the derived percentage displays.
    for _, _, _, sample_size, hit_rate in rows:
        if sample_size >= config.MIN_BAND_SAMPLE_SIZE:
            assert hit_rate != ""
        else:
            assert hit_rate == ""


# --- #13.2 / D-23: the Backtest tables are the probability source ----------


def test_d23_methodik_backtest_section_pins_the_source_and_gate(
    backtest_snapshot_dir: Path,
    run_cli: RunCli,
) -> None:
    code, out = run_cli(backtest_snapshot_dir, run_date="2026-05-31")
    assert code == 0
    methodik_html = (out / "methodik.html").read_text(encoding="utf-8")
    intro = methodik_html.split('<section id="backtest">', 1)[1].split("</p>", 1)[0]

    # D-23: the per-band n/Hit-rate tables are named as the probability
    # source, and the gate is the rendered config value.
    assert "Quelle der angezeigten Wahrscheinlichkeit" in intro
    assert "Jedes Score-Band erscheint mit seiner Stichprobe n" in intro
    assert f"n ≥ {config.MIN_BAND_SAMPLE_SIZE}" in intro

    # The wording matches the rendered rows: every band below the gate keeps
    # its n and shows „–" in the rate column.
    rows = list(_BACKTEST_ROW.finditer(methodik_html))
    assert rows
    assert any(int(match.group(4)) < config.MIN_BAND_SAMPLE_SIZE for match in rows)
    for match in rows:
        sample_size = int(match.group(4))
        row = methodik_html[match.start() : methodik_html.index("</tr>", match.end())]
        if sample_size < config.MIN_BAND_SAMPLE_SIZE:
            assert match.group(5) == ""
            assert "<td>–</td>" in row
        else:
            assert match.group(5) != ""
            assert "<td>–</td>" not in row

    # #24 / D-27: the same one BandResult derivation feeds the new interval
    # column and the explanation; the bounds are never clamped.
    assert methodik_html.count("<th>95 %-KI</th>") == len(config.ASSETS) * len(config.HORIZONS)
    interval_section = methodik_html.split('<section id="konfidenzintervall">', 1)[1]
    assert "z = 1,96" in interval_section
    assert f"nie auf {config.PROBABILITY_MIN}–{config.PROBABILITY_MAX} % gestutzt" in (
        interval_section
    )
    results = run_backtests(load_snapshot(backtest_snapshot_dir), date(2026, 5, 31))
    for match in rows:
        result = results[match.group(1)].horizon(match.group(2))
        assert result is not None
        band = result.for_band(int(match.group(3)))
        assert band is not None
        row = methodik_html[match.start() : methodik_html.index("</tr>", match.end())]
        if band.interval_low is None or band.interval_high is None:
            assert "<td>–</td>" in row
        else:
            low = f"{band.interval_low:.1f}".replace(".", ",")
            high = f"{band.interval_high:.1f}".replace(".", ",")
            assert f"<td>{low}–{high} %</td>" in row


# --- D-23 calibration gate and clamp at the exact n = 19/20 boundary -------


def _months_later(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 + months
    year, month0 = divmod(index, 12)
    next_month = date(year + (month0 + 1) // 12, (month0 + 1) % 12 + 1, 1)
    return next_month - timedelta(days=1)


def _calibration_snapshot(
    months: int,
    *,
    rising: bool,
) -> tuple[dict[str, list[Observation]], date]:
    """Gold-only synthetic history whose current band fills exactly ``months`` times.

    The three gold indicators are constant (+1, 0, +1 -> weighted S = +2/3),
    so every simulated month lands in D-25 band +2. The 70-day WGC lag and the
    3-month average put the window start at 2023-05-31.
    """

    run_date = _months_later(date(2023, 5, 31), months - 1)
    monthly = month_ends(date(2023, 1, 31), run_date)
    snapshot = {
        "DFII10": [Observation(day, 0.50) for day in monthly],
        "DTWEXBGS": [Observation(day, 115.0) for day in monthly],
        "WGC_CB_DEMAND": [Observation(date(day.year, day.month, 1), 50.0) for day in monthly],
    }
    prices = []
    day = date(2023, 1, 1)
    step = 0
    while day <= run_date + timedelta(days=31):
        value = 1000.0 + step if rising else 10000.0 - step
        prices.append(Observation(day, value))
        day += timedelta(days=1)
        step += 1
    snapshot["PRICE_GOLD"] = prices
    return snapshot, run_date


def _render_calibration(out_dir: Path, months: int, *, rising: bool) -> dict[str, Any]:
    snapshot, run_date = _calibration_snapshot(months, rising=rising)
    asset = config.ASSET_BY_ID["gold"]
    backtest = run_backtest(asset, snapshot, run_date)
    outlook = asset_outlook(
        asset,
        compute_readings(asset, snapshot, run_date),
        band_hit_rates(backtest),
    )
    render_site((outlook,), {"gold": backtest}, run_date, out_dir)
    return _read_data(out_dir)


def _horizon(asset: dict[str, Any], horizon_id: str) -> dict[str, Any]:
    return next(horizon for horizon in asset["horizons"] if horizon["id"] == horizon_id)


def test_d23_gate_and_clamp_at_the_boundary(tmp_path: Path) -> None:
    # n = 19 with 19 raw hits: the gate suppresses the frequency end to end.
    out = tmp_path / "n19"
    data = _render_calibration(out, 19, rising=True)
    one_month = _horizon(_asset_map(data)["gold"], "1m")
    assert one_month["band"] == 2
    assert one_month["sample_size"] == 19
    assert one_month["hit_rate"] is None
    assert one_month["probability"] is None
    index_html = (out / "index.html").read_text(encoding="utf-8")
    assert "steigend · –" in index_html
    assert "Trefferquote – · n = 19" in index_html
    methodik_html = (out / "methodik.html").read_text(encoding="utf-8")
    n19_row = re.search(
        r'<tr data-asset="gold" data-horizon="1m" data-band="2" data-n="19" '
        r'data-hit-rate="">.*?</tr>',
        methodik_html,
        re.DOTALL,
    )
    assert n19_row is not None
    assert "<td>–</td>" in n19_row.group(0)

    # n = 20 with 20 raw hits clamps to 95,0 on both displays.
    out = tmp_path / "n20-hits"
    data = _render_calibration(out, 20, rising=True)
    one_month = _horizon(_asset_map(data)["gold"], "1m")
    assert one_month["sample_size"] == 20
    assert one_month["hit_rate"] == pytest.approx(95.0)
    assert one_month["probability"] == pytest.approx(95.0)
    index_html = (out / "index.html").read_text(encoding="utf-8")
    assert "steigend · 95,0 %" in index_html
    assert "Trefferquote 95,0 % (95 %-KI 83,9–100,0 %) · n = 20" in index_html
    methodik_html = (out / "methodik.html").read_text(encoding="utf-8")
    assert 'data-n="20" data-hit-rate="95.000000"' in methodik_html
    assert "<td>95,0 %</td>" in methodik_html

    # n = 20 with 0 raw hits clamps to 5,0 on both displays.
    out = tmp_path / "n20-misses"
    data = _render_calibration(out, 20, rising=False)
    one_month = _horizon(_asset_map(data)["gold"], "1m")
    assert one_month["sample_size"] == 20
    assert one_month["hit_rate"] == pytest.approx(5.0)
    assert one_month["probability"] == pytest.approx(5.0)
    index_html = (out / "index.html").read_text(encoding="utf-8")
    assert "steigend · 5,0 %" in index_html
    assert "Trefferquote 5,0 % (95 %-KI 0,0–16,1 %) · n = 20" in index_html
    methodik_html = (out / "methodik.html").read_text(encoding="utf-8")
    assert 'data-n="20" data-hit-rate="5.000000"' in methodik_html
    assert "<td>5,0 %</td>" in methodik_html


# --- #12 window end / rerun integrity (design §7, NFR-004) ------------------


def test_mid_month_datenstand_ends_window_at_run_date(
    backtest_snapshot: dict[str, list[Observation]],
    backtest_snapshot_dir: Path,
    run_cli: RunCli,
) -> None:
    """The displayed window ends at the Datenstand, not at its month-end.

    The fixture's prices end 2026-05-29, so the old ``month_end(data_end)``
    rendering showed „bis 2026-05-31" — a future month-end. The run date
    2026-05-15 must also keep the simulated grid at the last month-end on or
    before it, 2026-04-30.
    """

    code, out = run_cli(backtest_snapshot_dir, run_date="2026-05-15")
    assert code == 0
    assets = _asset_map(_read_data(out))
    for asset in assets.values():
        assert asset["backtest"]["window_end"] == "2026-05-15"

    mid_month = run_backtests(backtest_snapshot, date(2026, 5, 15))
    last_month_end = run_backtests(backtest_snapshot, date(2026, 4, 30))
    assert _band_signature(mid_month) == _band_signature(last_month_end)


def test_rerun_past_datenstand_reproduces_the_truncated_grid(
    backtest_snapshot_dir: Path,
    tmp_path: Path,
    run_cli: RunCli,
) -> None:
    """NFR-004: a past Datenstand reproduces exactly the counts it knew.

    The early run (2026-04-30) is the truncated-grid reference: its simulated
    months stop at the Datenstand. The truncated snapshot cuts every series at
    2026-04-30 — exactly the data that run could know — so replaying it from
    the later 2026-06-30 Datenstand must reproduce the early counts band for
    band, not add a differential. Under the old data-end-derived grid the
    window ran to `month_end(price data end)` (2026-05-31) and the late window
    to 2026-04-30, so both pins below fail.
    """

    early_code, early_out = run_cli(backtest_snapshot_dir, out_name="early", run_date="2026-04-30")
    assert early_code == 0
    early = _asset_map(_read_data(early_out))
    for asset in early.values():
        assert asset["backtest"]["window_end"] == "2026-04-30"

    truncated_dir = tmp_path / "truncated"
    shutil.copytree(backtest_snapshot_dir, truncated_dir)
    cutoff = date(2026, 4, 30)
    for csv_path in truncated_dir.glob("*.csv"):
        lines = csv_path.read_text(encoding="utf-8").splitlines()
        kept = [
            line
            for line in lines[1:]
            if line and date.fromisoformat(line.split(",", 1)[0]) <= cutoff
        ]
        csv_path.write_text("\n".join([lines[0], *kept]) + "\n", encoding="utf-8")

    late_code, late_out = run_cli(truncated_dir, out_name="late", run_date="2026-06-30")
    assert late_code == 0
    late = _asset_map(_read_data(late_out))
    for asset in late.values():
        assert asset["backtest"]["window_end"] == "2026-06-30"

    assert _sample_sizes(late) == _sample_sizes(early)


# --- #18 / D-26: Signal-Folge versus Buy&Hold (TC-3.09..TC-3.16) -----------


def test_tc_3_09_single_hold_closed_form() -> None:
    start = date(2024, 1, 1)
    run_date = date(2024, 2, 15)
    prices = [
        Observation(date(2023, 12, 29), 100.0),
        Observation(date(2024, 1, 10), 110.0),
        Observation(date(2024, 1, 31), 130.0),
        Observation(date(2024, 2, 15), 140.0),
    ]
    curve = follower_curve(prices, {date(2024, 1, 1): 2.0 / 3.0}, 30, start, run_date)
    buyhold = buyhold_curve(prices, start, run_date)
    assert curve is not None
    assert buyhold is not None
    signal = curve_metrics(curve, start, run_date)
    hold = curve_metrics(buyhold, start, run_date)

    # Entry = last price on or before the signal (2023-12-29, 100), exit =
    # last on or before 2024-01-31 (130): Endwert = 100 * 130 / 100.
    assert signal.endwert == pytest.approx(130.0)
    # CAGR over Datenstand - window start = 45 days.
    assert signal.cagr == pytest.approx(1.3 ** (365.25 / 45.0) - 1.0)
    # Buy&Hold buys at the window start, marks to the Datenstand.
    assert hold.endwert == pytest.approx(140.0)
    assert hold.cagr == pytest.approx(1.4 ** (365.25 / 45.0) - 1.0)


def test_tc_3_10_steigend_inside_hold_never_reenters() -> None:
    start = date(2024, 1, 1)
    run_date = date(2024, 2, 15)
    prices = [
        Observation(date(2023, 12, 29), 100.0),
        Observation(date(2024, 1, 10), 110.0),
        Observation(date(2024, 1, 31), 130.0),
        Observation(date(2024, 2, 15), 140.0),
    ]
    single = follower_curve(prices, {date(2024, 1, 1): 1.0}, 30, start, run_date)
    inside = follower_curve(
        prices,
        {date(2024, 1, 1): 1.0, date(2024, 1, 15): 1.0},
        30,
        start,
        run_date,
    )
    assert single is not None
    assert inside is not None
    # 2024-01-15 lies strictly inside [2024-01-01, 2024-01-31): skipped.
    assert inside == single


def test_tc_3_11_signal_at_hold_end_starts_a_new_hold() -> None:
    start = date(2024, 1, 1)
    run_date = date(2024, 3, 10)
    prices = [
        Observation(date(2023, 12, 29), 100.0),
        Observation(date(2024, 1, 31), 130.0),
        Observation(date(2024, 2, 15), 135.0),
        Observation(date(2024, 3, 4), 150.0),
        Observation(date(2024, 3, 10), 160.0),
    ]
    curve = follower_curve(
        prices,
        {date(2024, 1, 1): 1.0, date(2024, 1, 31): 1.0},
        30,
        start,
        run_date,
    )
    assert curve is not None
    metrics = curve_metrics(curve, start, run_date)

    # Hold 1: 100 -> 130. The signal exactly at 2024-01-31 — the end of the
    # half-open [2024-01-01, 2024-01-31) — starts hold 2 at 130, exited at
    # 135: 100 * 130/100 * 135/130 = 135. A skipped re-entry would stop at 130.
    assert metrics.endwert == pytest.approx(135.0)
    assert abs(metrics.endwert - 130.0) > 1e-9
    # Afterwards cash: the later 150/160 prices never mark the curve.
    assert curve[-1][0] == run_date
    assert curve[-1][1] == pytest.approx(135.0)


def test_tc_3_12_cash_spells_stay_flat_and_never_short() -> None:
    start = date(2024, 1, 1)
    run_date = date(2024, 3, 31)
    prices = [
        Observation(date(2023, 12, 29), 100.0),
        Observation(date(2024, 1, 31), 130.0),
        Observation(date(2024, 2, 15), 90.0),
        Observation(date(2024, 3, 31), 60.0),
    ]
    signals = {date(2024, 1, 1): 1.0, date(2024, 2, 1): -1.0, date(2024, 3, 1): 0.0}
    curve = follower_curve(prices, signals, 30, start, run_date)
    buyhold = buyhold_curve(prices, start, run_date)
    assert curve is not None
    assert buyhold is not None

    signal = curve_metrics(curve, start, run_date)
    assert signal.endwert == pytest.approx(130.0)
    # From 2024-01-31 the follower is flat in cash: the 90/60 fall never moves
    # it and a fallend/„ausgewogen" month never shorts or exits early.
    after_exit = [(day, value) for day, value in curve if day >= date(2024, 1, 31)]
    assert after_exit
    assert all(value == pytest.approx(130.0) for _, value in after_exit)
    assert signal.max_drawdown == pytest.approx(0.0)

    hold = curve_metrics(buyhold, start, run_date)
    assert hold.endwert == pytest.approx(60.0)
    assert hold.max_drawdown == pytest.approx((130.0 - 60.0) / 130.0)


def test_tc_3_13_unfinished_hold_marks_at_last_available_price() -> None:
    start = date(2024, 1, 1)
    run_date = date(2024, 2, 15)
    prices = [
        Observation(date(2023, 12, 29), 100.0),
        Observation(date(2024, 1, 31), 130.0),
        Observation(date(2024, 2, 15), 140.0),
    ]
    curve = follower_curve(prices, {date(2024, 1, 1): 1.0}, 365, start, run_date)
    assert curve is not None
    # Exit target 2024-12-31 lies past the Datenstand: the open hold marks at
    # the last price on or before 2024-02-15.
    assert curve[-1][0] == date(2024, 2, 15)
    assert curve[-1][1] == pytest.approx(140.0)
    assert curve_metrics(curve, start, run_date).endwert == pytest.approx(140.0)


def test_tc_3_14_cagr_and_drawdown_closed_forms() -> None:
    start = date(2024, 1, 1)
    run_date = date(2024, 1, 4)
    days = (run_date - start).days
    assert days == 3

    prices = [
        Observation(date(2024, 1, 1), 100.0),
        Observation(date(2024, 1, 2), 110.0),
        Observation(date(2024, 1, 3), 90.0),
        Observation(date(2024, 1, 4), 120.0),
    ]
    buyhold = buyhold_curve(prices, start, run_date)
    assert buyhold is not None
    hold = curve_metrics(buyhold, start, run_date)
    assert hold.endwert == pytest.approx(120.0)
    assert hold.cagr == pytest.approx(1.2 ** (365.25 / days) - 1.0)
    assert hold.max_drawdown == pytest.approx((110.0 - 90.0) / 110.0)

    # The follower inside one hold marks the same ramp; a monotone rise has no
    # drawdown.
    follower = follower_curve(prices, {date(2024, 1, 1): 1.0}, 30, start, run_date)
    assert follower is not None
    follower_metrics = curve_metrics(follower, start, run_date)
    assert follower_metrics.endwert == pytest.approx(120.0)
    assert follower_metrics.max_drawdown == pytest.approx((110.0 - 90.0) / 110.0)

    rising = [
        Observation(date(2024, 1, 1), 100.0),
        Observation(date(2024, 1, 2), 105.0),
        Observation(date(2024, 1, 3), 110.0),
        Observation(date(2024, 1, 4), 120.0),
    ]
    rising_hold = buyhold_curve(rising, start, run_date)
    assert rising_hold is not None
    assert curve_metrics(rising_hold, start, run_date).max_drawdown == pytest.approx(0.0)


def test_tc_3_15_no_prices_unavailable_short_window_still_compares(
    backtest_snapshot: dict[str, list[Observation]],
) -> None:
    without_prices = dict(backtest_snapshot)
    del without_prices["PRICE_GOLD"]
    unavailable = run_backtest(config.ASSET_BY_ID["gold"], without_prices, date(2026, 5, 31))
    assert unavailable.available is False
    assert unavailable.followers == ()

    # A 12-month window is below the A-8 n >= 20 gate; the descriptive
    # comparison still shows (D-26).
    snapshot, run_date = _calibration_snapshot(12, rising=True)
    result = run_backtest(config.ASSET_BY_ID["gold"], snapshot, run_date)
    assert result.available is True
    assert len(result.followers) == len(config.HORIZONS)
    for follower in result.followers:
        assert follower.available is True
        assert follower.signal is not None
        assert follower.buy_and_hold is not None
    assert all(band.hit_rate is None for horizon in result.horizons for band in horizon.bands)


def test_tc_3_16_canary_covers_the_follower_comparison(
    backtest_snapshot: dict[str, list[Observation]],
) -> None:
    shifted = dict(backtest_snapshot)
    shifted["PRICE_GOLD"] = [
        Observation(observation.date - timedelta(days=365), observation.value)
        for observation in backtest_snapshot["PRICE_GOLD"]
    ]
    original = run_backtests(backtest_snapshot, date(2026, 5, 31))
    leaked = run_backtests(shifted, date(2026, 5, 31))
    assert _follower_signature(original) != _follower_signature(leaked)

    for horizon_id in ("1m", "12m"):
        before = original["gold"].follower(horizon_id)
        after = leaked["gold"].follower(horizon_id)
        assert before is not None
        assert after is not None
        assert before.signal is not None
        assert after.signal is not None
        assert abs(before.signal.endwert - after.signal.endwert) > 1e-9
        assert before.buy_and_hold is not None
        assert after.buy_and_hold is not None
        assert abs(before.buy_and_hold.endwert - after.buy_and_hold.endwert) > 1e-9


# --- #19 / D-27: Wilson interval per band (TC-3.17..TC-3.21) ---------------


def _calibration_band(months: int, *, rising: bool) -> tuple[Any, Any, Any, Any]:
    snapshot, run_date = _calibration_snapshot(months, rising=rising)
    backtest = run_backtest(config.ASSET_BY_ID["gold"], snapshot, run_date)
    horizon = backtest.horizon("1m")
    assert horizon is not None
    band = horizon.for_band(2)
    assert band is not None
    return snapshot, run_date, backtest, band


def test_tc_3_17_wilson_20_of_20_worked_pin() -> None:
    assert config.WILSON_Z == 1.959963984540054
    _, _, _, band = _calibration_band(20, rising=True)
    assert (band.sample_size, band.hits) == (20, 20)
    assert band.hit_rate == pytest.approx(95.0)
    # Raw lower bound 1/(1 + z^2/n), raw upper bound exactly 100.
    assert band.interval_low == pytest.approx(100.0 / (1.0 + config.WILSON_Z**2 / 20.0))
    assert band.interval_high == pytest.approx(100.0)
    assert band.interval_display == "95,0 % (95 %-KI 83,9–100,0 %)"


def test_tc_3_18_gate_boundary_nineteen_versus_twenty() -> None:
    asset = config.ASSET_BY_ID["gold"]

    below_snapshot, below_date, below_backtest, below = _calibration_band(19, rising=True)
    assert below.sample_size == 19
    assert below.hit_rate is None
    assert below.interval_low is None
    assert below.interval_high is None
    assert below.interval_display is None
    below_outlook = asset_outlook(
        asset,
        compute_readings(asset, below_snapshot, below_date),
        band_hit_rates(below_backtest),
    )
    below_horizon = next(horizon for horizon in below_outlook.horizons if horizon.id == "1m")
    assert below_horizon.probability is None

    at_snapshot, at_date, at_backtest, at = _calibration_band(20, rising=True)
    assert at.sample_size == 20
    assert at.hit_rate is not None
    assert at.interval_low is not None
    assert at.interval_high is not None
    assert at.interval_display is not None
    at_outlook = asset_outlook(
        asset,
        compute_readings(asset, at_snapshot, at_date),
        band_hit_rates(at_backtest),
    )
    at_horizon = next(horizon for horizon in at_outlook.horizons if horizon.id == "1m")
    assert at_horizon.probability == pytest.approx(95.0)


def test_tc_3_19_bounds_are_never_clamped() -> None:
    # 0/20: the A-3 clamp lifts the point to 5,0 while the bounds stay 0,0-16,1.
    _, _, _, band = _calibration_band(20, rising=False)
    assert band.hit_rate == pytest.approx(5.0)
    assert band.interval_low == pytest.approx(0.0, abs=1e-9)
    assert band.interval_high == pytest.approx(16.1125, abs=1e-3)
    assert band.interval_display == "5,0 % (95 %-KI 0,0–16,1 %)"

    # 10/20: center exactly 0.5, bounds 29,9-70,1.
    bounds = wilson_bounds(10, 20)
    assert bounds is not None
    low, high = bounds
    assert low == pytest.approx(29.9298, abs=1e-4)
    assert high == pytest.approx(70.0702, abs=1e-4)
    assert (low + high) / 2.0 == pytest.approx(50.0, abs=1e-9)


def test_tc_3_20_one_derivation_feeds_every_consumer() -> None:
    snapshot, run_date = _calibration_snapshot(20, rising=True)
    asset = config.ASSET_BY_ID["gold"]
    backtest = run_backtest(asset, snapshot, run_date)
    horizon = backtest.horizon("1m")
    assert horizon is not None
    band = horizon.for_band(2)
    assert band is not None
    outlook = asset_outlook(
        asset,
        compute_readings(asset, snapshot, run_date),
        band_hit_rates(backtest),
    )
    one_month = next(item for item in outlook.horizons if item.id == "1m")
    # The headline Probability, the Trefferquote value, and the interval
    # string all read this one BandResult; #23 renders, never recomputes.
    assert one_month.probability == pytest.approx(95.0)
    assert band.hit_rate == pytest.approx(95.0)
    assert band.interval_display == "95,0 % (95 %-KI 83,9–100,0 %)"
    assert wilson_bounds(band.hits, band.sample_size) == pytest.approx(
        (band.interval_low, band.interval_high)
    )


def test_tc_3_21_ausgewogen_has_no_band_no_interval_no_percentage(
    backtest_snapshot: dict[str, list[Observation]],
) -> None:
    asset = config.ASSET_BY_ID["sp500"]
    run_date = date(2024, 6, 30)
    assert combined_score_at(asset, backtest_snapshot, run_date) == pytest.approx(0.0)
    backtest = run_backtest(asset, backtest_snapshot, run_date)
    outlook = asset_outlook(
        asset,
        compute_readings(asset, backtest_snapshot, run_date),
        band_hit_rates(backtest),
    )
    for horizon in outlook.horizons:
        assert horizon.band is None
        assert horizon.probability is None
    # No banded result carries an interval without a Hit rate.
    assert all(
        band.interval_display is None
        for result in backtest.horizons
        for band in result.bands
        if band.sample_size == 0
    )


# --- #20 / D-24: isolated contribution and the weight fit (TC-3.22..TC-3.27) --


def _contribution(
    indicator_id: str,
    one_month: tuple[int, int],
    twelve_months: tuple[int, int],
) -> IndicatorContribution:
    """One synthetic derivation row on the gold Asset; tuples are (hits, n)."""

    return IndicatorContribution(
        indicator_id,
        "gold",
        (
            HorizonContribution("1m", one_month[1], one_month[0]),
            HorizonContribution("12m", twelve_months[1], twelve_months[0]),
        ),
    )


def _horizon_contribution(
    contribution: IndicatorContribution,
    horizon_id: str,
) -> HorizonContribution:
    result = contribution.horizon(horizon_id)
    assert result is not None
    return result


def test_tc_3_22_formula_perfect_anti_and_coin_flip() -> None:
    asset = config.ASSET_BY_ID["gold"]
    contributions = (
        _contribution("real_yield", (100, 100), (100, 100)),
        _contribution("dollar_index", (0, 100), (0, 100)),
        _contribution("central_bank_demand", (50, 100), (50, 100)),
    )
    assert [contribution.raw for contribution in contributions] == pytest.approx([50, 0, 0])

    weights = fit_weights(asset, contributions)
    assert weights["real_yield"] == pytest.approx(1.0)
    assert weights["dollar_index"] == pytest.approx(0.0)
    assert weights["central_bank_demand"] == pytest.approx(0.0)

    # An anti-predictor is never inverted: 0 % and 40 % both stay raw 0, so a
    # |hit − 50 %| formula would fail this pin.
    assert _contribution("dollar_index", (0, 100), (0, 100)).raw == pytest.approx(0.0)
    assert _contribution("dollar_index", (40, 100), (40, 100)).raw == pytest.approx(0.0)


def test_tc_3_22_isolated_measurement_uses_own_sign_and_own_n() -> None:
    """The grid counts each indicator's own sign; sᵢ = 0 months are excluded."""

    asset = config.AssetSpec(
        "gold",
        "Gold",
        ("real_yield", "dollar_index", "central_bank_demand"),
    )
    months = month_ends(date(2023, 12, 31), date(2024, 12, 31))
    daily: list[Observation] = []
    day = date(2023, 12, 1)
    step = 0
    while day <= date(2026, 1, 31):
        daily.append(Observation(day, 1000.0 + step))
        day += timedelta(days=1)
        step += 1
    snapshot: dict[str, list[Observation]] = {
        # Constant +1 each month, and a rising price path: perfect predictor.
        "DFII10": [Observation(day, 0.50) for day in months],
        # Constant −2 each month against the same rise: anti-predictor.
        "DTWEXBGS": [Observation(day, 135.0) for day in months],
        # Mean of three 20s scores 0 every month: excluded from every n.
        "WGC_CB_DEMAND": [
            Observation(date(2023, 6, 1), 20.0),
            Observation(date(2023, 7, 1), 20.0),
            Observation(date(2023, 8, 1), 20.0),
        ],
        "PRICE_GOLD": daily,
    }

    result = run_backtest(asset, snapshot, date(2024, 12, 31))
    assert result.available is True
    contributions = {item.indicator_id: item for item in result.contributions}
    assert set(contributions) == set(asset.indicator_ids)

    perfect = contributions["real_yield"]
    assert _horizon_contribution(perfect, "1m").sample_size == 12
    assert _horizon_contribution(perfect, "1m").hits == 12
    assert _horizon_contribution(perfect, "12m").sample_size == 12
    assert _horizon_contribution(perfect, "12m").hits == 12
    anti = contributions["dollar_index"]
    assert _horizon_contribution(anti, "1m").sample_size == 12
    assert _horizon_contribution(anti, "1m").hits == 0
    zero = contributions["central_bank_demand"]
    assert _horizon_contribution(zero, "1m").sample_size == 0
    assert _horizon_contribution(zero, "1m").hit_rate is None

    weights = fit_weights(asset, result.contributions)
    assert weights == pytest.approx(
        {"real_yield": 1.0, "dollar_index": 0.0, "central_bank_demand": 0.0}
    )


def test_tc_3_23_normalization_and_both_horizon_mean() -> None:
    asset = config.ASSET_BY_ID["gold"]
    contributions = (
        _contribution("real_yield", (60, 100), (60, 100)),
        _contribution("dollar_index", (80, 100), (80, 100)),
        _contribution("central_bank_demand", (50, 100), (50, 100)),
    )
    assert [contribution.raw for contribution in contributions] == pytest.approx([10, 30, 0])
    assert fit_weights(asset, contributions) == pytest.approx(
        {"real_yield": 0.25, "dollar_index": 0.75, "central_bank_demand": 0.0}
    )

    # raw = max(0, mean over both Horizons of hit − 50 %): 60 % and 80 % -> 20.
    assert _contribution("real_yield", (60, 100), (80, 100)).raw == pytest.approx(20.0)


def test_tc_3_24_all_zero_raws_keep_equal_thirds() -> None:
    asset = config.ASSET_BY_ID["gold"]
    contributions = tuple(
        _contribution(indicator_id, (50, 100), (50, 100)) for indicator_id in asset.indicator_ids
    )
    assert all(contribution.raw == pytest.approx(0.0) for contribution in contributions)
    assert fit_weights(asset, contributions) == pytest.approx(
        {indicator_id: 1.0 / 3.0 for indicator_id in asset.indicator_ids}
    )


def test_tc_3_25_fit_weights_prints_the_derivation_and_writes_nothing(
    tmp_path: Path,
    backtest_snapshot_dir: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snapshot_before = {
        path.relative_to(backtest_snapshot_dir): path.read_bytes()
        for path in backtest_snapshot_dir.rglob("*")
        if path.is_file()
    }
    config_path = Path(config.__file__)
    config_before = config_path.read_bytes()

    monkeypatch.chdir(tmp_path)
    code = main(
        [
            "--fit-weights",
            "--from-snapshot",
            str(backtest_snapshot_dir),
            "--run-date",
            "2026-05-31",
        ]
    )
    captured = capsys.readouterr()

    assert code == 0
    rows = [line for line in captured.out.splitlines() if "; roh " in line]
    assert len(rows) == len(config.INDICATORS)
    for row in rows:
        assert "1 Monat" in row
        assert "12 Monate" in row
        assert "n = " in row
        assert "; roh " in row
        assert "Gewicht" in row
    for spec in config.INDICATORS.values():
        assert spec.name_de in captured.out

    # Nothing written: same config bytes, same snapshot bytes, no site output.
    assert config_path.read_bytes() == config_before
    assert {
        path.relative_to(backtest_snapshot_dir): path.read_bytes()
        for path in backtest_snapshot_dir.rglob("*")
        if path.is_file()
    } == snapshot_before
    assert not (tmp_path / "site").exists()


def test_tc_3_26_publish_never_refits_and_two_runs_are_byte_identical(
    backtest_snapshot_dir: Path,
    run_cli: RunCli,
) -> None:
    config_path = Path(config.__file__)
    config_before = config_path.read_bytes()

    first_code, first_out = run_cli(backtest_snapshot_dir, out_name="first", run_date="2026-05-31")
    second_code, second_out = run_cli(
        backtest_snapshot_dir, out_name="second", run_date="2026-05-31"
    )
    assert (first_code, second_code) == (0, 0)
    # The pipeline never re-fits: config is untouched and both runs agree.
    assert config_path.read_bytes() == config_before
    for name in ("index.html", "methodik.html", "data.json", "styles.css"):
        assert (first_out / name).read_bytes() == (second_out / name).read_bytes()


def _contribution_signature(
    results: dict[str, Any],
) -> tuple[tuple[str, str, str, int, int], ...]:
    return tuple(
        (
            asset_id,
            contribution.indicator_id,
            horizon.horizon_id,
            horizon.sample_size,
            horizon.hits,
        )
        for asset_id, result in results.items()
        for contribution in result.contributions
        for horizon in contribution.horizons
    )


def test_tc_3_27_canary_covers_the_contribution_columns(
    backtest_snapshot: dict[str, list[Observation]],
) -> None:
    shifted = dict(backtest_snapshot)
    shifted["DFII10"] = [
        Observation(observation.date - timedelta(days=365), observation.value)
        for observation in backtest_snapshot["DFII10"]
    ]
    original = run_backtests(backtest_snapshot, date(2026, 5, 31))
    leaked = run_backtests(shifted, date(2026, 5, 31))
    assert _contribution_signature(original) != _contribution_signature(leaked)

    before = {item.indicator_id: item for item in original["gold"].contributions}["real_yield"]
    after = {item.indicator_id: item for item in leaked["gold"].contributions}["real_yield"]
    assert (
        _horizon_contribution(before, "1m").sample_size,
        _horizon_contribution(before, "1m").hits,
        _horizon_contribution(before, "12m").sample_size,
        _horizon_contribution(before, "12m").hits,
    ) != (
        _horizon_contribution(after, "1m").sample_size,
        _horizon_contribution(after, "1m").hits,
        _horizon_contribution(after, "12m").sample_size,
        _horizon_contribution(after, "12m").hits,
    )
