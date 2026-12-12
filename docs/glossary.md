# Glossary

| Term | Definition | Avoid |
|------|------------|-------|
| Visitor | Anyone who reads the published site; has no account and no role in the repository. | |
| Maintainer | The person who owns the repository and can trigger the Pipeline manually. | |
| Asset | One of the three instruments the site covers: gold, bitcoin, S&P 500. | |
| Leading indicator | A freely available data series that historically moves before the Asset it is watched for; the site shows nine, three per Asset. | |
| Score | An integer from −2 to +2 expressing how strongly one indicator currently points up (positive) or down (negative), by fixed thresholds. | |
| Combined score | The weighted sum S = Σ wᵢ·sᵢ of one Asset's available Scores — each weighted by its Beitragsgewicht, the three weights per Asset summing to 1.0, so S lives on the same −2…+2 scale as one indicator Score; the basis of the Probability. | |
| Beitragsgewicht | The fixed weight one indicator carries in its Asset's Combined score, derived from its isolated historical contribution in the Backtest and changed only by a Maintainer-approved fit; equal thirds are the default until the first fit is published. | |
| Probability | The measured share of past months in the same Score band whose predicted direction occurred — identical to the Hit rate beside it; bounded to 5–95 %, absent below the pinned minimum. | |
| Horizon | The forward span a Probability covers: rolling 30 days („1 Monat") or rolling 365 days („12 Monate"), counted from the Datenstand. | |
| Datenstand | The date of the last successful Pipeline run; the as-of date shown next to every number on the site. | |
| Pipeline | The monthly GitHub Actions run that fetches source data, computes Scores, runs the Backtest, and publishes the site. | |
| Backtest | A replay of the same scoring rules over past months to measure how often the predicted direction occurred. | |
| Score band | One of six half-open intervals of the Combined score — three tiers per side, cuts at ±0.50 and ±1.50, unbounded extremes — that share one Probability and one Backtest result; S = 0 is selected as „ausgewogen" before banding and never enters a band. | |
| Hit rate | Within a Score band, the share of past months in which the predicted direction actually occurred. | accuracy |
| Sample size | The number of past months in the same Score band that a Hit rate is computed over. | |
| Konfidenzintervall | The 95 % Wilson score interval shown beside every displayed Hit rate and Probability — computed from the band's raw hits and Sample size, never clamped; below the minimum Sample size neither rate nor interval shows. | |
| Signal-Folge | The comparison's follower: at each month-end with a steigend call, hold the Asset for the Horizon's length; hold cash otherwise — no shorting, no early exit, signals inside an active hold of that Horizon's length skipped, costs and cash interest zero. | |
| Buy&Hold | The comparison's benchmark: bought at the Backtest window's start and held to the Datenstand, ignoring every signal. | |
| Endwert | A comparison curve's value at the Datenstand; both curves are normalized to 100 at the Backtest window's start. | |
| CAGR | The annualized growth rate of a comparison curve: (Endwert/100)^(365.25/days) − 1 over days = Datenstand − window start. | |
| Maximaler Drawdown | The largest peak-to-trough loss of a comparison curve over the Backtest window, measured on its marked values. | |
| Real yield | The 10-year inflation-adjusted Treasury (TIPS) yield, FRED series `DFII10`. | |
| Dollar index | The trade-weighted broad US dollar index, FRED series `DTWEXBGS` — the free substitute the site uses instead of the ICE DXY. | |
| Central-bank gold demand | Net gold purchases by central banks, 3-month average of the World Gold Council monthly statistics. | |
| Halving position | The months elapsed since the last bitcoin halving within the 4-year cycle. | |
| M2 | The US money stock series, FRED `M2SL`, used as its year-over-year change. | liquidity |
| Funding rate | The periodic fee on perpetual bitcoin futures (Binance BTCUSDT), 3-month average; high positive values signal leveraged excess. | |
| Buffett indicator | Total US stock market capitalization (Wilshire 5000) divided by US GDP. | |
| Yield curve spread | The 10-year minus 3-month Treasury yield difference, FRED `T10Y3M`. | |
| CAPE | The Shiller cyclically adjusted price-earnings ratio from Yale's monthly data. | P/E ratio |
| Method page | The German page („Methodik") that documents the scoring thresholds, the indicator weights and their derivation, how the Probability and its Konfidenzintervall are measured, the Signal-Folge comparison, and the Backtest. | |
