"""Acceptance tests for ticket #6 (QA design TC-6.01..TC-6.04).

Structural, offline checks of the monthly workflow and README. The runtime
criteria (MC-6.05..MC-6.09) are the manual first-dispatch checklist in the
README; no test touches the network or dispatches a workflow.
"""

from __future__ import annotations

import json
import re
import shutil
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from market_signals import config
from market_signals.__main__ import main

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "monthly.yml"
README_PATH = REPO_ROOT / "README.md"

FRED_SECRET = "${{ secrets.FRED_API_KEY }}"


def _workflow() -> dict[str, Any]:
    document: Any = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


def _triggers(workflow: dict[str, Any]) -> dict[str, Any]:
    # PyYAML's YAML 1.1 loader reads the unquoted key ``on`` as ``True``.
    triggers = workflow.get("on")
    if triggers is None:
        triggers = next(value for key, value in workflow.items() if key is True)
    assert isinstance(triggers, dict)
    return triggers


def _steps(workflow: dict[str, Any]) -> list[dict[str, Any]]:
    steps = workflow["jobs"]["build"]["steps"]
    assert isinstance(steps, list)
    return steps


def _step_index(steps: list[dict[str, Any]], label: str, marker: str) -> int:
    for index, step in enumerate(steps):
        if marker in str(step.get("uses", "")) or marker in str(step.get("run", "")):
            return index
    raise AssertionError(f"missing workflow step: {label}")


def _step_with_env(steps: list[dict[str, Any]], name: str) -> dict[str, Any]:
    for step in steps:
        env = step.get("env")
        if isinstance(env, dict) and name in env:
            return step
    raise AssertionError(f"no step passes {name} via env")


# --- TC-6.01 ----------------------------------------------------------------


def test_tc_6_01_workflow_contract() -> None:
    workflow = _workflow()
    triggers = _triggers(workflow)

    assert triggers["schedule"] == [{"cron": "17 5 1 * *"}]
    dispatch = triggers["workflow_dispatch"]
    assert dispatch["inputs"]["run_date"]["required"] is False

    assert workflow["concurrency"] == {"group": "pipeline", "cancel-in-progress": False}
    assert workflow["permissions"] == {
        "contents": "write",
        "pages": "write",
        "id-token": "write",
    }

    build = workflow["jobs"]["build"]
    assert build["runs-on"] == "ubuntu-latest"
    assert build["timeout-minutes"] == 15
    steps = _steps(workflow)

    checkout = _step_index(steps, "checkout", "actions/checkout")
    setup = _step_index(steps, "python setup", "actions/setup-python")
    install = _step_index(steps, "install", "pip install -r requirements.txt")
    run = _step_index(steps, "live run", "python -m market_signals")
    commit = _step_index(steps, "snapshot commit", "git commit")
    configure = _step_index(steps, "configure pages", "actions/configure-pages")
    upload = _step_index(steps, "upload artifact", "actions/upload-pages-artifact")
    assert checkout < setup < install < run < commit < configure < upload

    setup_step = steps[setup]
    assert setup_step["with"]["python-version"] == "3.12"
    assert setup_step["with"]["cache"] == "pip"

    # The src-layout package must be installed before ``python -m market_signals``.
    assert "pip install -e ." in str(steps[install]["run"])

    run_step = _step_with_env(steps, "FRED_API_KEY")
    assert run_step is steps[run]
    assert run_step["env"]["FRED_API_KEY"] == FRED_SECRET

    configure_step = steps[configure]
    assert configure_step["with"]["enablement"] is True

    assert steps[upload]["with"]["path"] == "site"

    deploy = workflow["jobs"]["deploy"]
    assert deploy["needs"] == "build"
    assert deploy["environment"] == "github-pages"
    deploy_steps = deploy["steps"]
    assert any("actions/deploy-pages" in str(step.get("uses", "")) for step in deploy_steps)

    assert "gh-pages" not in WORKFLOW_PATH.read_text(encoding="utf-8").lower()


# --- TC-6.02 ----------------------------------------------------------------


def test_tc_6_02_snapshot_commit_contract() -> None:
    steps = _steps(_workflow())
    commit = steps[_step_index(steps, "snapshot commit", "git commit")]
    run = str(commit["run"])

    assert [line.strip() for line in run.splitlines() if line.strip().startswith("git add")] == [
        "git add data/raw"
    ]
    assert "git add ." not in run
    assert "git add -A" not in run
    assert "git add --all" not in run

    assert 'git config user.name "github-actions[bot]"' in run
    assert "github-actions[bot]@users.noreply.github.com" in run
    assert 'git commit -m "data: refresh ${DATENSTAND}"' in run
    assert 'DATENSTAND="${RUN_DATE:-$(date -u +%F)}"' in run


# --- TC-6.03 ----------------------------------------------------------------


def test_tc_6_03_key_hygiene_static_half() -> None:
    raw = WORKFLOW_PATH.read_text(encoding="utf-8")
    key_lines = [line for line in raw.splitlines() if "FRED_API_KEY" in line]
    assert len(key_lines) == 1
    assert key_lines[0].strip() == f"FRED_API_KEY: {FRED_SECRET}"
    assert not re.search(r"(?im)^\s*(echo|printf).*(fred|secret|api_key)", raw)
    assert "printenv" not in raw.lower()
    assert "set -x" not in raw


