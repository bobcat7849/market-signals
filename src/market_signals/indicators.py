"""Pure indicator computation: snapshot series + as-of date -> readings.

Every function here is offline and deterministic. The release lag of each
series gates usability (D-11): an observation is usable at ``as_of`` only when
``observation.date + release_lag_days <= as_of``. The trend reference is the
last usable observation on or before ``as_of - window_days`` (design §5).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from . import config
from .snapshot import Observation, last_on_or_before

OK = "ok"
MISSING = "missing"


@dataclass(frozen=True)
class IndicatorReading:
    """One indicator's displayed value and Score, or a missing marker."""

    id: str
    value: float | None
    observation_date: date | None
    score: int | None
    status: str


def missing_reading(indicator_id: str) -> IndicatorReading:
    """The FR-008 step-3 result: the row renders ``nicht verfügbar``."""

    return IndicatorReading(indicator_id, None, None, None, MISSING)


def score_from_bands(value: float, bands: tuple[config.Band, ...]) -> int:
    """Score one value against half-open ``[lower, upper)`` bands (design §5)."""

    for band in bands:
        if band.lower is not None and value < band.lower:
            continue
        if band.upper is not None and value >= band.upper:
            continue
        return band.score
    raise ValueError(f"value {value!r} is outside the configured bands")


def compute_readings(
    asset: config.AssetSpec,
    snapshot: dict[str, list[Observation]],
    as_of: date,
) -> tuple[IndicatorReading, ...]:
    """Compute one Asset's indicators in its fixed display order."""

    return tuple(
        compute_indicator(config.INDICATORS[indicator_id], snapshot, as_of)
        for indicator_id in asset.indicator_ids
    )


def compute_indicator(
    spec: config.IndicatorSpec,
    snapshot: dict[str, list[Observation]],
    as_of: date,
) -> IndicatorReading:
    """Dispatch one indicator by its configured kind."""

    if spec.kind == "level":
        return _level(spec, snapshot, as_of)
    if spec.kind == "level_trend":
        return _level_with_trend(spec, snapshot, as_of)
    if spec.kind == "mean_3m":
        return _mean_over_observations(spec, snapshot, as_of, count=3)
    if spec.kind == "mean_90d":
        return _mean_over_window(spec, snapshot, as_of, window_days=90)
    if spec.kind == "m2_yoy":
        return _m2_yoy(spec, snapshot, as_of)
    if spec.kind == "percentile_ratio":
        return _percentile_ratio(spec, snapshot, as_of)
    if spec.kind == "percentile_level":
        return _percentile_level(spec, snapshot, as_of)
    if spec.kind == "halving":
        return _halving(spec, as_of)
    raise ValueError(f"unknown indicator kind {spec.kind!r}")


def _usable(
    observations: list[Observation],
    as_of: date,
    release_lag_days: int,
) -> list[Observation]:
    return [
        observation
        for observation in observations
        if observation.date + timedelta(days=release_lag_days) <= as_of
    ]


def _series(
    snapshot: dict[str, list[Observation]],
    spec: config.IndicatorSpec,
) -> list[Observation] | None:
    if not spec.series:
        return None
    observations = snapshot.get(spec.series[0])
    if not observations:
        return None
    return observations


def _level(
    spec: config.IndicatorSpec,
    snapshot: dict[str, list[Observation]],
    as_of: date,
) -> IndicatorReading:
    observations = _series(snapshot, spec)
    if observations is None:
        return missing_reading(spec.id)
    lag = config.SERIES_BY_ID[spec.series[0]].release_lag_days
    usable = _usable(observations, as_of, lag)
    if not usable:
        return missing_reading(spec.id)
    latest = usable[-1]
    score = score_from_bands(latest.value, config.bands_for(spec.id))
    return IndicatorReading(spec.id, latest.value, latest.date, score, OK)


def _level_with_trend(
    spec: config.IndicatorSpec,
    snapshot: dict[str, list[Observation]],
    as_of: date,
) -> IndicatorReading:
    observations = _series(snapshot, spec)
    if observations is None or spec.trend is None:
        return missing_reading(spec.id)
    lag = config.SERIES_BY_ID[spec.series[0]].release_lag_days
    usable = _usable(observations, as_of, lag)
    if not usable:
        return missing_reading(spec.id)
    latest = usable[-1]
    score = score_from_bands(latest.value, config.bands_for(spec.id))
    score = _apply_trend(score, latest, usable, spec.trend, as_of)
    return IndicatorReading(spec.id, latest.value, latest.date, score, OK)


def _apply_trend(
    score: int,
    latest: Observation,
    usable: list[Observation],
    rule: config.TrendRule,
    as_of: date,
) -> int:
    reference = last_on_or_before(usable, as_of - timedelta(days=rule.window_days))
    if reference is None:
        return score
    if rule.mode == "diff":
        change = latest.value - reference.value
    elif rule.mode == "percent":
        if reference.value == 0:
            return score
        change = (latest.value / reference.value - 1.0) * 100.0
    else:
        return score
    if change <= -rule.threshold:
        score += 1
    elif change >= rule.threshold:
        score -= 1
    return max(-2, min(2, score))


