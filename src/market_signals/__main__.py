"""Entry point: live fetch or committed snapshot -> Scores -> site/.

Usage:
    python -m market_signals --from-snapshot <dir> --run-date <YYYY-MM-DD>
    python -m market_signals [--run-date <YYYY-MM-DD>] [--snapshot-dir data/raw]

Without ``--from-snapshot`` the run refreshes ``data/raw`` from every source
through the FR-008 ladder and renders ``site/``. A missing FRED key is a clean
configuration error (exit 2) before any request (D-02); the only ladder failure
that stops a publish is total blackout across all Assets (exit 1, design §8).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from . import config
from .backtest import band_hit_rates, run_backtests
from .fetch_binance import refresh_binance
from .fetch_cape import refresh_cape
from .fetch_fred import ConfigError
from .fetch_prices import refresh_snapshot
from .fetch_wgc import refresh_wgc
from .indicators import compute_readings
from .render import render_site
from .score import asset_outlook
from .snapshot import load_series_notes, load_snapshot


def _iso_date(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"invalid ISO date: {text!r}") from error


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m market_signals")
    parser.add_argument(
        "--from-snapshot",
        type=Path,
        metavar="DIR",
        help="render from an existing raw-data snapshot instead of fetching live",
    )
    parser.add_argument(
        "--snapshot-dir",
        type=Path,
        default=Path("data/raw"),
        metavar="DIR",
        help="live-fetch snapshot directory (default: data/raw)",
    )
    parser.add_argument(
        "--run-date",
        type=_iso_date,
        metavar="YYYY-MM-DD",
        help="Datenstand / as-of date (default: today)",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("site"),
        metavar="DIR",
        help="output directory for the rendered site (default: site)",
    )
    return parser


def _refresh_all(snapshot_dir: Path, run_date: date) -> None:
    """Refresh every source through the shared per-source FR-008 ladder."""

    refresh_snapshot(snapshot_dir, run_date=run_date)
    refresh_wgc(snapshot_dir, run_date=run_date)
    refresh_cape(snapshot_dir, run_date=run_date)
    refresh_binance(snapshot_dir, run_date=run_date)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    run_date: date = args.run_date or date.today()
    snapshot_dir: Path = args.from_snapshot or args.snapshot_dir

    if args.from_snapshot is None:
        try:
            _refresh_all(snapshot_dir, run_date)
        except ConfigError as error:
            print(f"configuration error: {error}", file=sys.stderr)
            return 2

    snapshot = load_snapshot(snapshot_dir)
    notes = load_series_notes(snapshot_dir)
    backtests = run_backtests(snapshot, run_date)
    outlooks = tuple(
        asset_outlook(
            asset,
            compute_readings(asset, snapshot, run_date),
            band_hit_rates(backtests.get(asset.id)),
        )
        for asset in config.ASSETS
    )
    if all(outlook.available_count == 0 for outlook in outlooks):
        print("no usable indicators in every asset; refusing to publish", file=sys.stderr)
        return 1
    render_site(outlooks, backtests, run_date, args.out_dir, series_notes=notes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
