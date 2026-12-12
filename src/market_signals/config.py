"""Single source of truth for every constant the pipeline scores with.

The Methodik page is rendered from these same objects (D-06, NFR-005), so a
threshold change can never drift from the documented table. All numbers are
the values pinned in ``docs/architecture/design.md`` §5-§6, including the
half-open ``[left, right)`` band convention from the 2026-12-08 pin.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

# --- Data series and release lags (design §3, D-11) -------------------------

# Shiller's maintained workbook is a config constant with the landing page
# documented beside it (D-17 pattern, D-22): the former Yale URL is frozen at
# 2023-10-17, so the maintained file lives on shillerdata.com.
SHILLER_CAPE_URL = (
    "https://img1.wsimg.com/blobby/go/e5e77e0b-59d1-44d9-ab25-4763ac982e53/"
    "downloads/0d0587e6-7cac-4f90-aca1-314aab25f4ae/ie_data.xls"
)
SHILLER_LANDING_PAGE_URL = "https://shillerdata.com/"


@dataclass(frozen=True)
class SeriesSource:
    """One raw series in the snapshot and where it comes from."""

    id: str
    name_de: str
    source: str
    url: str
    release_lag_days: int
    cadence: str = "daily"


SERIES_SOURCES: tuple[SeriesSource, ...] = (
    SeriesSource(
        "DFII10",
        "Realzins (10 Jahre, TIPS)",
        "FRED",
        "https://fred.stlouisfed.org/series/DFII10",
        2,
    ),
    SeriesSource(
        "DTWEXBGS",
        "Handelsgewichteter US-Dollar-Index",
        "FRED",
        "https://fred.stlouisfed.org/series/DTWEXBGS",
        2,
    ),
    SeriesSource(
        "WGC_CB_DEMAND",
        "Notenbank-Goldnachfrage",
        "World Gold Council",
        "https://www.gold.org/goldhub/data/gold-reserves-by-country",
        70,
        cadence="monthly",
    ),
    SeriesSource(
        "M2SL",
        "Geldmenge M2",
        "FRED",
        "https://fred.stlouisfed.org/series/M2SL",
        30,
        cadence="monthly",
    ),
    SeriesSource(
        "BINANCE_FUNDING",
        "Funding-Rate BTCUSDT",
        "Binance",
        "https://fapi.binance.com/fapi/v1/fundingRate?symbol=BTCUSDT",
        2,
    ),
    SeriesSource(
        "NCBEILQ027S",
        "Marktkapitalisierung US-Unternehmen",
        "FRED",
        "https://fred.stlouisfed.org/series/NCBEILQ027S",
        75,
        cadence="quarterly",
    ),
    SeriesSource(
        "GDP",
        "Bruttoinlandsprodukt der USA",
        "FRED",
        "https://fred.stlouisfed.org/series/GDP",
        35,
        cadence="quarterly",
    ),
    SeriesSource(
        "T10Y3M",
        "Zinskurve 10 Jahre minus 3 Monate",
        "FRED",
        "https://fred.stlouisfed.org/series/T10Y3M",
        2,
    ),
    SeriesSource(
        "SHILLER_CAPE",
        "CAPE nach Shiller",
        "Shiller",
        SHILLER_CAPE_URL,
        25,
        cadence="monthly",
    ),
)

SERIES_BY_ID: dict[str, SeriesSource] = {source.id: source for source in SERIES_SOURCES}
SERIES_IDS: tuple[str, ...] = tuple(source.id for source in SERIES_SOURCES)

# D-22: a fetch whose newest observation is older than the release lag plus its
# cadence grace is „stale", never „fresh" (design §8 step 2). The graces are
# sized so every source's legitimate arrears passes (NCBEILQ027S ~166 days).
STALENESS_GRACE_DAYS: dict[str, int] = {
    "daily": 10,
    "monthly": 70,
    "quarterly": 100,
}


def max_age_days(series: SeriesSource) -> int:
    """The D-22 max-age bound: release lag plus the cadence grace."""

    return series.release_lag_days + STALENESS_GRACE_DAYS[series.cadence]


# --- Score bands (design §5) ------------------------------------------------


@dataclass(frozen=True)
class Band:
    """A half-open score band ``[lower, upper)``; ``None`` means unbounded."""

    lower: float | None
    upper: float | None
    score: int


REAL_YIELD_BANDS: tuple[Band, ...] = (
    Band(None, 0.0, 2),
    Band(0.0, 1.0, 1),
    Band(1.0, 2.0, 0),
    Band(2.0, 2.5, -1),
    Band(2.5, None, -2),
)

DOLLAR_BANDS: tuple[Band, ...] = (
    Band(None, 100.0, 2),
    Band(100.0, 110.0, 1),
    Band(110.0, 120.0, 0),
    Band(120.0, 128.0, -1),
    Band(128.0, None, -2),
)

CENTRAL_BANK_BANDS: tuple[Band, ...] = (
    Band(None, -25.0, -2),
    Band(-25.0, 0.0, -1),
    Band(0.0, 40.0, 0),
    Band(40.0, 100.0, 1),
    Band(100.0, None, 2),
)

M2_BANDS: tuple[Band, ...] = (
    Band(None, -2.0, -2),
    Band(-2.0, 0.0, -1),
    Band(0.0, 5.0, 0),
    Band(5.0, 10.0, 1),
    Band(10.0, None, 2),
)

FUNDING_BANDS: tuple[Band, ...] = (
    Band(None, 0.0, 2),
    Band(0.0, 0.005, 1),
    Band(0.005, 0.015, 0),
    Band(0.015, 0.05, -1),
    Band(0.05, None, -2),
)

YIELD_CURVE_BANDS: tuple[Band, ...] = (
    Band(None, -0.75, -2),
    Band(-0.75, -0.25, -1),
    Band(-0.25, 0.25, 0),
    Band(0.25, 1.0, 1),
    Band(1.0, None, 2),
)

PERCENTILE_BANDS: tuple[Band, ...] = (
    Band(None, 30.0, 2),
    Band(30.0, 45.0, 1),
    Band(45.0, 70.0, 0),
    Band(70.0, 88.0, -1),
    Band(88.0, None, -2),
)


@dataclass(frozen=True)
class HalvingBand:
    """A half-open halving-cycle band ``[start_month, end_month)``."""

    start_month: int
    end_month: int
    score: int


HALVING_BANDS: tuple[HalvingBand, ...] = (
    HalvingBand(0, 6, 0),
    HalvingBand(6, 18, 2),
    HalvingBand(18, 30, 1),
    HalvingBand(30, 42, -1),
    HalvingBand(42, 48, 0),
)

HALVING_DATES: tuple[date, ...] = (
    date(2012, 11, 28),
    date(2016, 7, 9),
    date(2020, 5, 11),
    date(2024, 4, 19),
)

HALVING_CYCLE_MONTHS = 48


# --- Trend notch rules (design §5, D-08) ------------------------------------


@dataclass(frozen=True)
class TrendRule:
    """One optional trend step applied after the level score."""

    window_days: int
    threshold: float
    mode: str  # "diff" for percentage points, "percent" for relative change
    unit_de: str


TREND_RULES: dict[str, TrendRule] = {
    "real_yield": TrendRule(90, 0.25, "diff", "Prozentpunkte"),
    "dollar_index": TrendRule(90, 3.0, "percent", "Prozent"),
}


# --- Indicator metadata (design §5, §11) -----------------------------------


@dataclass(frozen=True)
class IndicatorSpec:
    """One displayed indicator and how it is derived from snapshot series."""

    id: str
    asset_id: str
    name_de: str
    kind: str
    series: tuple[str, ...]
    source_name: str
    rationale_de: str
    unit_de: str
    decimals: int
    trend: TrendRule | None = None


INDICATORS: dict[str, IndicatorSpec] = {
    "real_yield": IndicatorSpec(
        id="real_yield",
        asset_id="gold",
        name_de="Realzins",
        kind="level_trend",
        series=("DFII10",),
        source_name="FRED",
        rationale_de="Niedrige Realzinsen senken die Opportunitätskosten von Gold.",
        unit_de="%",
        decimals=2,
        trend=TREND_RULES["real_yield"],
    ),
    "dollar_index": IndicatorSpec(
        id="dollar_index",
        asset_id="gold",
        name_de="Dollar-Index",
        kind="level_trend",
        series=("DTWEXBGS",),
        source_name="FRED",
        rationale_de="Ein starker Dollar belastet Gold, ein schwacher stützt den Preis.",
        unit_de="Indexpunkte",
        decimals=2,
        trend=TREND_RULES["dollar_index"],
    ),
    "central_bank_demand": IndicatorSpec(
        id="central_bank_demand",
        asset_id="gold",
        name_de="Notenbank-Goldnachfrage",
        kind="mean_3m",
        series=("WGC_CB_DEMAND",),
        source_name="World Gold Council",
        rationale_de="Anhaltende Notenbankkäufe stützen den Goldpreis.",
        unit_de="t pro Monat",
        decimals=1,
    ),
    "halving_position": IndicatorSpec(
        id="halving_position",
        asset_id="bitcoin",
        name_de="Halving-Position",
        kind="halving",
        series=(),
        source_name="Bitcoin-Halving-Termine",
        rationale_de="Die Halving-Position ordnet Bitcoin in seinen Vierjahreszyklus ein.",
        unit_de="Monate seit Halving",
        decimals=0,
    ),
    "m2": IndicatorSpec(
        id="m2",
        asset_id="bitcoin",
        name_de="Geldmenge M2",
        kind="m2_yoy",
        series=("M2SL",),
        source_name="FRED",
        rationale_de="Eine wachsende Geldmenge stützt risikoreiche Anlagen.",
        unit_de="% gegenüber Vorjahr",
        decimals=2,
    ),
    "funding_rate": IndicatorSpec(
        id="funding_rate",
        asset_id="bitcoin",
        name_de="Funding-Rate",
        kind="mean_90d",
        series=("BINANCE_FUNDING",),
        source_name="Binance",
        rationale_de="Hohe positive Funding-Sätze zeigen gehebelte Überhitzung.",
        unit_de="% je 8 h",
        decimals=4,
    ),
    "buffett_indicator": IndicatorSpec(
        id="buffett_indicator",
        asset_id="sp500",
        name_de="Buffett-Indikator",
        kind="percentile_ratio",
        series=("NCBEILQ027S", "GDP"),
        source_name="FRED",
        rationale_de=(
            "Eine extreme Marktkapitalisierung im Verhältnis zum BIP spricht für "
            "niedrigere Renditen."
        ),
        unit_de="Perzentil",
        decimals=1,
    ),
    "yield_curve": IndicatorSpec(
        id="yield_curve",
        asset_id="sp500",
        name_de="Zinskurve",
        kind="level",
        series=("T10Y3M",),
        source_name="FRED",
        rationale_de="Eine inverse Zinskurve geht historisch Abschwüngen voraus.",
        unit_de="Prozentpunkte",
        decimals=2,
    ),
    "cape": IndicatorSpec(
        id="cape",
        asset_id="sp500",
        name_de="CAPE",
        kind="percentile_level",
        series=("SHILLER_CAPE",),
        source_name="Shiller",
        rationale_de="Eine hohe Bewertung (CAPE) spricht für niedrigere künftige Renditen.",
        unit_de="Perzentil",
        decimals=1,
    ),
}

INDICATOR_ORDER: tuple[str, ...] = tuple(INDICATORS)


BANDS: dict[str, tuple[Band, ...]] = {
    "real_yield": REAL_YIELD_BANDS,
    "dollar_index": DOLLAR_BANDS,
    "central_bank_demand": CENTRAL_BANK_BANDS,
    "m2": M2_BANDS,
    "funding_rate": FUNDING_BANDS,
    "yield_curve": YIELD_CURVE_BANDS,
    "buffett_indicator": PERCENTILE_BANDS,
    "cape": PERCENTILE_BANDS,
}


def bands_for(indicator_id: str) -> tuple[Band, ...]:
    """Return the current band table for one indicator."""

    return BANDS[indicator_id]


# --- Assets (design §5, §11) ------------------------------------------------


@dataclass(frozen=True)
class AssetSpec:
    id: str
    name_de: str
    indicator_ids: tuple[str, ...]


ASSETS: tuple[AssetSpec, ...] = (
    AssetSpec("gold", "Gold", ("real_yield", "dollar_index", "central_bank_demand")),
    AssetSpec("bitcoin", "Bitcoin", ("halving_position", "m2", "funding_rate")),
    AssetSpec(
        "sp500",
        "S&P 500",
        ("buffett_indicator", "yield_curve", "cape"),
    ),
)

ASSET_BY_ID: dict[str, AssetSpec] = {asset.id: asset for asset in ASSETS}


# --- Combined score to direction and Probability (design §6) ----------------


@dataclass(frozen=True)
class HorizonSpec:
    id: str
    label_de: str


HORIZONS: tuple[HorizonSpec, ...] = (
    HorizonSpec("1m", "1 Monat"),
    HorizonSpec("12m", "12 Monate"),
)

HORIZON_BY_ID: dict[str, HorizonSpec] = {horizon.id: horizon for horizon in HORIZONS}

PROBABILITY_MIN = 5
PROBABILITY_MAX = 95
MIN_BAND_SAMPLE_SIZE = 20
COMBINED_SCORE_DECIMALS = 2

# D-27: the two-sided 95 % normal quantile for the Wilson score interval, and
# D-26's CAGR day count (the Gregorian mean year). The bounds use this z raw
# (never the A-3 5–95 % clamp, which applies to the displayed point only).
WILSON_Z = 1.959963984540054
CAGR_DAYS_PER_YEAR = 365.25


# D-24: the fixed weight each indicator carries in its Asset's Combined score.
# Equal thirds are the recorded A-4 default until the first fit is published;
# each Asset's three weights sum to 1.0.
INDICATOR_WEIGHTS: dict[str, float] = {indicator_id: 1.0 / 3.0 for indicator_id in INDICATOR_ORDER}


# D-25: the six half-open Combined-score bands, three tiers per side. A band
# owns its left edge and excludes its right edge (design §5); S = 0 is
# selected as „ausgewogen" before banding and never enters a band.
COMBINED_SCORE_BANDS: tuple[Band, ...] = (
    Band(None, -1.5, -3),
    Band(-1.5, -0.5, -2),
    Band(-0.5, 0.0, -1),
    Band(0.0, 0.5, 1),
    Band(0.5, 1.5, 2),
    Band(1.5, None, 3),
)


# --- Methodik context helpers (rendered from this module, D-06) -------------


def threshold_tables() -> tuple[dict[str, object], ...]:
    """Return the §5 threshold tables exactly as the Methodik page renders them."""

    tables: list[dict[str, object]] = []
    for indicator_id in INDICATOR_ORDER:
        spec = INDICATORS[indicator_id]
        if indicator_id not in BANDS:
            continue
        tables.append(
            {
                "id": indicator_id,
                "name_de": spec.name_de,
                "unit_de": spec.unit_de,
                "bands": bands_for(indicator_id),
            }
        )
    return tuple(tables)


def release_lag_rows() -> tuple[SeriesSource, ...]:
    """Every snapshot series with its release lag, for the Methodik table."""

    return SERIES_SOURCES


def sources() -> tuple[SeriesSource, ...]:
    """Every external source with its URL, for the Methodik Quellen section."""

    return SERIES_SOURCES


# --- Fetch layer I (ticket #4; design §3, D-02, D-05, D-11) -----------------


FRED_API_BASE = "https://api.stlouisfed.org/fred/series/observations"
FRED_API_KEY_ENV = "FRED_API_KEY"
FRED_SERIES_IDS: tuple[str, ...] = tuple(
    series.id for series in SERIES_SOURCES if series.source == "FRED"
)

COINGECKO_SPOT_URL = "https://api.coingecko.com/api/v3/simple/price?ids=bitcoin&vs_currencies=usd"
SNAPSHOT_META_FILE = "meta.json"
FETCH_TIMEOUT_SECONDS = 30.0

# --- Price ladder (design §3 row P, D-21 v2) --------------------------------
# The direct v8 chart endpoint is the primary rung: pinned epoch spans plus a
# browser User-Agent (the urllib default is verified-blocked with HTTP 429), and
# a density guard so a silently downsampled or truncated payload fails the rung
# honestly instead of poisoning the Backtest. Never ``range=max``.
YAHOO_CHART_BASE = "https://query1.finance.yahoo.com/v8/finance/chart"
YAHOO_CHART_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
YAHOO_CHART_MIN_BARS_PER_YEAR = 200
YAHOO_CHART_FIRST_BAR_TOLERANCE_DAYS = 45
STOOQ_CSV_URL = "https://stooq.com/q/d/l/"
STOOQ_API_KEY_ENV = "STOOQ_API_KEY"
PRICE_SOURCE_CHART = "Yahoo Finance (Chart API)"
PRICE_SOURCE_STOOQ = "Stooq"
PRICE_SOURCE_YFINANCE = "yfinance"
SNAPSHOT_SOURCE = "Committed snapshot"


@dataclass(frozen=True)
class PriceSource:
    """One outcome/backtest price history (design §3 row P, A-5).

    ``id`` is the snapshot series id the Backtest reads (``PRICE_GOLD`` etc.);
    ``ticker`` is the Yahoo Finance symbol the chart/yfinance rungs request;
    ``chart_period1`` pins the chart API's epoch span start; ``stooq_symbol`` is
    the fallback rung's symbol.
    """

    id: str
    ticker: str
    name_de: str
    url: str
    release_lag_days: int
    chart_period1: date
    stooq_symbol: str


PRICE_SERIES: tuple[PriceSource, ...] = (
    PriceSource(
        "PRICE_GOLD",
        "GC=F",
        "Goldpreis (Futures)",
        "https://finance.yahoo.com/quote/GC%3DF",
        2,
        date(2000, 8, 30),
        "xauusd",
    ),
    PriceSource(
        "PRICE_BITCOIN",
        "BTC-USD",
        "Bitcoin-Preis",
        "https://finance.yahoo.com/quote/BTC-USD",
        2,
        date(2014, 9, 17),
        "btcusd",
    ),
    PriceSource(
        "PRICE_SP500",
        "^GSPC",
        "S&P 500 Index",
        "https://finance.yahoo.com/quote/%5EGSPC",
        2,
        date(1981, 1, 1),
        "^spx",
    ),
)

PRICE_BY_TICKER: dict[str, PriceSource] = {price.ticker: price for price in PRICE_SERIES}
PRICE_BY_ID: dict[str, PriceSource] = {price.id: price for price in PRICE_SERIES}
PRICE_RELEASE_LAG_DAYS = 2


def buffett_ratio(numerator_millions_usd: float, denominator_billions_usd: float) -> float:
    """Harmonize ``NCBEILQ027S`` (millions) over ``GDP`` (billions) into percent.

    ``500_000`` million USD over ``25_000`` billion USD is 2.0 (200 %), so
    forgetting either the million/billion conversion or the ×100 fails the
    published units (design §3 row 7, D-03).
    """

    if denominator_billions_usd == 0:
        raise ValueError("GDP denominator must not be zero")
    return numerator_millions_usd / 1000.0 / denominator_billions_usd * 100.0


# --- Backtest constants (ticket #3; design §3 row P, §7) --------------------
# Reuses ticket #4's PRICE_SERIES as the single source for the outcome price
# histories and adds their ids to the snapshot series so ``load_snapshot``
# reads them. Never redefine a price source here.

OUTCOME_PRICES: dict[str, PriceSource] = {
    "gold": PRICE_BY_TICKER["GC=F"],
    "bitcoin": PRICE_BY_TICKER["BTC-USD"],
    "sp500": PRICE_BY_TICKER["^GSPC"],
}

HORIZON_DAYS: dict[str, int] = {"1m": 30, "12m": 365}

SERIES_SOURCES = SERIES_SOURCES + tuple(
    SeriesSource(
        price.id,
        price.name_de,
        PRICE_SOURCE_CHART,
        price.url,
        price.release_lag_days,
    )
    for price in PRICE_SERIES
)
SERIES_BY_ID = {source.id: source for source in SERIES_SOURCES}
SERIES_IDS = tuple(source.id for source in SERIES_SOURCES)


# --- Fetch layer II (ticket #5; design §3, §5, D-17, D-20) -------------------
# The WGC workbook URL is a constant with its landing page beside it (D-17);
# a moved or login-gated URL degrades through the FR-008 ladder. Binance asks
# one page of 8-hourly funding rates covering the 90-day mean window.

WGC_LANDING_PAGE_URL = "https://www.gold.org/goldhub/data/gold-reserves-by-country"
WGC_CHANGES_XLSX_URL = (
    "https://www.gold.org/download/file/7741/Changes_latest_as_of_Nov2026_IFS.xlsx"
)

BINANCE_FUNDING_BASE = "https://fapi.binance.com/fapi/v1/fundingRate"
BINANCE_FUNDING_SYMBOL = "BTCUSDT"
BINANCE_FUNDING_LIMIT = 1000
BINANCE_FUNDING_WINDOW_DAYS = 90


def halving_cycle_month(as_of: date) -> int | None:
    """Months since the last halving constant, wrapped at 48 (design §5).

    ``None`` before the first halving constant: design §5 states no month for
    dates the published windows never reach. The projected next halving is the
    last constant + 48 months, so ``m = 48`` wraps into the next cycle's zero.
    """

    previous = [halving for halving in HALVING_DATES if halving <= as_of]
    if not previous:
        return None
    start = max(previous)
    months = (as_of.year - start.year) * 12 + (as_of.month - start.month)
    if as_of.day < start.day:
        months -= 1
    return months % HALVING_CYCLE_MONTHS


def halving_score(month: int) -> int | None:
    """Score one halving-cycle month against the §5 half-open bands."""

    for band in HALVING_BANDS:
        if band.start_month <= month < band.end_month:
            return band.score
    return None
