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

## OQ-003: How does the 12-Monate follower handle overlapping signals?

**Element:** FR-009  
**Raised by:** /requirements, 2026-12-12  
**Blocking:** No  
**Status:** Resolved  
**Assumed:** Episodic holds — each steigend signal at a month-end starts one Horizon-length hold; further
signals during an active hold of the Horizon's length are skipped (A-7).  

The direction call at a month-end is identical for both Horizons (the same Combined score), so two follower
strategies exist only if the holding length differs. Readings: (a) episodic holds per Horizon — the default,
honest for a lump-sum follower; (b) one monthly-rebalanced long/cash strategy per Asset, identical for both
Horizons, which would drop FR-009's „per Horizon" split; (c) a 1/12 overlapping ladder portfolio.

**Answer:** Reading (a) — episodic holds: at each month-end with a steigend call the follower holds the Asset
for the Horizon's length, signals inside an active hold of the Horizon's length are skipped; FR-009 keeps the „per Horizon"
split.  
**Answered by:** bobcat7849, 2026-12-12  
**Resolved in:** A-7 in docs/requirements.md with the FR-009 row  

## OQ-004: Signal-change comparison basis: recomputed or as-published?

**Element:** FR-011  
**Raised by:** /requirements, 2026-12-12  
**Blocking:** No  
**Status:** Resolved  
**Assumed:** Recompute the previous Datenstand's readings from the current committed snapshot (A-9) — pure,
offline, one new meta.json field.  

FR-011 compares each indicator's Score against the previous Datenstand's readings, derivable offline two
ways: (a) recomputed from the current snapshot at the recorded previous Datenstand — a pure function of the
snapshot, with the caveat that source revisions can shift a marker versus what was published; (b) as-published,
computed from the checked-out pre-refresh snapshot, which is exactly the previous publish's data, at the cost
of widening the pipeline's test seam from `(snapshot, run-date)` to include the previous pair.

**Answer:** Reading (a) — recomputed at the previous Datenstand from the current committed snapshot; the
revision caveat is stated on the Method page.  
**Answered by:** bobcat7849, 2026-12-12  
**Resolved in:** A-9 in docs/requirements.md with FR-011 and the FR-002 Datenstand stamp  

## OQ-005: How often are indicator weights re-fitted, and over which window?

**Element:** FR-012  
**Raised by:** /requirements, 2026-12-12  
**Blocking:** No  
**Status:** Resolved  
**Assumed:** Fixed at publish, changed only by Maintainer-approved edit (A-10); a periodic auto re-fit would
make the displayed Hit rates silently self-fitted each run.  

FR-012 derives fixed weights from each indicator's measured historical contribution. Readings: (a) fixed at
publish — the default; (b) annual auto re-fit with a stated change note; (c) fit on the first half of the
Backtest window and measure on the second — out-of-sample, at the cost of halving the calibration data.

**Answer:** Reading (a) — weights are fixed constants, re-fit only by a Maintainer-approved change; the
Method page states that the same window also measures the displayed Hit rates (in-sample).  
**Answered by:** bobcat7849, 2026-12-12  
**Resolved in:** A-10 in docs/requirements.md with the FR-012 row  

## OQ-006: Continuous bands or an integer grid for the weighted Combined score?

**Element:** FR-004, FR-012  
**Raised by:** /requirements, 2026-12-12  
**Blocking:** No  
**Status:** Resolved  
**Assumed:** The weighted Combined score's value set and bands are re-pinned at design time (A-10).  

Weighted indicator scores no longer produce the integer −6…+6 Combined score that today's pooled bands
({−6,−5} → −5, {+5,+6} → +5) assume. Readings: (a) continuous bands re-pinned at design time — the default;
(b) constrain the weights so the Combined score stays on a small integer grid, keeping today's pooled
extremes. Either reading re-pins design §6 and the glossary's „Combined score" wording.

**Answer:** Reading (a) — continuous bands are re-pinned at design time for the weighted Combined score.  
**Answered by:** bobcat7849, 2026-12-12  
**Resolved in:** A-10 in docs/requirements.md with the FR-012 row
