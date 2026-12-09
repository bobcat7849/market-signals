"""Combined score -> direction only; the Probability is passed in per D-23.

Pure and deterministic: the same readings always produce the same outlook.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from . import config
from .indicators import OK, IndicatorReading

STEIGEND = "steigend"
FALLEND = "fallend"
AUSGEWOGEN = "ausgewogen"

HitRates = Mapping[str, Mapping[int, float | None]]


@dataclass(frozen=True)
class HorizonOutlook:
    """One Asset's direction and Probability for one Horizon."""

    id: str
    label_de: str
    direction: str
    direction_key: str
    probability: float | None
    combined_score: int
    band: int


@dataclass(frozen=True)
class AssetOutlook:
    """One Asset's scored indicators and both Horizon headlines."""

    asset: config.AssetSpec
    readings: tuple[IndicatorReading, ...]
    combined_score: int
    available_count: int
    total_count: int
    horizons: tuple[HorizonOutlook, ...]


def combined_score(readings: tuple[IndicatorReading, ...]) -> int:
    """Sum the available Scores; a missing indicator is simply absent (D-13)."""

    return sum(reading.score for reading in readings if reading.score is not None)


def direction_for(score: int) -> tuple[str, str]:
    """Return ``(German label, key)``: steigend, fallend, or ausgewogen (A-2)."""

    if score > 0:
        return STEIGEND, "up"
    if score < 0:
        return FALLEND, "down"
    return AUSGEWOGEN, "flat"


def horizon_outlook(
    score: int,
    horizon: config.HorizonSpec,
    hit_rate: float | None,
) -> HorizonOutlook:
    """Build one Horizon headline from the direction rule and the measured Hit rate.

    The Hit rate is the one D-23 derivation (``backtest._horizon_results``),
    passed in as a value so this module never imports ``backtest``. A Combined
    score of 0 predicts nothing, so it has no Probability (A-2, D-23).
    """

    direction, direction_key = direction_for(score)
    probability = None if direction_key == "flat" else hit_rate
    return HorizonOutlook(
        id=horizon.id,
        label_de=horizon.label_de,
        direction=direction,
        direction_key=direction_key,
        probability=probability,
        combined_score=score,
        band=config.band_score(score),
    )


def asset_outlook(
    asset: config.AssetSpec,
    readings: tuple[IndicatorReading, ...],
    hit_rates: HitRates | None = None,
) -> AssetOutlook:
    """Assemble one Asset's outlook from its readings and the backtest Hit rates."""

    score = combined_score(readings)
    available = sum(1 for reading in readings if reading.status == OK)
    band = config.band_score(score)
    rates = hit_rates or {}
    horizons = tuple(
        horizon_outlook(score, horizon, rates.get(horizon.id, {}).get(band))
        for horizon in config.HORIZONS
    )
    return AssetOutlook(
        asset=asset,
        readings=readings,
        combined_score=score,
        available_count=available,
        total_count=len(readings),
        horizons=horizons,
    )
