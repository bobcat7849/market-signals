"""Small calendar helpers shared by the fetch layer and the backtest."""

from __future__ import annotations

import calendar
from datetime import date


def month_end(year: int, month: int) -> date:
    """Return the last calendar day of a month."""

    return date(year, month, calendar.monthrange(year, month)[1])