def _mean_over_observations(
    spec: config.IndicatorSpec,
    snapshot: dict[str, list[Observation]],
    as_of: date,
    count: int,
) -> IndicatorReading:
    observations = _series(snapshot, spec)
    if observations is None:
        return missing_reading(spec.id)
    lag = config.SERIES_BY_ID[spec.series[0]].release_lag_days
    usable = _usable(observations, as_of, lag)
    if len(usable) < count:
        # The glossary defines a 3-Monats-Durchschnitt: fewer than three usable
        # observations is not the published average yet.
        return missing_reading(spec.id)
    window = usable[-count:]
    value = sum(observation.value for observation in window) / len(window)
    score = score_from_bands(value, config.bands_for(spec.id))
    return IndicatorReading(spec.id, value, window[-1].date, score, OK)


def _mean_over_window(
    spec: config.IndicatorSpec,
    snapshot: dict[str, list[Observation]],
    as_of: date,
    window_days: int,
) -> IndicatorReading:
    observations = _series(snapshot, spec)
    if observations is None:
        return missing_reading(spec.id)
    lag = config.SERIES_BY_ID[spec.series[0]].release_lag_days
    usable = _usable(observations, as_of, lag)
    window = [
        observation
        for observation in usable
        if observation.date > as_of - timedelta(days=window_days)
    ]
    if not window:
        return missing_reading(spec.id)
    value = sum(observation.value for observation in window) / len(window)
    score = score_from_bands(value, config.bands_for(spec.id))
    return IndicatorReading(spec.id, value, window[-1].date, score, OK)


def _m2_yoy(
    spec: config.IndicatorSpec,
    snapshot: dict[str, list[Observation]],
    as_of: date,
) -> IndicatorReading:
    observations = _series(snapshot, spec)
    if observations is None:
        return missing_reading(spec.id)
    lag = config.SERIES_BY_ID[spec.series[0]].release_lag_days
    usable = _usable(observations, as_of, lag)
    if not usable:
        return missing_reading(spec.id)
    latest = usable[-1]
    previous = last_on_or_before(usable, latest.date - timedelta(days=365))
    if previous is None or previous.value == 0:
        return missing_reading(spec.id)
    value = (latest.value / previous.value - 1.0) * 100.0
    score = score_from_bands(value, config.bands_for(spec.id))
    return IndicatorReading(spec.id, value, latest.date, score, OK)


def _percentile_rank(values: list[float], value: float) -> float:
    """Share of the historical window at or below ``value``, in percent."""

    return 100.0 * sum(1 for observation in values if observation <= value) / len(values)


def _percentile_ratio(
    spec: config.IndicatorSpec,
    snapshot: dict[str, list[Observation]],
    as_of: date,
) -> IndicatorReading:
    if len(spec.series) != 2:
        return missing_reading(spec.id)
    numerator = snapshot.get(spec.series[0])
    denominator = snapshot.get(spec.series[1])
    if not numerator or not denominator:
        return missing_reading(spec.id)
    numerator_by_date = {observation.date: observation.value for observation in numerator}
    denominator_by_date = {observation.date: observation.value for observation in denominator}
    lags = [config.SERIES_BY_ID[series_id].release_lag_days for series_id in spec.series]
    release_lag = max(lags)
    usable: list[Observation] = []
    for observation_date in sorted(set(numerator_by_date) & set(denominator_by_date)):
        if observation_date + timedelta(days=release_lag) > as_of:
            continue
        divisor = denominator_by_date[observation_date]
        if divisor == 0:
            continue
        usable.append(
            Observation(
                observation_date,
                config.buffett_ratio(
                    numerator_by_date[observation_date],
                    denominator_by_date[observation_date],
                ),
            )
        )
    if not usable:
        return missing_reading(spec.id)
    latest = usable[-1]
    value = _percentile_rank([observation.value for observation in usable], latest.value)
    score = score_from_bands(value, config.bands_for(spec.id))
    return IndicatorReading(spec.id, value, latest.date, score, OK)


def _percentile_level(
    spec: config.IndicatorSpec,
    snapshot: dict[str, list[Observation]],
    as_of: date,
) -> IndicatorReading:
    observations = _series(snapshot, spec)
    if observations is None:
        return missing_reading(spec.id)
    lag = config.SERIES_BY_ID[spec.series[0]].release_lag_days
    usable = _usable(observations, as_of, lag)
    if not usable:
        return missing_reading(spec.id)
    latest = usable[-1]
    value = _percentile_rank([observation.value for observation in usable], latest.value)
    score = score_from_bands(value, config.bands_for(spec.id))
    return IndicatorReading(spec.id, value, latest.date, score, OK)


def _months_since(start: date, as_of: date) -> int:
    months = (as_of.year - start.year) * 12 + (as_of.month - start.month)
    if as_of.day < start.day:
        months -= 1
    return months


def _halving(spec: config.IndicatorSpec, as_of: date) -> IndicatorReading:
    halvings = [halving for halving in config.HALVING_DATES if halving <= as_of]
    if not halvings:
        return missing_reading(spec.id)
    months = _months_since(max(halvings), as_of) % config.HALVING_CYCLE_MONTHS
    for band in config.HALVING_BANDS:
        if band.start_month <= months < band.end_month:
            return IndicatorReading(spec.id, float(months), as_of, band.score, OK)
    return missing_reading(spec.id)
