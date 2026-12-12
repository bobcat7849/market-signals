"""Read and write the committed raw-data snapshot (``data/raw``).

Snapshot layout (D-05): one ``<series-id>.csv`` per series with the header
``date,value`` and an optional ``meta.json`` that maps a series id to its file
name. Values are ISO dates and numbers; FRED ``.`` markers are dropped here
(D-19), never forward-filled, so an observation date on the site is always a
real observation.

This module owns the one CSV reader and the missing-marker set, so the fetch
layer and the snapshot share exactly one D-19 rule. It also owns the one
``meta.json`` writer and the D-28 Datenstand stamp (top-level ``run_date``).
"""

from __future__ import annotations

import bisect
import csv
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from . import config

MISSING_MARKERS = frozenset({"", ".", "NA", "N/A", "NaN"})
SNAPSHOT_SCHEMA = 1
SNAPSHOT_DESCRIPTION = "Raw-data snapshot written by the fetch layer (D-05)."


def _meta_document(path: Path) -> dict[str, Any]:
    """Parse ``meta.json``; an absent or unusable file reads as ``{}``."""

    if not path.is_file():
        return {}
    try:
        document: Any = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return document if isinstance(document, dict) else {}


def read_datenstand(directory: Path) -> date | None:
    """The committed Datenstand stamp ``P`` (D-28), or ``None`` without one.

    A snapshot written before the stamp existed, or one whose stamp is not an
    ISO date, yields ``None`` — the honest "no previous publish" state.
    """

    raw = _meta_document(directory / config.SNAPSHOT_META_FILE).get("run_date")
    if not isinstance(raw, str):
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


def write_meta(
    path: Path,
    entries: Mapping[str, Mapping[str, Any]],
    *,
    run_date: date | None = None,
) -> None:
    """Write ``meta.json`` with sorted keys and no wall-clock timestamp (D-16).

    ``run_date`` is the D-28 Datenstand stamp; live refreshes set it once, after
    every series entry is written.
    """

    document: dict[str, Any] = {
        "schema": SNAPSHOT_SCHEMA,
        "description": SNAPSHOT_DESCRIPTION,
        "series": dict(entries),
    }
    if run_date is not None:
        document["run_date"] = run_date.isoformat()
    path.write_text(
        json.dumps(document, sort_keys=True, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def write_datenstand(directory: Path, run_date: date) -> None:
    """Stamp a live refresh's run date into ``meta.json`` exactly once (D-28)."""

    meta_path = directory / config.SNAPSHOT_META_FILE
    entries = _meta_document(meta_path).get("series")
    write_meta(meta_path, entries if isinstance(entries, dict) else {}, run_date=run_date)


@dataclass(frozen=True, order=True)
class Observation:
    """One normalized date/value pair from a snapshot series."""

    date: date
    value: float


def load_snapshot(directory: Path) -> dict[str, list[Observation]]:
    """Return every readable series in ``directory``, keyed by series id.

    A series whose CSV is absent or unusable is simply missing from the result;
    the caller renders that indicator as ``nicht verfügbar`` (FR-008).
    """

    files = _series_files(directory)
    snapshot: dict[str, list[Observation]] = {}
    for series_id in config.SERIES_IDS:
        path = files.get(series_id)
        if path is None or not path.is_file():
            continue
        observations = read_series_csv(path)
        if observations:
            snapshot[series_id] = observations
    return snapshot


def load_series_notes(directory: Path) -> dict[str, str]:
    """Stale notes from ``meta.json``, keyed by series id (FR-008 step 2).

    Only ``stale`` entries carry a displayable note; a ``missing`` row renders
    ``nicht verfügbar`` from the indicator status instead, so its diagnostic
    note stays in the snapshot and off the public page.
    """

    meta_path = directory / config.SNAPSHOT_META_FILE
    if not meta_path.is_file():
        return {}
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    entries = meta.get("series") if isinstance(meta, dict) else None
    if not isinstance(entries, dict):
        return {}
    notes: dict[str, str] = {}
    for series_id, entry in entries.items():
        if not isinstance(entry, dict) or entry.get("status") != "stale":
            continue
        note = entry.get("note_de")
        if isinstance(note, str) and note:
            notes[series_id] = note
    return notes


def _series_files(directory: Path) -> dict[str, Path]:
    """Resolve each expected series id to a file, honouring ``meta.json``."""

    files = {series_id: directory / f"{series_id}.csv" for series_id in config.SERIES_IDS}
    meta_path = directory / "meta.json"
    if not meta_path.is_file():
        return files
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return files
    entries = meta.get("series")
    if not isinstance(entries, dict):
        return files
    for series_id in config.SERIES_IDS:
        entry = entries.get(series_id)
        if isinstance(entry, str):
            files[series_id] = directory / entry
        elif isinstance(entry, dict) and isinstance(entry.get("file"), str):
            files[series_id] = directory / entry["file"]
    return files


def read_series_csv(path: Path) -> list[Observation]:
    """Read one ``date,value`` CSV, dropping missing markers and duplicates.

    The single D-19 reader: the snapshot loader and the fetch layer's committed
    fallbacks both call this function.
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


def last_on_or_before(
    observations: list[Observation],
    target: date,
) -> Observation | None:
    """The last observation dated on or before ``target`` (shared §7 rule)."""

    dates = [observation.date for observation in observations]
    index = bisect.bisect_right(dates, target) - 1
    if index < 0:
        return None
    return observations[index]
