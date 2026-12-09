# Open Questions

Questions about the specification that the specification does not answer yet. A question is `Resolved` only when
the answer is in the specification itself; **Resolved in** names where. Resolved and withdrawn questions stay as
history.

## OQ-001: Confirm the final indicator set per asset?

**Element:** FR-003  
**Raised by:** /requirements, 2026-12-08  
**Blocking:** No  
**Status:** Resolved  
**Assumed:** The nine-indicator set proposed in docs/requirements.md stands as the working default until the user confirms or adjusts it.  

User decision 1 fixed the basis per asset — gold: real yields, dollar, central-bank demand; bitcoin: halving
cycle position, M2, funding rates; S&P 500: Buffett indicator, yield curve, CAPE — with the user confirming the
final set. The proposal in docs/requirements.md maps that basis to concrete free sources and adds three
adjustments the user has not ruled on yet: (a) the dollar leg is FRED's trade-weighted broad Dollar index
(`DTWEXBGS`), a free substitute for the ICE DXY; (b) central-bank gold demand comes from the World Gold
Council's monthly XLSX download, a URL that may move; (c) bitcoin's Funding rate history starts ~2019, so
bitcoin's Backtest window is shorter than the other Assets'. Readings: confirm as proposed; swap the dollar leg
to the ICE DXY via Yahoo Finance; drop central-bank demand or the Funding rate to reduce fragile sources at the
cost of a two-indicator Asset.

**Answer:** Confirmed as proposed, including all three adjustments: the FRED trade-weighted broad Dollar index
(`DTWEXBGS`) instead of the ICE DXY; the World Gold Council XLSX as the central-bank gold demand source, with
pipeline failure tolerance per FR-008; and the shorter bitcoin Backtest window shown honestly on the site.  
**Answered by:** bobcat7849, 2026-12-08  
**Resolved in:** FR-003 with the indicator table in docs/requirements.md  

## OQ-002: Does the real WGC „Changes in World Official Gold Reserves" workbook match the parser's reconstructed layout?

**Element:** FR-002  
**Raised by:** the implement stage (ticket #5), 2026-12-09  
**Blocking:** No  
**Status:** Open  
**Assigned to:** bobcat7849  
**Assumed:** The reconstructed „Monthly" layout — one row per country, one column per month, a month's
world net change the sum of that column's country values, no aggregate row — is what the real workbook
has; `parse_wgc_changes` and the synthetic excerpt `tests/fixtures/sources/wgc_changes_excerpt.xlsx`
follow it.  

FR-003's indicator table (confirmed in OQ-001) assigns the World Gold Council monthly XLSX as the
central-bank gold demand source; C-003 warns the URL may move. The real workbook could not be verified
during implementation of ticket #5: the pinned `WGC_CHANGES_XLSX_URL` in `config.py` served an HTML
sign-in page (auth-gated), and an archived copy returned HTTP 429. The parser in
`src/market_signals/fetch_wgc.py` is therefore pinned to a layout reconstructed from public production
parsers, and the committed excerpt is synthetic to that layout. Residual risk while unverified: if the
real workbook carries a „World"/aggregate row in addition to the per-country rows, the per-month sum
double-counts. Readings: (a) the real layout matches the reconstruction and the parser mapping stands;
(b) it differs and the mapping must be corrected. Once the workbook is accessible (Goldhub session or a
public mirror), verify its layout and confirm or correct the parser mapping; the pipeline degrades
gracefully meanwhile (D-17 stale fallback per FR-008).
