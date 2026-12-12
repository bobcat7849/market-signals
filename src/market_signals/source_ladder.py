"""The one per-source FR-008 ladder (design §8; FR-008).

Fresh fetch → committed snapshot (``stale``) → missing. The ladder is a neutral
seam shared by every fetch module: the transport, parser, and even unexpected
exceptions degrade to the next rung instead of aborting the run. A failure is
never swallowed silently — the stale note or the missing status names it.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from . import config
from .fetch_fred import SourceUnavailable, write_series_csv
from .snapshot import Observation, read_datenstand, read_series_csv, write_meta

FRESH = "fresh"
STALE = "stale"
MISSING = "missing"


@dataclass(frozen=True)
class SeriesReport:
    """What the ladder did for one series in this run."""

    series_id: str
    status: str
    observation_date: date | None = None
    note_de: str | None = None


@dataclass(frozen=True)
class FetchedSeries:
    """A successful fetch, optionally naming a different source (CoinGecko)."""

    observations: Sequence[Observation]
    source: str | None = None
    url: str | None = None


LadderFetcher = Callable[[], FetchedSeries]


def stale_note(observation_date: date) -> str:
    """The pinned German stale label for a committed observation date (§11)."""

    return f"Quelle seit {observation_date.isoformat()} nicht aktualisiert"


def entry(
    *,
    source: str,
    url: str,
    file_name: str | None,
    observations: Sequence[Observation],
    status: str,
    note_de: str | None,
) -> dict[str, Any]:
    """Build one ``meta.json`` series entry in the pinned shape."""

    record: dict[str, Any] = {
        "source": source,
        "url": url,
        "rows": len(observations),
        "status": status,
        "note_de": note_de,
    }
    if file_name is not None:
        record["file"] = file_name
    record["observation_date"] = observations[-1].date.isoformat() if observations else None
    return record


def _failure_label(error: Exception) -> str:
    return f"{error.__class__.__name__}: {error}"


def _meta_entries(snapshot_dir: Path) -> dict[str, Any]:
    path = snapshot_dir / config.SNAPSHOT_META_FILE
    if not path.is_file():
        return {}
    try:
        document: Any = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    entries = document.get("series") if isinstance(document, dict) else None
    return dict(entries) if isinstance(entries, dict) else {}


def _write_entry(snapshot_dir: Path, series_id: str, record: Mapping[str, Any]) -> None:
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    entries = _meta_entries(snapshot_dir)
    entries[series_id] = record
    # Keep the committed Datenstand stamp across a refresh's per-series writes;
    # the live pipeline writes the new stamp once after every source is done.
    write_meta(
        snapshot_dir / config.SNAPSHOT_META_FILE,
        entries,
        run_date=read_datenstand(snapshot_dir),
    )


def run_source_ladder(
    snapshot_dir: Path,
    *,
    series_id: str,
    url: str,
    fetcher: LadderFetcher,
    as_of: date,
    source: str | None = None,
) -> SeriesReport:
    """Apply FR-008 to one source: fresh, stale, or missing.

    Any exception from the fetcher is caught here, so an unexpected openpyxl,
    xlrd, or transport error cannot abort the run: the committed series is
    preserved with a note that states the failure, or the row is missing when no
    snapshot exists (design §8 steps 2-3). A successful fetch whose newest
    observation is older than its max-age bound is written but recorded ``stale``
    (D-22), the same step as a failed fetch.
    """

    snapshot_dir.mkdir(parents=True, exist_ok=True)
    series = config.SERIES_BY_ID[series_id]
    entry_source = source or series.source
    file_name = f"{series_id}.csv"
    committed = read_series_csv(snapshot_dir / file_name)

    failure: Exception | None = None
    fetched: FetchedSeries | None = None
    try:
        fetched = fetcher()
    except Exception as error:  # noqa: BLE001 - the ladder seam must absorb any source error
        failure = error

    observations: list[Observation] = list(fetched.observations) if fetched else []
    if not observations and failure is None:
        failure = SourceUnavailable("keine Beobachtungen")

    if observations:
        assert fetched is not None
        write_series_csv(snapshot_dir / file_name, observations)
        newest = max(observation.date for observation in observations)
        status = FRESH
        note: str | None = None
        if (as_of - newest).days > config.max_age_days(series):
            status = STALE
            note = stale_note(newest)
        _write_entry(
            snapshot_dir,
            series_id,
            entry(
                source=fetched.source or entry_source,
                url=fetched.url or url,
                file_name=file_name,
                observations=observations,
                status=status,
                note_de=note,
            ),
        )
        return SeriesReport(series_id, status, newest, note)

    if committed:
        note = stale_note(committed[-1].date)
        if failure is not None and not isinstance(failure, SourceUnavailable):
            note = f"{note} ({_failure_label(failure)})"
        _write_entry(
            snapshot_dir,
            series_id,
            entry(
                source=config.SNAPSHOT_SOURCE,
                url=url,
                file_name=file_name,
                observations=committed,
                status=STALE,
                note_de=note,
            ),
        )
        return SeriesReport(series_id, STALE, committed[-1].date, note)

    note = f"Quelle nicht verfügbar ({_failure_label(failure)})" if failure else None
    _write_entry(
        snapshot_dir,
        series_id,
        entry(
            source=entry_source,
            url=url,
            file_name=None,
            observations=(),
            status=MISSING,
            note_de=note,
        ),
    )
    return SeriesReport(series_id, MISSING, note_de=note)


__all__ = [
    "FRESH",
    "MISSING",
    "STALE",
    "FetchedSeries",
    "LadderFetcher",
    "SeriesReport",
    "entry",
    "run_source_ladder",
    "stale_note",
]
