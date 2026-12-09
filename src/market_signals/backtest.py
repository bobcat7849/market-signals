"""Monthly backtest replay of the scoring rules (design §7; FR-005, NFR-004).

The replay is a pure function of the snapshot: at every month-end inside an
Asset's window it recomputes the indicators from observations whose
``date + release_lag <= month_end`` (the same lag rule the live headline uses,
D-11), sums the Combined score, and compares the predicted direction with the
Asset's outcome price at ``t + 30`` / ``t + 365`` calendar days, using the last
price on or before the target date. Months without a prediction (Combined score
0) never enter a Sample size, and a month whose outcome reaches past the data
end is excluded for that Horizon only (§7).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from . import config
from .date_utils import month_end
from .indicators import OK, compute_indicator, compute_readings
from .score import combined_score
from .snapshot import Observation, last_on_or_before


@dataclass(frozen=True)
class BandResult:
    """One Score band's Sample size and Hit rate for one Horizon."""

    band: int
    sample_size: int
    hits: int
    hit_rate: float | None


@dataclass(frozen=True)
class HorizonResult:
    """All Score bands of one Horizon, in published band order."""

    horizon_id: str
    days: int
    bands: tuple[BandResult, ...]

    def for_band(self, band: int) -> BandResult | None:
        """Return the result of one Score band, or ``None`` if unknown."""

        for result in self.bands:
            if result.band == band:
                return result
        return None


@dataclass(frozen=True)
class AssetBacktest:
    """One Asset's Backtest window and per-Horizon band results."""

    asset_id: str
    window_start: date | None
    window_end: date | None
    data_end: date | None
    horizons: tuple[HorizonResult, ...]

    @property
    def available(self) -> bool:
        """Whether a price history made a replay possible (FR-008 step 3)."""

        return bool(self.horizons)

    def horizon(self, horizon_id: str) -> HorizonResult | None:
        """Return one Horizon's results, or ``None`` when unavailable."""

        for result in self.horizons:
            if result.horizon_id == horizon_id:
                return result
        return None


def _next_month(day: date) -> date:
    if day.month == 12:
        return date(day.year + 1, 1, 1)
    return date(day.year, day.month + 1, 1)


def month_ends(first: date, last: date) -> tuple[date, ...]:
    """Every month-end from ``first``'s month through ``last``'s month."""

    current = month_end(first.year, first.month)
    final = month_end(last.year, last.month)
    months: list[date] = []
    while current <= final:
        months.append(current)
        following = _next_month(current)
        current = month_end(following.year, following.month)
    return tuple(months)


def _month_ends_until(first: date, last: date) -> tuple[date, ...]:
    """Every month-end from ``first`` through the last one on or before ``last``.

    A mid-month ``last`` (a Datenstand) never pulls in its month's month-end:
    the replay must not simulate months the run date could not know (§7).
    """

    return tuple(day for day in month_ends(first, last) if day <= last)


# §7's outcome lookup is the shared last-on-or-before rule (one owner: snapshot);
# the §7 name stays here because the Backtest tests cite that wording.
price_on_or_before = last_on_or_before


def combined_score_at(
    asset: config.AssetSpec,
    snapshot: dict[str, list[Observation]],
    as_of: date,
) -> int:
    """Replay one Asset's Combined score at one simulated month-end."""

    return combined_score(compute_readings(asset, snapshot, as_of))


def _series_available(
    spec: config.IndicatorSpec,
    snapshot: dict[str, list[Observation]],
) -> bool:
    if spec.kind == "halving":
        return True
    if spec.kind == "percentile_ratio":
        return all(snapshot.get(series_id) for series_id in spec.series)
    return bool(spec.series and snapshot.get(spec.series[0]))


def _first_date(
    spec: config.IndicatorSpec,
    snapshot: dict[str, list[Observation]],
) -> date:
    if spec.kind == "halving":
        return min(config.HALVING_DATES)
    firsts = [
        observations[0].date
        for series_id in spec.series
        if (observations := snapshot.get(series_id))
    ]
    return min(firsts)


def _warm_up_satisfied(
    spec: config.IndicatorSpec,
    snapshot: dict[str, list[Observation]],
    as_of: date,
) -> bool:
    """Whether the indicator has the history its derivation needs at ``as_of``.

    Only the 90-day mean has an explicit warm-up in design §7 (the funding rate
    starts 2019-09 and needs 90 days); every other derivation already reports
    itself missing until its own inputs exist (M2 needs a prior-year reading).
    """

    if spec.kind != "mean_90d":
        return True
    observations = snapshot.get(spec.series[0])
    if not observations:
        return False
    return observations[0].date <= as_of - timedelta(days=90)


