"""Entry point: live fetch or committed snapshot -> Scores -> site/.

Usage:
    python -m market_signals --from-snapshot <dir> --run-date <YYYY-MM-DD>
    python -m market_signals [--run-date <YYYY-MM-DD>] [--snapshot-dir data/raw]
    python -m market_signals --fit-weights [--from-snapshot <dir>] [--run-date <YYYY-MM-DD>]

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
from .backtest import (
    HorizonContribution,
    band_hit_rates,
    fit_weights,
    measure_contributions,
    recorded_weights,
    run_backtests,
)
from .fetch_binance import refresh_binance
from .fetch_cape import refresh_cape
from .fetch_fred import ConfigError
from .fetch_prices import refresh_snapshot
from .fetch_wgc import refresh_wgc
from .format_utils import german_decimal
from .indicators import compute_readings
from .render import render_site
from .score import asset_outlook
from .snapshot import (
    Observation,
    load_series_notes,
    load_snapshot,
    read_datenstand,
    write_datenstand,
)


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
    parser.add_argument(
        "--fit-weights",
        action="store_true",
        help="print the D-24 weight derivation from a snapshot and write nothing",
    )
    return parser


def _refresh_all(snapshot_dir: Path, run_date: date) -> date | None:
    """Refresh every source, then stamp the run date; return the previous Datenstand.

    The committed stamp is read *before* the refresh can overwrite it (D-28);
    the returned value is the previous Datenstand ``P`` for FR-011's change
    block (ticket #22). One stamp per live refresh, written after every source.
    """

    previous = read_datenstand(snapshot_dir)
    refresh_snapshot(snapshot_dir, run_date=run_date)
    refresh_wgc(snapshot_dir, run_date=run_date)
    refresh_cape(snapshot_dir, run_date=run_date)
    refresh_binance(snapshot_dir, run_date=run_date)
    write_datenstand(snapshot_dir, run_date)
    return previous


def _contribution_horizon_display(contribution: HorizonContribution) -> str:
    label = config.HORIZON_BY_ID[contribution.horizon_id].label_de
    if contribution.hit_rate is None:
        return f"{label} – (n = {contribution.sample_size})"
    return f"{label} {german_decimal(contribution.hit_rate, 1)} % (n = {contribution.sample_size})"


def _print_weight_derivation(
    snapshot: dict[str, list[Observation]],
    run_date: date,
) -> None:
    """Print the D-24 derivation table; it writes no config, snapshot, or site."""

    print(f"Weight derivation (D-24), as of {run_date.isoformat()}")
    for asset in config.ASSETS:
        contributions = measure_contributions(asset, snapshot, run_date)
        weights = recorded_weights(asset, fit_weights(asset, contributions))
        print(asset.name_de)
        for contribution in contributions:
            spec = config.INDICATORS[contribution.indicator_id]
            horizons = "; ".join(
                _contribution_horizon_display(item) for item in contribution.horizons
            )
            print(
                f"  {spec.name_de}: {horizons}; roh "
                f"{german_decimal(contribution.raw, 1)}; Gewicht "
                f"{german_decimal(weights[contribution.indicator_id], 2)}"
            )


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    run_date: date = args.run_date or date.today()
    snapshot_dir: Path = args.from_snapshot or args.snapshot_dir

    # D-24: the fit is a deliberate Maintainer run. It reads a snapshot and
    # prints the derivation, but never refreshes, re-fits at publish, or writes
    # config, snapshot, or site output.
    if args.fit_weights:
        _print_weight_derivation(load_snapshot(snapshot_dir), run_date)
        return 0

    # Previous Datenstand P (D-28), for FR-011's change block (#22): live runs
    # read the committed stamp before the refresh overwrites it, an offline run
    # reads the given snapshot's stamp.
    previous_datenstand: date | None
    if args.from_snapshot is None:
        try:
            previous_datenstand = _refresh_all(snapshot_dir, run_date)
        except ConfigError as error:
            print(f"configuration error: {error}", file=sys.stderr)
            return 2
    else:
        previous_datenstand = read_datenstand(snapshot_dir)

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
    render_site(
        outlooks,
        backtests,
        run_date,
        args.out_dir,
        series_notes=notes,
        snapshot=snapshot,
        previous_datenstand=previous_datenstand,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
