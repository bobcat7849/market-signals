"""FRED fetch layer: official REST API behind an injectable HTTP transport.

One request per series (C-003), key from ``FRED_API_KEY`` (D-02), and the
normalized frame contains only real observations — FRED's ``.`` missing marker
is dropped, never forward-filled (D-19). A transport failure becomes
``SourceUnavailable`` so the FR-008 ladder can fall back to the committed
snapshot; a missing key is a hard ``ConfigError`` deliberately *not* softened.

The snapshot writers live here because this ticket owns only the two fetch
modules; ``fetch_prices`` reuses them (design §9 names a single ``fetch.py``,
which a later ticket owns).
"""

from __future__ import annotations

import csv
import json
import math
import os
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from . import config
from .snapshot import Observation

MISSING_MARKERS = frozenset({"", ".", "NA", "N/A", "NaN"})
SNAPSHOT_SCHEMA = 1


class SourceUnavailable(RuntimeError):
    """One source could not be fetched; the FR-008 ladder takes over."""


class ConfigError(RuntimeError):
    """Hard configuration error, never softened into a stale fallback (D-02)."""


@dataclass(frozen=True)
class HttpResponse:
    """The minimal HTTP response the fetchers consume."""

    status: int
    body: str


Transport = Callable[[str, float], HttpResponse]


def http_get(url: str, timeout: float) -> HttpResponse:
    """Default transport: one GET, no retries, no logging of the URL."""

    request = urllib.request.Request(
        url,
        headers={"User-Agent": "market-signals/0.1"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
            return HttpResponse(int(response.status), body)
    except urllib.error.HTTPError as error:
        raise SourceUnavailable(f"HTTP {error.code}") from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise SourceUnavailable(f"HTTP request failed ({error.__class__.__name__})") from error


def load_api_key(environ: Mapping[str, str] | None = None) -> str:
    """Read ``FRED_API_KEY``; a missing key aborts before any request (D-02)."""

    source = os.environ if environ is None else environ
    api_key = source.get(config.FRED_API_KEY_ENV, "").strip()
    if not api_key:
        raise ConfigError(
            f"{config.FRED_API_KEY_ENV} is not set; a FRED API key is required (design D-02)"
        )
    return api_key


def fred_observations_url(series_id: str, api_key: str) -> str:
    """Build the one observations URL for a series (the key stays out of logs)."""

    query = urllib.parse.urlencode(
        {
            "series_id": series_id,
            "api_key": api_key,
            "file_type": "json",
        }
    )
    return f"{config.FRED_API_BASE}?{query}"


def parse_fred_observations(payload: str, series_id: str) -> list[Observation]:
    """Normalize a FRED ``observations`` JSON payload to a sorted frame.

    Rows encoded ``.`` (or another missing marker) are dropped here, never
    forward-filled (D-19); duplicate dates keep the last real value.
    """

    try:
        document: Any = json.loads(payload)
    except json.JSONDecodeError as error:
        raise SourceUnavailable(f"FRED {series_id}: invalid JSON") from error
    rows: Any = document.get("observations") if isinstance(document, dict) else None
    if not isinstance(rows, list):
        raise SourceUnavailable(f"FRED {series_id}: payload has no observations list")

    by_date: dict[date, float] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        raw_date = row.get("date")
        raw_value = row.get("value")
        if not isinstance(raw_date, str) or not isinstance(raw_value, str):
            continue
        if raw_value.strip() in MISSING_MARKERS:
            continue
        try:
            observation_date = date.fromisoformat(raw_date.strip())
            value = float(raw_value)
        except ValueError:
            continue
        if not math.isfinite(value):
            continue
        by_date[observation_date] = value

    observations = [
        Observation(observation_date, by_date[observation_date])
        for observation_date in sorted(by_date)
    ]
    if not observations:
        raise SourceUnavailable(f"FRED {series_id}: no usable observations")
    return observations


def fetch_fred_series(
    series_id: str,
    api_key: str,
    *,
    transport: Transport = http_get,
    timeout: float = config.FETCH_TIMEOUT_SECONDS,
) -> list[Observation]:
    """Fetch exactly one FRED series with exactly one request (C-003)."""

    url = fred_observations_url(series_id, api_key)
    try:
        response = transport(url, timeout)
    except SourceUnavailable:
        raise
    except (OSError, TimeoutError) as error:
        raise SourceUnavailable(
            f"FRED {series_id}: request failed ({error.__class__.__name__})"
        ) from error
    if response.status != 200:
        raise SourceUnavailable(f"FRED {series_id}: HTTP {response.status}")
    return parse_fred_observations(response.body, series_id)


def format_snapshot_value(value: float) -> str:
    """Fixed-precision float text for the committed snapshot (D-16, NFR-003)."""

    text = f"{value:.10f}".rstrip("0").rstrip(".")
    return text or "0"


def write_series_csv(path: Path, observations: Sequence[Observation]) -> None:
    """Write one deterministic ``date,value`` CSV, sorted by date."""

    ordered = sorted(observations, key=lambda observation: observation.date)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write("date,value\n")
        for observation in ordered:
            handle.write(
                f"{observation.date.isoformat()},{format_snapshot_value(observation.value)}\n"
            )


def read_series_csv(path: Path) -> list[Observation]:
    """Read one ``date,value`` CSV, dropping missing markers (D-19).

    ``snapshot.load_snapshot`` only knows the indicator series ids, so the
    price fallback reads its own committed files here; both readers share the
    same marker set and sort/dedupe rule.
    """

    by_date: dict[date, float] = {}
    try:
        handle = path.open(newline="", encoding="utf-8")
    except OSError:
        return []
    with handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            return []
        date_field = "date" if "date" in reader.fieldnames else "observation_date"
        if date_field not in reader.fieldnames or "value" not in reader.fieldnames:
            return []
        for row in reader:
            raw_date = (row.get(date_field) or "").strip()
            raw_value = (row.get("value") or "").strip()
            if not raw_date or raw_value in MISSING_MARKERS:
                continue
            try:
                observation_date = date.fromisoformat(raw_date)
                value = float(raw_value)
            except ValueError:
                continue
            if not math.isfinite(value):
                continue
            by_date[observation_date] = value
    return [
        Observation(observation_date, by_date[observation_date])
        for observation_date in sorted(by_date)
    ]


def write_meta(path: Path, entries: Mapping[str, Mapping[str, Any]]) -> None:
    """Write ``meta.json`` with sorted keys and no wall-clock timestamp (D-16)."""

    document = {
        "schema": SNAPSHOT_SCHEMA,
        "description": "Raw-data snapshot written by the fetch layer (D-05).",
        "series": dict(entries),
    }
    path.write_text(
        json.dumps(document, sort_keys=True, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
