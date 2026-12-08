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
