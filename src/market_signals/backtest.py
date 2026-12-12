"""Monthly backtest replay of the scoring rules (design §7; FR-005, NFR-004).

The replay is a pure function of the snapshot: at every month-end inside an
Asset's window it recomputes the indicators from observations whose
``date + release_lag <= month_end`` (the same lag rule the live headline uses,
D-11), sums the Combined score, and compares the predicted direction with the
Asset's outcome price at ``t + 30`` / ``t + 365`` calendar days, using the last
price on or before the target date. Months without a prediction (Combined score
0) never enter a Sample size, and a month whose outcome reaches past the data
end is excluded for that Horizon only (§7). The same replay pass also derives
each band's 95 % Wilson interval (D-27) and the Signal-Folge versus Buy&Hold
comparison of that window (D-26).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import cast

from . import config
from .date_utils import month_end
from .format_utils import german_decimal
from .indicators import OK, compute_indicator, compute_readings
from .score import band_for, combined_score
from .snapshot import Observation, last_on_or_before


def wilson_bounds(hits: int, sample_size: int) -> tuple[float, float] | None:
    """The 95 % Wilson score interval of ``hits/n`` in percent, never clamped (D-27).

    ``z`` comes from config and the bounds are computed from the raw frequency;
    the A-3 5–95 % clamp applies to the displayed point value only. A zero
    sample has no interval.
    """

    if sample_size <= 0:
        return None
    z = config.WILSON_Z
    proportion = hits / sample_size
    denominator = 1.0 + z * z / sample_size
    center = (proportion + z * z / (2.0 * sample_size)) / denominator
    half = (
        z
        * math.sqrt(
            proportion * (1.0 - proportion) / sample_size
            + z * z / (4.0 * sample_size * sample_size)
        )
        / denominator
    )
    return (100.0 * (center - half), 100.0 * (center + half))


@dataclass(frozen=True)
class BandResult:
    """One Score band's Sample size, Hit rate, and 95 % Wilson interval (D-27)."""

    band: int
    sample_size: int
    hits: int
    hit_rate: float | None
    interval_low: float | None = None
    interval_high: float | None = None

    @property
    def interval_display(self) -> str | None:
        """The one interval string every consumer renders from this result (D-27).

        ``hit_rate`` is the A-3-clamped point value; the bounds stay unclamped.
        ``None`` below the n ≥ 20 gate, where no Hit rate and no interval show.
        """

        if self.hit_rate is None or self.interval_low is None or self.interval_high is None:
            return None
        return (
            f"{german_decimal(self.hit_rate, 1)} % "
            f"(95 %-KI {german_decimal(self.interval_low, 1)}–"
            f"{german_decimal(self.interval_high, 1)} %)"
        )


@dataclass(frozen=True)
class CurveMetrics:
    """Endwert, CAGR, and maximum Drawdown of one marked curve (D-26)."""

    endwert: float
    cagr: float
    max_drawdown: float


@dataclass(frozen=True)
class FollowerComparison:
    """Signal-Folge versus Buy&Hold over one Horizon's window (D-26, FR-009)."""

    horizon_id: str
    days: int
    available: bool
    signal: CurveMetrics | None
    buy_and_hold: CurveMetrics | None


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
class HorizonContribution:
    """One indicator's isolated hits and sample size for one Horizon (D-24)."""

    horizon_id: str
    sample_size: int
    hits: int

    @property
    def hit_rate(self) -> float | None:
        """The raw hit rate in percent, or ``None`` without samples.

        The derivation shows the unclamped frequency: A-3's 5–95 % clamp is a
        display rule for the Band Hit rate, not part of the weight formula.
        """

        if self.sample_size <= 0:
            return None
        return 100.0 * self.hits / self.sample_size


@dataclass(frozen=True)
class IndicatorContribution:
    """One indicator's isolated contribution on the §7 replay grid (D-24).

    The recomputed columns the Methodik page renders (ticket #23): per Horizon
    the indicator's own sample size and hits, plus its raw contribution. The
    fitted weight is a Maintainer-approved config constant and is never applied
    from this object.
    """

    indicator_id: str
    asset_id: str
    horizons: tuple[HorizonContribution, ...]

    def horizon(self, horizon_id: str) -> HorizonContribution | None:
        """Return one Horizon's contribution, or ``None`` if unknown."""

        for contribution in self.horizons:
            if contribution.horizon_id == horizon_id:
                return contribution
        return None

    @property
    def raw(self) -> float:
        """``max(0, mean over both Horizons of (hit rate − 50 %))`` (D-24).

        A Horizon without samples does not drag the mean; no sample at all
        yields 0. A hit rate at or below a coin flip stays 0: an anti-predictor
        is never inverted, so ``|hit − 50|`` never enters the formula.
        """

        rates = [
            contribution.hit_rate - 50.0
            for contribution in self.horizons
            if contribution.hit_rate is not None
        ]
        if not rates:
            return 0.0
        return max(0.0, sum(rates) / len(rates))


