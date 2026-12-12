# Market Signals

Monthly German leading-indicator outlook for gold, bitcoin, and the S&P 500 —
live at <https://bobcat7849.github.io/market-signals/>.
GitHub Actions runs the pipeline on the first day of each month, commits the raw
snapshot, and publishes the static site to GitHub Pages.

## Monthly update

`.github/workflows/monthly.yml` runs:

- on cron `17 5 1 * *` (05:17 UTC on the first of each month), and
- on manual `workflow_dispatch`, with an optional `run_date` input (the
  Datenstand, `YYYY-MM-DD`; empty means today).

One run fetches every source through the FR-008 ladder, writes the raw-data
snapshot to `data/raw/`, renders `site/`, commits the refreshed snapshot to main
as `data: refresh <Datenstand>`, and deploys the site through the official Pages
actions. A single failing source still publishes with the indicator marked
stale or „nicht verfügbar"; only a total blackout across all three Assets stops
the run without publishing.

## One-time repository setup

1. **Pages source:** repository Settings → Pages → Source „GitHub Actions"
   (D-04). The workflow's `actions/configure-pages` step keeps this idempotent
   with `enablement: true`.
2. **FRED key:** create a free API key at <https://fredaccount.stlouisfed.org/apikeys>
   and add it under Settings → Secrets and variables → Actions → New repository
   secret with the name `FRED_API_KEY`. The workflow passes it to the pipeline
   only through `env`; the key is never echoed.

## First live dispatch — walk the checklist

After the two settings above, open Actions → „Monthly update" → „Run workflow"
(leave `run_date` empty unless you want to reproduce a past Datenstand), then
record the outcome in the PR:

- **MC-6.05 End-to-end dispatch (AC1; FR-001, C-001):** one `workflow_dispatch` run fetches live data, computes, backtests, and publishes the German site.
- **MC-6.06 Runtime (AC2; NFR-001):** wall-clock duration of the complete run recorded, well under 15 minutes.
- **MC-6.07 Snapshot fallback in production (AC3 runtime half; FR-002, D-05):** the `data: refresh <Datenstand>` commit appears on main after the run; a subsequent run succeeds and falls back to the committed snapshot where a source fails.
- **MC-6.08 Outage simulation end to end (AC4; FR-008, D-17):** temporarily point the WGC URL config constant (D-17 — the designed seam for exactly this) at a dead URL → run still builds and deploys, central-bank row degraded and labeled per §8; revert the constant afterwards. This uses the designed mechanism — no new failure-injection input is invented.
- **MC-6.09 Key hygiene, runtime half (AC5; C-003):** the Actions run logs contain no FRED_API_KEY material.

TC-6.01–TC-6.04 (workflow contract, snapshot-commit scope, key hygiene, and this
README) are automated offline structural tests; no CI test touches the network.

## Run the pipeline locally

Install the package and its dependencies from the checkout (the src layout is
not importable until it is installed):

```sh
pip install -r requirements.txt
pip install -e .
```

Offline, from a snapshot directory (the whole downstream system is a pure
function of the snapshot and the run date):

```sh
python -m market_signals --from-snapshot <dir> --run-date <YYYY-MM-DD>
```

For example, against the synthetic test fixture:

```sh
python -m market_signals --from-snapshot tests/fixtures/core --run-date 2025-04-19 --out-dir /tmp/site
```

Print the D-24 weight derivation from a snapshot without writing anything:

```sh
python -m market_signals --fit-weights --from-snapshot <dir> --run-date <YYYY-MM-DD>
```

Live, with a FRED key in the environment (writes `data/raw/` and `site/`):

```sh
FRED_API_KEY=... python -m market_signals
```

A missing `FRED_API_KEY` exits with code 2 before any request; a run where every
Asset has zero usable indicators exits with code 1 and does not render.
