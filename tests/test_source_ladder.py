"""Regression tests for the shared FR-008 ladder (review follow-up).

The ladder is the one owner of fresh → stale → missing; these tests pin that an
*unexpected* exception at a source boundary degrades instead of aborting the run
and that the failure is named in the note (never swallowed silently).
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

from market_signals import config
from market_signals.source_ladder import MISSING, STALE, FetchedSeries, run_source_ladder


def test_unexpected_error_without_snapshot_degrades_to_missing_with_note(
    tmp_path: Path,
) -> None:
    def fetcher() -> FetchedSeries:
        raise RuntimeError("boom")

    report = run_source_ladder(
        tmp_path / "raw",
        series_id="WGC_CB_DEMAND",
        url=config.WGC_CHANGES_XLSX_URL,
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
        fetcher=fetcher,
    )

    assert report.status == STALE
    assert report.observation_date == date(2026, 2, 1)
    assert report.note_de is not None
    assert report.note_de.startswith("Quelle seit 2026-02-01 nicht aktualisiert")
    assert "ValueError" in report.note_de
    assert (raw / "WGC_CB_DEMAND.csv").read_text(encoding="utf-8") == committed