@dataclass(frozen=True)
class AssetBacktest:
    """One Asset's Backtest window, per-Horizon band results, and follower comparison."""

    asset_id: str
    window_start: date | None
    window_end: date | None
    data_end: date | None
    horizons: tuple[HorizonResult, ...]
    followers: tuple[FollowerComparison, ...] = ()
    contributions: tuple[IndicatorContribution, ...] = ()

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

    def follower(self, horizon_id: str) -> FollowerComparison | None:
        """Return one Horizon's Signal-Folge comparison, or ``None``."""

        for result in self.followers:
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


def month_ends_until(first: date, last: date) -> tuple[date, ...]:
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
) -> float:
    """Replay one Asset's weighted Combined score at one simulated month-end."""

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
    for candidate in month_ends_until(first, run_date):
        if all(
            compute_indicator(spec, snapshot, candidate).status == OK
            and _warm_up_satisfied(spec, snapshot, candidate)
            for spec in specs
        ):
            return candidate
    return None


def _empty_counts() -> dict[str, dict[int, list[int]]]:
    return {
        horizon.id: {band.score: [0, 0] for band in config.COMBINED_SCORE_BANDS}
        for horizon in config.HORIZONS
    }


def _empty_contribution_counts(
    asset: config.AssetSpec,
) -> dict[str, dict[str, list[int]]]:
    return {
        indicator_id: {horizon.id: [0, 0] for horizon in config.HORIZONS}
        for indicator_id in asset.indicator_ids
    }


def _contributions(
    asset: config.AssetSpec,
    counts: dict[str, dict[str, list[int]]],
) -> tuple[IndicatorContribution, ...]:
    """Build each indicator's isolated result from the replay counts (D-24)."""

    return tuple(
        IndicatorContribution(
            indicator_id,
            asset.id,
            tuple(
                HorizonContribution(horizon.id, *counts[indicator_id][horizon.id])
                for horizon in config.HORIZONS
            ),
        )
        for indicator_id in asset.indicator_ids
    )


def fit_weights(
    asset: config.AssetSpec,
    contributions: Sequence[IndicatorContribution],
) -> dict[str, float]:
    """Normalize isolated contributions into one Asset's fitted weights (D-24).

    ``wᵢ = rawᵢ / Σ raw``. When every raw is zero the equal-thirds A-4 default
    stands — never the previously published weights; an anti-predictor's raw is
    zero, so it can never earn weight by inversion.
    """

    indicators = tuple(asset.indicator_ids)
    if not indicators:
        return {}
    raws = {contribution.indicator_id: contribution.raw for contribution in contributions}
    total = sum(raws.get(indicator_id, 0.0) for indicator_id in indicators)
    if total <= 0:
        equal = 1.0 / len(indicators)
        return {indicator_id: equal for indicator_id in indicators}
    return {indicator_id: raws.get(indicator_id, 0.0) / total for indicator_id in indicators}


def recorded_weights(
    asset: config.AssetSpec,
    weights: Mapping[str, float],
) -> dict[str, float]:
    """Round a fit to the two-decimal constants copied into config (D-24).

    The recording rule prints two-decimal weights: the largest of each Asset's
    three absorbs the rounding remainder, so they sum to exactly 1.00. One
    percent of weight is far below the fit's statistical resolution, and every
    fitted Combined score is then a two-decimal value whose display is exact.
    """

    indicators = tuple(asset.indicator_ids)
    if not indicators:
        return {}
    hundredths = {
        indicator_id: round(weights.get(indicator_id, 0.0) * 100) for indicator_id in indicators
    }
    largest = max(indicators, key=lambda indicator_id: weights.get(indicator_id, 0.0))
    hundredths[largest] += 100 - sum(hundredths.values())
    return {indicator_id: hundredths[indicator_id] / 100 for indicator_id in indicators}


