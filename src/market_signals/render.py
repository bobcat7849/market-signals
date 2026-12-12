"""Render the static German site from scored results and config (D-06).

No wall-clock, sorted JSON keys, fixed iteration order, and one newline style
keep two runs over the same snapshot byte-identical (NFR-003, D-16).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, cast

from jinja2 import Environment, FileSystemLoader

from . import config
from .backtest import (
    AssetBacktest,
    BandResult,
    CurveMetrics,
    FollowerComparison,
    month_ends_until,
    window_start,
)
from .format_utils import german_decimal
from .indicators import MISSING, IndicatorReading, compute_readings
from .score import SCORE_DECIMALS, AssetOutlook, HorizonOutlook, combined_score, direction_for
from .snapshot import Observation

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"

JSON_INDENT = 2


@dataclass(frozen=True)
class IndicatorChange:
    """One indicator's recomputed Score at the previous Datenstand (D-28)."""

    previous_score: int | None
    previous_status: str
    changed: bool


@dataclass(frozen=True)
class AssetChange:
    """One Asset's D-28 change block, recomputed from the current snapshot."""

    previous_datenstand: date
    previous_combined_score: float
    delta: float
    streak_months: int | None
    indicators: Mapping[str, IndicatorChange]


def render_site(
    outlooks: tuple[AssetOutlook, ...],
    backtests: dict[str, AssetBacktest],
    run_date: date,
    out_dir: Path,
    series_notes: Mapping[str, str] | None = None,
    *,
    snapshot: dict[str, list[Observation]] | None = None,
    previous_datenstand: date | None = None,
) -> None:
    """Write index.html, methodik.html, data.json, and styles.css.

    ``series_notes`` carries the FR-008 step-2 stale labels from ``meta.json``;
    every indicator row whose series is stale displays its note in place.
    ``previous_datenstand`` is the D-28 stamp read before the refresh (``P``);
    with ``snapshot`` it renders the change block recomputed at ``P``.
    """

    notes = dict(series_notes or {})
    changes = _signal_changes(outlooks, snapshot, run_date, previous_datenstand)

    out_dir.mkdir(parents=True, exist_ok=True)
    environment = Environment(
        loader=FileSystemLoader(str(TEMPLATE_DIR)),
        autoescape=True,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )
    datenstand = run_date.isoformat()
    assets_view = tuple(
        _asset_view(
            outlook,
            backtests.get(outlook.asset.id),
            notes,
            changes.get(outlook.asset.id),
        )
        for outlook in outlooks
    )

    index_html = environment.get_template("index.html.j2").render(
        datenstand=datenstand,
        assets=assets_view,
        score_bands=_score_band_rows(),
    )
    methodik_html = environment.get_template("methodik.html.j2").render(
        datenstand=datenstand,
        threshold_tables=_threshold_tables(),
        halving_bands=_halving_bands(),
        trend_rules=_trend_rules(),
        score_bands=_score_band_rows(),
        min_band_sample_size=config.MIN_BAND_SAMPLE_SIZE,
        probability_min=config.PROBABILITY_MIN,
        probability_max=config.PROBABILITY_MAX,
        weight_tables=_weight_tables(outlooks, backtests),
        wilson_z_display=german_decimal(config.WILSON_Z, 2),
        cagr_days_display=german_decimal(config.CAGR_DAYS_PER_YEAR, 2),
        backtest_tables=_backtest_tables(outlooks, backtests),
        release_lags=_release_lag_views(),
        sources=_source_views(),
    )
    # ``_signal_changes`` returns a block only with a previous Datenstand.
    previous_iso = cast(date, previous_datenstand).isoformat() if changes else None
    data = _data_json(outlooks, backtests, datenstand, notes, changes, previous_iso)

    _write_text(out_dir / "index.html", index_html)
    _write_text(out_dir / "methodik.html", methodik_html)
    _write_text(
        out_dir / "data.json",
        json.dumps(data, sort_keys=True, ensure_ascii=False, indent=JSON_INDENT) + "\n",
    )
    (out_dir / "styles.css").write_bytes((TEMPLATE_DIR / "styles.css").read_bytes())


