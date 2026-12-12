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

# D-24 rounding pin: the repo's float-serialization precision. The weighted sum
# is rounded here, at its one producer, so every consumer reads the same value
# the site records (design D-24, §12).
SCORE_DECIMALS = 6


@dataclass(frozen=True)
class HorizonOutlook:
    """One Asset's direction and Probability for one Horizon."""

    id: str
    label_de: str
    direction: str
    direction_key: str
    probability: float | None
    combined_score: float
    band: int | None


@dataclass(frozen=True)
class AssetOutlook:
    """One Asset's scored indicators and both Horizon headlines."""

    asset: config.AssetSpec
    readings: tuple[IndicatorReading, ...]
    combined_score: float
    available_count: int
    total_count: int
    horizons: tuple[HorizonOutlook, ...]


def combined_score(readings: tuple[IndicatorReading, ...]) -> float:
    """Weighted sum ``Σ wᵢ·sᵢ``, rounded to the recorded precision (D-13, D-24).

    The rounding happens here, at the one producer: direction, banding, the
    replay, the change block, and ``data.json`` all read this value, so what
    decides is what is recorded. A mathematically-zero sum snaps to exactly
    ``0.0`` and a negative zero is normalized away (D-24).
    """

    total = 0.0
    for reading in readings:
        if reading.score is None:
            continue
        total += config.INDICATOR_WEIGHTS[reading.id] * reading.score
    rounded = round(total, SCORE_DECIMALS)
    return 0.0 if rounded == 0 else rounded


def band_for(score: float) -> int | None:
    """Return the D-25 band id for ``S``, or ``None`` at exactly ``S = 0``.

    The bands are half-open ``[lower, upper)``: a band owns its left edge and
    excludes its right edge (design §5). ``S = 0`` is selected as „ausgewogen"
    before banding, so it never enters the +1 band.
    """

    if score == 0:
        return None
    for band in config.COMBINED_SCORE_BANDS:
        if band.lower is not None and score < band.lower:
            continue
        if band.upper is not None and score >= band.upper:
            continue
        return band.score
    raise ValueError(f"Combined score outside every band: {score!r}")


def direction_for(score: float) -> tuple[str, str]:
    """Return ``(German label, key)``: steigend, fallend, or ausgewogen (A-2)."""

    if score > 0:
        return STEIGEND, "up"
    if score < 0:
        return FALLEND, "down"
    return AUSGEWOGEN, "flat"


def horizon_outlook(
    score: float,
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
        band=band_for(score),
    )


def asset_outlook(
    asset: config.AssetSpec,
    readings: tuple[IndicatorReading, ...],
    hit_rates: HitRates | None = None,
) -> AssetOutlook:
    """Assemble one Asset's outlook from its readings and the backtest Hit rates."""

    score = combined_score(readings)
    available = sum(1 for reading in readings if reading.status == OK)
    band = band_for(score)
    rates = hit_rates or {}
    horizons = tuple(
        horizon_outlook(
            score,
            horizon,
            rates.get(horizon.id, {}).get(band) if band is not None else None,
        )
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
