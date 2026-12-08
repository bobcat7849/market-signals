"""Offline entry point: snapshot -> Scores -> Probabilities -> site/.

Usage:
    python -m market_signals --from-snapshot <dir> --run-date <YYYY-MM-DD>
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from . import config
from .backtest import run_backtests
from .indicators import compute_readings
from .render import render_site
from .score import asset_outlook
from .snapshot import load_snapshot


def _iso_date(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"invalid ISO date: {text!r}") from error


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m market_signals")
    parser.add_argument(
        "--from-snapshot",
        required=True,
        type=Path,
        metavar="DIR",
        help="raw-data snapshot directory (CSV files + meta.json)",
    )
    parser.add_argument(
        "--run-date",
        required=True,
        type=_iso_date,
        metavar="YYYY-MM-DD",
        help="Datenstand / as-of date",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("site"),
        metavar="DIR",
        help="output directory for the rendered site (default: site)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    snapshot = load_snapshot(args.from_snapshot)
    backtests = run_backtests(snapshot)
    outlooks = tuple(
        asset_outlook(asset, compute_readings(asset, snapshot, args.run_date))
        for asset in config.ASSETS
    )
    if all(outlook.available_count == 0 for outlook in outlooks):
        print("no usable indicators in every asset; refusing to publish", file=sys.stderr)
        return 1
    render_site(outlooks, backtests, args.run_date, args.out_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