# --- TC-6.04 ----------------------------------------------------------------


def test_tc_6_04_readme_documents_setup_and_offline_run() -> None:
    readme = README_PATH.read_text(encoding="utf-8")

    assert "Settings → Pages → Source" in readme
    assert "GitHub Actions" in readme
    assert "python -m market_signals --from-snapshot <dir> --run-date <YYYY-MM-DD>" in readme
    assert "FRED_API_KEY" in readme
    assert "Run workflow" in readme

    # The first dispatch is manual; every runtime criterion is a named item.
    for item in ("MC-6.05", "MC-6.06", "MC-6.07", "MC-6.08", "MC-6.09"):
        assert re.search(rf"\b{item}\b", readme), item
    assert "well under 15 minutes" in readme
    assert "no FRED_API_KEY material" in readme


# --- Deferred CLI half of the FRED key contract (D-02) ----------------------


def test_missing_fred_key_exits_2_before_any_fetch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("FRED_API_KEY", raising=False)

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("no network request may run without a key")

    monkeypatch.setattr(urllib.request, "urlopen", forbidden)

    raw = tmp_path / "raw"
    site = tmp_path / "site"
    code = main(["--snapshot-dir", str(raw), "--run-date", "2026-08-01", "--out-dir", str(site)])

    assert code == 2
    assert not raw.exists()
    assert not site.exists()
    assert "FRED_API_KEY" in capsys.readouterr().err


# --- FR-008 stale/missing display flow (snapshot -> render -> template) ------


def test_stale_note_renders_and_missing_row_stays_unavailable(
    tmp_path: Path,
    run_cli: Callable[..., tuple[int, Path]],
) -> None:
    snapshot = tmp_path / "snapshot"
    shutil.copytree(REPO_ROOT / "tests" / "fixtures" / "core", snapshot)

    note = "Quelle seit 2025-03-31 nicht aktualisiert"
    meta_path = snapshot / "meta.json"
    meta: Any = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["series"]["DFII10"]["status"] = "stale"
    meta["series"]["DFII10"]["note_de"] = note
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    (snapshot / "T10Y3M.csv").unlink()

    code, out = run_cli(snapshot)
    assert code == 0

    index_html = (out / "index.html").read_text(encoding="utf-8")
    real_yield_row = re.search(r"<tr[^>]*>.*?Realzins.*?</tr>", index_html, re.DOTALL)
    assert real_yield_row is not None
    assert note in real_yield_row.group(0)
    assert "nicht verfügbar" in index_html

    data: Any = json.loads((out / "data.json").read_text(encoding="utf-8"))
    assets = {asset["id"]: asset for asset in data["assets"]}
    real_yield = {indicator["id"]: indicator for indicator in assets["gold"]["indicators"]}[
        "real_yield"
    ]
    assert real_yield["notes"] == [note]
    yield_curve = {indicator["id"]: indicator for indicator in assets["sp500"]["indicators"]}[
        "yield_curve"
    ]
    assert yield_curve["status"] == "missing"


def test_two_stale_notes_join_in_series_order(
    tmp_path: Path,
    run_cli: Callable[..., tuple[int, Path]],
) -> None:
    snapshot = tmp_path / "snapshot"
    shutil.copytree(REPO_ROOT / "tests" / "fixtures" / "core", snapshot)

    ncbeilq_note = "Quelle seit 2026-04-01 nicht aktualisiert"
    gdp_note = "Quelle seit 2026-07-01 nicht aktualisiert"
    meta_path = snapshot / "meta.json"
    meta: Any = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["series"]["NCBEILQ027S"].update({"status": "stale", "note_de": ncbeilq_note})
    meta["series"]["GDP"].update({"status": "stale", "note_de": gdp_note})
    meta_path.write_text(json.dumps(meta), encoding="utf-8")

    code, out = run_cli(snapshot)
    assert code == 0

    index_html = (out / "index.html").read_text(encoding="utf-8")
    row = re.search(r"<tr[^>]*>.*?Buffett-Indikator.*?</tr>", index_html, re.DOTALL)
    assert row is not None
    visible = re.sub(r"<[^>]+>", "", row.group(0))
    rationale = config.INDICATORS["buffett_indicator"].rationale_de
    # Both notes follow the rationale in config series order, every one set off
    # by „ · "; nothing is glued to the rationale or to its neighbour (§8 pin).
    assert f"{rationale} · {ncbeilq_note} · {gdp_note}" in visible
    assert f"{rationale}Quelle" not in visible
    assert f"{ncbeilq_note}{gdp_note}" not in visible

    data: Any = json.loads((out / "data.json").read_text(encoding="utf-8"))
    assets = {asset["id"]: asset for asset in data["assets"]}
    buffett = {indicator["id"]: indicator for indicator in assets["sp500"]["indicators"]}[
        "buffett_indicator"
    ]
    assert buffett["notes"] == [ncbeilq_note, gdp_note]
