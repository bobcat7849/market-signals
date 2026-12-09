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

## 1. Problem

A Visitor wants, once a month and without touching the repository, a German page per Asset
(gold, bitcoin, S&P 500) that shows each leading indicator's current reading, one quantified
direction statement with a Probability for „1 Monat" and „12 Monate", and an honest confidence
figure — with no server, no cost, and no black box (C-001, C-005, C-007).

## 2. Solution overview

One scheduled GitHub Actions workflow runs a Python pipeline on the first day of each month
(A-6) and on manual dispatch. The pipeline fetches all free inputs (FR-002), writes them to a
committed raw-data snapshot, computes the nine indicator readings and Scores, sums each Asset's
Combined score, replays the same rules over ~20 years (C-004, FR-005) and reads each Horizon's
headline Probability from that one replay — the measured Hit rate of the current Score band
(D-23, C-005) — and renders a static German site (C-002, C-006) that GitHub Pages serves.

```
cron 17 5 1 * * ─┐                         ┌─ commit refreshed data/raw to main
workflow_dispatch┴─> Actions job (ubuntu) ─┤
                   Python 3.12 pipeline:    └─ upload site/ artifact ─> deploy-pages ─> GitHub Pages
                     fetch (FRED·WGC·Yale·Binance·yfinance·CoinGecko)
                       → raw-data snapshot data/raw (CSV + meta.json)
                       → indicators.py  (values + Scores, release-lag gated)
                       → score.py       (Combined score, band, direction)
                       → backtest.py    (monthly replay → hit rate = Probability, Sample size, window)
                       → render.py      (index.html, methodik.html, data.json, styles.css)
```

Everything downstream of the snapshot is a pure, deterministic function of
`(snapshot, run-date)` — that boundary is the system's one test seam (§12).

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
    splitting the extremes would thin exactly the smallest cells further.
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

## 5. Scoring model (values fixed by this design; Methodik renders these tables from config)

Every indicator produces one integer Score in −2…+2 (glossary). „Usable" means the observation
satisfies its release lag (D-11). Values are the latest usable observations at the Datenstand.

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

## 6. Combined score → direction and Probability

