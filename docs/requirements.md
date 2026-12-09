# Requirements — Market Signals

A German GitHub Pages site with leading indicators for gold, bitcoin, and the S&P 500, plus the direction
call and — where the Backtest's sample for that band reaches the design-time minimum — the measured
Hit rate as its Probability for the next month and the next year. A monthly GitHub Actions pipeline
fetches free data, computes the indicators, scores them, backtests the same signals over history, and publishes
the static site. Domain terms are defined in `docs/glossary.md`; open questions live in `docs/open_questions.md`.

## Scope

- **Assets:** gold, bitcoin, S&P 500.
- **Horizons:** rolling 30 days (site label „1 Monat") and rolling 365 days („12 Monate"), counted from the Datenstand.
- **Outcome measured:** the Asset price at the Horizon end versus the price at the Datenstand.
- **Indicator set:** nine leading indicators, three per Asset (table below) — the working default per user
  decision 1; the user confirms the final set (OQ-001, `docs/open_questions.md`).

### Proposed indicators (FR-003)

| Asset | Indicator | Signal reading | Free source | History from |
|-------|-----------|----------------|-------------|--------------|
| Gold | Real yield | Falling or low real yields historically support gold | FRED `DFII10`, daily | 2003 |
| Gold | Dollar index | A strong dollar is a gold headwind, a weak one support | FRED `DTWEXBGS`, daily — free substitute for the ICE DXY | 2006 |
| Gold | Central-bank gold demand | Sustained official buying supports the price | World Gold Council monthly statistics (XLSX), 3-month average | ~2002 |
| Bitcoin | Halving position | 4-year cycle; historically the strongest phase is 6–18 months after a halving | Computed from the halving constants (2012, 2016, 2020, 2024) | 2009 |
| Bitcoin | M2 | Expanding money stock historically favors risk assets | FRED `M2SL`, monthly, year-over-year change | 1959 |
| Bitcoin | Funding rate | Overheated positive funding signals leveraged excess (contrarian) | Binance public REST `/fapi/v1/fundingRate` (BTCUSDT), 3-month average | 2019 |
| S&P 500 | Buffett indicator | Extreme market capitalization versus GDP means lower forward returns | FRED Wilshire 5000 ÷ `GDP` (verify the current series id at design time) | ~1974 |
| S&P 500 | Yield curve spread | An inverted curve historically precedes downturns with a lead | FRED `T10Y3M`, daily | 1982 |
| S&P 500 | CAPE | A high valuation percentile means lower forward returns | Shiller/Yale `ie_data.xls`, monthly | 1871 |

Series ids and years are indicative; design verifies each one. Price series for outcomes and backtests
(Yahoo Finance via yfinance): gold `GC=F`, bitcoin `BTC-USD`, S&P 500 `^GSPC`. CoinGecko's free tier
(history capped at 365 days) is the fallback for bitcoin's current spot price only.

### Scoring, Probability, and confidence (C-005)

- Each indicator is normalized to a Score from −2 to +2 by fixed thresholds documented on the Method page;
  v1 uses equal weights (A-4).
- The Combined score per Asset maps to the headline: most likely direction (steigend/fallend; „ausgewogen" at
  a Combined score of 0) with a Probability bounded to 5–95 %.
- The same signals are backtested per Asset over the longest window where its indicators exist (C-004); the
  site shows the window, the Sample size, and the Hit rate as the confidence figure.

## Functional Requirements

| ID | Title | User Story | Priority | Status |
|----|-------|------------|----------|--------|
| FR-001 | Monthly self-update | As a Visitor, I want the outlook recomputed and republished automatically every month so that I always see the current market picture without anyone working the repo. | High | Open |
| FR-002 | Data acquisition | As a Maintainer, I want each indicator's input series fetched from its assigned free source and cached in a raw-data snapshot so that every published number stays reproducible. | High | Open |
| FR-003 | Indicator scoring | As a Visitor, I want each Asset's three leading indicators displayed with value, observation date, Score, and a one-line German rationale so that I can see what drives the outlook. | High | Open |
| FR-004 | Direction and Probability | As a Visitor, I want the model's direction call (steigend/fallend; „ausgewogen" at a Combined score of 0) for the next month and the next year, with the measured Hit rate of that call's Score band as its Probability, so that I get one quantified statement per Horizon whose number matches the Trefferquote shown beside it. | High | Open |
| FR-005 | Backtest confidence | As a Visitor, I want the Backtest's window, Sample size, and Hit rate shown next to every Probability so that I can judge how much to trust the headline. | High | Open |
| FR-006 | Site on GitHub Pages | As a Visitor, I want a static German site with one section per Asset and a Method page so that I can read the whole outlook in my language without installing anything. | High | Open |
| FR-007 | Datenstand display | As a Visitor, I want the Datenstand shown on every page and each indicator's own observation date next to its value so that I never mistake stale numbers for fresh ones. | High | Open |
| FR-008 | Partial-source failure | As a Visitor, I want the site to keep publishing when one data source fails so that a single broken download never blanks the whole outlook. | Medium | Open |

