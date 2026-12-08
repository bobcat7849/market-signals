"""WGC central-bank gold changes and the fragile-source FR-008 ladder.

The World Gold Council „Changes in World Official Gold Reserves" workbook is
the one no-SDK source whose file URL moves between releases (D-17). Its
``Monthly`` sheet carries one row per country and one column per month; a
month's world net change is the sum of that column's country values in tonnes
(design §3 row 3). The observation date is the first of the month, the reference
period the 70-day release lag counts from (TC-5.05).

This module also owns the binary HTTP transport that ``fetch_cape`` needs and
the shared per-source ladder used by the three ticket-#5 fetchers: fresh fetch →
committed snapshot (``stale``) → missing (FR-008). No source can abort the run;
the run-level blackout exit stays the CLI's decision (design §8).
"""

from __future__ import annotations

import io
import json
import math
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.utils.datetime import from_excel
from openpyxl.utils.exceptions import InvalidFileException

from . import config
from .fetch_fred import (
    SourceUnavailable,
    read_series_csv,
    write_meta,
    write_series_csv,
)
from .fetch_prices import FRESH, MISSING, STALE, SeriesReport, _entry, _stale_note
from .snapshot import Observation


@dataclass(frozen=True)
class BinaryHttpResponse:
    """The minimal binary HTTP response the XLSX/XLS fetchers consume."""

    status: int
    body: bytes


BinaryTransport = Callable[[str, float], BinaryHttpResponse]

_SKIP_ROW_LABELS = frozenset({"last month", "this month", "month column"})