def window_start(
    asset: config.AssetSpec,
    snapshot: dict[str, list[Observation]],
    run_date: date,
) -> date | None:
    """First month-end on or before ``run_date`` where every available indicator is usable.

    The window is computed from the snapshot at run time (design §7), never
    hard-coded: indicators absent from the snapshot are dropped (FR-008 step 3)
    and the window starts when the remaining ones all yield a reading.
    """

    specs = [
        config.INDICATORS[indicator_id]
        for indicator_id in asset.indicator_ids
        if _series_available(config.INDICATORS[indicator_id], snapshot)
    ]
    if not specs:
        return None
    first = min(_first_date(spec, snapshot) for spec in specs)
    for candidate in _month_ends_until(first, run_date):
        if all(
            compute_indicator(spec, snapshot, candidate).status == OK
            and _warm_up_satisfied(spec, snapshot, candidate)
            for spec in specs
        ):
            return candidate
    return None


def _empty_counts() -> dict[str, dict[int, list[int]]]:
    return {
        horizon.id: {band: [0, 0] for band in config.SCORE_BANDS} for horizon in config.HORIZONS
    }


def _horizon_results(
    counts: dict[str, dict[int, list[int]]],
) -> tuple[HorizonResult, ...]:
    results: list[HorizonResult] = []
    for horizon in config.HORIZONS:
        bands = []
        for band in config.SCORE_BANDS:
            sample_size, hits = counts[horizon.id][band]
            hit_rate: float | None = None
            if sample_size >= config.MIN_BAND_SAMPLE_SIZE:
                raw = 100.0 * hits / sample_size
                hit_rate = max(config.PROBABILITY_MIN, min(config.PROBABILITY_MAX, raw))
            bands.append(BandResult(band, sample_size, hits, hit_rate))
        results.append(HorizonResult(horizon.id, config.HORIZON_DAYS[horizon.id], tuple(bands)))
    return tuple(results)


def run_backtest(
    asset: config.AssetSpec,
    snapshot: dict[str, list[Observation]],
    run_date: date,
) -> AssetBacktest:
    """Replay one Asset over its computed window up to ``run_date``.

    The window ends at the Datenstand, never at a future month-end, and the
    simulated grid stops at the last month-end on or before it (§7). The
    per-Horizon outcome guard stays price-data-end bounded. No prices means no
    replay.
    """

    price_source = config.OUTCOME_PRICES.get(asset.id)
    prices = snapshot.get(price_source.id, []) if price_source else []
    if not prices:
        return AssetBacktest(asset.id, None, None, None, ())
    data_end = prices[-1].date
    start = window_start(asset, snapshot, run_date)
    if start is None:
        return AssetBacktest(asset.id, None, None, data_end, ())

    counts = _empty_counts()
    for simulated in _month_ends_until(start, run_date):
        readings = compute_readings(asset, snapshot, simulated)
        if not any(reading.status == OK for reading in readings):
            continue
        score = combined_score(readings)
        if score == 0:
            continue
        band = config.band_score(score)
        price_at_start = price_on_or_before(prices, simulated)
        if price_at_start is None:
            continue
        for horizon in config.HORIZONS:
            target = simulated + timedelta(days=config.HORIZON_DAYS[horizon.id])
            if target > data_end:
                continue
            price_at_target = price_on_or_before(prices, target)
            if price_at_target is None:
                continue
            counts[horizon.id][band][0] += 1
            if (score > 0 and price_at_target.value > price_at_start.value) or (
                score < 0 and price_at_target.value < price_at_start.value
            ):
                counts[horizon.id][band][1] += 1

    return AssetBacktest(
        asset.id,
        start,
        run_date,
        data_end,
        _horizon_results(counts),
    )


def run_backtests(
    snapshot: dict[str, list[Observation]],
    run_date: date,
) -> dict[str, AssetBacktest]:
    """Replay every Asset in the published order, ending at ``run_date``."""

    return {asset.id: run_backtest(asset, snapshot, run_date) for asset in config.ASSETS}


def band_hit_rates(backtest: AssetBacktest | None) -> dict[str, dict[int, float | None]]:
    """Return each Horizon's Score bands mapped to their one derived Hit rate (D-23).

    ``__main__`` passes this mapping to the outlook and the same ``AssetBacktest``
    to the renderer, so the headline Probability and the Trefferquote both read
    the same ``BandResult.hit_rate`` from a single replay pass.
    """

    if backtest is None or not backtest.available:
        return {}
    return {
        result.horizon_id: {band.band: band.hit_rate for band in result.bands}
        for result in backtest.horizons
    }
