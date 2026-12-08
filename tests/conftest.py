from __future__ import annotations

import shutil
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "core"


@pytest.fixture
def snapshot_dir(tmp_path: Path) -> Path:
    """Copy the synthetic snapshot into ``tmp_path``; no test mutates the fixture."""

    destination = tmp_path / "snapshot"
    shutil.copytree(FIXTURE_DIR, destination)
    return destination


@pytest.fixture
def run_cli(tmp_path: Path) -> Callable[..., tuple[int, Path]]:
    """Run the offline CLI in-process and return ``(exit code, output dir)``."""

    from market_signals.__main__ import main

    def run(
        snapshot: Path,
        out_name: str = "site",
        run_date: str = "2025-04-19",
    ) -> tuple[int, Path]:
        out_dir = tmp_path / out_name
        code = main(
            [
                "--from-snapshot",
                str(snapshot),
                "--run-date",
                run_date,
                "--out-dir",
                str(out_dir),
            ]
        )
        return code, out_dir

    return run