Combined score `s` = sum of the Asset's three Scores (−6…+6); a missing indicator is simply
absent from the sum (D-13) and the page says so. Direction: `s > 0` steigend, `s < 0` fallend,
`s = 0` „ausgewogen" with no percentage (A-2, D-23). Score bands `{−6,−5}` and `{+5,+6}` stay
pooled (glossary „Score band"). The displayed Probability is **D-23's calibrated frequency**:
the Hit rate of the current band and Horizon from the one §7 replay pass, clamped to 5–95 %
(A-3), displayed only from `n ≥ 20`, shown beside the Trefferquote and Sample size it equals
(FR-005) — the same number, the same data basis. The Methodik page carries no fixed Probability
table anymore: its per-band `n` and Hit rate tables (§7) are the mapping, and its text names the
D-23 rules (NFR-005).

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
observations whose `date + release_lag ≤ t` (D-11), sum the Combined score, look up the band,
predict the direction (`s = 0` predicts nothing). Outcome: Asset price at `t+30` calendar days
versus `t` („1 Monat") and at `t+365` days versus `t` („12 Monate"), using the last available
price on or before the target date; months whose outcome reaches past the data end are excluded
per Horizon. Aggregate per (Asset, Horizon, band): Sample size `n` and Hit rate (share of
months where the predicted direction occurred; `s = 0` months excluded — no prediction to hit).
The Asset card shows the **current** band's `n`, Hit rate, and the window next to each
Probability (FR-005) — and that Hit rate **is** the headline Probability (D-23): one replay pass
produces both numbers, bands with `n < 20` show „–" for both while their `n` stays displayed;
the Methodik page lists every band's `n` and Hit rate per Asset.
The same lag rule produces the current headline, so the Backtest replays exactly what the site
does today (C-005: „the same signals").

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
   additionally blanks the confidence block („Backtest nicht verfügbar") and the Probability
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
  __main__.py    # CLI: --from-snapshot DIR | live fetch; --run-date YYYY-MM-DD; exit codes (§8)
  config.py      # single source of truth: assets, indicators, §5 thresholds, halving dates,
                 #   release lags, §6 band pooling, the D-23 minimum-sample constant, source URLs,
                 #   German one-line rationales
  fetch_fred.py, fetch_prices.py, fetch_wgc.py, fetch_cape.py, fetch_binance.py
                 # one fetch module per source family → normalized (date, value) frames + metadata
  source_ladder.py # the shared §8 ladder per source: fetch → stale snapshot → missing
  date_utils.py    # shared month_end helper (Shiller month-end mapping, backtest grid)
  snapshot.py    # data/raw CSV + meta.json read/write; stale-fallback resolution (§8)
  indicators.py  # pure: (frames, as-of) → per-indicator value, observation date, Score, status
  score.py       # pure: scores → Combined score, band, direction; Probability = the same-pass
                 #   band Hit rate (D-23), passed in — score.py never imports backtest
  backtest.py    # pure: monthly replay → per-band n, Hit rate, window (§7)
  render.py      # pure: results + config → site/ (index.html, methodik.html, data.json, styles.css)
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
  the three indicator rows — Wert, Beobachtungsdatum,
  Score, one-line German rationale (FR-003) — plus any stale/missing notes (§8).
- `methodik.html` — in German: the §5 threshold tables, the D-23 explanation of where the
  Probability comes from (measured band Hit rate, minimum n, 5–95 % bounds), the Backtest
  description with windows and the `s = 0` exclusion rule, all band tables (n, Hit rate), the
  release-lag list, and a Quellen section naming every source and its URL (NFR-005).
  All threshold tables render from `config.py` (D-06).
- `data.json` — machine-readable mirror of every displayed number: Datenstand, per Asset the
  indicators (id, value, observation date, Score, status), per Horizon direction, Probability,
  band, n, Hit rate, window, and source URLs (FR-002/NFR-005 traceability).
- `styles.css` — one small stylesheet; no JavaScript anywhere (D-06). First load = index.html +
  styles.css ≈ tens of KB, far under the NFR-002 500 KB cap (asserted in tests).
- All links relative (Pages serves under `/market-signals/`).

## 12. Testing strategy

One primary seam: the **raw-data snapshot boundary**. `python -m market_signals --from-snapshot
<dir> --run-date <date>` runs the entire downstream system offline; tests drive it with small
synthetic fixtures and assert on `data.json` and the rendered pages. The secondary seam is the
per-source fetcher behind an injectable fake transport (no live-network test in CI, ever —
flaky tests serve no one; live behavior is verified by the first real dispatched run).

- **Indicator units:** each §5 band edge, trend notch, halving seams, expanding-percentile
  correctness (a later-added high value must not change an earlier month's percentile).
- **Score/probability units:** direction rule, band pooling, D-23's gate and clamp — plus the
  same-number pin: the offline CLI's `data.json` must show every Horizon's `probability` equal
  to the current band's `hit_rate` (one pass), and a hand-computed mini-history fixture pins the
  exact displayed value, the n = 19/20 gate boundary, and the 95/5 clamp.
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
| NFR-001 runtime | §10 budget |
| NFR-002 page weight | §11, §12 test |
| NFR-003 reproducibility | D-05, D-16, §12 test |
| NFR-004 backtest integrity | D-10, D-11, §7, §12 canary |
| NFR-005 traceability | D-06 (thresholds), D-23 (Probability provenance), §11 Methodik |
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

## 15. Out of scope

Charts and interactivity (A-4), custom domain, legal pages (Impressum/Datenschutz — the
Maintainer may add them as static pages later), alerting beyond GitHub's default failed-run
email, any shrinkage or smoothing of the measured frequencies beyond D-23's gate and clamp (C-005
forbids black boxes — the displayed number stays the measured share), live
intraday data, and non-German content.