## Non-Functional Requirements

| ID | Title | Requirement | Category | Priority | Status |
|----|-------|-------------|----------|----------|--------|
| NFR-001 | Pipeline runtime | A complete monthly Pipeline run (fetch, score, backtest, render, publish) finishes within 15 minutes. | Performance | High | Open |
| NFR-002 | Page weight | The rendered site's first load transfers at most 500 KB total (HTML, CSS, JS, and embedded data combined). | Performance | Medium | Open |
| NFR-003 | Reproducibility | Two Pipeline runs over the same raw-data snapshot produce byte-identical Probability output. | Maintainability | High | Open |
| NFR-004 | Backtest integrity | At every simulated historical month, the Backtest consumes only observations dated on or before that month; a unit test with a deliberately shifted (lookahead) series must fail. | Maintainability | High | Open |
| NFR-005 | Traceability | Every number on the site is traceable in place: each indicator row names source and observation date, and the Method page documents thresholds, how the Probability is measured, and the Backtest in German. | Usability | High | Open |

## Constraints

| ID | Title | Constraint | Category | Priority | Status |
|----|-------|------------|----------|----------|--------|
| C-001 | Hosting and automation (user decision 3) | The product is the repository https://github.com/bobcat7849/market-signals: a static site on GitHub Pages, rebuilt monthly by a scheduled GitHub Actions workflow with a manual dispatch trigger; there is no server component. | Technical | High | Open |
| C-002 | Language policy (orchestrator decision) | All Visitor-facing site content is German; code, commits, and repository docs (README, requirements, use cases) are English. | Business | High | Open |
| C-003 | Free data sources only | Every input comes from a free tier: FRED (free API key, per-minute request cap — a run needs ≈10 series requests), Yahoo Finance via yfinance (unofficial, no SLA, tolerated via FR-008 and raw-data snapshots), CoinGecko free tier (~30 requests/min, history capped at 365 days — bitcoin spot fallback only), Binance public REST (weight-limited, no key), World Gold Council XLSX and Shiller/Yale XLSX (no API; URLs may move). API keys are stored as GitHub Actions secrets only. One complete run stays under ~25 external requests in total, far below every free-tier cap. | Technical | High | Open |
| C-004 | History depth | Free history limits differ per Asset: bitcoin prices from ~2014 (Yahoo `BTC-USD`) and Funding rate from ~2019; the gold set is complete from ~2006; the S&P 500 set from 1982. Each Asset's Backtest window is the longest window where its indicators exist and is stated on the site (FR-005). | Technical | Medium | Open |
| C-005 | Probability method (user decision 2) | The headline direction comes from the transparent Score model; the headline Probability is the Backtest's measured Hit rate for the current Score band, shown with its Sample size. No black-box model. | Technical | High | Open |
| C-006 | Static-baked site | All external data is fetched inside the Pipeline and baked into the site at publish time; the Visitor's browser makes no data-source calls. | Operational | High | Open |
| C-007 | Zero recurring cost | No paid hosting, data, or automation: the project runs on free tiers only. | Business | High | Open |

## Assumptions (recorded defaults)

Decisions taken with the best domain default so the stage is not blocked; each is correctable via `/requirements`
without a stage gate.

- A-1 (FR-004): Horizons are rolling 30 and 365 days from the Datenstand, not calendar months.
- A-2 (FR-004): Direction compares the Asset price at the Horizon end with the price at the Datenstand; a
  Combined score of 0 shows „ausgewogen" instead of a forced direction.
- A-3 (FR-004): The displayed Probability is the Backtest's measured Hit rate of the current Score band
  and Horizon — the same number as the Trefferquote, from the same Pipeline run; it is bounded to 5–95 %
  and shown only when the band's Sample size reaches the minimum pinned at design time (n ≥ 20).
- A-4 (FR-003): v1 uses equal indicator weights and shows no charts — values, Scores, rationales, and
  probabilities only.
- A-5 (FR-002): Outcome and Backtest price series: gold `GC=F`, bitcoin `BTC-USD`, S&P 500 `^GSPC`
  (Yahoo Finance); CoinGecko as bitcoin spot fallback.
- A-6 (FR-001): The monthly schedule runs on the first day of each month; the manual dispatch trigger covers
  fixes between runs.