def _horizon_results(
    counts: dict[str, dict[int, list[int]]],
) -> tuple[HorizonResult, ...]:
    results: list[HorizonResult] = []
    for horizon in config.HORIZONS:
        bands = []
        for band_spec in config.COMBINED_SCORE_BANDS:
            band = band_spec.score
            sample_size, hits = counts[horizon.id][band]
            hit_rate: float | None = None
            interval_low: float | None = None
            interval_high: float | None = None
            if sample_size >= config.MIN_BAND_SAMPLE_SIZE:
                raw = 100.0 * hits / sample_size
                hit_rate = max(config.PROBABILITY_MIN, min(config.PROBABILITY_MAX, raw))
                interval_low, interval_high = cast(
                    tuple[float, float], wilson_bounds(hits, sample_size)
                )
            bands.append(BandResult(band, sample_size, hits, hit_rate, interval_low, interval_high))
        results.append(HorizonResult(horizon.id, config.HORIZON_DAYS[horizon.id], tuple(bands)))
    return tuple(results)


def follower_curve(
    prices: list[Observation],
    scores: Mapping[date, float],
    days: int,
    start: date,
    run_date: date,
) -> tuple[tuple[date, float], ...] | None:
    """The marked Signal-Folge curve, normalized to 100 at the window start (D-26).

    At each simulated month-end with ``S > 0`` one ``days``-long hold starts,
    entered at the last price on or before the month-end and exited at the last
    price on or before ``month-end + days``; a steigend signal strictly inside an
    active hold is skipped and one exactly at its end starts a new hold (the
    half-open ``[t, t + days)``). Every other month holds cash: no shorting, no
    early exit. A hold still active at the Datenstand marks at the last price on
    or before it. A month without an entry price starts no hold.
    """

    start_price = price_on_or_before(prices, start)
    end_price = price_on_or_before(prices, run_date)
    if start_price is None or end_price is None or end_price.date < start_price.date:
        return None
    dates = [observation.date for observation in prices]
    curve: list[tuple[date, float]] = [(start_price.date, 100.0)]
    value = 100.0
    held_until: date | None = None
    for signal_date in sorted(day for day, score in scores.items() if score > 0 and day >= start):
        if held_until is not None and signal_date < held_until:
            continue
        entry = price_on_or_before(prices, signal_date)
        if entry is None:
            continue
        target = signal_date + timedelta(days=days)
        if target > run_date:
            exit_observation: Observation | None = end_price
            still_active = True
        else:
            exit_observation = price_on_or_before(prices, target)
            still_active = False
        if exit_observation is None or exit_observation.date < entry.date:
            continue
        entry_index = dates.index(entry.date)
        exit_index = dates.index(exit_observation.date)
        for observation in prices[entry_index : exit_index + 1]:
            curve.append((observation.date, value * observation.value / entry.value))
        value = value * exit_observation.value / entry.value
        held_until = target
        if still_active:
            break
    if curve[-1][0] < end_price.date:
        curve.append((end_price.date, value))
    return tuple(curve)


def buyhold_curve(
    prices: list[Observation],
    start: date,
    run_date: date,
) -> tuple[tuple[date, float], ...] | None:
    """The Buy&Hold curve, bought at the window start and marked to the Datenstand (D-26)."""

    start_price = price_on_or_before(prices, start)
    end_price = price_on_or_before(prices, run_date)
    if start_price is None or end_price is None or end_price.date < start_price.date:
        return None
    dates = [observation.date for observation in prices]
    start_index = dates.index(start_price.date)
    end_index = dates.index(end_price.date)
    return tuple(
        (observation.date, 100.0 * observation.value / start_price.value)
        for observation in prices[start_index : end_index + 1]
    )


def curve_metrics(
    curve: tuple[tuple[date, float], ...],
    start: date,
    run_date: date,
) -> CurveMetrics:
    """Endwert, CAGR, and maximum peak-to-trough Drawdown of a marked curve (D-26).

    ``CAGR = (Endwert/100)^(365.25/days) − 1`` over ``days = Datenstand − window
    start``; the Drawdown walks the marked values, so it honours cash spells and
    unfinished holds alike.
    """

    endwert = curve[-1][1]
    days = (run_date - start).days
    cagr = (
        (endwert / 100.0) ** (config.CAGR_DAYS_PER_YEAR / days) - 1.0
        if days > 0 and endwert > 0
        else 0.0
    )
    peak = curve[0][1]
    max_drawdown = 0.0
    for _, value in curve:
        peak = max(peak, value)
        if peak > 0:
            max_drawdown = max(max_drawdown, (peak - value) / peak)
    return CurveMetrics(endwert=endwert, cagr=cagr, max_drawdown=max_drawdown)


