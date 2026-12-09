"""Render the static German site from scored results and config (D-06).

No wall-clock, sorted JSON keys, fixed iteration order, and one newline style
keep two runs over the same snapshot byte-identical (NFR-003, D-16).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader

from . import config
from .backtest import AssetBacktest
from .indicators import MISSING, IndicatorReading
from .score import AssetOutlook, HorizonOutlook

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"

JSON_INDENT = 2


def render_site(
    outlooks: tuple[AssetOutlook, ...],
    backtests: dict[str, AssetBacktest],
    run_date: date,
    out_dir: Path,
    series_notes: Mapping[str, str] | None = None,
) -> None:
    """Write index.html, methodik.html, data.json, and styles.css.

    ``series_notes`` carries the FR-008 step-2 stale labels from ``meta.json``;
    every indicator row whose series is stale displays its note in place.
    """

    notes = dict(series_notes or {})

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
        _asset_view(outlook, backtests.get(outlook.asset.id), notes) for outlook in outlooks
    )

    index_html = environment.get_template("index.html.j2").render(
        datenstand=datenstand,
        assets=assets_view,
    )
    methodik_html = environment.get_template("methodik.html.j2").render(
        datenstand=datenstand,
        threshold_tables=_threshold_tables(),
        halving_bands=_halving_bands(),
        trend_rules=_trend_rules(),
        probability_tables=_probability_tables(),
        backtest_tables=_backtest_tables(outlooks, backtests),
        release_lags=_release_lag_views(),
        sources=_source_views(),
    )
    data = _data_json(outlooks, backtests, datenstand, notes)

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


def _band_label(band: config.Band) -> str:
    if band.lower is None:
        return f"unter {_plain_number(band.upper)}"
    if band.upper is None:
        return f"ab {_plain_number(band.lower)}"
    return f"ab {_plain_number(band.lower)} bis unter {_plain_number(band.upper)}"


def _indicator_notes(spec: config.IndicatorSpec, notes: Mapping[str, str]) -> tuple[str, ...]:
    return tuple(notes[series_id] for series_id in spec.series if series_id in notes)


def _indicator_view(
    reading: IndicatorReading,
    spec: config.IndicatorSpec,
    notes: Mapping[str, str],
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
    }


def _format_hit_rate(value: float | None) -> str:
    if value is None:
        return "–"
    return f"{value:.1f}".replace(".", ",") + " %"


def _band_label_short(band: int) -> str:
    if band <= -5:
        return "≤ −5"
    if band >= 5:
        return "≥ +5"
    return f"+{band}" if band > 0 else str(band)


def _window_display(backtest: AssetBacktest | None) -> str:
    if backtest is None or backtest.window_start is None or backtest.window_end is None:
        return "–"
    return f"{backtest.window_start.isoformat()} bis {backtest.window_end.isoformat()}"


def _confidence(horizon: HorizonOutlook, backtest: AssetBacktest | None) -> dict[str, Any]:
    if backtest is None or not backtest.available:
        return {"available": False, "sample_size": None, "hit_rate": None}
    result = backtest.horizon(horizon.id)
    band = result.for_band(horizon.band) if result is not None else None
    if band is None:
        return {"available": False, "sample_size": None, "hit_rate": None}
    return {
        "available": True,
        "sample_size": band.sample_size,
        "hit_rate": band.hit_rate,
        "hit_rate_display": _format_hit_rate(band.hit_rate),
    }


def _asset_view(
    outlook: AssetOutlook,
    backtest: AssetBacktest | None,
    notes: Mapping[str, str],
) -> dict[str, Any]:
    indicators = tuple(
        _indicator_view(reading, config.INDICATORS[reading.id], notes)
        for reading in outlook.readings
    )
    horizons = tuple(
        {
            "id": horizon.id,
            "label": horizon.label_de,
            "direction": horizon.direction,
            "direction_key": horizon.direction_key,
            "probability": horizon.probability,
            "combined_score": horizon.combined_score,
            "confidence": _confidence(horizon, backtest),
        }
        for horizon in outlook.horizons
    )
    return {
        "id": outlook.asset.id,
        "name": outlook.asset.name_de,
        "combined_score": outlook.combined_score,
        "available_count": outlook.available_count,
        "total_count": outlook.total_count,
        "horizons": horizons,
        "indicators": indicators,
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
    }


def _iso(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


def _data_json(
    outlooks: tuple[AssetOutlook, ...],
    backtests: dict[str, AssetBacktest],
    datenstand: str,
    notes: Mapping[str, str],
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
                    "probability": horizon.probability,
                    "probability_steigend": horizon.probability_steigend,
                    "combined_score": horizon.combined_score,
                    "band": horizon.band,
                    "sample_size": confidence["sample_size"],
                    "hit_rate": (
                        None if confidence["hit_rate"] is None else round(confidence["hit_rate"], 6)
                    ),
                }
            )
        assets.append(
            {
                "id": outlook.asset.id,
                "name": outlook.asset.name_de,
                "combined_score": outlook.combined_score,
                "available_indicators": outlook.available_count,
                "total_indicators": outlook.total_count,
                "indicators": [
                    _indicator_data(reading, config.INDICATORS[reading.id], notes)
                    for reading in outlook.readings
                ],
                "horizons": horizons,
                "backtest": _backtest_data(backtest, outlook),
            }
        )
    return {
        "schema": 1,
        "datenstand": datenstand,
        "assets": assets,
        "horizons": [{"id": horizon.id, "label": horizon.label_de} for horizon in config.HORIZONS],
        "sources": [
            {"name": series.name_de, "source": series.source, "url": series.url}
            for series in config.sources()
        ],
    }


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


def _probability_tables() -> tuple[dict[str, Any], ...]:
    return tuple(
        {
            "id": horizon.id,
            "label": horizon.label_de,
            "rows": tuple(
                {
                    "score": score,
                    "score_display": _format_score(score),
                    "probability": probability,
                }
                for score, probability in config.probability_rows(horizon.id)
            ),
        }
        for horizon in config.HORIZONS
    )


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
                                "hit_rate_display": _format_hit_rate(band.hit_rate),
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
