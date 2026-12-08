"""Combined score -> direction and Probability (design §6).

Pure and deterministic: the same readings always produce the same outlook.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import config
from .indicators import IndicatorReading

STEIGEND = "steigend"
FALLEND = "fallend"
AUSGEWOGEN = "ausgewogen"


@dataclass(frozen=True)
class HorizonOutlook:
    """One Asset's direction and Probability for one Horizon."""

    id: str
    label_de: str
    direction: str
    direction_key: str
    probability: int
    probability_steigend: int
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

    return sum(
        reading.score
        for reading in readings
        if reading.score is not None
    )


def direction_for(score: int) -> tuple[str, str]:
    """Return ``(German label, key)``: steigend, fallend, or ausgewogen (A-2)."""

    if score > 0:
        return STEIGEND, "up"
    if score < 0:
        return FALLEND, "down"
    return AUSGEWOGEN, "flat"


def horizon_outlook(score: int, horizon: config.HorizonSpec) -> HorizonOutlook:
    """Map a Combined score through the published §6 table."""

    probability_steigend = config.probability(score, horizon.id)
    direction, direction_key = direction_for(score)
    if score < 0:
        probability = 100 - probability_steigend
    else:
        probability = probability_steigend
    return HorizonOutlook(
        id=horizon.id,
        label_de=horizon.label_de,
        direction=direction,
        direction_key=direction_key,
        probability=probability,
        probability_steigend=probability_steigend,
        combined_score=score,
        band=config.band_score(score),
    )


def asset_outlook(
    asset: config.AssetSpec,
    readings: tuple[IndicatorReading, ...],
) -> AssetOutlook:
    """Assemble one Asset's outlook from its readings."""

    score = combined_score(readings)
    available = sum(1 for reading in readings if reading.status == "ok")
    horizons = tuple(horizon_outlook(score, horizon) for horizon in config.HORIZONS)
    return AssetOutlook(
        asset=asset,
        readings=readings,
        combined_score=score,
        available_count=available,
        total_count=len(readings),
        horizons=horizons,
    )