def http_get_bytes(url: str, timeout: float) -> BinaryHttpResponse:
    """Default binary transport: one GET, no retries, no logging of the URL."""

    request = urllib.request.Request(
        url,
        headers={"User-Agent": "market-signals/0.1"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return BinaryHttpResponse(int(response.status), response.read())
    except urllib.error.HTTPError as error:
        raise SourceUnavailable(f"HTTP {error.code}") from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise SourceUnavailable(f"HTTP request failed ({error.__class__.__name__})") from error


# --- WGC „Changes in World Official Gold Reserves" --------------------------


def _month_from_header(value: Any) -> tuple[int, int] | None:
    """Read a month header cell as ``(year, month)``; ``None`` when not a date."""

    if isinstance(value, datetime | date):
        return value.year, value.month
    if isinstance(value, int | float) and not isinstance(value, bool):
        if 20_000 <= float(value) <= 80_000:
            converted = from_excel(float(value))
            return converted.year, converted.month
        return None
    if isinstance(value, str):
        text = value.strip()
        try:
            converted = datetime.strptime(text, "%Y-%m-%d")
        except ValueError:
            try:
                converted = datetime.strptime(text, "%Y-%m")
            except ValueError:
                return None
        return converted.year, converted.month
    return None


def _find_header(sheet: Any) -> tuple[int, int, int]:
    """Locate ``Country``/``Comments`` and return (row, name column, first month).

    The real workbook has shifted its layout between releases (header row 1 with
    the country in column A, or header row 8 with the country in column B), so
    the row and column are detected from the two adjacent header labels rather
    than hard-coded.
    """

    max_row = min(int(sheet.max_row or 1), 20)
    max_col = min(int(sheet.max_column or 1), 3)
    for row in range(1, max_row + 1):
        for column in range(1, max_col + 1):
            name = sheet.cell(row=row, column=column).value
            comment = sheet.cell(row=row, column=column + 1).value
            if (
                isinstance(name, str)
                and name.strip() == "Country"
                and isinstance(comment, str)
                and comment.strip() == "Comments"
            ):
                return row, column, column + 2
    raise SourceUnavailable("WGC: Monthly sheet has no Country/Comments header")


def _column_has_data(sheet: Any, column: int, first_row: int) -> bool:
    for row in range(first_row, int(sheet.max_row or 0) + 1):
        value = sheet.cell(row=row, column=column).value
        if value is not None and not (isinstance(value, str) and not value.strip()):
            return True
    return False


def _is_label(name: str) -> bool:
    lowered = name.strip().lower()
    return lowered.startswith("=>") or "country lookup" in lowered or lowered in _SKIP_ROW_LABELS


def parse_wgc_changes(body: bytes) -> list[Observation]:
    """Normalize one WGC ``Monthly`` sheet to first-of-month world net tonnes."""

    try:
        workbook = load_workbook(io.BytesIO(body), data_only=True)
    except (BadZipFile, InvalidFileException, KeyError, OSError, ValueError) as error:
        raise SourceUnavailable("WGC: response is not an XLSX workbook") from error
    if "Monthly" not in workbook.sheetnames:
        raise SourceUnavailable("WGC: workbook has no Monthly sheet")
    sheet = workbook["Monthly"]

    header_row, name_column, first_month_column = _find_header(sheet)
    month_columns: list[tuple[int, date]] = []
    for column in range(first_month_column, int(sheet.max_column or 0) + 1):
        raw_header = sheet.cell(row=header_row, column=column).value
        if raw_header is None or (isinstance(raw_header, str) and not raw_header.strip()):
            if _column_has_data(sheet, column, header_row + 1):
                raise SourceUnavailable(f"WGC: data column {column} has no month header")
            continue
        year_month = _month_from_header(raw_header)
        if year_month is None:
            raise SourceUnavailable(f"WGC: invalid month header in column {column}")
        month_columns.append((column, date(year_month[0], year_month[1], 1)))
    if not month_columns:
        raise SourceUnavailable("WGC: Monthly sheet has no month columns")

    totals: dict[date, float] = {}
    counts: dict[date, int] = {}
    for row in range(header_row + 1, int(sheet.max_row or 0) + 1):
        name = sheet.cell(row=row, column=name_column).value
        if not isinstance(name, str) or not name.strip() or _is_label(name):
            continue
        for column, month in month_columns:
            value = sheet.cell(row=row, column=column).value
            if value is None or (isinstance(value, str) and not value.strip()):
                continue
            if isinstance(value, bool) or not isinstance(value, int | float):
                raise SourceUnavailable(f"WGC: non-numeric change at row {row}, column {column}")
            number = float(value)
            if not math.isfinite(number):
                raise SourceUnavailable(f"WGC: non-finite change at row {row}, column {column}")
            totals[month] = totals.get(month, 0.0) + number
            counts[month] = counts.get(month, 0) + 1

    observations = [
        Observation(month, totals[month]) for month in sorted(totals) if counts.get(month, 0) > 0
    ]
    if not observations:
        raise SourceUnavailable("WGC: Monthly sheet has no usable changes")
    return observations


def fetch_wgc_changes(
    *,
    transport: BinaryTransport = http_get_bytes,
    timeout: float = config.FETCH_TIMEOUT_SECONDS,
) -> list[Observation]:
    """Fetch the configured WGC workbook with exactly one request (C-003)."""

    url = config.WGC_CHANGES_XLSX_URL
    try:
        response = transport(url, timeout)
    except SourceUnavailable:
        raise
    except (OSError, TimeoutError) as error:
        raise SourceUnavailable(f"WGC: request failed ({error.__class__.__name__})") from error
    if response.status != 200:
        raise SourceUnavailable(f"WGC: HTTP {response.status}")
    return parse_wgc_changes(response.body)


# --- Shared per-source FR-008 ladder ----------------------------------------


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


def _write_entry(snapshot_dir: Path, series_id: str, entry: Mapping[str, Any]) -> None:
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    entries = _meta_entries(snapshot_dir)
    entries[series_id] = entry
    write_meta(snapshot_dir / config.SNAPSHOT_META_FILE, entries)


def run_source_ladder(
    snapshot_dir: Path,
    *,
    series_id: str,
    url: str,
    fetcher: Callable[[], Sequence[Observation]],
) -> SeriesReport:
    """Apply FR-008 to one fragile source: fresh, stale, or missing.

    A transport or parse failure never propagates: the committed series is
    preserved with its observation date and the stale note, or the row is
    missing when no snapshot exists (design §8 steps 2-3).
    """

    source = config.SERIES_BY_ID[series_id]
    file_name = f"{series_id}.csv"
    committed = read_series_csv(snapshot_dir / file_name)

    observations: list[Observation] = []
    try:
        observations = list(fetcher())
    except SourceUnavailable:
        pass

    if observations:
        write_series_csv(snapshot_dir / file_name, observations)
        _write_entry(
            snapshot_dir,
            series_id,
            _entry(
                source=source.source,
                url=url,
                file_name=file_name,
                observations=observations,
                status=FRESH,
                note_de=None,
            ),
        )
        return SeriesReport(series_id, FRESH, observations[-1].date)

    if committed:
        note = _stale_note(committed[-1].date)
        _write_entry(
            snapshot_dir,
            series_id,
            _entry(
                source=source.source,
                url=url,
                file_name=file_name,
                observations=committed,
                status=STALE,
                note_de=note,
            ),
        )
        return SeriesReport(series_id, STALE, committed[-1].date, note)

    _write_entry(
        snapshot_dir,
        series_id,
        _entry(
            source=source.source,
            url=url,
            file_name=None,
            observations=(),
            status=MISSING,
            note_de=None,
        ),
    )
    return SeriesReport(series_id, MISSING)


def refresh_wgc(
    snapshot_dir: Path,
    *,
    transport: BinaryTransport = http_get_bytes,
    timeout: float = config.FETCH_TIMEOUT_SECONDS,
) -> SeriesReport:
    """Refresh the WGC series through the FR-008 ladder."""

    return run_source_ladder(
        snapshot_dir,
        series_id="WGC_CB_DEMAND",
        url=config.WGC_CHANGES_XLSX_URL,
        fetcher=lambda: fetch_wgc_changes(transport=transport, timeout=timeout),
    )


__all__ = [
    "BinaryHttpResponse",
    "BinaryTransport",
    "fetch_wgc_changes",
    "http_get_bytes",
    "parse_wgc_changes",
    "refresh_wgc",
    "run_source_ladder",
]
