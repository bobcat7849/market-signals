# Solution Design — Market Signals

Stage 2 design for issue #1, based on `docs/requirements.md` (FR-001–008, NFR-001–005, C-001–007,
assumptions A-1–A-6), `docs/glossary.md`, and the resolved OQ-001 (indicator set confirmed as-is,
`docs/open_questions.md:25-27`). All vocabulary follows `docs/glossary.md`. This design changes no
requirement: it fixes the values the requirements delegated to design time (indicator thresholds,
the score-to-Probability mapping per A-3, verified series ids per the indicator table note
„Series ids and years are indicative; design verifies each one"). The 2026-12-09 user-approved change
(D-23) is the one exception: the displayed Probability becomes the measured Backtest frequency,
superseding A-3's fixed mapping. The requirements wording that implies (A-3's monotonicity and
fixed mapping, FR-004's „most likely direction", C-005's two-source framing, glossary
„Probability") is flagged to the user for approval — no requirements file is changed here.

**Stage 2, batch 2 (2026-12-12): FR-009–FR-012.** The four newly approved requirements come
with A-7–A-10 recorded and OQ-003–OQ-006 resolved on their default readings (episodic holds
per Horizon, recomputed previous Datenstand, weights fixed at publish, continuous bands
re-pinned). D-24…D-28 below pin what those assumptions left to design time: the weight formula
and its config home, the re-pinned Score-band table, the follower replay mechanics, the Wilson
constant, and the change-block semantics. FR-002's Datenstand-stamp clause needs no
requirements edit — `meta.json` simply does not implement it yet; D-28 closes that gap. The
glossary's „Combined score" and „Score band" wording needs the stage-1 re-pin OQ-006
anticipated — flagged for the user's edit, not changed here.

## 1. Problem

A Visitor wants, once a month and without touching the repository, a German page per Asset
(gold, bitcoin, S&P 500) that shows each leading indicator's current reading, one quantified
direction statement with a Probability for „1 Monat" and „12 Monate", and an honest confidence
figure — with no server, no cost, and no black box (C-001, C-005, C-007).

## 2. Solution overview

One scheduled GitHub Actions workflow runs a Python pipeline on the first day of each month
(A-6) and on manual dispatch. The pipeline fetches all free inputs (FR-002), writes them to a
committed raw-data snapshot, computes the nine indicator readings and Scores, sums each
Asset's weighted Combined score (D-24), replays the same rules over ~20 years (C-004, FR-005)
and reads each Horizon's headline Probability from that one replay — the measured Hit rate of
the current Score band with its 95 % interval (D-23, D-27, C-005) — and renders a static
German site (C-002, C-006) that GitHub Pages serves.

```
cron 17 5 1 * * ─┐                         ┌─ commit refreshed data/raw to main
workflow_dispatch┴─> Actions job (ubuntu) ─┤
                   Python 3.12 pipeline:    └─ upload site/ artifact ─> deploy-pages ─> GitHub Pages
                     fetch (FRED·WGC·Yale·Binance·yfinance·CoinGecko)
                       → raw-data snapshot data/raw (CSV + meta.json)
                       → indicators.py  (values + Scores, release-lag gated)
                       → score.py       (weighted Combined score, band, direction)
                       → backtest.py    (monthly replay → hit rate + Wilson interval, Sample size,
                                               window, follower comparison, weight derivation)
                       → render.py      (index.html, methodik.html, data.json, styles.css)
```

Everything downstream of the snapshot is a pure, deterministic function of
`(snapshot, run-date)` — that boundary is the system's one test seam (§12). The previous
Datenstand is a snapshot property (D-28), so the seam's shape survives FR-011.

## 3. Verified data sources (design-time verification, checked 2026-12-08)

| # | Series / file | Verified id or URL | Frequency | Usable from | Release lag used |
|---|---------------|--------------------|-----------|-------------|------------------|
| 1 | Real yield | FRED `DFII10` (daily, %) | Daily | 2003-01 | 2 d |
| 2 | Dollar index | FRED `DTWEXBGS` (daily, Index 2006=100) | Daily | 2006-01 | 2 d |
| 3 | Central-bank demand | WGC „Changes in World Official Gold Reserves" XLSX, landing page <https://www.gold.org/goldhub/data/gold-reserves-by-country> (monthly detail since Jan 2002; files update within the first 10 days of the month, data two months in arrears) | Monthly | 2002-01 | 70 d |
| 4 | Halving position | constants 2012-11-28, 2016-07-09, 2020-05-11, 2024-04-19 (±1 d block-time tolerance, irrelevant at monthly granularity) | computed | 2009-01 | 0 d |
| 5 | M2 | FRED `M2SL` (monthly, SA, Bns USD) | Monthly | 1959-01 | 30 d |
| 6 | Funding rate | Binance `GET /fapi/v1/fundingRate?symbol=BTCUSDT` (8-hourly; one paged call covers 90 days at limit=1000) | 8 h | 2019-09 | 2 d |
| 7 | Buffett indicator | FRED `NCBEILQ027S` ÷ `GDP` × 100 (quarterly, end of period) | Quarterly | 1945-Q4 | 75 d (Z.1 ~10 weeks) / GDP 35 d |
| 8 | Yield curve | FRED `T10Y3M` (daily, pp) | Daily | 1982-01 | 2 d |
| 9 | CAPE | Shiller `ie_data.xls`, sheet „Data", header row 8, decimal `YYYY.MM` dates, legacy BIFF `.xls` (xlrd engine); URL <https://img1.wsimg.com/blobby/go/e5e77e0b-59d1-44d9-ab25-4763ac982e53/downloads/0d0587e6-7cac-4f90-aca1-314aab25f4ae/ie_data.xls> (D-22 — the former Yale URL is frozen at 2023-10-17), landing page <https://shillerdata.com/> | Monthly | 1871-01 | 25 d |
| P | Outcome/backtest prices | Yahoo chart API `GC=F`, `BTC-USD`, `^GSPC` — v8 `/finance/chart` with pinned epoch spans, browser UA, density guard (D-21 v2) → Stooq CSV `xauusd`/`^spx`/`btcusd` with `apikey` (`STOOQ_API_KEY` secret; PoW handshake when challenged) → yfinance (`period="max"`) → CoinGecko `/api/v3/simple/price` bitcoin spot (A-5, last rung) | Daily | 2000-08 / 2014-09 / 1981-01-02 (committed seed starts per the D-21 v2 pinned spans; chart API verified 2026-12-09 from a datacenter vantage; the runner pool is verified by the first dispatched run) | 2 d |

**Design-time correction (the case `docs/requirements.md:26` anticipated):** FRED removed its
entire Wilshire index family on 2024-06-03 (St. Louis Fed announcement, April 2024), so
„Wilshire 5000 ÷ GDP" no longer exists on FRED in any form. The Buffett numerator becomes
`NCBEILQ027S` — „Nonfinancial Corporate Business; Corporate Equities; Liability, Level", the
Federal Reserve's own Z.1 measure of US corporate equity market value (quarterly since 1945-Q4,
verified live, Q2 2026: 83,050,847 M USD). Same concept (total market capitalization versus
GDP), same free source family the requirements name, longer history than Wilshire on FRED.
Because its level scale differs from the discontinued Wilshire ratio, the Buffett indicator is
scored by **historical percentile**, not absolute bands (§5) — which also matches the
requirements' own framing („Extreme market capitalization versus GDP"). No requirements edit:
the spec's „(verify the current series id at design time)" delegated exactly this choice.

One complete run makes ≈12 external requests (6 FRED + 1 Binance + 1 WGC + 1 Shiller + 3
chart-API price calls + 0–1 CoinGecko); a fully degraded price run adds up to 3 keyed Stooq
rounds (challenge GET + verify POST + keyed CSV GET each, only when `STOOQ_API_KEY` exists)
and 3 yfinance attempts — a worst case of ≈25, the C-003 cap's edge, reached only when every
price rung fails, which is itself the outage signal.

## 4. Decisions

Each decision cites what it serves; the trade-off states what we knowingly accept.