def _write_text(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8", newline="\n")


def _plain_number(value: float | None) -> str:
    if value is None:
        return ""
    return f"{value:g}".replace(".", ",")


def _format_value(reading: IndicatorReading, spec: config.IndicatorSpec) -> str:
    if reading.value is None:
        return "nicht verfügbar"
    formatted = f"{reading.value:.{spec.decimals}f}".replace(".", ",")
    return f"{formatted} {spec.unit_de}"


def _format_score(score: int | None) -> str:
    if score is None:
        return "–"
    if score > 0:
        return f"+{score}"
    return str(score)


def _format_combined_score(value: float) -> str:
    """German fixed-decimal display of the weighted Combined score (D-16)."""

    text = f"{value:.{config.COMBINED_SCORE_DECIMALS}f}".replace(".", ",")
    if value > 0:
        return f"+{text}"
    return text


def _round_score(value: float) -> float:
    return round(value, SCORE_DECIMALS)


def _signal_changes(
    outlooks: tuple[AssetOutlook, ...],
    snapshot: dict[str, list[Observation]] | None,
    run_date: date,
    previous: date | None,
) -> dict[str, AssetChange]:
    """Recompute every Asset at the previous Datenstand ``P`` (D-28).

    No stamp, or ``P >= run_date``, is the honest first-publish state and
    yields no block. Otherwise the previous readings come from the current
    snapshot, never from what was published then (A-9, OQ-004 (a)).
    """

    if snapshot is None or previous is None or previous >= run_date:
        return {}
    return {
        outlook.asset.id: _asset_change(outlook, snapshot, run_date, previous)
        for outlook in outlooks
    }


def _asset_change(
    outlook: AssetOutlook,
    snapshot: dict[str, list[Observation]],
    run_date: date,
    previous: date,
) -> AssetChange:
    previous_readings = compute_readings(outlook.asset, snapshot, previous)
    previous_by_id = {reading.id: reading for reading in previous_readings}
    indicators = {
        reading.id: IndicatorChange(
            previous_score=previous_by_id[reading.id].score,
            previous_status=previous_by_id[reading.id].status,
            changed=previous_by_id[reading.id].score != reading.score,
        )
        for reading in outlook.readings
    }
    previous_score = combined_score(previous_readings)
    delta = outlook.combined_score - previous_score
    _, current_direction = direction_for(outlook.combined_score)
    return AssetChange(
        previous_datenstand=previous,
        previous_combined_score=previous_score,
        delta=delta,
        streak_months=_direction_streak(outlook.asset, snapshot, run_date, current_direction),
        indicators=indicators,
    )


def _direction_streak(
    asset: config.AssetSpec,
    snapshot: dict[str, list[Observation]],
    run_date: date,
    current_direction: str,
) -> int | None:
    """Months the current direction has run, walking back the §7 grid (D-28).

    The walk starts at the last month-end on or before the Datenstand and stops
    at the first month-end whose recomputed direction differs. ``None`` means
    the snapshot has no §7 window; ``0`` means the direction changed after the
    last Monatsultimo (displayed as „neu").
    """

    start = window_start(asset, snapshot, run_date)
    if start is None:
        return None
    grid = month_ends_until(start, run_date)
    streak = 0
    for simulated in reversed(grid):
        _, direction = direction_for(combined_score(compute_readings(asset, snapshot, simulated)))
        if direction != current_direction:
            break
        streak += 1
    return streak


def _streak_display(months: int | None) -> str:
    if months is None:
        return "–"
    if months == 0:
        return "neu"
    if months == 1:
        return "1 Monat"
    return f"{months} Monate"


def _indicator_change_view(change: IndicatorChange) -> dict[str, Any]:
    previous_display = (
        "nicht verfügbar"
        if change.previous_status == MISSING
        else _format_score(change.previous_score)
    )
    return {
        "changed": change.changed,
        "previous_score": change.previous_score,
        "previous_status": change.previous_status,
        "previous_display": previous_display,
    }


def _change_view(change: AssetChange) -> dict[str, Any]:
    return {
        "previous_datenstand": change.previous_datenstand.isoformat(),
        "previous_combined_score": _round_score(change.previous_combined_score),
        "previous_combined_score_display": _format_combined_score(change.previous_combined_score),
        "delta": _round_score(change.delta),
        "delta_display": _format_combined_score(change.delta),
        "streak_months": change.streak_months,
        "streak_display": _streak_display(change.streak_months),
        "indicators": {
            indicator_id: _indicator_change_view(item)
            for indicator_id, item in change.indicators.items()
        },
    }


def _change_data(change: AssetChange) -> dict[str, Any]:
    return {
        "previous_datenstand": change.previous_datenstand.isoformat(),
        "previous_combined_score": _round_score(change.previous_combined_score),
        "delta": _round_score(change.delta),
        "streak_months": change.streak_months,
        "indicators": [
            {
                "id": indicator_id,
                "previous_score": item.previous_score,
                "previous_status": item.previous_status,
                "changed": item.changed,
            }
            for indicator_id, item in change.indicators.items()
        ],
    }


def _band_label(band: config.Band) -> str:
    if band.lower is None:
        return f"unter {_plain_number(band.upper)}"
    if band.upper is None:
        return f"ab {_plain_number(band.lower)}"
    return f"ab {_plain_number(band.lower)} bis unter {_plain_number(band.upper)}"


def _score_band_label(band: config.Band) -> str:
    """D-25 band label with German comma decimals and signed cut points."""

    if band.lower is None:
        assert band.upper is not None
        return f"unter {_format_combined_score(band.upper)}"
    if band.upper is None:
        return f"ab {_format_combined_score(band.lower)}"
    return f"ab {_format_combined_score(band.lower)} bis unter {_format_combined_score(band.upper)}"


def _score_band_rows() -> tuple[dict[str, Any], ...]:
    return tuple(
        {
            "score": band.score,
            "score_display": _format_score(band.score),
            "label": _score_band_label(band),
            "lower": "" if band.lower is None else _format_combined_score(band.lower),
            "upper": "" if band.upper is None else _format_combined_score(band.upper),
        }
        for band in config.COMBINED_SCORE_BANDS
    )


def _format_two_decimals(value: float) -> str:
    """German fixed two-decimal figure (D-16), e.g. ``z = 1,96`` (D-27)."""

    return german_decimal(value, 2)


def _format_weight(value: float) -> str:
    """German fixed three-decimal Beitragsgewicht (D-24, D-16)."""

    return german_decimal(value, 3)


def _hit_rate_with_sample(hit_rate: float | None, sample_size: int) -> str:
    """One derivation cell: the isolated Hit rate with its own n (D-24)."""

    if hit_rate is None:
        return f"– (n = {sample_size})"
    return f"{_format_percentage(hit_rate)} (n = {sample_size})"


def _weight_tables(
    outlooks: tuple[AssetOutlook, ...],
    backtests: dict[str, AssetBacktest],
) -> tuple[dict[str, Any], ...]:
    """Render the D-24 weights from config and the derivation from this run.

    The weight cell reads ``config.INDICATOR_WEIGHTS`` (D-06); the isolated Hit
    rates, their own sample sizes, and the raw contribution come from the same
    ``AssetBacktest.contributions`` the replay pass produced. Without a Backtest
    the weight still shows and the derivation stays empty.
    """

    tables = []
    for outlook in outlooks:
        asset = outlook.asset
        backtest = backtests.get(asset.id)
        contributions = (
            {item.indicator_id: item for item in backtest.contributions}
            if backtest is not None
            else {}
        )
        rows = []
        for indicator_id in asset.indicator_ids:
            spec = config.INDICATORS[indicator_id]
            contribution = contributions.get(indicator_id)
            cells = []
            for horizon in config.HORIZONS:
                item = contribution.horizon(horizon.id) if contribution is not None else None
                cells.append(
                    {
                        "id": horizon.id,
                        "label": horizon.label_de,
                        "display": _hit_rate_with_sample(
                            None if item is None else item.hit_rate,
                            0 if item is None else item.sample_size,
                        ),
                    }
                )
            rows.append(
                {
                    "id": indicator_id,
                    "name": spec.name_de,
                    "weight": config.INDICATOR_WEIGHTS[indicator_id],
                    "weight_display": _format_weight(config.INDICATOR_WEIGHTS[indicator_id]),
                    "raw_display": "–"
                    if contribution is None
                    else german_decimal(contribution.raw, 1),
                    "horizons": tuple(cells),
                }
            )
        tables.append(
            {
                "id": asset.id,
                "name": asset.name_de,
                "horizons": tuple(
                    {"id": horizon.id, "label": horizon.label_de} for horizon in config.HORIZONS
                ),
                "rows": tuple(rows),
            }
        )
    return tuple(tables)


def _indicator_notes(spec: config.IndicatorSpec, notes: Mapping[str, str]) -> tuple[str, ...]:
    return tuple(notes[series_id] for series_id in spec.series if series_id in notes)


def _indicator_view(
    reading: IndicatorReading,
    spec: config.IndicatorSpec,
    notes: Mapping[str, str],
    change: IndicatorChange | None = None,
) -> dict[str, Any]:
    return {
        "id": spec.id,
        "name": spec.name_de,
        "value_display": _format_value(reading, spec),
        "observation_date": (
            reading.observation_date.isoformat() if reading.observation_date else None
        ),
        "score": reading.score,
        "score_display": _format_score(reading.score),
        "status": reading.status,
        "is_missing": reading.status == MISSING,
        "source_name": spec.source_name,
        "rationale": spec.rationale_de,
        "notes": _indicator_notes(spec, notes),
        "change": None if change is None else _indicator_change_view(change),
    }


def _format_percentage(value: float | None) -> str:
    if value is None:
        return "–"
    return german_decimal(value, 1) + " %"


def _format_metric_percent(fraction: float) -> str:
    """A CurveMetrics rate (CAGR, Drawdown) as a German one-decimal percentage (D-16)."""

    return german_decimal(100.0 * fraction, 1) + " %"


def _format_interval_bounds(band: BandResult) -> str:
    """The D-27 bounds of one BandResult as a German range, or „–" below the gate."""

    if band.interval_low is None or band.interval_high is None:
        return "–"
    return f"{german_decimal(band.interval_low, 1)}–{german_decimal(band.interval_high, 1)} %"


def _band_label_short(band: int) -> str:
    return f"+{band}" if band > 0 else str(band)


def _window_display(backtest: AssetBacktest | None) -> str:
    if backtest is None or backtest.window_start is None or backtest.window_end is None:
        return "–"
    return f"{backtest.window_start.isoformat()} bis {backtest.window_end.isoformat()}"


def _confidence(horizon: HorizonOutlook, backtest: AssetBacktest | None) -> dict[str, Any]:
    if horizon.band is None:
        return {"available": False, "sample_size": None, "hit_rate": None, "interval_display": None}
    if backtest is None or not backtest.available:
        return {"available": False, "sample_size": None, "hit_rate": None, "interval_display": None}
    result = backtest.horizon(horizon.id)
    band = result.for_band(horizon.band) if result is not None else None
    if band is None:
        return {"available": False, "sample_size": None, "hit_rate": None, "interval_display": None}
    return {
        "available": True,
        "sample_size": band.sample_size,
        "hit_rate": band.hit_rate,
        "hit_rate_display": _format_percentage(band.hit_rate),
        "interval_display": band.interval_display,
    }


def _curve_data(metrics: CurveMetrics | None) -> dict[str, Any] | None:
    if metrics is None:
        return None
    return {
        "endwert": round(metrics.endwert, 6),
        "cagr": round(metrics.cagr, 6),
        "max_drawdown": round(metrics.max_drawdown, 6),
    }


def _curve_view(metrics: CurveMetrics | None) -> dict[str, Any] | None:
    data = _curve_data(metrics)
    if data is None or metrics is None:
        return None
    return {
        **data,
        "endwert_display": german_decimal(metrics.endwert, 1),
        "cagr_display": _format_metric_percent(metrics.cagr),
        "max_drawdown_display": _format_metric_percent(metrics.max_drawdown),
    }


def _follower_view(backtest: AssetBacktest | None, horizon_id: str) -> dict[str, Any]:
    follower = backtest.follower(horizon_id) if backtest is not None else None
    if (
        follower is None
        or not follower.available
        or follower.signal is None
        or follower.buy_and_hold is None
    ):
        return {"available": False, "signal": None, "buy_and_hold": None}
    return {
        "available": True,
        "signal": _curve_view(follower.signal),
        "buy_and_hold": _curve_view(follower.buy_and_hold),
    }


def _horizon_view(horizon: HorizonOutlook, backtest: AssetBacktest | None) -> dict[str, Any]:
    confidence = _confidence(horizon, backtest)
    return {
        "id": horizon.id,
        "label": horizon.label_de,
        "direction": horizon.direction,
        "direction_key": horizon.direction_key,
        "probability": horizon.probability,
        "probability_display": _format_percentage(horizon.probability),
        "probability_interval_display": confidence["interval_display"],
        "combined_score": horizon.combined_score,
        "confidence": confidence,
        "follower": _follower_view(backtest, horizon.id),
    }


def _asset_view(
    outlook: AssetOutlook,
    backtest: AssetBacktest | None,
    notes: Mapping[str, str],
    change: AssetChange | None = None,
) -> dict[str, Any]:
    change_view = None if change is None else _change_view(change)
    indicators = tuple(
        _indicator_view(
            reading,
            config.INDICATORS[reading.id],
            notes,
            None if change is None else change.indicators.get(reading.id),
        )
        for reading in outlook.readings
    )
    horizons = tuple(_horizon_view(horizon, backtest) for horizon in outlook.horizons)
    return {
        "id": outlook.asset.id,
        "name": outlook.asset.name_de,
        "combined_score": outlook.combined_score,
        "combined_score_display": _format_combined_score(outlook.combined_score),
        "available_count": outlook.available_count,
        "total_count": outlook.total_count,
        "horizons": horizons,
        "indicators": indicators,
        "change": change_view,
        "backtest": {
            "available": bool(backtest is not None and backtest.available),
            "window_display": _window_display(backtest),
        },
    }


def _indicator_data(
    reading: IndicatorReading,
    spec: config.IndicatorSpec,
    notes: Mapping[str, str],
) -> dict[str, Any]:
    urls = [config.SERIES_BY_ID[series_id].url for series_id in spec.series]
    return {
        "id": spec.id,
        "name": spec.name_de,
        "kind": spec.kind,
        "value": None if reading.value is None else round(reading.value, 6),
        "unit": spec.unit_de,
        "observation_date": (
            reading.observation_date.isoformat() if reading.observation_date else None
        ),
        "score": reading.score,
        "status": reading.status,
        "rationale": spec.rationale_de,
        "notes": list(_indicator_notes(spec, notes)),
        "source": {"name": spec.source_name, "urls": urls},
    }


def _follower_data(follower: FollowerComparison) -> dict[str, Any]:
    return {
        "horizon_id": follower.horizon_id,
        "days": follower.days,
        "available": follower.available,
        "signal": _curve_data(follower.signal),
        "buy_and_hold": _curve_data(follower.buy_and_hold),
    }


def _backtest_data(
    backtest: AssetBacktest | None,
    outlook: AssetOutlook,
) -> dict[str, Any]:
    if backtest is None or not backtest.available:
        return {
            "available": False,
            "window_start": None,
            "window_end": None,
            "horizons": [],
            "followers": [],
        }
    horizons = []
    for result in backtest.horizons:
        horizons.append(
            {
                "id": result.horizon_id,
                "window_start": _iso(backtest.window_start),
                "window_end": _iso(backtest.window_end),
                "bands": [
                    {
                        "band": band.band,
                        "sample_size": band.sample_size,
                        "hit_rate": None if band.hit_rate is None else round(band.hit_rate, 6),
                        "interval_low": (
                            None if band.interval_low is None else round(band.interval_low, 6)
                        ),
                        "interval_high": (
                            None if band.interval_high is None else round(band.interval_high, 6)
                        ),
                    }
                    for band in result.bands
                ],
                "current_band": next(
                    (
                        horizon.band
                        for horizon in outlook.horizons
                        if horizon.id == result.horizon_id
                    ),
                    None,
                ),
            }
        )
    return {
        "available": True,
        "window_start": _iso(backtest.window_start),
        "window_end": _iso(backtest.window_end),
        "horizons": horizons,
        "followers": [_follower_data(follower) for follower in backtest.followers],
    }


def _iso(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


def _data_json(
    outlooks: tuple[AssetOutlook, ...],
    backtests: dict[str, AssetBacktest],
    datenstand: str,
    notes: Mapping[str, str],
    changes: Mapping[str, AssetChange],
    previous_iso: str | None,
) -> dict[str, Any]:
    assets = []
    for outlook in outlooks:
        backtest = backtests.get(outlook.asset.id)
        horizons = []
        for horizon in outlook.horizons:
            confidence = _confidence(horizon, backtest)
            horizons.append(
                {
                    "id": horizon.id,
                    "label": horizon.label_de,
                    "direction": horizon.direction,
                    "direction_key": horizon.direction_key,
                    "probability": (
                        None if horizon.probability is None else round(horizon.probability, 6)
                    ),
                    "combined_score": _round_score(horizon.combined_score),
                    "band": horizon.band,
                    "sample_size": confidence["sample_size"],
                    "hit_rate": (
                        None if confidence["hit_rate"] is None else round(confidence["hit_rate"], 6)
                    ),
                }
            )
        asset_data: dict[str, Any] = {
            "id": outlook.asset.id,
            "name": outlook.asset.name_de,
            "combined_score": _round_score(outlook.combined_score),
            "available_indicators": outlook.available_count,
            "total_indicators": outlook.total_count,
            "indicators": [
                _indicator_data(reading, config.INDICATORS[reading.id], notes)
                for reading in outlook.readings
            ],
            "horizons": horizons,
            "backtest": _backtest_data(backtest, outlook),
        }
        change = changes.get(outlook.asset.id)
        if change is not None:
            asset_data["change"] = _change_data(change)
        assets.append(asset_data)
    document: dict[str, Any] = {
        "schema": 2,
        "datenstand": datenstand,
        "assets": assets,
        "horizons": [{"id": horizon.id, "label": horizon.label_de} for horizon in config.HORIZONS],
        "sources": [
            {"name": series.name_de, "source": series.source, "url": series.url}
            for series in config.sources()
        ],
    }
    if previous_iso is not None:
        document["previous_datenstand"] = previous_iso
    return document


def _threshold_tables() -> tuple[dict[str, Any], ...]:
    tables = []
    for table in config.threshold_tables():
        bands = table["bands"]
        assert isinstance(bands, tuple)
        rows = []
        for band in bands:
            assert isinstance(band, config.Band)
            rows.append(
                {
                    "score": band.score,
                    "score_display": _format_score(band.score),
                    "lower": "" if band.lower is None else str(band.lower),
                    "upper": "" if band.upper is None else str(band.upper),
                    "label": _band_label(band),
                }
            )
        tables.append(
            {
                "id": table["id"],
                "name": table["name_de"],
                "unit": table["unit_de"],
                "bands": tuple(rows),
            }
        )
    return tuple(tables)


def _halving_bands() -> tuple[dict[str, Any], ...]:
    return tuple(
        {
            "start": band.start_month,
            "end": band.end_month,
            "score": band.score,
            "score_display": _format_score(band.score),
            "label": f"ab {band.start_month} bis unter {band.end_month} Monaten",
        }
        for band in config.HALVING_BANDS
    )


def _trend_rules() -> tuple[dict[str, Any], ...]:
    rows = []
    for indicator_id, rule in config.TREND_RULES.items():
        spec = config.INDICATORS[indicator_id]
        threshold = f"{_plain_number(rule.threshold)} {rule.unit_de}"
        rows.append(
            {
                "id": indicator_id,
                "name": spec.name_de,
                "window_days": rule.window_days,
                "threshold": str(rule.threshold),
                "threshold_display": threshold,
                "up_text": f"Änderung ≤ −{threshold}",
                "down_text": f"Änderung ≥ +{threshold}",
            }
        )
    return tuple(rows)


def _backtest_tables(
    outlooks: tuple[AssetOutlook, ...],
    backtests: dict[str, AssetBacktest],
) -> tuple[dict[str, Any], ...]:
    tables = []
    for outlook in outlooks:
        backtest = backtests.get(outlook.asset.id)
        available = bool(backtest is not None and backtest.available)
        horizons = []
        if backtest is not None and available:
            for result in backtest.horizons:
                horizons.append(
                    {
                        "id": result.horizon_id,
                        "label": config.HORIZON_BY_ID[result.horizon_id].label_de,
                        "rows": tuple(
                            {
                                "band": band.band,
                                "band_display": _band_label_short(band.band),
                                "sample_size": band.sample_size,
                                "hit_rate": band.hit_rate,
                                "hit_rate_value": (
                                    "" if band.hit_rate is None else f"{band.hit_rate:.6f}"
                                ),
                                "hit_rate_display": _format_percentage(band.hit_rate),
                                "interval_bounds_display": _format_interval_bounds(band),
                            }
                            for band in result.bands
                        ),
                    }
                )
        tables.append(
            {
                "id": outlook.asset.id,
                "name": outlook.asset.name_de,
                "available": available,
                "window_display": _window_display(backtest),
                "horizons": tuple(horizons),
            }
        )
    return tuple(tables)


def _release_lag_views() -> tuple[dict[str, Any], ...]:
    return tuple(
        {
            "id": series.id,
            "name": series.name_de,
            "source": series.source,
            "lag_days": series.release_lag_days,
        }
        for series in config.release_lag_rows()
    )


def _source_views() -> tuple[dict[str, Any], ...]:
    return tuple(
        {
            "name": series.name_de,
            "source": series.source,
            "url": series.url,
        }
        for series in config.sources()
    )
