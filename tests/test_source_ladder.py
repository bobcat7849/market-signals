"""Regression tests for the shared FR-008 ladder (review follow-up).

The ladder is the one owner of fresh → stale → missing; these tests pin that an
*unexpected* exception at a source boundary degrades instead of aborting the run
and that the failure is named in the note (never swallowed silently).
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from market_signals import config
from market_signals.snapshot import Observation
from market_signals.source_ladder import (
    FRESH,
    MISSING,
    STALE,
    FetchedSeries,
    LadderFetcher,
    run_source_ladder,
    stale_note,
)


def test_unexpected_error_without_snapshot_degrades_to_missing_with_note(
    tmp_path: Path,
) -> None:
    def fetcher() -> FetchedSeries:
        raise RuntimeError("boom")

    report = run_source_ladder(
        tmp_path / "raw",
        series_id="WGC_CB_DEMAND",
        url=config.WGC_CHANGES_XLSX_URL,
        as_of=date(2026, 6, 30),
        fetcher=fetcher,
    )

    assert report.status == MISSING
    assert report.note_de is not None
    assert "RuntimeError" in report.note_de
    meta: Any = json.loads((tmp_path / "raw" / config.SNAPSHOT_META_FILE).read_text("utf-8"))
    assert meta["series"]["WGC_CB_DEMAND"]["status"] == MISSING
    assert "RuntimeError" in meta["series"]["WGC_CB_DEMAND"]["note_de"]


def test_unexpected_error_with_committed_series_degrades_to_stale_with_note(
    tmp_path: Path,
) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    committed = "date,value\n2026-02-01,50.0\n"
    (raw / "WGC_CB_DEMAND.csv").write_text(committed, encoding="utf-8")

    def fetcher() -> FetchedSeries:
        raise ValueError("unexpected parser state")

    report = run_source_ladder(
        raw,
        series_id="WGC_CB_DEMAND",
        url=config.WGC_CHANGES_XLSX_URL,
        as_of=date(2026, 6, 30),
        fetcher=fetcher,
    )

    assert report.status == STALE
    assert report.observation_date == date(2026, 2, 1)
    assert report.note_de is not None
    assert report.note_de.startswith("Quelle seit 2026-02-01 nicht aktualisiert")
    assert "ValueError" in report.note_de
    assert (raw / "WGC_CB_DEMAND.csv").read_text(encoding="utf-8") == committed
    meta: Any = json.loads((raw / config.SNAPSHOT_META_FILE).read_text("utf-8"))
    assert meta["series"]["WGC_CB_DEMAND"]["source"] == config.SNAPSHOT_SOURCE


# --- Ticket #10 (D-22): max-age staleness gate ------------------------------
# Frozen source → written but stale; legitimate quarterly arrears → fresh; the
# bound itself is inclusive (exactly at max age is fresh, one day older stale).

FROZEN_RUN_DATE = date(2026, 12, 9)


def _frozen_fetcher(observation_date: date) -> LadderFetcher:
    def fetcher() -> FetchedSeries:
        return FetchedSeries([Observation(observation_date, 30.0)])

    return fetcher


def test_max_age_constants_are_pinned() -> None:
    assert config.STALENESS_GRACE_DAYS == {"daily": 10, "monthly": 70, "quarterly": 100}
    assert config.max_age_days(config.SERIES_BY_ID["SHILLER_CAPE"]) == 25 + 70
    assert config.max_age_days(config.SERIES_BY_ID["NCBEILQ027S"]) == 75 + 100
    assert config.max_age_days(config.SERIES_BY_ID["DFII10"]) == 2 + 10


def test_frozen_source_is_stale_with_pinned_note_and_data_written(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    observation_date = date(2023, 9, 30)

    report = run_source_ladder(
        raw,
        series_id="SHILLER_CAPE",
        url=config.SHILLER_CAPE_URL,
        as_of=FROZEN_RUN_DATE,
        fetcher=_frozen_fetcher(observation_date),
    )

    assert report.status == STALE
    assert report.observation_date == observation_date
    assert report.note_de == stale_note(observation_date)
    assert report.note_de == "Quelle seit 2023-09-30 nicht aktualisiert"
    assert (raw / "SHILLER_CAPE.csv").read_text(encoding="utf-8") == ("date,value\n2023-09-30,30\n")
    meta: Any = json.loads((raw / config.SNAPSHOT_META_FILE).read_text("utf-8"))
    assert meta["series"]["SHILLER_CAPE"]["status"] == STALE
    assert meta["series"]["SHILLER_CAPE"]["note_de"] == report.note_de
    assert meta["series"]["SHILLER_CAPE"]["observation_date"] == "2023-09-30"


def test_legitimate_quarterly_arrears_stays_fresh(tmp_path: Path) -> None:
    observation_date = FROZEN_RUN_DATE - timedelta(days=150)

    report = run_source_ladder(
        tmp_path / "raw",
        series_id="NCBEILQ027S",
        url=config.SERIES_BY_ID["NCBEILQ027S"].url,
        as_of=FROZEN_RUN_DATE,
        fetcher=_frozen_fetcher(observation_date),
    )

    assert report.status == FRESH
    assert report.note_de is None


def test_max_age_boundary_is_inclusive(tmp_path: Path) -> None:
    bound = config.max_age_days(config.SERIES_BY_ID["DFII10"])

    fresh = run_source_ladder(
        tmp_path / "fresh",
        series_id="DFII10",
        url=config.SERIES_BY_ID["DFII10"].url,
        as_of=FROZEN_RUN_DATE,
        fetcher=_frozen_fetcher(FROZEN_RUN_DATE - timedelta(days=bound)),
    )
    stale = run_source_ladder(
        tmp_path / "stale",
        series_id="DFII10",
        url=config.SERIES_BY_ID["DFII10"].url,
        as_of=FROZEN_RUN_DATE,
        fetcher=_frozen_fetcher(FROZEN_RUN_DATE - timedelta(days=bound + 1)),
    )

    assert fresh.status == FRESH
    assert stale.status == STALE