- **D-01 Runtime: Python 3.12, pinned `requirements.txt`.** Rationale: the spec names yfinance
  (`docs/requirements.md:31`), which is Python-only; pandas covers the CSV/XLSX/backtest work
  in one language. Trade-off: XLSX parsing needs two Excel engines (openpyxl for WGC `.xlsx`,
  xlrd for Shiller's legacy `.xls`) — accepted, both are small and stable.
- **D-02 FRED via the official REST API (`api.stlouisfed.org/fred/series/observations`), key
  from the `FRED_API_KEY` Actions secret.** Rationale: C-003 explicitly names „free API key …
  stored as GitHub Actions secrets only"; one code path for all six FRED series. Trade-off: a
  missing/invalid key is a hard configuration error, deliberately not softened — that is not a
  source outage, and hiding it would silently publish stale numbers.
- **D-03 Buffett numerator `NCBEILQ027S ÷ GDP`, scored by percentile** (see §3). Rationale: the
  Wilshire family is gone from FRED; the Z.1 series is the Fed's own market-cap measure.
  Trade-off: it excludes financial-sector equities, so its level reads lower than the classic
  Wilshire ratio — immaterial, because scoring uses its own percentile history, and the
  Methodik page says so.
- **D-04 Publishing via the official Pages Actions (`upload-pages-artifact` +
  `actions/deploy-pages`), no `gh-pages` branch.** Rationale: C-001 wants Pages; the official
  actions are atomic, keep the branch set at one, and the last deployment survives a failed
  run. Trade-off: the repository Pages setting must be flipped to „GitHub Actions" once,
  manually (documented in ticket #1.5 and README).
- **D-05 Raw-data snapshot committed to the repo (`data/raw/`, one CSV per series + `meta.json`),
  and the workflow commits the refreshed snapshot back to main every run.** Rationale: FR-002
  demands reproducibility; git history makes every published number auditable, and the committed
  snapshot is the FR-008 stale fallback. Trade-off: the repo grows by a few hundred KB per year —
  accepted at C-007's zero cost.
- **D-06 Rendering: server-side Jinja2 templates, zero client-side JavaScript, and the Methodik
  page renders its threshold tables **from the same config constants the code
  scores with**.** Rationale: C-006 (static-baked), NFR-002 (≤500 KB first load is trivial
  without JS), NFR-005 (methodology can never drift from the code because both read one
  config). Trade-off: no interactivity/charts in v1 — already A-4. (D-23: the Probability no
  longer comes from config — the Methodik page renders the measured band tables and the D-23
  rules instead; every threshold table stays config-driven.)
- **D-07 Scoring model: two transparent threshold classes** (§5): fixed absolute bands for
  level/flow indicators, fixed percentile cuts with an expanding (lookahead-free) reference
  window for the two valuation indicators; an optional one-notch trend adjustment for the two
  daily gold indicators.** Rationale: fixed thresholds are required („fixed thresholds documented
  on the Method page"); percentile framing for Buffett/CAPE follows the spec's own wording and
  survives source/scale changes. Trade-off: absolute bands go stale if a series changes regime —
  accepted; the Methodik page states the values and the Backtest reports the honest hit rate.
- **D-08 One notch of trend adjustment max** (real yield ±0.25 pp / 90 d, dollar ±3 % / 90 d).
  Rationale: the spec's signal text for gold says „falling **or** low" and „strong dollar is a
  headwind" — level alone misses turns. Trade-off: two more constants per indicator; documented
  beside the level bands on the Methodik page.
- **D-09 Direction and Probability: two horizon-specific band tables (§6), direction from the
  sign of the Combined score, „ausgewogen" only at 0 (A-2), all Probabilities inside 5–95 %
  (A-3).** Rationale: identical percentages for „1 Monat" and „12 Monate" from the same score
  would misrepresent the (backtest-visible) fact that slow indicators carry almost no 30-day
  power; two published tables keep the model transparent while letting each Horizon's headline
  reflect its horizon. Trade-off: twice the mapping constants — both are published, so
  transparency is kept. **Superseded 2026-12-09 by D-23** (user-approved): the two fixed tables no
  longer produce the displayed Probability; the direction rule and the band pooling survive, the
  table percentages and the monotonicity rationale die.
- **D-10 Backtest: monthly replay grid, release-lag-gated observations (§7), rolling 30/365-day
  price outcomes from the month-end, per-(Asset, Horizon, Score-band) Sample size and Hit
  rate.** Rationale: C-004 (per-Asset window), NFR-004 (no lookahead), FR-005 (window, Sample
  size, Hit rate next to every Probability). Trade-off: band-level Sample sizes get thin
  (bitcoin's short window especially) — accepted and displayed honestly; the site never hides a
  small n.
- **D-11 Release-lag constants per source (§3 table) gate both the headline reading and every
  simulated month.** Rationale: FRED/Yale observation dates are reference periods, not
  publication dates; using a value before it was published is lookahead (NFR-004). Trade-off:
  monthly/quarterly indicators read up to ~2.5 months old — honest, and each row shows its own
  observation date anyway (FR-007).
- **D-12 Schedule: cron `17 5 1 * *` (05:17 UTC, day 1, per A-6) plus `workflow_dispatch` with
  an optional `run_date` override.** Rationale: month start per A-6; the off-round minute avoids
  the top-of-hour API stampede; the dispatch input covers between-month fixes and lets a rerun
  reproduce a past Datenstand. Trade-off: 05:17 UTC means the site refreshes mid-morning
  Central European — acceptable for a monthly cadence.
- **D-13 Failure ladder (FR-008, §8): fetch → stale committed snapshot → indicator „nicht
  verfügbar"; the run hard-fails only on total blackout across all Assets.** Rationale: FR-008
  demands the site keeps publishing; Pages retains the last deployment when a run fails, and a
  failed scheduled run alerts the Maintainer via Actions email. Trade-off: under outages the
  site can carry up to ~2.5-month-old readings — labeled as such in place (FR-007, NFR-005).
- **D-14 Repo layout: one flat Python package `src/market_signals/` with a thin
  `python -m market_signals` CLI; no `scripts/` directory at all** (§9). Rationale: the project
  is one pipeline and two pages; business logic lives in the package, the CLI is the only entry
  point, satisfying the module-hygiene rule by construction (nothing to exempt from it).
  Trade-off: a package this size does not deserve sub-package layering — none is created.
- **D-15 Site dates ISO 8601 (`YYYY-MM-DD`).** Rationale: unambiguous for an international
  audience reading a German page, matches the raw data. Trade-off: not the German `dd.mm.yyyy`
  convention — accepted for date-safety.
- **D-16 Determinism: all computation is a pure function of `(snapshot, run-date)`; JSON keys
  sorted, floats printed with fixed precision, assets/indicators iterated in fixed order, no
  wall-clock in the renderer.** Rationale: NFR-003 byte-identical reruns by construction.
  Trade-off: a genuine same-day rerun shows a new Datenstand only if the run-date changes —
  by design.
- **D-17 WGC file URL is a config constant with the landing page documented beside it; a moved
  URL degrades through the D-13 ladder, never crashes the run.** Rationale: OQ-001's confirmed
  answer accepts exactly this fragility („pipeline failure tolerance per FR-008"); the Maintainer
  updates one constant. Trade-off: the central-bank indicator can go silent until a human
  updates the URL — the accepted cost of a no-API source.
- **D-18 Binance risk noted: `fapi.binance.com` is reachable unauthenticated (verified), but
  future geo-blocking of Actions runner IPs would send the funding indicator down the D-13
  ladder.** Rationale: the spec locks Binance (C-003); FR-008 covers the failure mode. Trade-off:
  a permanently blocked endpoint would leave one indicator permanently stale — visible as such,
  never silently.
- **D-19 FRED missing marker: observations encoded `.` are dropped at normalization, never
  skipped-with-earlier-value.** (Pins the interpretation risk named in QA's #4 test design;
  applies to the whole FRED family, practically to the daily DFII10/DTWEXBGS/T10Y3M.) Rationale:
  the normalized frame then contains only real observations — nothing is invented, the
  observation date shown is a real one (FR-007), and „latest usable" is simply the last real
  observation; a forward-fill would fabricate a date–value pair and blur the D-11 lag gating.
  Trade-off: a run of `.` days (rare on the daily series) leaves an older observation date on
  the row — displayed honestly. TC-4.01's real-valued rows stay valid under this rule.
- **D-20 Shiller `YYYY.MM` maps to month-end (1871.01 → 1871-01-31).** (Pins the TC-5.02 risk
  named in QA's #5 test design.) In D-10/D-11 terms: the reference period ends at month-end, so
  with the 25-day release lag a CAPE value first becomes usable around the 25th of the
  following month — at or after the file's actual early-following-month publication. A
  first-of-month mapping would make the current month's value usable before publication and
  break the no-lookahead guarantee (NFR-004). Trade-off: the observation date sits a few days
  after the monthly average it represents — immaterial at monthly granularity.
- **D-21 Price-history ladder v2: direct Yahoo chart API first, keyed Stooq CSV second,
  yfinance third, CoinGecko bitcoin spot last (re-pinned 2026-12-09, ticket #8; first live
  run 64fe93d; serves FR-002, FR-005, FR-008, C-003).** The first dispatched run proved the
  yfinance boundary dead on Actions runners (all three tickers empty, `data/raw/meta.json`
  2026-12-09), and v1's PoW-only Stooq premise is disproven (ticket #8 evidence): the
  solver works, `POST /__verify` returns 200 plus a cookie, but the CSV GET still answers
  „Access denied" on both hosts — Stooq's download API now requires the captcha-obtained
  `apikey`, a one-time human step. The primary rung becomes the direct chart endpoint
  `https://query1.finance.yahoo.com/v8/finance/chart/<ticker>?period1=…&period2=…&interval=1d`
  with a pinned browser User-Agent and per-symbol epoch spans (gold 2000-08-30, S&P 1981-01-01,
  bitcoin 2014-09-17; `period2` = the run date): verified 2026-12-09 from a datacenter vantage
  that it serves full true daily history (^GSPC 11 074 bars since 1982, GC=F 6 678 since
  2000, BTC-USD 4 467 since 2014), while `range=max` silently downsamples (monthly or
  quarterly bars — poison for the 30-day Backtest horizon) and the plain urllib UA gets
  429 „Edge" — so the span is pinned, never `range=max`, and a density guard (≥ 200 bars
  per requested year and the first bar within 45 days of `period1`, else
  `SourceUnavailable`) turns Yahoo's silent degradation or truncation into honest failure
  the D-13 ladder degrades, never a poisoned Backtest. The second rung is Stooq's CSV
  endpoint with the registered `apikey` from the `STOOQ_API_KEY` Actions secret (the PoW
  handshake stays, the apikey is appended; a missing key skips the rung with a named note
  and no request — not a D-02 hard error — and the rung activates without code change once
  the secret exists); yfinance stays the third rung, pinned to `period="max"` (its default
  span is one month, the latent bug from the v1 diagnosis); CoinGecko stays the
  bitcoin-only spot rung per A-5. Trade-offs, accepted: the chart API's behavior on the
  actual runner pool is unverified until the first dispatched run — if Yahoo blocks it
  there, gold and S&P 500 degrade to the keyed Stooq rung after the maintainer once solves
  stooq's captcha at `/q/d/?s=xauusd&get_apikey`, and gold's series then means XAU/USD
  spot instead of `GC=F` futures (the rung that answered names itself in `meta.json`;
  Stooq's per-symbol usable-from dates get recorded then); the stooq key's terms and
  per-symbol coverage are unverified — if they do not fit CI use, the named contingency is
  a keyed free EOD provider (Tiingo or FMP — both verified reachable and auth-gated from a
  datacenter 2026-12-09, coverage unverified). With the chart API primary, A-5's „Yahoo
  Finance" wording stays true; only its „via yfinance" mechanism phrase is stale and can
  follow at stage 1 whenever convenient.
- **D-22 CAPE freshness: the maintained shillerdata.com URL, and a too-old fetch counts as
  „stale", never „fresh" (pinned 2026-12-09; serves FR-002, FR-007, FR-008, NFR-005).**
  Two defects, one live run. (1) The pinned Yale URL serves a workbook frozen at
  2023-10-17 (`Last-Modified` header, verified 2026-12-09), so the site displayed a
  2023-09-30 CAPE as a current percentile. The maintained file lives on Shiller's own
  site (verified current, no anti-bot): the config constant becomes that file URL with the
  landing page documented beside it (the D-17 pattern). The parser is innocent — it reads
  the sheet to its last row, and the 1713 committed rows are exactly 1881-01 → 2023-09.
  (2) Structural: the ladder blessed any answered fetch as „fresh" and the D-11 lag gate
  only bounds observations from below, so nothing compared an observation's age against a
  staleness bound. Fix at the ladder seam: a successful fetch whose newest observation is
  older than `release_lag_days + staleness_grace_days` (grace per cadence: daily 10,
  monthly 70, quarterly 100 — sized so every §3 source's legitimate arrears passes;
  NCBEILQ027S's newest *usable* observation can legitimately be ~166 days old) is written
  but recorded „stale" with the pinned „Quelle seit <date> nicht aktualisiert" note — §8
  step 2, not step 1. Scoring continues on stale data with the observation date displayed
  (FR-007), and the Backtest keeps running on the stale series (D-13). Trade-off,
  accepted: a genuinely delayed-but-live source carries the stale note a few extra weeks —
  the honest direction of error; the run-level blackout exit and the stale→missing
  semantics are unchanged.
- **D-23 Calibrated Probability: the displayed Probability is the measured Hit rate of the current
  Score band and Horizon, taken from the same Backtest pass that produces the Trefferquote
  (pinned 2026-12-09; user-approved change of the same day; serves FR-004, FR-005, NFR-005,
  C-005).** The fixed band tables (D-09) stop producing the headline number, with no prior and
  no fallback: a fallback would fire exactly in the thin bands where the honest answer is
  „keine Aussage" (live gold's n = 2 would display the pinned 70/85 % the user rejected).
  Rules, each with one owner:
  - *Frequency:* `probability = hit_rate(band, horizon)` — the share of the band's past months in
    which the band's predicted direction occurred. Within a Score band every month predicts the
    same direction (band values share a sign), so the Hit rate is already the direction-consistent
    probability; the old `100 − P(steigend)` flip dies with `probability_steigend`.
  - *One pass:* `run_backtests(snapshot, run_date)` runs once (as today) and the same
    `BandResult.hit_rate` feeds both the headline Probability and the Trefferquote — the lookup
    `render._confidence` already performs. Probability and Trefferquote are the same number with
    the same data basis by construction; no second replay, no re-derivation from counts.
  - *Minimum sample:* a band with `n < 20` shows no frequency — Hit rate and Probability both
    „–", the Sample size still displayed (D-10's „never hide a small n" keeps its letter).
    Rationale: at n = 20 the 95 % interval around a share near 50 % is ≈ ±22 percentage points,
    the widest at which a displayed percentage still says something; judged against the live
    run 2 distributions (gold's current band n = 2, populated bands n = 20–146), the gate
    suppresses exactly the thin cells while every well-populated band keeps its number.
  - *Bounds (A-3's clamp survives):* the frequency is clamped to 5–95 % at that one derivation
    point — an empirical 100 %/0 % displays as 95 %/5 %, because twenty hits out of twenty is
    not certainty. Probability and Trefferquote read the same derived value, so both display the
    clamped number and stay identical. Trade-off: the raw 100,0 %/0,0 % never displays —
    recomputable from the committed snapshot; the bound gets one Methodik sentence (NFR-005).
  - *Bands stay pooled:* {−6,−5} → −5 and {+5,+6} → +5 (glossary „Score band", `band_score`).
    The calibration unit is the Score band — the same unit the Trefferquote tables publish;
    splitting the extremes would thin exactly the smallest cells further. **Superseded
    2026-12-12 by D-25** (OQ-006 reading (a)): the integer bands and this pooling die with the
    weighted Combined score; D-25's unbounded extremes keep the pooling intent on the new
    value scale.
  - *Ausgewogen:* a Combined score of 0 shows „ausgewogen" with no percentage — §7 excludes
    s = 0 months from the replay, so no frequency exists; the old table's 50 placeholder dies
    (`data.json`'s `probability` is null there, matching the live bitcoin case).
  - *No Backtest → no Probability:* §8 step 3's „score-based Probability still publishes" is
    superseded — without a price history there is no measured frequency; the direction alone
    publishes and the headline probability is „–".
  Trade-offs, accepted: the headline can carry a probability under 50 % — the honest calibration
  of the model's call (live S&P at 12 Monate: fallend 18,6 %); thin bands and fresh windows show
  „–" instead of a hand-picked number; the requirements wording implied above (A-3's
  monotonicity and fixed mapping, FR-004's „most likely direction", C-005's two-source framing,
  glossary „Probability") is flagged for the user's edit, not changed by this design.

- **D-24 Weighted Combined score: fixed indicator weights in config, fitted only by a
  Maintainer-approved procedure (A-4 default, A-10, OQ-005 reading (a); serves FR-012, C-005,
  NFR-003, NFR-005).** The Combined score becomes `S = Σ wᵢ·sᵢ` over the Asset's available
  Scores — the weights are fixed floats in `config.py` (`INDICATOR_WEIGHTS`, keyed by
  indicator id, each Asset's three summing to 1.0), so `S` lives on the same −2…+2 scale as
  one indicator Score. Equal thirds are the recorded default until the first fit is published
  (A-4); a missing indicator stays absent from the sum (D-13), its weight idling. The fit runs
  deliberately, never at publish: on the same §7 replay grid, measure each indicator's
  **isolated contribution** per Horizon — the share of grid months where that indicator's
  Score alone predicted the outcome (its own sign, `sᵢ = 0` months excluded for it, same lag
  gating, same last-on-or-before prices) — then `rawᵢ = max(0, mean over both Horizons of
  (hit rateᵢ − 50 %))` and `wᵢ = rawᵢ / Σ raw`; all-zero raws keep the equal default.
  `python -m market_signals --fit-weights --from-snapshot … --run-date …` prints the
  derivation table (per indicator: both isolated hit rates with their n, raw, fitted weight)
  and writes nothing; the Maintainer copies approved numbers into `config.py` as a reviewed
  change. The pipeline never re-fits — weights are constants at publish, so the
  `(snapshot, run-date)` seam and D-16 determinism keep their letter (OQ-005's rejection of
  the silent self-fit). The Methodik page renders the weights from config and the isolated
  hit rates recomputed in the same run — one window for the fit and the displayed Hit rates,
  in-sample, stated (NFR-005); the derivation numbers move with the window while the weights
  stay fixed, the accepted cost of A-10, one Methodik sentence. Alternatives rejected:
  `|hit − 50|` (would reward an anti-predictive indicator by inverting it — the site scores
  direction, never flips one), regression weights (a black box, C-005). Trade-offs, accepted:
  in-sample weights; a zero-weight indicator keeps its row and Score on the site (FR-003)
  while contributing nothing — visible in the weights table, not hidden; the float sum ends
  the integer Combined score, so D-25 re-pins its bands and every test pinning the old integer
  score or band ids changes once (§12).

  **Rounding and recording pin (2026-12-12, spec-review follow-up):** the weighted sum is
  rounded to 6 decimals at its one producer — `combined_score` itself — before any consumer
  reads it: direction, banding, the §7 replay with its D-26 signals, the D-28 streak and
  previous-score recompute, the change block's delta, and the `data.json` value all read
  that one rounded number, and −0.0 normalizes to 0.0 (no signed zero is ever recorded).
  Why 6: the float error of three weight-score products with `|S| ≤ 2` stays near 10⁻¹⁵ —
  nine orders below the 5·10⁻⁷ snap distance — so a mathematically-zero sum rounds to
  exactly 0.0 and „ausgewogen" is exact for every weight set float64 can express, not just
  for thirds; the D-25 cuts ±0,50/±1,50 are 6-decimal grid points, so a value that
  legitimately sits on an edge keeps its half-open owner; and 6 is the repo's
  float-serialization precision, so the value that decides direction and band is
  bit-identical to the value recorded — any other N would reintroduce the second rounding
  this pin deletes (today the noise is patched only locally, in the change block's
  `abs(delta) < 1e-9` guard; that guard dies). Recording rule: `--fit-weights` prints fitted
  weights already rounded to two decimals — the largest of each Asset's three adjusted so
  they sum to 1.00 — and only those two-decimal constants are copied into config; one
  percent of weight is far below the fit's statistical resolution, every fitted `S` is
  then a 2-decimal value, and the 2-decimal display is exact. Equal default: the rounding
  applies unconditionally — one code path, no fitted-only branch — and under equal thirds
  it is a no-op for every decision and every displayed value, with the recorded
  `combined_score` bit-identical to today's round-6 serialization. One recorded
  consequence, accepted: the change block's delta becomes the difference of the rounded
  endpoints, so under thirds a ±1/3 move records 0,333334 (= 0,666667 − 0,333333) where
  the raw-derived value was 0,333333 — the delta now always equals the difference of the
  recorded values, which is the agreement this pin exists for; the displayed delta
  („+0,33") is unchanged, and whole-grid moves (the pinned ±1,0 cases) record identically.
  With both regimes, a displayed „0,00" — score line or delta — always means exactly 0:
  under thirds every nonzero value is at least ±0,33, under fitted weights the display is
  exact. The pre-pin hazard (a −10⁻¹⁶ sum rendering „−0,00 · fallend") is dead.

- **D-25 Score bands re-pinned for the weighted score: six half-open bands, „ausgewogen" stays
  exactly `S = 0` (pinned 2026-12-12; OQ-006 reading (a), A-10; serves FR-004, FR-010, D-23,
  D-27).** The integer grid −6…+6, `band_score`, and D-23's {−6,−5}/{+5,+6} pooling die; the
  calibration unit becomes a value interval on the −2…+2 scale (half-open `[lower, upper)`, the
  §5 convention; unbounded extremes keep the pooling intent):

  | Band | Weighted-score interval |
  |---|---|
  | −3 | unter −1,50 |
  | −2 | ab −1,50 bis unter −0,50 |
  | −1 | ab −0,50 bis unter 0 |
  | +1 | ab 0 bis unter +0,50 |
  | +2 | ab +0,50 bis unter +1,50 |
  | +3 | ab +1,50 |

  Three tiers per side — weak, moderate, strong — read directly off the indicator scale:
  under 0,50 the signals disagree; from 1,50 they are near-unanimous. `S = 0` is selected
  before banding (as today: no prediction, no Sample size, „ausgewogen"; `data.json` carries
  `null` for the band there), so band +1's left edge is never reached by a banded value.
  Both the selected-check and the banding read D-24's rounded value, and the cuts
  ±0,50/±1,50 are 6-decimal grid points: rounding never moves a value that legitimately
  sits on an edge — it keeps its half-open owner — and a real value one grid step away
  (≥ 0,01 under the two-decimal fitted weights, ≥ 0,33 under thirds) is thousands of times
  the snap distance, so no rounding can carry a value across an edge and the band-edge
  pins (§12) stay exact.
  Under the equal default `S = k/3`, and the map is monotone and symmetric: `k = ±1` → ±1,
  `k = ±2, ±3, ±4` → ±2, `k = ±5, ±6` → ±3 — six bands pool today's eleven, thickening
  exactly the cells D-23's `n ≥ 20` gate was thinning. Trade-offs, accepted: coarser than
  today (a moderate band pools different consensus strengths — D-27's interval carries that
  within-band honesty); the cut points 0,50/1,50 are design constants, printed beside the
  table; `data.json`'s band ids change (schema 2) and every band-value pin in the suite
  changes once (§12).

- **D-26 Signal-following comparison: episodic holds replayed on the §7 grid — cash otherwise,
  no shorting, zero costs, zero cash interest (A-7, OQ-003 reading (a); serves FR-009, C-003,
  NFR-004).** One more consumer of the same replay pass, on the snapshot's existing daily price
  series — no new source (C-003). At each simulated month-end the grid already scores: a
  steigend call starts one Horizon-length hold (`HORIZON_DAYS` 30/365), entered at the last
  price on or before the month-end, exited at the last price on or before month-end + days; a
  hold is active on `[t, t + days)` and steigend signals strictly inside an active hold are
  skipped; a fallend or „ausgewogen" month holds cash, never exits an active hold early,
  never shorts. Both curves normalize to 100 at the window start. The follower marks to
  market at every price date — flat in cash, `V(x) = V(t_entry)·P(x)/P(t_entry)` inside a
  hold — and a hold still active at the Datenstand marks at the last available price
  (unrealized, stated). Buy&Hold buys at the last price on or before the window start and
  marks to the last price on or before the Datenstand. Per Asset and Horizon the site shows
  Endwert, CAGR (`(Endwert/100)^(365.25/days) − 1` over `days = Datenstand − window start`),
  and the maximum Drawdown of the marked curve, for Signal-Folge and Buy&Hold beside the
  window (FR-005's window line). Honesty rules: no price series → the block shows „nicht
  verfügbar" (§8 step 3); a month without an entry price starts no hold (the §7 skip); the
  comparison is a full-window description, so A-8's `n ≥ 20` gate never applies to it.
  Lookahead-free by the same construction — inputs at `t` lag-gated, outcomes via the §7
  lookup — and the NFR-004 canary covers the comparison's numbers (§12). Trade-offs,
  accepted: transaction costs, slippage, and interest on cash are ignored — stated on
  Methodik; episodic 12-month holds miss re-entries inside a year (the OQ-003 (a) choice); an
  unfinished hold's Endwert depends on the last mark — one Methodik sentence says so.

- **D-27 Every displayed Hit rate and Probability carries its 95 % Wilson score interval,
  computed from the band's raw hits and Sample size, never clamped (A-8; serves FR-010,
  NFR-005).** One more field on the same `BandResult`: `z = 1.959963984540054` (config
  constant, shown „1,96"), `p̂ = hits/n`,
  `center = (p̂ + z²/2n)/(1 + z²/n)`,
  `half = z·√(p̂(1−p̂)/n + z²/4n²)/(1 + z²/n)`, bounds `center ± half` in percent. The bounds
  come from the raw frequency — the 5–95 % clamp (A-3) applies to the displayed point value
  only, so a 20/20 band shows „95,0 % (95 %-KI 83,9–100,0 %)": the clamp keeps the point value
  from claiming certainty, the interval keeps saying what 20 observations support. Below the
  `n ≥ 20` gate D-23's rule is unchanged — no Hit rate and no interval, the Sample size stays
  displayed; at „ausgewogen" neither shows (no prediction). The interval string rides beside
  every displayed percentage — headline Probability, Trefferquote line, and the Methodik band
  tables' new column — one derivation per (band, Horizon) in the one replay pass (D-23's
  one-pass rule extends). Trade-offs, accepted: point value and interval can disagree at the
  clamp edges — the honest direction; the interval is wide exactly where FR-010 wants the
  Visitor to see the width.

- **D-28 Signal change: the previous Datenstand is stamped into `meta.json`; the previous
  readings are recomputed from the current snapshot at that date (A-9, OQ-004 reading (a);
  serves FR-011, FR-002's stamp clause, C-003, NFR-003).** `meta.json` gains the stamp FR-002
  already words: every live refresh writes the run date once (top-level `run_date`), and the
  pipeline reads the committed stamp **before** the refresh overwrites it — that committed
  value is the previous Datenstand `P`; `--from-snapshot` reads the given directory's stamp.
  A snapshot without a stamp, or `P ≥ run date`, renders no change block — the honest
  first-publish state. Then `P`'s readings are `compute_readings(asset, current snapshot, P)`
  — the same lag-gated pure functions as the headline, at `P` — so source revisions can shift
  a marker versus what was published then; Methodik states this, and `data.json` records `P`
  so the recompute stays auditable offline (FR-002's clause). An indicator row is marked iff
  its Score changed between that recompute and the current reading — any value change,
  including a status change („nicht verfügbar" ↔ Score) — the marker showing the previous
  Score. The asset line shows the Combined-score movement (`S_now` against the recomputed
  `S_prev`, signed delta; both Horizons share it — the direction call is one number). The
  direction streak: running for `N` months, `N` counted walking back over the §7 window's
  month-ends from the last one on or before the Datenstand, stopping at the first month-end
  whose recomputed direction differs; `N = 0` (the direction changed after the last
  Monatsultimo) displays „neu". Pure `(snapshot, run-date)` throughout — `P` is a snapshot
  property, the §12 seam keeps its shape, and no new source is touched (C-003). Trade-offs,
  accepted: recomputed-not-as-published (OQ-004's choice — one pure seam; a revision can
  move a marker); the streak is month-grained, so a mid-month flip shows „neu", not a
  fractional month.

## 5. Scoring model (values fixed by this design; Methodik renders these tables from config)

Every indicator produces one integer Score in −2…+2 (glossary). „Usable" means the observation
satisfies its release lag (D-11). Values are the latest usable observations at the Datenstand.
Indicator Scores stay integers — the weighting and the band re-pin happen above them (§6,
D-24/D-25; this section's tables are unchanged, per OQ-006 reading (a)).

**Absolute-band indicators:**

| Asset | Indicator (quantity scored) | +2 | +1 | 0 | −1 | −2 |
|---|---|---|---|---|---|---|
| Gold | Real yield (DFII10 level, %) | < 0.00 | 0–1.00 | 1.00–2.00 | 2.00–2.50 | ≥ 2.50 |
| Gold | Dollar index (DTWEXBGS level) | < 100 | 100–110 | 110–120 | 120–128 | ≥ 128 |
| Gold | Central-bank demand (WGC 3-month average, tonnes/month) | ≥ 100 | 40–100 | 0–40 | −25–0 | < −25 |
| Bitcoin | M2 YoY (M2SL, %) | ≥ 10 | 5–10 | 0–5 | −2–0 | < −2 |
| Bitcoin | Funding rate (Binance BTCUSDT, 90-day mean, % per 8 h) | < 0 | 0–0.005 | 0.005–0.015 | 0.015–0.05 | ≥ 0.05 |
| S&P 500 | Yield curve (T10Y3M, pp) | ≥ 1.00 | 0.25–1.00 | −0.25–0.25 | −0.75–−0.25 | < −0.75 |

Trend notch (gold only, ±1 step, clamped to −2…+2): real yield 90-day change ≤ −0.25 pp → one
step up, ≥ +0.25 pp → one step down; dollar 90-day change ≤ −3 % → up, ≥ +3 % → down. Rationale
per D-08.

**Halving position** (months `m` since the last halving constant; the projected next halving is
the last constant + 48 months, and `m` wraps there until a real date is added to config):

| m (months) | 0–6 | 6–18 | 18–30 | 30–42 | 42–48 |
|---|---|---|---|---|---|
| Score | 0 | +2 | +1 | −1 | 0 |

Rationale: the spec names 6–18 months after a halving as the historically strongest phase; the
adjacent bands grade the rest of the 4-year cycle; the seams stay neutral.

**Percentile indicators** (Buffett `NCBEILQ027S/GDP×100`, CAPE): percentile of the current
value within **all usable observations up to the as-of date** (headline) or up to the simulated
month (Backtest) — the window only ever grows, never peeks ahead (NFR-004):

| Percentile | < 30 | 30–45 | 45–70 | 70–88 | ≥ 88 |
|---|---|---|---|---|---|
| Score | +2 | +1 | 0 | −1 | −2 |

High valuation percentile → negative Score, per `docs/requirements.md:26-28`.

**Percentile convention (pinned 2026-12-09; batch review 2026-12-08, tickets #3–#5):**
self-inclusive, at-or-below — the latest reading counts itself, so it can rank at most at 1/n
below itself (never 0, even at a fresh all-time low). That is how `_percentile_rank` implements
it and how the Methodik page documents it.

**Band-edge convention (pinned 2026-12-08; resolves the TC-2.02 gap named in QA's #2 test
design).** Every band in this section is half-open `[left, right)`: a band owns its left edge
and excludes its right edge; the topmost band is unbounded above, the bottommost below — the
notation ticket #5's halving seams already use. The extreme cells above therefore read
`< lower bound` / `≥ upper bound`. The trend-notch thresholds trigger inclusively as printed
(≥ +0.25 pp / ≤ −0.25 pp; ±3 %), and the 90-day trend reference is the last observation on or
before as-of − 90 days (the same last-on-or-before rule §7 uses for price lookups). Edge owners
that change versus the ≤/≥ extremes as first printed:

| Indicator | Changing edges (value → owner; previous) |
|---|---|
| Real yield | 0.00 → +1 (was +2 via „≤ 0.00"); 1.00 → 0, 2.00 → −1, 2.50 → −2 (each unpinned before) |
| Dollar index | 100 → +1 (was +2 via „≤ 100"); 110 → 0, 120 → −1, 128 → −2 (unpinned before) |
| Funding rate | 0 → +1 (was +2 via „≤ 0"); 0.005 → 0, 0.015 → −1, 0.05 → −2 (unpinned before) |
| Buffett percentile | 30 → +1 (was +2 via „≤ 30"); 45 → 0, 70 → −1, 88 → −2 (unpinned before) |
| CAPE percentile | 30 → +1, 45 → 0, 70 → −1, 88 → −2 (same cuts, same changes as Buffett) |
| Yield curve | −0.75 → −1 (was −2 via „≤ −0.75"); 1.00 → +2, 0.25 → +1, −0.25 → 0 keep their printed owners |

No owner changes for central-bank demand (100 → +2, 40 → +1, 0 → 0, −25 → −1), M2 YoY
(10 → +2, 5 → +1, 0 → 0, −2 → −1), or the halving lookup (seams as printed; m = 48 wraps
into the next cycle's [0,6) → 0): their printed bands were already left-owned. With every
edge pinned, TC-2.02's boundary family can assert the exact values above — the
strictly-interior restriction is lifted — and TC-2.01's anchor fixture (all strictly interior
readings) is unaffected.

## 6. Combined score → direction and Probability (re-pinned 2026-12-12: D-24, D-25)

Combined score `S` = the **weighted** sum of the Asset's available Scores, `Σ wᵢ·sᵢ` with the
config-resident weights of D-24 — equal thirds until the first fit is published (A-4); a
missing indicator is simply absent from the sum (D-13) and the page says so. `S` is a float on
the same −2…+2 scale as one indicator Score, and every consumer — direction, band, change
block, `data.json` — reads D-24's one rounded value (6 decimals), never the raw sum.
Direction: `S > 0` steigend, `S < 0` fallend,
`S = 0` „ausgewogen" with no percentage (A-2, D-23). The Score bands are **D-25's six
half-open intervals** — the table lives there; it is the calibration unit for every Hit rate,
Probability, and interval below, and `S = 0` never enters it. The displayed Probability stays
**D-23's calibrated frequency**: the Hit rate of the current band and Horizon from the one §7
replay pass, clamped to 5–95 % (A-3), displayed only from `n ≥ 20`, now carrying **D-27's
95 % Wilson interval** beside it and beside the Trefferquote and Sample size it equals
(FR-005, FR-010) — the same number, the same data basis. The Methodik page carries no fixed
Probability table: its per-band `n`, Hit rate, and interval tables (§7) are the mapping, its
text names the D-23/D-27 rules, and it renders the weights and their derivation from config
and the same pass (D-24, NFR-005).

## 7. Backtest (FR-005, C-004, C-005, NFR-004)

Per Asset, over the longest window where all its indicators exist (C-004):

| Asset | Window starts | Gating indicator |
|---|---|---|
| Gold | 2006-01 | DTWEXBGS |
| Bitcoin | 2020-01 | funding rate (2019-09 + 90-day warm-up); shown honestly per OQ-001 |
| S&P 500 | 1982-01 | T10Y3M |

**Window source — confirmed as QA #3's test design reads it (2026-12-08):** the window is
computed at run time from the snapshot — the first month-end at which every one of the Asset's
currently available indicators is usable after its warm-up (under §8 step 3, over the
remaining indicators) — and the rows above state that rule's expected outcome on current real
data; nothing is hard-coded.

**3-month-average warm-up (pinned 2026-12-09; batch review 2026-12-08, tickets #3–#5):** a
`mean_3m` indicator (central-bank demand) reports a value only once all three usable
observations exist — consistent with the funding rate's 90-day warm-up in the table above and
the glossary's „3-month average" definition.

**Window end (pinned 2026-12-09, live run 2 48387773824):** the window ends at the Datenstand
(`run_date`), never at a future month-end. Run 2 displayed „… bis 2026-12-31" at Datenstand
2026-12-09 because the replay derived its end from the price series — `window_end =
month_end(data_end.year, data_end.month)` over `data_end = prices[-1].date` — overshooting a
mid-month Datenstand by up to 22 days; harmless for the counts (the per-Horizon exclusion below
already drops unreached outcomes) but a dishonest display, and a `--run-date` rerun would even
simulate months the requested Datenstand could not know (NFR-004). Simulated month-ends
therefore stop at the last month-end on or before the Datenstand — months beyond it are excluded
from the window, never simulated, never shown as pending — while the outcome lookup stays
bounded by the price data end exactly as below (no outcome price, no count; the last stale price
is never a substitute). The replay is thereby the pure function of `(snapshot, run-date)` §2
declares: `run_backtests` takes the run date.

At every month-end `t` in the window, with an outcome available: recompute each indicator from
observations whose `date + release_lag ≤ t` (D-11), weight-sum the Combined score (D-24), look
up the D-25 band, predict the direction (`S = 0` predicts nothing). Outcome: Asset price at `t+30` calendar days
versus `t` („1 Monat") and at `t+365` days versus `t` („12 Monate"), using the last available
price on or before the target date; months whose outcome reaches past the data end are excluded
per Horizon. Aggregate per (Asset, Horizon, band): Sample size `n` and Hit rate (share of
months where the predicted direction occurred; `S = 0` months excluded — no prediction to hit).
The Asset card shows the **current** band's `n`, Hit rate, and the window next to each
Probability (FR-005) — and that Hit rate **is** the headline Probability (D-23): one replay pass
produces both numbers, bands with `n < 20` show „–" for both while their `n` stays displayed;
the Methodik page lists every band's `n`, Hit rate, and 95 % interval per Asset (D-27).
The same lag rule produces the current headline, so the Backtest replays exactly what the site
does today (C-005: „the same signals").

**Wilson interval per band (D-27, FR-010).** The aggregation extends one field: every
`(Asset, Horizon, band)` result carries the 95 % Wilson bounds of its raw `hits/n` — never
clamped, `z` from config (A-8). Below the `n ≥ 20` gate D-23's rule stands: no Hit rate, no
interval, the Sample size stays displayed. Worked pin: a 20/20 band shows Hit rate 95,0 %
(clamped) with raw bounds 83,9–100,0 %.

**Isolated indicator contributions and the weight fit (D-24, FR-012).** The same replay pass
also measures each indicator alone: per Horizon, the share of grid months where that
indicator's own Score predicted the outcome (`sᵢ = 0` months excluded for it, same lag gating,
same last-on-or-before prices, its own n). These columns feed the Methodik derivation table;
the `--fit-weights` invocation turns them into weights (D-24's formula) and writes nothing.
The pipeline itself never re-fits — weights are constants in config, changed only by a
Maintainer-approved edit (A-10, OQ-005 (a)); the fit and the displayed Hit rates share one
window, in-sample, and the Methodik page says both.

**Signal-following replay (D-26, FR-009).** A third consumer of the same grid: at each
month-end the replay already scores, a steigend call starts one Horizon-length hold, entered
at the last price on or before the month-end and exited at the last price on or before
month-end + days; a hold is active on `[t, t + days)`, steigend signals strictly inside it
are skipped (OQ-003 (a)); fallend or „ausgewogen" months hold cash — no shorting, no early
exit. Both curves normalize to 100 at the window start; the follower marks to market at every
price date (flat in cash), a hold still active at the Datenstand marks at the last available
price; Buy&Hold buys at the last price on or before the window start and marks to the last
price on or before the Datenstand. Per Asset and Horizon the site shows Endwert, CAGR
(`(Endwert/100)^(365.25/days) − 1`, `days = Datenstand − window start`), and the maximum
Drawdown of the marked curve, for Signal-Folge and Buy&Hold; transaction costs and interest
on cash are zero and stated (A-7). No price series → the block shows „nicht verfügbar"
(§8 step 3); months without an entry price start no hold (the same skip as the band replay).
The comparison is descriptive — A-8's gate never applies to it. Lookahead-free by the same
construction: inputs at `t` are lag-gated, outcome prices use the §7 lookup, and the NFR-004
canary covers the comparison's numbers (§12).

## 7a. Signal change since the previous Datenstand (FR-011, D-28)

The snapshot metadata carries the stamp FR-002 already requires: every live refresh writes
the run date once (top-level `run_date` in `meta.json`), and the pipeline reads the committed
stamp **before** the refresh overwrites it — that committed value is the previous Datenstand
`P`; `--from-snapshot` reads the given directory's stamp. A snapshot without a stamp, or
`P ≥ run date`, renders no change block (the honest first-publish state). The change block
itself:

- **Recompute, don't replay the publish (OQ-004 (a)):** `P`'s readings are
  `compute_readings(asset, current snapshot, P)` — the same lag-gated pure functions as the
  headline, run at `P`. Source revisions can shift a marker versus what was published then;
  the Methodik page states this, and `data.json` records `P` so the recompute stays auditable
  offline (FR-002's clause).
- **Flip markers:** an indicator row is marked iff its Score changed between the recomputed
  `P` reading and the current one — any value change, including a status change
  („nicht verfügbar" ↔ Score); the marker shows the previous Score.
- **Combined-score movement:** the asset line shows `S_now` against the recomputed `S_prev`
  with the signed delta (both Horizons share it — the direction call is one number).
- **Direction streak:** the current direction has been running for `N` months, `N` counted
  walking back over the §7 window's month-ends from the last one on or before the Datenstand,
  stopping at the first month-end whose recomputed direction differs; `N = 0` (a change after
  the last Monatsultimo) displays „neu".

Pure `(snapshot, run-date)` throughout — `P` is a snapshot property, so the §12 seam keeps its
shape, and no new source is touched (C-003).

## 8. Failure handling (FR-008)

Ladder per source, never per run:

1. **Fetch ok** → fresh values; snapshot CSV rewritten. A fetch whose newest observation is
   older than the series' max-age bound (D-22) is not „ok": its data is written, but the
   series lands as step 2.
2. **Fetch fails** → reuse the last committed snapshot series for that source; every affected
   row displays its (older) observation date and a „Quelle seit <date> nicht aktualisiert"
   note; Backtest runs on the stale series.
3. **No committed snapshot either** → the indicator row renders „nicht verfügbar", is excluded
   from the Combined score, and the Asset card states „2 von 3 Indikatoren"; price-history loss
   additionally blanks the confidence block („Backtest nicht verfügbar"), the D-26 comparison
   block, and the Probability
   (D-23: without a replay there is no measured frequency, so the headline shows „–"); the
   score-based direction still publishes.
4. **Hard failure (exit 1, no deploy)** only when every Asset would have zero usable indicators
   — total blackout. Pages then keeps serving last month's deployment and the failed scheduled
   run emails the Maintainer.

**Stale-note display (pinned 2026-12-09, live run 2 48387773824):** a row displays one note per
stale series, in config series order, joined „ · “ and set off from the rationale by the same
separator — run 2's Buffett row (both its series, `NCBEILQ027S` and `GDP`, sat in step 2)
concatenated them bare: „…spricht für niedrigere Renditen.Quelle seit 2026-04-01 nicht
aktualisiertQuelle seit 2026-07-01 nicht aktualisiert". The join belongs to render/templates
(the HTML display); `data.json` keeps the notes as the ordered list.

WGC's movable URL (D-17), Binance geo-blocking (D-18), Stooq's browser wall (D-21), and any
frozen-but-answering source (D-22) are the anticipated residents of step 2.

## 9. Repo layout and module decomposition

```
.github/workflows/monthly.yml   # schedule + dispatch → build → commit snapshot → deploy
src/market_signals/
  __main__.py    # CLI: --from-snapshot DIR | live fetch; --run-date YYYY-MM-DD; --fit-weights
                 #   (prints D-24's derivation, writes nothing); exit codes (§8)
  config.py      # single source of truth: assets, indicators, §5 thresholds, halving dates,
                 #   release lags, the D-24 indicator weights, the D-25 combined-score bands,
                 #   the D-23 minimum-sample constant, the D-27 Wilson z, source URLs,
                 #   German one-line rationales
  fetch_fred.py, fetch_prices.py, fetch_wgc.py, fetch_cape.py, fetch_binance.py
                 # one fetch module per source family → normalized (date, value) frames + metadata
  source_ladder.py # the shared §8 ladder per source: fetch → stale snapshot → missing
  date_utils.py    # shared month_end helper (Shiller month-end mapping, backtest grid)
  snapshot.py    # data/raw CSV + meta.json read/write; stale-fallback resolution (§8);
                 #   the D-28 Datenstand stamp
  indicators.py  # pure: (frames, as-of) → per-indicator value, observation date, Score, status
  score.py       # pure: scores → weighted Combined score (D-24), band (D-25), direction;
                 #   Probability = the same-pass band Hit rate (D-23), passed in — score.py
                 #   never imports backtest
  backtest.py    # pure: monthly replay → per-band n, Hit rate + Wilson interval (D-27), window,
                 #   the D-26 follower comparison, the D-24 fit's isolated contributions (§7)
  render.py      # pure: results + config → site/ (index.html, methodik.html, data.json,
                 #   styles.css); comparison tables (D-26), interval strings (D-27),
                 #   change block (D-28)
templates/       # Jinja2 (German site content, C-002)
tests/fixtures/  # small synthetic snapshot series — no test ever reads shipped data/ contents
data/raw/       # committed raw-data snapshot (FR-002)
site/           # generated output, git-ignored
docs/           # requirements, glossary, open questions, architecture/design.md (this file)
```

**Fetch-layer record (pinned 2026-12-09; batch review 2026-12-08, tickets #3–#5):** the
single `fetch.py` consolidation promise is superseded — the fetch layer is the five per-source
modules above plus the shared `source_ladder.py` (§8 ladder) and `date_utils.py`; that is the
record of what landed.

**Live-run record (pinned 2026-12-09, first dispatched run 64fe93d; re-pinned same day per
ticket #8):** the price family stays one module — `fetch_prices.py` owns the chart-API
client, the keyed Stooq CSV boundary with its proof-of-work handshake, the yfinance rung,
and the CoinGecko spot rung (D-21 v2); the staleness gate is one rule in the shared
`source_ladder.py`, fed the run date by every refresh caller (D-22). No new module is
created.

Responsibilities are one-per-module (DoR „one responsibility, one owner"): config holds every
constant a Visitor can verify on Methodik; fetch touches the network; everything after snapshot
is pure and offline-testable. No `scripts/` directory exists (D-14).

## 10. Workflow contract (FR-001, NFR-001, C-001, C-003)

- Triggers: `schedule: cron "17 5 1 * *"` (A-6, D-12) and `workflow_dispatch` with optional
  `run_date` input (Datenstand override).
- Permissions: `contents: write` (snapshot commit), `pages: write`, `id-token: write`.
- `concurrency: group: pipeline, cancel-in-progress: false` — a dispatch never kills a run
  mid-publish.
- Steps: checkout → Python 3.12 with pip cache → `pip install -r requirements.txt` →
  `python -m market_signals` (env `FRED_API_KEY` from secrets) → commit changed `data/raw/`
  (bot identity, message `data: refresh <Datenstand>`) → `upload-pages-artifact path: site` →
  deploy job (`environment: github-pages`, `actions/deploy-pages`).
- One-time setup, documented in README: repository Settings → Pages → Source „GitHub Actions".
- Runtime budget: ~13 requests plus seconds of pandas work — minutes, comfortably under the
  NFR-001 15-minute cap.

## 11. Site contents (C-002, C-006; German)

- `index.html` — Datenstand in the header on every page (FR-007); one section per Asset with:
  the two Horizon headlines (direction + Probability — D-23's measured frequency, one decimal,
  „–" below the minimum n, no percentage at „ausgewogen"), the confidence line per Horizon
  (Hit rate, Sample size, window from §7 — the Hit rate identical to the headline Probability),
  each displayed percentage with its 95 % interval (D-27), the Signal-Folge vs Buy&Hold table
  per Horizon (Endwert, CAGR, maximum Drawdown over the stated window, D-26), the change block
  since the previous Datenstand (D-28) — flip markers on changed indicator rows, the
  Combined-score movement, the direction streak — and the three indicator rows — Wert,
  Beobachtungsdatum,
  Score, one-line German rationale (FR-003) — plus any stale/missing notes (§8).
- `methodik.html` — in German: the §5 threshold tables, the D-23 explanation of where the
  Probability comes from (measured band Hit rate, minimum n, 5–95 % bounds) with D-27's
  interval (z, raw basis, gate), the D-24 weights table with its derivation and the fit
  procedure (fixed at publish, Maintainer-approved change, in-sample statement), the Backtest
  description with windows and the `S = 0` exclusion rule, all band tables (n, Hit rate,
  95 % interval), the D-26 follower rules (episodic holds, skip rule, zero costs and cash
  interest, mark-to-market, CAGR convention), the D-28 recompute and revision caveat, the
  release-lag list, and a Quellen section naming every source and its URL (NFR-005).
  All threshold, band, and weight tables render from `config.py` (D-06).
- `data.json` — machine-readable mirror of every displayed number: Datenstand, per Asset the
  indicators (id, value, observation date, Score, status), the weights with their derivation
  columns (D-24), per Horizon direction, Probability, band, n, Hit rate with Wilson bounds
  (D-27), window, the Signal-Folge/Buy&Hold metrics (D-26), the change block — previous
  Datenstand, per-indicator previous Scores, Combined-score delta, direction streak (D-28) —
  and source URLs (FR-002/NFR-005 traceability). `schema`: 2.
- `styles.css` — one small stylesheet; no JavaScript anywhere except the single
  `<script src="/feedback.js" data-bob-page="…" defer></script>` line each page carries: the user's
  fleet-wide feedback standard, not a chart mechanism, and it adds no chart or plotting code (A-4,
  D-06). First load = index.html + styles.css ≈ tens of KB, far under the NFR-002 500 KB cap
  (asserted in tests).
- All links relative (Pages serves under `/market-signals/`).

## 12. Testing strategy

One primary seam: the **raw-data snapshot boundary**. `python -m market_signals --from-snapshot
<dir> --run-date <date>` runs the entire downstream system offline; tests drive it with small
synthetic fixtures and assert on `data.json` and the rendered pages. The secondary seam is the
per-source fetcher behind an injectable fake transport (no live-network test in CI, ever —
flaky tests serve no one; live behavior is verified by the first real dispatched run).

- **Indicator units:** each §5 band edge, trend notch, halving seams, expanding-percentile
  correctness (a later-added high value must not change an earlier month's percentile).
- **Score/probability units:** direction rule, the weighted sum with hand-set weights (D-24),
  the D-25 band edges at exactly ±0,50/±1,50 (half-open owners; `S = 0` selected before
  banding), D-23's gate and clamp — plus the
  same-number pin: the offline CLI's `data.json` must show every Horizon's `probability` equal
  to the current band's `hit_rate` (one pass), and a hand-computed mini-history fixture pins the
  exact displayed value, the n = 19/20 gate boundary, and the 95/5 clamp. A float-score
  determinism pin covers the rendered precision (German comma, fixed decimals — D-16).
- **Rounding pin (D-24 follow-up):** a fitted-weights fixture whose mathematically-zero score
  combination sums to a nonzero ulp asserts „ausgewogen", a `null` band, and a recorded
  `0.0` with no signed zero; the band-edge family drives `S` to exactly ±0,50/±1,50 (half-open
  owners +2/+3 and −2/−3 unchanged) and one grid step off via the two-decimal
  fitted-weights fixture; a thirds fixture asserts the recorded value stays bit-identical to
  the round-6 serialization (TC-2.14's raw-sum equality pin re-derives from the rounded
  grid); the change-block delta pins survive — whole-grid moves like TC-2.22/2.32 record the
  same ±1,0 — and the local `abs(delta) < 1e-9` guard is gone.
- **Backtest:** a hand-computed mini-history fixture → exact n, Hit rate, window; release-lag
  gating (an observation inside its lag is invisible at `t`); **the NFR-004 canary**: run the
  Backtest twice, once with a series whose values are date-shifted 12 months into the past
  (leaking the future into history); assert the results differ — if the cutoff logic is ever
  broken, the two runs converge and the test fails, as NFR-004 demands.
- **FR-008 ladder:** fake transport raises → stale committed snapshot used, exit 0; no snapshot
  → „nicht verfügbar" row, remaining indicators score; total blackout → exit 1.
- **D-21/D-22 live-run families:** captured chart-API JSON fixtures (a full daily one and a
  silently-downsampled one) drive the v8 parser and its density guard; a captured
  challenge-page fixture (small difficulty) drives the PoW handshake plus the apikey round
  trip against a fake transport; captured-format CSV fixtures drive the Stooq parser;
  ordering tests pin chart API → keyed Stooq → yfinance → CoinGecko (gold and S&P 500 never
  reach CoinGecko), the missing-key skip, and the request budget; the yfinance boundary
  asserts its pinned full-history span. The staleness gate gets a frozen-source fixture
  (far past its bound → „stale" with the pinned note, data still written), a
  legitimate-arrears fixture (NCBEILQ027S-style quarterly ~150 days old → stays „fresh"),
  and a boundary-day pin. No CI test touches the network (unchanged); the next dispatched
  run verifies the chart API on the actual runner pool and records which rung answered per
  symbol.
- **NFR-003 determinism:** two offline runs over the same fixture and run-date → byte-identical
  `site/` tree.
- **NFR-002 weight:** sum of generated first-load files ≤ 500 KB.
- **Weight fit (D-24, FR-012):** a synthetic history where one indicator predicts perfectly and
  another anti-predicts → the fit yields the expected weights; an all-coin-flip history → the
  equal fallback; `--fit-weights` prints and writes nothing; a normal publish run never changes
  config. The isolated replay inherits the NFR-004 canary (a shifted series moves the
  contributions).
- **Follower comparison (D-26, FR-009):** hand-computed mini-price histories drive the
  episodic replay — one steigend month → one hold's exact math; a second signal inside the hold
  skipped, a signal at the hold's end date taken; fallend/„ausgewogen" months flat in cash; a
  hold past the data end marked at the last price; CAGR and Drawdown closed forms on a linear
  ramp; no prices → „nicht verfügbar"; the shifted-series canary covers the comparison's
  numbers.
- **Wilson interval (D-27, FR-010):** closed-form pins — 20/20 → point 95,0 (clamped) with raw
  bounds 83,9–100,0; the n = 19/20 gate boundary shows the interval exactly where the Hit rate
  shows; bounds never clamped; one derivation feeds headline, Trefferquote, and the Methodik
  row.
- **Change block (D-28, FR-011):** fixture snapshots carry a stamped previous Datenstand — a
  Score flip marks and a non-flip does not; a status change marks; a mid-month direction
  change → streak „neu"; an agreeing run → streak N; a missing stamp or `P ≥ R` → block
  omitted; an appended revised observation shows the recompute stays pure and deterministic
  (byte-identical reruns).
- **FR-012's test impact (flagged; lands with ticket #16.1):** every test that pins band values
  or equal-weight Combined scores changes when the weighted score lands — the hand-computed
  band families and `combined_score_at` pins in `test_backtest.py` (TC-3.01…TC-3.08, the D-23
  gate/clamp helper), the anchor and direction pins in `test_offline_pipeline.py`
  (TC-2.01/2.06/2.07/2.08/2.10, flat, D-23 family), and the one-indicator sum pins in
  `test_fetch.py` TC-4.03 and `test_fetch_sources.py` TC-5.07; `config.SCORE_BANDS`/
  `band_score` are replaced by the D-25 table. All expected values are re-derived from the
  synthetic fixtures, never from `data/`.
- Per the DoR, no test asserts the contents of `data/` or any operator-owned file — fixtures
  are synthetic and drive the code's behavior.

## 13. Traceability

| Requirement | Where satisfied |
|---|---|
| FR-001 monthly self-update | §10 schedule + dispatch (D-12) |
| FR-002 data acquisition + snapshot | §3, D-05, `snapshot.py` |
| FR-003 indicator display | §5, §11 index rows (D-06) |
| FR-004 direction + Probability | §6 (D-09 direction/bands, D-23 probability) |
| FR-005 backtest confidence | §7, §11 confidence lines |
| FR-006 German static site | §11 (C-002), Pages deploy (D-04) |
| FR-007 Datenstand + observation dates | §11, D-11, §8 stale labels |
| FR-008 partial-source failure | §8 ladder (D-13, D-17, D-18) |
| FR-009 signal-following comparison | §7 replay (D-26), §11 comparison tables |
| FR-010 calibration transparency | §7 (D-27), §11 interval strings |
| FR-011 signal change | §7a (D-28), §11 change block |
| FR-012 backtest-derived weights | §6 (D-24, D-25), §7 fit, §11 Methodik |
| NFR-001 runtime | §10 budget |
| NFR-002 page weight | §11, §12 test |
| NFR-003 reproducibility | D-05, D-16, §12 test |
| NFR-004 backtest integrity | D-10, D-11, D-26, §7, §12 canary |
| NFR-005 traceability | D-06 (thresholds), D-23 (Probability), D-24/D-26/D-27/D-28 (weights, comparison, interval, change), §11 Methodik |
| C-001…C-007 | D-04/D-12, C-002 §11, §3 request budget, §7 windows, §6 C-005, D-06 C-006, D-05 C-007 |

## 14. Task breakdown (children of issue #1)

Five vertical tracer-bullet tickets; each is demoable alone and fits one context window.
Blocking edges: #1.2/#1.3/#1.4 need #1.1's snapshot seam and render path; #1.5 needs all three.

| Ticket | Delivers (end-to-end) | Blocked by |
|---|---|---|
| [#1.1] Offline pipeline core | synthetic snapshot → Scores → Probabilities → rendered German site + Methodik from config + data.json | — |
| [#1.2] Backtest + confidence | monthly replay with no-lookahead gating → Hit rate/Sample size/window shown on both pages | [#1.1] |
| [#1.3] Fetch layer I: FRED + prices | six FRED series via API key, yfinance prices, CoinGecko fallback, snapshot writing, stale-fallback ladder | [#1.1] |
| [#1.4] Fetch layer II: WGC/Yale/Binance | the three fragile-source fetchers through the same ladder, halving constants | [#1.1] |
| [#1.5] Workflow + Pages | cron + dispatch pipeline that publishes the live site and commits the snapshot monthly | [#1.2], [#1.3], [#1.4] |

### Batch 2 (2026-12-12): FR-009–FR-012 (children of the batch-2 parent issue)

Bottom-up order; `[#16.k]` assumes the batch-2 parent is the tracker's next issue (#16) —
renumber at creation. Genuine blocking edges only: [#16.5] is independent of [#16.1]–[#16.4]
and may run in parallel. Every ticket drives code with synthetic fixtures — no shipped-data
assertions (DoR); [#16.1] carries the FR-012 test-impact flag (§12).

| Ticket | Delivers (end-to-end) | Blocked by | Test hooks and existing pins it touches |
|---|---|---|---|
| [#16.1] Weighted Combined score + re-pinned bands | `config` weights (equal thirds default, A-4) and the D-25 band table; the weighted sum in `score`, the band lookup, render band labels, `data.json` schema 2 — the site publishes with re-pinned bands under the equal default | — | units: weighted sum, D-25 band edges at ±0,50/±1,50, exact-0 „ausgewogen", float precision determinism. Re-pins every band-value and equal-weight pin: `test_backtest.py` TC-3.01–3.08 + D-23 helper, `test_offline_pipeline.py` TC-2.01/2.06/2.07/2.08/2.10 + flat + D-23 family, `test_fetch.py` TC-4.03, `test_fetch_sources.py` TC-5.07; replaces `config.SCORE_BANDS`/`band_score` |
| [#16.2] FR-009 follower comparison | the D-26 episodic-hold replay on the same grid → Signal-Folge vs Buy&Hold Endwert/CAGR/maximum Drawdown per Asset and Horizon in `data.json` | [#16.1] | hand-computed mini-price fixtures: single hold, in-hold skip, signal at the hold's end, cash spells, truncated hold at the data end, CAGR/Drawdown closed forms, no-price → „nicht verfügbar"; the shifted-series canary covers the comparison |
| [#16.3] FR-010 Wilson interval | the D-27 bounds on every `BandResult` (raw hits/n, unclamped, `z` from config; null below the gate) in `data.json` | [#16.1] | closed-form pins: 20/20 → 95,0 clamped with raw bounds 83,9–100,0; n = 19/20 boundary; unclamped-bounds pin; the same-number pin (headline = Trefferquote = interval) extends |
| [#16.4] FR-012 weight fit | the D-24 isolated-contribution replay, the fit formula, `--fit-weights` (prints, never writes), the derivation columns in `data.json` | [#16.1] | synthetic histories: perfect predictor vs anti-predictor → expected weights; all-coin-flip → equal fallback; publish never changes config; the canary covers the contributions |
| [#16.5] FR-002 Datenstand stamp | `meta.json` `run_date` written once per live refresh, read before overwrite, exposed to `--from-snapshot`; old snapshots behave as „no previous" | — | tmp-dir fixture snapshots: stamp written, overwritten, read; missing stamp → None; `test_fetch.py` TC-4.12's meta shape pin extends |
| [#16.6] FR-011 change computation | the D-28 recompute at the previous Datenstand → per-indicator flip markers, Combined-score movement, direction streak in `data.json`; honest omission when no stamp or `P ≥ R` | [#16.5], [#16.1] | stamped fixtures: flip and non-flip, status change, mid-month direction change → streak „neu", agreeing run → N, revision stays pure and byte-identical |
| [#16.7] Site pages: comparison, intervals, change | index gains the Signal-Folge/Buy&Hold tables per Horizon, the interval string beside every displayed percentage, the change block; final `data.json` shape | [#16.2], [#16.3], [#16.6] | rendered-string pins from the standard fixtures (German comma, interval beside every rate, marker only on the flipped row); page-weight ≤ 500 KB and no-JavaScript pins stay green |
| [#16.8] Methodik batch 2 | the D-24 weights table + derivation + in-sample statement, the D-26 follower rules, the D-27 interval explanation, the D-28 recompute caveat, the band tables' interval column (NFR-005) | [#16.4], [#16.7] | renders-from-config pins (monkeypatched weights change the table, the D-06 pattern); German prose pins naming z, the gate, the zero-cost rule, and the revision caveat |

## 15. Out of scope

Charts and interactivity (A-4), custom domain, legal pages (Impressum/Datenschutz — the
Maintainer may add them as static pages later), alerting beyond GitHub's default failed-run
email, any shrinkage or smoothing of the measured frequencies beyond D-23's gate and clamp (C-005
forbids black boxes — the displayed number stays the measured share), live
intraday data, and non-German content. Batch 2 adds: transaction costs, slippage, and interest
on cash in the follower comparison (A-7 pins zero, stated on Methodik), out-of-sample or
periodic weight re-fitting (OQ-005 readings (b)/(c), rejected), the as-published past as the
FR-011 basis (OQ-004 reading (b), rejected).
