"""Render the static German site from scored results and config (D-06).

No wall-clock, sorted JSON keys, fixed iteration order, and one newline style
keep two runs over the same snapshot byte-identical (NFR-003, D-16).
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader

from . import config
from .indicators import IndicatorReading
from .score import AssetOutlook

TEMPLATE_DIR = Path(__file__).resolve().parents[2] / "templates"

JSON_INDENT = 2


def render_site(
    outlooks: tuple[AssetOutlook, ...],
    run_date: date,
    out_dir: Path,
) -> None:
    """Write index.html, methodik.html, data.json, and styles.css."""

    out_dir.mkdir(parents=True, exist_ok=True)
    environment = Environment(
        loader=FileSystemLoader(str(TEMPLATE_DIR)),
        autoescape=True,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )
    datenstand = run_date.isoformat()
    assets_view = tuple(_asset_view(outlook) for outlook in outlooks)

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
        release_lags=_release_lag_views(),
        sources=_source_views(),
    )
    data = _data_json(outlooks, datenstand)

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


def _indicator_view(
    reading: IndicatorReading,
    spec: config.IndicatorSpec,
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
        "source_name": spec.source_name,
        "rationale": spec.rationale_de,
    }


def _asset_view(outlook: AssetOutlook) -> dict[str, Any]:
    indicators = tuple(
        _indicator_view(reading, config.INDICATORS[reading.id])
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
    }


def _indicator_data(
    reading: IndicatorReading,
    spec: config.IndicatorSpec,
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
        "source": {"name": spec.source_name, "urls": urls},
    }


def _data_json(
    outlooks: tuple[AssetOutlook, ...],
    datenstand: str,
) -> dict[str, Any]:
    assets = []
    for outlook in outlooks:
        assets.append(
            {
                "id": outlook.asset.id,
                "name": outlook.asset.name_de,
                "combined_score": outlook.combined_score,
                "available_indicators": outlook.available_count,
                "total_indicators": outlook.total_count,
                "indicators": [
                    _indicator_data(reading, config.INDICATORS[reading.id])
                    for reading in outlook.readings
                ],
                "horizons": [
                    {
                        "id": horizon.id,
                        "label": horizon.label_de,
                        "direction": horizon.direction,
                        "direction_key": horizon.direction_key,
                        "probability": horizon.probability,
                        "probability_steigend": horizon.probability_steigend,
                        "combined_score": horizon.combined_score,
                        "band": horizon.band,
                    }
                    for horizon in outlook.horizons
                ],
            }
        )
    return {
        "schema": 1,
        "datenstand": datenstand,
        "assets": assets,
        "horizons": [
            {"id": horizon.id, "label": horizon.label_de} for horizon in config.HORIZONS
        ],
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
                "up_text": f"Änderung ≤ −{threshold} in {rule.window_days} Tagen",
                "down_text": f"Änderung ≥ +{threshold} in {rule.window_days} Tagen",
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
