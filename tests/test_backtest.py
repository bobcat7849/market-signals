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
from market_signals.backtest import (
    band_hit_rates,
    combined_score_at,
    month_ends,
    price_on_or_before,
    run_backtest,
    run_backtests,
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


# --- TC-3.01 ----------------------------------------------------------------

# Hand-computed from the fixture: gold's real yield is +1 (0.50) and steps to
# -2 (2.60) on 2025-06-30, so the Combined score is +2 through 2025-06 and -1
# from 2025-07 (the 2-day lag hides each month-end observation at that month).
# D-23's gate hides the Hit rate below n = 20; the counts stay hand-computed.
GOLD_BANDS = {
    "1m": {-1: (9, None), 2: (30, 76.666667)},
    "12m": {2: (28, 64.285714)},
}
BITCOIN_BANDS = {
    "1m": {1: (9, None), 2: (6, None), 3: (12, None)},
    "12m": {1: (9, None), 3: (7, None)},
}
SP500_BANDS = {
    "1m": {-4: (17, None), -2: (1, None), -1: (1, None)},
    "12m": {-4: (6, None), -2: (1, None), -1: (1, None)},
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
            for band in config.SCORE_BANDS:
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
    # Probability (FR-005, D-23): gold's current Combined score is -1 at
    # 2026-05-31, and its n = 9 is below the gate, so no frequency shows.
    assert assets["gold"]["combined_score"] == -1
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
    assert combined_score_at(gold, wgc_snapshot, may) == -1
    assert combined_score_at(gold, wgc_snapshot, june) == 0

    # A 30-day-lag monthly series (M2SL): the 2024-01-15 observation is
    # invisible on 2024-01-31 and visible on 2024-02-29.
    bitcoin = config.ASSET_BY_ID["bitcoin"]
    m2_snapshot = dict(backtest_snapshot)
    m2_snapshot["M2SL"] = _append(backtest_snapshot["M2SL"], Observation(date(2024, 1, 15), 118.0))
    assert combined_score_at(bitcoin, m2_snapshot, date(2024, 1, 31)) == 1
    assert combined_score_at(bitcoin, m2_snapshot, date(2024, 2, 29)) == 2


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
    # (+2), Buffett's ratio its maximum (-2), the yield curve 0 -> s = 0.
    for month in (date(2023, 6, 30), date(2024, 6, 30)):
        assert combined_score_at(sp500, backtest_snapshot, month) == 0

    code, out = run_cli(backtest_snapshot_dir, run_date="2026-05-31")
    assert code == 0
    asset = _asset_map(_read_data(out))["sp500"]
    for horizon_id in ("1m", "12m"):
        rows = _bands(asset, horizon_id)
        assert rows[0]["sample_size"] == 0
        assert rows[0]["hit_rate"] is None
    # 19 months have a prediction and an outcome; the 20 s=0 months (plus the
    # outcome-less last months) never inflate any band.
    assert sum(row["sample_size"] for row in _bands(asset, "1m").values()) == 19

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
        ("bitcoin", 3): (12, 7),
        ("sp500", -4): (17, 6),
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
    assert len(rows) == len(config.ASSETS) * len(config.HORIZONS) * len(config.SCORE_BANDS)
    seen = {(asset_id, horizon_id, band) for asset_id, horizon_id, band, _, _ in rows}
    expected = {
        (asset.id, horizon.id, band)
        for asset in config.ASSETS
        for horizon in config.HORIZONS
        for band in config.SCORE_BANDS
    }
    assert seen == expected

    # Empty bands render honestly instead of being hidden.
    assert sum(1 for *_, sample_size, _ in rows if sample_size == 0) == 66 - 14
    sp500_band_zero = [row for row in rows if row[0] == "sp500" and row[2] == 0]
    assert len(sp500_band_zero) == 2
    assert all(row[3] == 0 and row[4] == "" for row in sp500_band_zero)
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

    The three gold indicators are constant (+1, 0, +1 -> Combined score +2),
    so every simulated month lands in band +2. The 70-day WGC lag and the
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
    assert "Trefferquote 95,0 % · n = 20" in index_html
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
    assert "Trefferquote 5,0 % · n = 20" in index_html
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
