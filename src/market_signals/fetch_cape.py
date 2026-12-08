"""Yale/Shiller CAPE fetch layer (legacy BIFF ``.xls`` via xlrd).

Design §3 row 9 pins sheet „Data" and header row 8; D-20 pins ``YYYY.MM`` to
month-end (1871.01 → 1871-01-31, so the 25-day lag never makes a month usable
before its publication). The decimal date keeps October (``2022.1``) distinct
from January (``2022.01``): the month is the rounded two-digit fraction.

A transport or parse failure becomes ``SourceUnavailable`` so the FR-008 ladder
falls back to the committed series or to „nicht verfügbar".
"""

from __future__ import annotations

import calendar
import math
from datetime import date
from pathlib import Path
from typing import Any, Literal, cast

import xlrd
from xlrd.biffh import XLRDError

from . import config
from .fetch_fred import SourceUnavailable
from .fetch_prices import SeriesReport
from .fetch_wgc import (
    BinaryTransport,
    http_get_bytes,
    run_source_ladder,
)
from .snapshot import Observation

SHEET_NAME = "Data"
HEADER_ROW_INDEX = 7  # design §3: header row 8, 1-based


def _month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def _decimal_year_month(value: float) -> tuple[int, int] | None:
    """Read Shiller's decimal ``YYYY.MM`` date (``2022.1`` is October)."""

    if not math.isfinite(value) or not 1800.0 <= value <= 2200.0:
        return None
    year = int(value)
    month = round((value - year) * 100.0)
    if 1 <= month <= 12:
        return year, month
    return None


def _date_cell(
    sheet: Any,
    row: int,
    column: int,
    datemode: Literal[0, 1],
) -> tuple[int, int] | None:
    cell_type = sheet.cell_type(row, column)
    value = sheet.cell_value(row, column)
    if cell_type == xlrd.XL_CELL_DATE:
        converted = xlrd.xldate_as_datetime(value, datemode)
        return converted.year, converted.month
    if cell_type == xlrd.XL_CELL_NUMBER and isinstance(value, float):
        return _decimal_year_month(value)
    return None


def parse_shiller_cape(body: bytes) -> list[Observation]:
    """Normalize the Shiller ``Data`` sheet to month-end CAPE observations."""

    try:
        workbook = xlrd.open_workbook(file_contents=body)
    except XLRDError as error:
        raise SourceUnavailable("Yale/Shiller: response is not an XLS workbook") from error
    if SHEET_NAME not in workbook.sheet_names():
        raise SourceUnavailable("Yale/Shiller: workbook has no Data sheet")
    sheet = workbook.sheet_by_name(SHEET_NAME)
    if sheet.nrows <= HEADER_ROW_INDEX:
        raise SourceUnavailable("Yale/Shiller: Data sheet has no header row 8")

    headers = [
        str(sheet.cell_value(HEADER_ROW_INDEX, column)).strip() for column in range(sheet.ncols)
    ]
    if "Date" not in headers:
        raise SourceUnavailable("Yale/Shiller: Data sheet has no Date column")
    if "CAPE" not in headers:
        raise SourceUnavailable("Yale/Shiller: Data sheet has no CAPE column")
    date_column = headers.index("Date")
    cape_column = headers.index("CAPE")

    datemode = cast(Literal[0, 1], workbook.datemode)
    by_date: dict[date, float] = {}
    for row in range(HEADER_ROW_INDEX + 1, sheet.nrows):
        raw_date = sheet.cell_value(row, date_column)
        if raw_date is None or (isinstance(raw_date, str) and not raw_date.strip()):
            continue
        year_month = _date_cell(sheet, row, date_column, datemode)
        if year_month is None:
            raise SourceUnavailable(f"Yale/Shiller: invalid date at row {row + 1}")
        raw_value = sheet.cell_value(row, cape_column)
        if raw_value is None or (
            isinstance(raw_value, str) and raw_value.strip() in {"", "NA", "N/A"}
        ):
            continue
        try:
            value = float(raw_value)
        except (TypeError, ValueError) as error:
            raise SourceUnavailable(f"Yale/Shiller: non-numeric CAPE at row {row + 1}") from error
        if not math.isfinite(value):
            raise SourceUnavailable(f"Yale/Shiller: non-finite CAPE at row {row + 1}")
        by_date[_month_end(*year_month)] = value

    observations = [
        Observation(observation_date, by_date[observation_date])
        for observation_date in sorted(by_date)
    ]
    if not observations:
        raise SourceUnavailable("Yale/Shiller: no usable CAPE observations")
    return observations


def fetch_shiller_cape(
    *,
    transport: BinaryTransport = http_get_bytes,
    timeout: float = config.FETCH_TIMEOUT_SECONDS,
) -> list[Observation]:
    """Fetch the Shiller workbook with exactly one request (C-003)."""

    url = config.SERIES_BY_ID["SHILLER_CAPE"].url
    try:
        response = transport(url, timeout)
    except SourceUnavailable:
        raise
    except (OSError, TimeoutError) as error:
        raise SourceUnavailable(
            f"Yale/Shiller: request failed ({error.__class__.__name__})"
        ) from error
    if response.status != 200:
        raise SourceUnavailable(f"Yale/Shiller: HTTP {response.status}")
    return parse_shiller_cape(response.body)


def refresh_cape(
    snapshot_dir: Path,
    *,
    transport: BinaryTransport = http_get_bytes,
    timeout: float = config.FETCH_TIMEOUT_SECONDS,
) -> SeriesReport:
    """Refresh the CAPE series through the FR-008 ladder."""

    return run_source_ladder(
        snapshot_dir,
        series_id="SHILLER_CAPE",
        url=config.SERIES_BY_ID["SHILLER_CAPE"].url,
        fetcher=lambda: fetch_shiller_cape(transport=transport, timeout=timeout),
    )


__all__ = [
    "fetch_shiller_cape",
    "parse_shiller_cape",
    "refresh_cape",
]