def _follower_results(
    prices: list[Observation],
    scores: Mapping[date, float],
    start: date,
    run_date: date,
) -> tuple[FollowerComparison, ...]:
    """Build both Horizons' Signal-Folge comparisons from the one replay pass (D-26)."""

    buy_and_hold = buyhold_curve(prices, start, run_date)
    results: list[FollowerComparison] = []
    for horizon in config.HORIZONS:
        days = config.HORIZON_DAYS[horizon.id]
        signal = follower_curve(prices, scores, days, start, run_date)
        if signal is None or buy_and_hold is None:
            results.append(FollowerComparison(horizon.id, days, False, None, None))
        else:
            results.append(
                FollowerComparison(
                    horizon.id,
                    days,
                    True,
                    curve_metrics(signal, start, run_date),
                    curve_metrics(buy_and_hold, start, run_date),
                )
            )
    return tuple(results)


@dataclass(frozen=True)
class _Replay:
    """The one §7 replay pass: prices, scores, band counts, and contributions."""

    prices: list[Observation]
    start: date | None
    data_end: date | None
    scores: dict[date, float]
    band_counts: dict[str, dict[int, list[int]]]
    contribution_counts: dict[str, dict[str, list[int]]]


def _replay(
    asset: config.AssetSpec,
    snapshot: dict[str, list[Observation]],
    run_date: date,
) -> _Replay:
    """Walk the §7 grid once, counting both Score bands and each indicator (D-24).

    Every simulated month-end with a start price contributes to an indicator
    whose own Score is non-zero (``sᵢ = 0`` months are excluded for it); the
    per-Horizon outcome uses the same last-on-or-before price and data-end
    guard as the band Sample sizes. A month with Combined score 0 still counts
    for the indicators, but never enters a band (§7).
    """

    price_source = config.OUTCOME_PRICES.get(asset.id)
    prices = snapshot.get(price_source.id, []) if price_source else []
    band_counts = _empty_counts()
    contribution_counts = _empty_contribution_counts(asset)
    if not prices:
        return _Replay(prices, None, None, {}, band_counts, contribution_counts)
    data_end = prices[-1].date
    start = window_start(asset, snapshot, run_date)
    if start is None:
        return _Replay(prices, None, data_end, {}, band_counts, contribution_counts)

    scores: dict[date, float] = {}
    for simulated in month_ends_until(start, run_date):
        readings = compute_readings(asset, snapshot, simulated)
        score = combined_score(readings)
        scores[simulated] = score
        if not any(reading.status == OK for reading in readings):
            continue
        price_at_start = price_on_or_before(prices, simulated)
        if price_at_start is None:
            continue
        targets: dict[str, Observation] = {}
        for horizon in config.HORIZONS:
            target = simulated + timedelta(days=config.HORIZON_DAYS[horizon.id])
            if target > data_end:
                continue
            price_at_target = price_on_or_before(prices, target)
            if price_at_target is None:
                continue
            targets[horizon.id] = price_at_target
        for reading in readings:
            if reading.score is None or reading.score == 0:
                continue
            for horizon in config.HORIZONS:
                target_price = targets.get(horizon.id)
                if target_price is None:
                    continue
                contribution = contribution_counts[reading.id][horizon.id]
                contribution[0] += 1
                if (reading.score > 0 and target_price.value > price_at_start.value) or (
                    reading.score < 0 and target_price.value < price_at_start.value
                ):
                    contribution[1] += 1
        if score == 0:
            continue
        band = band_for(score)
        if band is None:
            continue
        for horizon in config.HORIZONS:
            target_price = targets.get(horizon.id)
            if target_price is None:
                continue
            counts = band_counts[horizon.id][band]
            counts[0] += 1
            if (score > 0 and target_price.value > price_at_start.value) or (
                score < 0 and target_price.value < price_at_start.value
            ):
                counts[1] += 1
    return _Replay(prices, start, data_end, scores, band_counts, contribution_counts)


def measure_contributions(
    asset: config.AssetSpec,
    snapshot: dict[str, list[Observation]],
    run_date: date,
) -> tuple[IndicatorContribution, ...]:
    """Recompute each indicator's isolated contribution on the §7 grid (D-24).

    The derivation the Methodik page renders; it reads the same window, lag
    gating, and outcome prices as :func:`run_backtest`. It never changes a
    weight: those stay Maintainer-approved constants at publish.
    """

    replay = _replay(asset, snapshot, run_date)
    return _contributions(asset, replay.contribution_counts)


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

    replay = _replay(asset, snapshot, run_date)
    if not replay.prices:
        return AssetBacktest(asset.id, None, None, None, ())
    if replay.start is None:
        return AssetBacktest(asset.id, None, None, replay.data_end, ())

    return AssetBacktest(
        asset.id,
        replay.start,
        run_date,
        replay.data_end,
        _horizon_results(replay.band_counts),
        _follower_results(replay.prices, replay.scores, replay.start, run_date),
        _contributions(asset, replay.contribution_counts),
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
