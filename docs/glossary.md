# Glossary

| Term | Definition | Avoid |
|------|------------|-------|
| Visitor | Anyone who reads the published site; has no account and no role in the repository. | |
| Maintainer | The person who owns the repository and can trigger the Pipeline manually. | |
| Asset | One of the three instruments the site covers: gold, bitcoin, S&P 500. | |
| Leading indicator | A freely available data series that historically moves before the Asset it is watched for; the site shows nine, three per Asset. | |
| Score | An integer from −2 to +2 expressing how strongly one indicator currently points up (positive) or down (negative), by fixed thresholds. | |
| Combined score | The sum of one Asset's three Scores; the basis of the Probability. | |
| Probability | The measured share of past months in the same Score band whose predicted direction occurred — identical to the Hit rate beside it; bounded to 5–95 %, absent below the pinned minimum. | |
| Horizon | The forward span a Probability covers: rolling 30 days („1 Monat") or rolling 365 days („12 Monate"), counted from the Datenstand. | |
| Datenstand | The date of the last successful Pipeline run; the as-of date shown next to every number on the site. | |
| Pipeline | The monthly GitHub Actions run that fetches source data, computes Scores, runs the Backtest, and publishes the site. | |
| Backtest | A replay of the same scoring rules over past months to measure how often the predicted direction occurred. | |
| Score band | The group of Combined score values that share one Probability and one Backtest result. | |
| Hit rate | Within a Score band, the share of past months in which the predicted direction actually occurred. | accuracy |
| Sample size | The number of past months in the same Score band that a Hit rate is computed over. | |
| Real yield | The 10-year inflation-adjusted Treasury (TIPS) yield, FRED series `DFII10`. | |
| Dollar index | The trade-weighted broad US dollar index, FRED series `DTWEXBGS` — the free substitute the site uses instead of the ICE DXY. | |
| Central-bank gold demand | Net gold purchases by central banks, 3-month average of the World Gold Council monthly statistics. | |
| Halving position | The months elapsed since the last bitcoin halving within the 4-year cycle. | |
| M2 | The US money stock series, FRED `M2SL`, used as its year-over-year change. | liquidity |
| Funding rate | The periodic fee on perpetual bitcoin futures (Binance BTCUSDT), 3-month average; high positive values signal leveraged excess. | |
| Buffett indicator | Total US stock market capitalization (Wilshire 5000) divided by US GDP. | |
| Yield curve spread | The 10-year minus 3-month Treasury yield difference, FRED `T10Y3M`. | |
| CAPE | The Shiller cyclically adjusted price-earnings ratio from Yale's monthly data. | P/E ratio |
| Method page | The German page („Methodik") that documents the scoring thresholds, the score-to-Probability mapping, and the Backtest. | |
