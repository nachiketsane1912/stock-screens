"""Loading and reshaping for Raw data.xlsx.

No Streamlit UI logic here (aside from the @st.cache_data decorator on load_raw) —
this module is about getting the raw workbook into clean, usable pandas structures.
"""

import os
import re
from functools import reduce

import numpy as np
import pandas as pd
import streamlit as st
from scipy.optimize import minimize

RAW_FILE = "Raw data.xlsx"
UNIVERSE_CACHE_FILE = "universe_cache.csv"

WIDE_SHEETS = ("Quarter", "IS", "BS")
COL_RE = re.compile(r"^([A-Za-z]+)-(.+)$")
YEAR_RE = re.compile(r"(\d{2})$")
INTERIM_PERIOD_RE = re.compile(r"H[12]$")

# Net Profit ("Net") is reported in crores; NOS (BS) is an absolute share
# count. 1 crore = 1e7, so this converts crores to rupees for EPS.
CRORE = 10_000_000

# The screens on the Screens page (Moats tab and Nalanda's F tab): each entry is
# one screen. "row" is the underlying IS row the screen reads (several screens
# can share a row, e.g. ROCE's Median and 10Y variants); "direction" controls
# both the industry-percentile pick (75th for higher-is-better, 25th for
# lower-is-better) and the pass/fail comparison (> vs <); "consistency" is
# "all_years" (every one of the last 10 years must clear the bar) or "median"
# (the median of the last 10 years must clear it); "group" is which tab it's on.
MOAT_METRIC_CONFIG = {
    "OPM": {"row": "OPM", "label": "Operating Margin", "default": 40.0, "direction": "higher", "percentile": 0.75, "consistency": "all_years", "group": "moats"},
    "NPM": {"row": "NPM", "label": "Net Margin", "default": 20.0, "direction": "higher", "percentile": 0.75, "consistency": "all_years", "group": "moats"},
    "LowDebt": {"row": "LowDebt", "label": "Interest / Operating Profit", "default": 15.0, "direction": "lower", "percentile": 0.25, "consistency": "all_years", "group": "moats"},
    "LowCapex": {"row": "LowCapex", "label": "Capex / Revenue", "default": 10.0, "direction": "lower", "percentile": 0.25, "consistency": "all_years", "group": "moats"},
    "CapexNI": {"row": "CapexNI", "label": "Capex / Net Income", "default": 25.0, "direction": "lower", "percentile": 0.25, "consistency": "all_years", "group": "moats"},
    "LiabEquity": {"row": "LiabEquity", "label": "Liabilities / Equity", "default": 80.0, "direction": "lower", "percentile": 0.25, "consistency": "all_years", "group": "moats"},
    "ROE": {"row": "ROE", "label": "Net Income / Equity (ROE)", "default": 15.0, "direction": "higher", "percentile": 0.75, "consistency": "all_years", "group": "moats"},
    "ROCEMedian": {"row": "ROCE", "label": "ROCE (Median)", "default": 20.0, "direction": "higher", "percentile": 0.75, "consistency": "median", "group": "nalanda"},
    "ROCEAllYears": {"row": "ROCE", "label": "ROCE (10Y)", "default": 20.0, "direction": "higher", "percentile": 0.75, "consistency": "all_years", "group": "nalanda"},
    "NalandaFMedian": {"row": "ROCEExCash", "label": "Nalanda's F (Median)", "default": 20.0, "direction": "higher", "percentile": 0.75, "consistency": "median", "group": "nalanda"},
    "NalandaFAllYears": {"row": "ROCEExCash", "label": "Nalanda's F (10Y)", "default": 20.0, "direction": "higher", "percentile": 0.75, "consistency": "all_years", "group": "nalanda"},
}


@st.cache_data
def load_raw(path: str = RAW_FILE) -> dict[str, pd.DataFrame]:
    """Read every sheet from the workbook into a dict of DataFrames.

    Raises a RuntimeError with a friendly message if the file is missing or
    locked (e.g. still open in Excel), instead of letting the raw
    PermissionError/FileNotFoundError surface.
    """
    try:
        sheets = pd.read_excel(path, sheet_name=None)
    except PermissionError as exc:
        raise RuntimeError(
            f"Can't read '{path}' — it looks like it's open in Excel. "
            "Close it there and reload this page."
        ) from exc
    except FileNotFoundError as exc:
        raise RuntimeError(f"Can't find '{path}'. Check the file is in this folder.") from exc

    for name, df in sheets.items():
        sheets[name] = df.replace("NA", pd.NA)

    return sheets


def parse_metric_periods(columns) -> dict[str, list[tuple[str, str]]]:
    """Group data column names (all but the leading Symbol column) by metric.

    Returns {metric: [(period, original_column_name), ...]} preserving the
    order periods appear in the sheet (which is most-recent-first).
    """
    blocks: dict[str, list[tuple[str, str]]] = {}
    for col in columns:
        m = COL_RE.match(str(col))
        if not m:
            continue
        metric, period = m.group(1), m.group(2)
        blocks.setdefault(metric, []).append((period, col))
    return blocks


def annual_period_labels(sheets: dict[str, pd.DataFrame], years: int = 10) -> list[str]:
    """Real fiscal-year labels ('FY26', 'FY25', ...) for the `years` most
    recent annual periods, most-recent-first. Derived once from the `IS`
    sheet's own Rev-* column headers (parse_metric_periods groups the whole
    sheet's columns, not one company's row) rather than per company, since
    every company's Y1..Y10 line up to the same real FY across the universe
    (confirmed: IS's Rev-* and BS's Borr-* periods are identical). Returns
    fewer than `years` entries only if the sheet itself has less than
    `years` years of data.
    """
    periods = parse_metric_periods(sheets["IS"].columns[1:]).get("Rev", [])
    return [f"FY{period}" for period, _ in periods[:years]]


def company_metric_table(df: pd.DataFrame, symbol: str) -> pd.DataFrame:
    """Pivot one wide sheet (Quarter/IS/BS) for a single symbol into a
    metric-by-period table (rows = metric, columns = period, most-recent
    period first).
    """
    row = df.loc[df["Symbol"] == symbol]
    if row.empty:
        return pd.DataFrame()
    row = row.iloc[0]

    blocks = parse_metric_periods(df.columns[1:])

    # Union of periods across metrics, in first-seen (chronological, newest-first) order.
    period_order: list[str] = []
    for periods in blocks.values():
        for period, _ in periods:
            if period not in period_order:
                period_order.append(period)

    table = pd.DataFrame(index=list(blocks.keys()), columns=period_order, dtype=object)
    for metric, periods in blocks.items():
        for period, col in periods:
            table.loc[metric, period] = row[col]

    return table


def _year_of(period: str) -> str:
    """Fiscal year suffix of a period label ('26' for IS/BS, 'Q127' for Quarter)."""
    m = YEAR_RE.search(period)
    return m.group(1) if m else period


def _shares_by_year(bs_df: pd.DataFrame, symbol: str) -> dict[str, float]:
    """Map fiscal year -> NOS (number of shares) for one symbol, from the BS sheet."""
    row = bs_df.loc[bs_df["Symbol"] == symbol]
    if row.empty:
        return {}
    row = row.iloc[0]
    return {
        col.split("-", 1)[1]: row[col]
        for col in bs_df.columns
        if col.startswith("NOS-") and pd.notna(row[col])
    }


def _shares_for_period(shares_by_year: dict[str, float], period: str) -> float:
    """NOS for a period's fiscal year, falling back to the nearest year with data
    (BS's most recent NOS lags the latest quarter/year in Quarter/IS).
    """
    year = _year_of(period)
    if year in shares_by_year:
        return shares_by_year[year]
    if not shares_by_year:
        return float("nan")
    earlier = [y for y in shares_by_year if y <= year]
    closest = max(earlier) if earlier else min(shares_by_year)
    return shares_by_year[closest]


def _numeric_row(table: pd.DataFrame, name: str) -> pd.Series:
    """Numeric version of one row of a metric table, or all-NA if the metric is absent."""
    if name not in table.index:
        return pd.Series(float("nan"), index=table.columns, dtype="float64")
    return pd.to_numeric(table.loc[name], errors="coerce")


def _annual_flow_cols(columns) -> list:
    """BS columns with any interim half-year column removed (a period label
    ending in H1/H2, e.g. "27H1" — a company's half-year result pasted in
    ahead of the full fiscal year closing). A point-in-time balance (Cash,
    NOS, NB, Borr, ...) treats that column as a perfectly legitimate "latest
    balance" and uses the unfiltered column list; a flow total for the
    period (CFO, CFI, CFF) for half a year is not a smaller version of a
    full year's, so those reads use this filtered list instead and fall back
    to the last complete annual column until the real one replaces the
    interim column.
    """
    return [c for c in columns if not INTERIM_PERIOD_RE.search(str(c))]


def add_derived_metrics(table: pd.DataFrame, shares_by_year: dict[str, float]) -> pd.DataFrame:
    """Add OP, OPM, PBIT, PBT, NPM and EPS rows to an IS/Quarter metric table.

    OP = Rev - Exp
    PBIT = OP + OI - Dep   (Int is treated as a financing cost, added back for PBIT)
    PBT = PBIT - Int
    EPS = Net (in crores, converted to rupees) / NOS for that period's fiscal year
    """
    if table.empty:
        return table

    rev, exp, oi, interest, dep, net = (
        _numeric_row(table, "Rev"), _numeric_row(table, "Exp"), _numeric_row(table, "OI"),
        _numeric_row(table, "Int"), _numeric_row(table, "Dep"), _numeric_row(table, "Net"),
    )

    op = rev - exp
    pbit = op + oi - dep
    pbt = pbit - interest
    opm = (op / rev * 100).replace([float("inf"), float("-inf")], float("nan")).round(2)
    npm = (net / rev * 100).replace([float("inf"), float("-inf")], float("nan")).round(2)

    shares = pd.Series(
        [_shares_for_period(shares_by_year, period) for period in table.columns],
        index=table.columns,
        dtype="float64",
    )
    eps = (net * CRORE / shares).replace([float("inf"), float("-inf")], float("nan")).round(2)

    table.loc["OP"] = op
    table.loc["OPM"] = opm
    table.loc["PBIT"] = pbit
    table.loc["PBT"] = pbt
    table.loc["NPM"] = npm
    table.loc["EPS"] = eps

    return table


def add_ttm_column(is_table: pd.DataFrame, quarterly_table: pd.DataFrame) -> pd.DataFrame:
    """Insert a TTM (trailing twelve months) column into an IS metric table, built
    from the 4 most-recent quarters of `quarterly_table` (already run through
    add_derived_metrics, most-recent quarter first).

    Flow metrics are summed over the 4 quarters; OPM/NPM are recomputed from the
    summed OP/Net over summed Rev (not averaged); EPS is the sum of the 4
    quarterly EPS values. `Div` has no quarterly source and is left blank.
    """
    if is_table.empty or quarterly_table.shape[1] < 4:
        return is_table

    last4 = quarterly_table.iloc[:, :4]
    flow_metrics = ("Rev", "Exp", "OI", "Int", "Dep", "Net", "OP", "PBIT", "PBT")

    ttm = {
        metric: pd.to_numeric(last4.loc[metric], errors="coerce").sum(min_count=4)
        for metric in flow_metrics
        if metric in last4.index
    }

    def safe_margin(numerator, denominator):
        if pd.isna(numerator) or pd.isna(denominator) or denominator == 0:
            return float("nan")
        return round(numerator / denominator * 100, 2)

    ttm["OPM"] = safe_margin(ttm.get("OP"), ttm.get("Rev"))
    ttm["NPM"] = safe_margin(ttm.get("Net"), ttm.get("Rev"))

    if "EPS" in last4.index:
        eps_ttm = pd.to_numeric(last4.loc["EPS"], errors="coerce").sum(min_count=4)
        ttm["EPS"] = round(eps_ttm, 2) if pd.notna(eps_ttm) else float("nan")

    is_table.insert(0, "TTM", pd.Series(ttm, index=is_table.index, dtype="float64"))
    return is_table


def _safe_divide(numerator: pd.Series, denominator: pd.Series) -> pd.Series:
    """Elementwise numerator/denominator, NaN where the denominator is NaN or 0.

    Negative denominators pass through unchanged — unlike CAGR's root operation,
    a plain ratio with a negative denominator is still mathematically meaningful.
    """
    result = numerator / denominator
    return result.mask(denominator.isna() | (denominator == 0))


def add_ssgr(is_table: pd.DataFrame, bs_table: pd.DataFrame) -> pd.DataFrame:
    """Add NFAT, DPR, DepNFA and SSGR rows to an IS metric table (annual only —
    Div, needed for DPR, has no quarterly source).

    NFAT = Rev / NFA                    (NFA = NB, Net Block, from BS)
    DPR = Div / Net * 100
    DepNFA = Dep / NFA * 100
    SSGR = (NFAT * (Net/Rev) * (1 - DPR/100) - DepNFA/100) * 100
    """
    if is_table.empty or bs_table.empty:
        return is_table

    rev = _numeric_row(is_table, "Rev")
    net = _numeric_row(is_table, "Net")
    div = _numeric_row(is_table, "Div")
    dep = _numeric_row(is_table, "Dep")
    nfa = _numeric_row(bs_table, "NB").reindex(is_table.columns)

    nfat = _safe_divide(rev, nfa)
    npm_frac = _safe_divide(net, rev)
    dpr_frac = _safe_divide(div, net)
    dep_nfa_frac = _safe_divide(dep, nfa)

    ssgr = (nfat * npm_frac * (1 - dpr_frac) - dep_nfa_frac) * 100

    is_table.loc["NFAT"] = nfat.round(2)
    is_table.loc["DPR"] = (dpr_frac * 100).round(2)
    is_table.loc["DepNFA"] = (dep_nfa_frac * 100).round(2)
    is_table.loc["SSGR"] = ssgr.round(2)

    return is_table


def add_capex_and_ratios(is_table: pd.DataFrame, bs_table: pd.DataFrame) -> pd.DataFrame:
    """Add NetWorth, Capex, LowCapex, LowDebt, CapexNI, LiabEquity, ROE,
    DebtEquity, TotalLiabExEquity, TaxPayoutRatio and InterestCoverage rows to
    an IS metric table (annual only, like add_ssgr).

    NetWorth = Eq + Res (Equity Capital + Reserves — the standard "Equity" in
               Debt/Equity and ROE ratios)
    Capex = Δ(NB + WIP) + Dep   (indirect approximation: capex sits in WIP before
            being capitalized into Net Block; NaN for the oldest available year,
            which has no earlier year to diff against)
    LowCapex = Capex / Rev * 100
    LowDebt = Int / OP * 100    (needs no BS data — Int and OP are already on IS)
    CapexNI = Capex / Net * 100
    LiabEquity = (Borr + OL) / NetWorth * 100
    ROE = Net / NetWorth * 100
    DebtEquity = Borr / NetWorth * 100   (borrowings only, unlike LiabEquity's
        Borr + OL — this is the textbook "Debt/Equity", used by the Vijay Malik screen)
    TotalLiabExEquity = Borr + OL   (the same quantity as LiabEquity's numerator,
        exposed directly — used as part of Enterprise Value in the Magic Formula screen)
    TaxPayoutRatio = (PBT - Net) / PBT * 100   (the workbook has no Tax line;
        PBT - Net *is* tax paid — this is Vijay Malik's own published "tax
        payout ratio", checked against the ~20-35% normal corporate-tax band)
    InterestCoverage = PBIT / Int   (PBIT is EBIT under a different name —
        see add_roce — making this the textbook interest-coverage ratio)
    """
    if is_table.empty or bs_table.empty:
        return is_table

    rev = _numeric_row(is_table, "Rev")
    net = _numeric_row(is_table, "Net")
    interest = _numeric_row(is_table, "Int")
    op = _numeric_row(is_table, "OP")
    pbt = _numeric_row(is_table, "PBT")
    pbit = _numeric_row(is_table, "PBIT")

    nb_wip = _numeric_row(bs_table, "NB") + _numeric_row(bs_table, "WIP")
    prior_nb_wip = nb_wip.shift(-1)  # BS columns are most-recent-first; shift(-1) pulls in the prior year
    dep_bs = _numeric_row(is_table, "Dep").reindex(bs_table.columns)
    capex = ((nb_wip - prior_nb_wip) + dep_bs).reindex(is_table.columns)

    net_worth = (_numeric_row(bs_table, "Eq") + _numeric_row(bs_table, "Res")).reindex(is_table.columns)
    borr = _numeric_row(bs_table, "Borr").reindex(is_table.columns)
    borr_ol = (_numeric_row(bs_table, "Borr") + _numeric_row(bs_table, "OL")).reindex(is_table.columns)

    is_table.loc["NetWorth"] = net_worth.round(2)
    is_table.loc["Capex"] = capex.round(2)
    is_table.loc["LowCapex"] = (_safe_divide(capex, rev) * 100).round(2)
    is_table.loc["LowDebt"] = (_safe_divide(interest, op) * 100).round(2)
    is_table.loc["CapexNI"] = (_safe_divide(capex, net) * 100).round(2)
    is_table.loc["LiabEquity"] = (_safe_divide(borr_ol, net_worth) * 100).round(2)
    is_table.loc["ROE"] = (_safe_divide(net, net_worth) * 100).round(2)
    is_table.loc["DebtEquity"] = (_safe_divide(borr, net_worth) * 100).round(2)
    is_table.loc["TotalLiabExEquity"] = borr_ol.round(2)
    is_table.loc["TaxPayoutRatio"] = (_safe_divide(pbt - net, pbt) * 100).round(2)
    is_table.loc["InterestCoverage"] = _safe_divide(pbit, interest).round(2)

    return is_table


def add_roce(is_table: pd.DataFrame, bs_table: pd.DataFrame) -> pd.DataFrame:
    """Add WC, CapitalEmployed, ROCE, CapitalEmployedExCash, ROCEExCash, NCAV,
    NCAVCashInvRec, MagicROC, MagicROCExCash and CurrentRatio rows to an IS
    table (annual only).

    WC = OA - OL   (the workbook has no granular Current Assets/Liabilities
         split, so this reuses the same OA/OL aggregates as add_bs_totals/
         add_capex_and_ratios)
    CapitalEmployed = NB + WIP + Invest + WC
    ROCE = PBIT / CapitalEmployed * 100   (PBIT is EBIT under a different name)
    CapitalEmployedExCash = CapitalEmployed - Cash - Invest   ("Nalanda's F"
        basis — excludes cash and investments, both treated as non-operating
        surplus, from capital employed)
    ROCEExCash = PBIT / CapitalEmployedExCash * 100
    NCAV = WC - Borr   (Net Current Asset Value, Benjamin Graham's "net-net"
        basis: Current Assets - Total Liabilities excluding equity, i.e.
        OA - (Borr + OL); since WC is already OA - OL, this is just WC - Borr)
    NCAVCashInvRec = (Cash + Inv + Rec) - (Borr + OL)   (a more conservative
        net-net basis: only cash, inventory and receivables count as "current
        assets", not all of OA's other current-asset odds and ends)
    MagicROC = PBIT / (NB + WC) * 100   (Joel Greenblatt's "Magic Formula"
        Return on Capital — a different, smaller capital base than ROCE's,
        with no WIP/Invest term at all)
    MagicROCExCash = PBIT / (NB + WC - Cash) * 100   (excludes only Cash —
        Invest was never part of this capital base to begin with, unlike
        ROCEExCash's CapitalEmployed, so there's nothing else to exclude)
    CurrentRatio = OA / OL   (reuses the same OA-as-Current-Assets,
        OL-as-Current-Liabilities proxy already established for WC/NCAV)
    """
    if is_table.empty or bs_table.empty:
        return is_table

    pbit = _numeric_row(is_table, "PBIT")

    oa = _numeric_row(bs_table, "OA").reindex(is_table.columns)
    ol = _numeric_row(bs_table, "OL").reindex(is_table.columns)
    nb = _numeric_row(bs_table, "NB").reindex(is_table.columns)
    wip = _numeric_row(bs_table, "WIP").reindex(is_table.columns)
    invest = _numeric_row(bs_table, "Invest").reindex(is_table.columns)
    cash = _numeric_row(bs_table, "Cash").reindex(is_table.columns)
    borr = _numeric_row(bs_table, "Borr").reindex(is_table.columns)
    inv = _numeric_row(bs_table, "Inv").reindex(is_table.columns)
    rec = _numeric_row(bs_table, "Rec").reindex(is_table.columns)

    wc = oa - ol
    capital_employed = nb + wip + invest + wc
    capital_employed_ex_cash = capital_employed - cash - invest

    is_table.loc["WC"] = wc.round(2)
    is_table.loc["CapitalEmployed"] = capital_employed.round(2)
    is_table.loc["ROCE"] = (_safe_divide(pbit, capital_employed) * 100).round(2)
    is_table.loc["CapitalEmployedExCash"] = capital_employed_ex_cash.round(2)
    is_table.loc["ROCEExCash"] = (_safe_divide(pbit, capital_employed_ex_cash) * 100).round(2)
    is_table.loc["NCAV"] = (wc - borr).round(2)
    is_table.loc["NCAVCashInvRec"] = ((cash + inv + rec) - (borr + ol)).round(2)
    is_table.loc["MagicROC"] = (_safe_divide(pbit, nb + wc) * 100).round(2)
    is_table.loc["MagicROCExCash"] = (_safe_divide(pbit, nb + wc - cash) * 100).round(2)
    is_table.loc["CurrentRatio"] = _safe_divide(oa, ol).round(2)

    return is_table


def add_rev_growth(is_table: pd.DataFrame) -> pd.DataFrame:
    """Add a RevGrowth row (year-over-year revenue growth, %) to an IS table.

    RevGrowth = (Rev - prior year's Rev) / prior year's Rev * 100, via
    .shift(-1) on IS's most-recent-first columns (same technique as Capex's
    year-over-year diff). NaN for the oldest available year (no earlier year
    to diff against) and for TTM (which isn't a fiscal year).
    """
    if is_table.empty:
        return is_table

    rev = _numeric_row(is_table, "Rev")
    prior_rev = rev.shift(-1)
    is_table.loc["RevGrowth"] = (_safe_divide(rev - prior_rev, prior_rev) * 100).round(2)

    return is_table


# Extra IS rows the CCP screen needs cached, beyond whatever MOAT_METRIC_CONFIG
# already requires (ROCE/ROCEExCash are already covered via the Nalanda's F entries).
CCP_EXTRA_CACHE_ROWS = {"RevGrowth"}

# Raw (non-ratio) IS rows cached as "{row} Y1..Y10 (Cr)" for the bottom-up
# macro rollup (Macro page) — summed across the whole universe per year, not
# averaged per company like the MOAT_METRIC_CONFIG "(%)" rows above. `Int` is
# not listed here since it's already cached in this shape for the Vantage
# screen; the bottom-up rollup reuses that column as-is.
BOTTOM_UP_IS_ROWS = ["Rev", "Exp", "OP", "Dep", "PBT", "Net", "Capex"]

# Raw BS rows cached as "{row} Y1..Y10 (Cr)" for the bottom-up macro rollup —
# Borr for the Borr-vs-NB leverage chart, NB (Net Block / Net Fixed Assets)
# as the other half of that comparison.
BOTTOM_UP_BS_ROWS = ["Borr", "NB"]

# Curated {label: row} set of already-cached quality metrics, shared by the
# Screens page's Insights tab (Quality vs Valuation scatter) and the
# Industries page (Industry spread) — both let the user pick which metric to
# look at from the same options, so the choices and labels stay in sync
# between the two pages rather than drifting apart as separate literals.
QUALITY_METRIC_OPTIONS = {
    "ROCE": "ROCE",
    "Nalanda's F (ROCE ex-cash)": "ROCEExCash",
    "ROE": "ROE",
    "Operating Margin": "OPM",
    "Net Margin": "NPM",
}


def _cagr_pct(latest: float, base: float, years: float) -> float:
    """Annualized % growth from `base` to `latest` over `years`.

    NaN if either endpoint is missing or non-positive (a root of a non-positive
    base/latest is undefined), or if `years` isn't positive.
    """
    if pd.isna(latest) or pd.isna(base) or latest <= 0 or base <= 0 or years <= 0:
        return float("nan")
    return round(((latest / base) ** (1 / years) - 1) * 100, 2)


def cagr_series(latest: pd.Series, base: pd.Series, years: float) -> pd.Series:
    """Elementwise _cagr_pct over two aligned Series — the vectorized form
    used by screens (like Underestimated) that need a CAGR% column across
    the whole universe rather than one row of a single company's table.
    """
    return pd.Series(
        [_cagr_pct(l, b, years) for l, b in zip(latest, base)], index=latest.index, dtype="float64"
    )


def build_cagr_table(
    table: pd.DataFrame, metrics: list[str], windows: tuple[int, ...], periods_per_year: int, unit_suffix: str
) -> pd.DataFrame:
    """CAGR% of each metric in `metrics` over each window in `windows` (counted in
    columns of `table`, most-recent first). `periods_per_year` annualizes the
    window (1 for annual tables, 4 for quarterly). Column labels are e.g. "3Y"/"3Q".
    """
    columns = [f"{w}{unit_suffix}" for w in windows]
    result = pd.DataFrame(index=metrics, columns=columns, dtype="float64")
    if table.empty:
        return result

    for metric in metrics:
        series = _numeric_row(table, metric)
        latest = series.iloc[0] if len(series) else float("nan")
        for w, col in zip(windows, columns):
            base = series.iloc[w] if len(series) > w else float("nan")
            result.loc[metric, col] = _cagr_pct(latest, base, w / periods_per_year)

    return result


def build_trend_frame(table: pd.DataFrame, rows: list[str]) -> pd.DataFrame:
    """Transpose selected rows of an annual metric table (IS/BS) into a
    chronological (oldest-first) period x metric frame, suitable for a line
    chart. Drops the TTM column (not a fiscal year) if present; a row not in
    `table` comes back as an all-NaN column rather than raising.
    """
    annual_cols = [c for c in table.columns if c != "TTM"]
    chronological = list(reversed(annual_cols))
    data = {row: _numeric_row(table, row).reindex(chronological) for row in rows}
    return pd.DataFrame(data, index=chronological)


def add_bs_totals(table: pd.DataFrame) -> pd.DataFrame:
    """Add TL (Total Liabilities), TA (Total Assets) and NCF (Net Cash Flow) rows.

    TL = Eq + Res + Borr + OL
    TA = NB + WIP + Invest + OA   (Rec/Inv/Cash are informational sub-breakdowns
                                    already folded into OA, not separately additive)
    NCF = CFO + CFI + CFF
    """
    if table.empty:
        return table

    table.loc["TL"] = (
        _numeric_row(table, "Eq") + _numeric_row(table, "Res")
        + _numeric_row(table, "Borr") + _numeric_row(table, "OL")
    )
    table.loc["TA"] = (
        _numeric_row(table, "NB") + _numeric_row(table, "WIP")
        + _numeric_row(table, "Invest") + _numeric_row(table, "OA")
    )
    table.loc["NCF"] = (
        _numeric_row(table, "CFO") + _numeric_row(table, "CFI") + _numeric_row(table, "CFF")
    )

    return table


def get_company_view(symbol: str, sheets: dict[str, pd.DataFrame]) -> dict:
    """Assemble everything about one company: industry + quarterly/IS/BS tables."""
    industry_row = sheets["Industry"].loc[sheets["Industry"]["Symbol"] == symbol]
    industry = industry_row["Industry"].iloc[0] if not industry_row.empty else "Unknown"
    basic_industry = industry_row["Basic Industry"].iloc[0] if not industry_row.empty else "Unknown"
    sector = industry_row["Sector"].iloc[0] if not industry_row.empty else "Unknown"
    macro_sector = industry_row["Macro-economic Sector"].iloc[0] if not industry_row.empty else "Unknown"

    shares_by_year = _shares_by_year(sheets["BS"], symbol)

    quarterly = add_derived_metrics(company_metric_table(sheets["Quarter"], symbol), shares_by_year)
    income_statement = add_ttm_column(
        add_derived_metrics(company_metric_table(sheets["IS"], symbol), shares_by_year),
        quarterly,
    )
    balance_sheet = add_bs_totals(company_metric_table(sheets["BS"], symbol))
    income_statement = add_ssgr(income_statement, balance_sheet)
    income_statement = add_capex_and_ratios(income_statement, balance_sheet)
    income_statement = add_roce(income_statement, balance_sheet)
    income_statement = add_rev_growth(income_statement)

    windows = (1, 3, 5, 10)
    annual_cagr = pd.concat([
        build_cagr_table(income_statement, ["Rev", "Exp", "OP", "PBIT", "PBT", "Net"], windows, 1, "Y"),
        build_cagr_table(balance_sheet, ["NB", "Borr"], windows, 1, "Y"),
    ])
    quarterly_cagr = build_cagr_table(quarterly, ["Rev"], windows, 4, "Q")

    annual_cols = [c for c in income_statement.columns if c != "TTM"]
    latest_ssgr = income_statement.loc["SSGR", annual_cols[0]] if annual_cols else float("nan")
    rev_cagr_10y = annual_cagr.loc["Rev", "10Y"] if "Rev" in annual_cagr.index else float("nan")
    passes = (
        bool(latest_ssgr > rev_cagr_10y)
        if pd.notna(latest_ssgr) and pd.notna(rev_cagr_10y)
        else None
    )

    market = _company_market_data(symbol, sheets)

    return {
        "industry": industry,
        "basic_industry": basic_industry,
        "sector": sector,
        "macro_sector": macro_sector,
        "quarterly": quarterly,
        "income_statement": income_statement,
        "balance_sheet": balance_sheet,
        "cagr": annual_cagr,
        "quarterly_cagr": quarterly_cagr,
        "ssgr_screen": {
            "latest_year": annual_cols[0] if annual_cols else None,
            "ssgr_pct": latest_ssgr,
            "rev_cagr_10y_pct": rev_cagr_10y,
            "passes": passes,
        },
        "market": market,
    }


def _company_market_data(symbol: str, sheets: dict[str, pd.DataFrame]) -> dict:
    """Price, P/E and Market Cap for one company, read directly from the
    optional `Market` sheet's `CMP`/`PE`/`Market cap (INR Cr)` columns (a data
    vendor export, not derived by this app — it already knows actual current
    shares outstanding and reported EPS, which we can't reproduce as
    accurately from the annual workbook alone). Kept separate from the
    once-a-year fundamentals cadence — see `merge_market_data()` for the
    universe-wide equivalent of this same lookup.
    """
    price = pe = market_cap_cr = float("nan")
    market_sheet = sheets.get("Market")
    if market_sheet is not None:
        match = market_sheet.loc[market_sheet["Symbol"] == symbol]
        if not match.empty:
            row = match.iloc[0]
            price = pd.to_numeric(row.get("CMP"), errors="coerce")
            pe = pd.to_numeric(row.get("PE"), errors="coerce")
            market_cap_cr = pd.to_numeric(row.get("Market cap (INR Cr)"), errors="coerce")

    return {"price": price, "pe": pe, "market_cap_cr": market_cap_cr}


def build_universe_cache(
    sheets: dict[str, pd.DataFrame], progress_callback=None
) -> pd.DataFrame:
    """Run get_company_view for every symbol in Industry and collect the fields
    needed by every Screens-page screen, so they all share one expensive pass.

    `progress_callback(done, total)`, if given, is called periodically (every
    ~25 companies, not every one) so a UI layer can show progress during the
    ~1-minute run this takes across the full universe. Returns one row per
    symbol: Symbol, Industry, SSGR (%), Rev 10Y CAGR (%), SSGR Passes, and for
    every underlying IS row referenced by MOAT_METRIC_CONFIG ("row", not the
    config key — several screens can share one row, e.g. ROCE's Median and 10Y
    variants), "{row} Y1 (%)" .. "{row} Y10 (%)" — that row's value for the 10
    most recent completed fiscal years (Y1 = latest completed FY), NaN where
    fewer than 10 years exist. Also includes single-scalar columns for the
    Vijay Malik screen (`Net 10Y CAGR (%)`, `DebtEquity Latest (%)`, `CFO
    Latest (Cr)`), the Net-Net screen (`NCAV Latest (Cr)`, `NCAVCashInvRec
    Latest (Cr)` — the two asset bases), the Vantage screen (`Cash Latest
    (Cr)`, plus `Int Y1 (Cr)`..`Int Y10 (Cr)` and `CFO Y1 (Cr)`..`CFO Y10
    (Cr)` — a 10-year raw series, not a precomputed average, since Vantage's
    year-weighting is user-adjustable and must be recomputable instantly on
    every rerun), the Magic Formula screen (`PBIT Latest (Cr)`,
    `TotalLiabExEquity Latest (Cr)`, `MagicROC Latest (%)`, `MagicROCExCash
    Latest (%)`), and the Vijay Malik Pro screen (`TaxPayoutRatio Latest (%)`,
    `InterestCoverage Latest (x)`, `CurrentRatio Latest (x)`) — all are the
    latest completed fiscal year's value or a raw 10-year series, not a fixed
    consistency bar, since these screens check a balance-sheet snapshot or a
    configurable weighted average/ranking.
    Price/P·E/Market Cap are *not* here — `merge_market_data()` reads those
    straight from the `Market` sheet on every page load instead, since Price
    changes far more often than fundamentals do.
    Also includes raw (non-ratio) `Y1..Y10 (Cr)` series for `BOTTOM_UP_IS_ROWS`
    (Rev, Exp, OP, OI, Dep, PBT, Net) plus `Borr Y1..Y10 (Cr)` (a BS row) — for
    the Macro page's bottom-up universe rollup, which sums these across every
    company per year rather than reading one company's own value.
    For the Underestimated screen: `Rev/Net/Exp TTM (Cr)` (free — `TTM` is
    already a column on `income_statement` via `add_ttm_column`, just never
    read into the cache before), `Rev/Net Prior TTM (Cr)` (the 4 quarters
    before the TTM window, summed the same `sum(min_count=4)` way — NaN if
    the company has fewer than 8 quarterly columns), `NetWorth Y1 (Cr)` /
    `NetWorth Y8 (Cr)` (the row `add_capex_and_ratios` already computes,
    narrowly cached at just the two years this screen's fresh-equity gate
    needs) and `OI Y1 (Cr)` (the raw sheet row, latest year only).
    """
    rows_needed = {config["row"] for config in MOAT_METRIC_CONFIG.values()} | CCP_EXTRA_CACHE_ROWS
    symbols = sheets["Industry"]["Symbol"].dropna().unique()
    total = len(symbols)
    rows = []
    for i, symbol in enumerate(symbols):
        view = get_company_view(symbol, sheets)
        screen = view["ssgr_screen"]
        income_statement = view["income_statement"]
        balance_sheet = view["balance_sheet"]
        quarterly = view["quarterly"]
        annual_cols = [c for c in income_statement.columns if c != "TTM"]
        annual_bs_cols = list(balance_sheet.columns)
        annual_bs_flow_cols = _annual_flow_cols(annual_bs_cols)

        row = {
            "Symbol": symbol,
            "Industry": view["industry"],
            "Basic Industry": view["basic_industry"],
            "Sector": view["sector"],
            "Macro-economic Sector": view["macro_sector"],
            "SSGR (%)": screen["ssgr_pct"],
            "Rev 10Y CAGR (%)": screen["rev_cagr_10y_pct"],
            "SSGR Passes": screen["passes"],
            "Net 10Y CAGR (%)": view["cagr"].loc["Net", "10Y"] if "Net" in view["cagr"].index else float("nan"),
            "DebtEquity Latest (%)": income_statement.loc["DebtEquity", annual_cols[0]]
            if "DebtEquity" in income_statement.index and annual_cols else float("nan"),
            "CFO Latest (Cr)": balance_sheet.loc["CFO", annual_bs_flow_cols[0]]
            if "CFO" in balance_sheet.index and annual_bs_flow_cols else float("nan"),
            "NCAV Latest (Cr)": income_statement.loc["NCAV", annual_cols[0]]
            if "NCAV" in income_statement.index and annual_cols else float("nan"),
            "NCAVCashInvRec Latest (Cr)": income_statement.loc["NCAVCashInvRec", annual_cols[0]]
            if "NCAVCashInvRec" in income_statement.index and annual_cols else float("nan"),
            "Cash Latest (Cr)": balance_sheet.loc["Cash", annual_bs_cols[0]]
            if "Cash" in balance_sheet.index and annual_bs_cols else float("nan"),
            "PBIT Latest (Cr)": income_statement.loc["PBIT", annual_cols[0]]
            if "PBIT" in income_statement.index and annual_cols else float("nan"),
            "TotalLiabExEquity Latest (Cr)": income_statement.loc["TotalLiabExEquity", annual_cols[0]]
            if "TotalLiabExEquity" in income_statement.index and annual_cols else float("nan"),
            "MagicROC Latest (%)": income_statement.loc["MagicROC", annual_cols[0]]
            if "MagicROC" in income_statement.index and annual_cols else float("nan"),
            "MagicROCExCash Latest (%)": income_statement.loc["MagicROCExCash", annual_cols[0]]
            if "MagicROCExCash" in income_statement.index and annual_cols else float("nan"),
            "TaxPayoutRatio Latest (%)": income_statement.loc["TaxPayoutRatio", annual_cols[0]]
            if "TaxPayoutRatio" in income_statement.index and annual_cols else float("nan"),
            "InterestCoverage Latest (x)": income_statement.loc["InterestCoverage", annual_cols[0]]
            if "InterestCoverage" in income_statement.index and annual_cols else float("nan"),
            "CurrentRatio Latest (x)": income_statement.loc["CurrentRatio", annual_cols[0]]
            if "CurrentRatio" in income_statement.index and annual_cols else float("nan"),
            "Rev TTM (Cr)": income_statement.loc["Rev", "TTM"]
            if "Rev" in income_statement.index and "TTM" in income_statement.columns else float("nan"),
            "Net TTM (Cr)": income_statement.loc["Net", "TTM"]
            if "Net" in income_statement.index and "TTM" in income_statement.columns else float("nan"),
            "Exp TTM (Cr)": income_statement.loc["Exp", "TTM"]
            if "Exp" in income_statement.index and "TTM" in income_statement.columns else float("nan"),
            "NetWorth Y1 (Cr)": income_statement.loc["NetWorth", annual_cols[0]]
            if "NetWorth" in income_statement.index and annual_cols else float("nan"),
            "NetWorth Y8 (Cr)": income_statement.loc["NetWorth", annual_cols[7]]
            if "NetWorth" in income_statement.index and len(annual_cols) > 7 else float("nan"),
            "OI Y1 (Cr)": income_statement.loc["OI", annual_cols[0]]
            if "OI" in income_statement.index and annual_cols else float("nan"),
        }

        # The TTM window itself (quarterly.iloc[:, :4]) is already computed by
        # add_ttm_column; the 4 quarters before it have no existing computation
        # anywhere, so this mirrors that same sum(min_count=4) pattern one
        # window further back. Fewer than 8 quarterly columns means .iloc[:, 4:8]
        # comes back with fewer than 4 columns, so sum(min_count=4) is NaN —
        # no explicit length guard needed.
        prior4 = quarterly.iloc[:, 4:8]
        row["Rev Prior TTM (Cr)"] = (
            pd.to_numeric(prior4.loc["Rev"], errors="coerce").sum(min_count=4)
            if "Rev" in prior4.index else float("nan")
        )
        row["Net Prior TTM (Cr)"] = (
            pd.to_numeric(prior4.loc["Net"], errors="coerce").sum(min_count=4)
            if "Net" in prior4.index else float("nan")
        )
        for is_row in rows_needed:
            row_values = _numeric_row(income_statement, is_row)
            for y in range(10):
                row[f"{is_row} Y{y + 1} (%)"] = row_values[annual_cols[y]] if y < len(annual_cols) else float("nan")

        int_values = _numeric_row(income_statement, "Int")
        cfo_values = _numeric_row(balance_sheet, "CFO")
        for y in range(10):
            row[f"Int Y{y + 1} (Cr)"] = int_values[annual_cols[y]] if y < len(annual_cols) else float("nan")
            row[f"CFO Y{y + 1} (Cr)"] = (
                cfo_values[annual_bs_flow_cols[y]] if y < len(annual_bs_flow_cols) else float("nan")
            )

        bottom_up_is_values = {r: _numeric_row(income_statement, r) for r in BOTTOM_UP_IS_ROWS}
        bottom_up_bs_values = {r: _numeric_row(balance_sheet, r) for r in BOTTOM_UP_BS_ROWS}
        for y in range(10):
            for r in BOTTOM_UP_IS_ROWS:
                row[f"{r} Y{y + 1} (Cr)"] = (
                    bottom_up_is_values[r][annual_cols[y]] if y < len(annual_cols) else float("nan")
                )
            for r in BOTTOM_UP_BS_ROWS:
                row[f"{r} Y{y + 1} (Cr)"] = (
                    bottom_up_bs_values[r][annual_bs_cols[y]] if y < len(annual_bs_cols) else float("nan")
                )
        rows.append(row)

        if progress_callback and (i % 25 == 0 or i == total - 1):
            progress_callback(i + 1, total)
    return pd.DataFrame(rows)


def merge_market_data(universe: pd.DataFrame, sheets: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Join the optional `Market` sheet's Price/P·E/Market Cap onto `universe`
    by Symbol. Reads `CMP`/`PE`/`Market cap (INR Cr)` directly (a data
    vendor's own export — it already knows real current shares outstanding
    and reported EPS, which this app can't reproduce as accurately from the
    annual workbook alone) rather than deriving them from fundamentals.
    Deliberately uncached and cheap (a plain merge, not the 53s per-company
    loop) so callers can run it on every page load and always see today's
    Price, independent of the once-a-year `universe_cache.csv` cadence.
    """
    result = universe.copy()

    market_sheet = sheets.get("Market")
    if market_sheet is None:
        result["Price"] = float("nan")
        result["Market Cap (Cr)"] = float("nan")
        result["PE"] = float("nan")
        return result

    market_cols = market_sheet[["Symbol", "CMP", "PE", "Market cap (INR Cr)"]].rename(
        columns={"CMP": "Price", "Market cap (INR Cr)": "Market Cap (Cr)"}
    )
    result = result.merge(market_cols, on="Symbol", how="left")
    result["Price"] = pd.to_numeric(result["Price"], errors="coerce")
    result["PE"] = pd.to_numeric(result["PE"], errors="coerce")
    market_cap = pd.to_numeric(result["Market Cap (Cr)"], errors="coerce")
    # A listed operating company can never have zero market cap — a 0 here is a
    # vendor data-export artifact (seen in practice for a handful of symbols,
    # including at least one large-cap), not a real value. Treat as missing,
    # same as the elsewhere-established "non-positive isn't meaningful" pattern
    # (e.g. _cagr_pct's non-positive endpoints).
    result["Market Cap (Cr)"] = market_cap.mask(market_cap <= 0)

    return result


PORTFOLIO_VIEW_COLUMNS = [
    "Symbol", "Industry", "Quantity", "Invested", "CMP", "PE", "Current Value",
    "Gain/Loss", "Gain (%)", "Weight (%)",
]


def portfolio_view(sheets: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """One row per holding from the optional `Portfolio` sheet (Symbol,
    Quantity, Invested, CMP), joined with Industry and the optional `Market`
    sheet's PE, and extended with computed columns:

    Current Value = Quantity * CMP
    Gain/Loss = Current Value - Invested
    Gain (%) = Gain/Loss / Invested * 100
    Weight (%) = Current Value as a % of the whole portfolio's Current Value

    Returns an empty DataFrame (with PORTFOLIO_VIEW_COLUMNS) if there's no
    `Portfolio` sheet, so callers can check `.empty` rather than handle a
    missing key. Deliberately uncached, like merge_market_data — a portfolio
    is small (dozens to low hundreds of holdings), so recomputing on every
    page load is cheap and always reflects the workbook's current numbers.
    """
    portfolio_sheet = sheets.get("Portfolio")
    if portfolio_sheet is None or portfolio_sheet.empty:
        return pd.DataFrame(columns=PORTFOLIO_VIEW_COLUMNS)

    result = portfolio_sheet[["Symbol", "Quantity", "Invested", "CMP"]].copy()
    result["Quantity"] = pd.to_numeric(result["Quantity"], errors="coerce")
    result["Invested"] = pd.to_numeric(result["Invested"], errors="coerce")
    result["CMP"] = pd.to_numeric(result["CMP"], errors="coerce")

    result["Current Value"] = (result["Quantity"] * result["CMP"]).round(2)
    result["Gain/Loss"] = (result["Current Value"] - result["Invested"]).round(2)
    result["Gain (%)"] = (_safe_divide(result["Gain/Loss"], result["Invested"]) * 100).round(2)

    total_value = result["Current Value"].sum()
    if pd.notna(total_value) and total_value != 0:
        result["Weight (%)"] = (result["Current Value"] / total_value * 100).round(2)
    else:
        result["Weight (%)"] = float("nan")

    result = result.merge(sheets["Industry"][["Symbol", "Industry"]], on="Symbol", how="left")
    result["Industry"] = result["Industry"].fillna("Unknown")

    market_sheet = sheets.get("Market")
    if market_sheet is not None:
        pe_col = market_sheet[["Symbol", "PE"]].copy()
        pe_col["PE"] = pd.to_numeric(pe_col["PE"], errors="coerce")
        result = result.merge(pe_col, on="Symbol", how="left")
    else:
        result["PE"] = float("nan")

    return result[PORTFOLIO_VIEW_COLUMNS]


def portfolio_weighted_pe(holdings: pd.DataFrame) -> float:
    """Overall portfolio PE: a simple weighted average of each holding's PE,
    weighted by its Current Value. Holdings with no usable PE (missing, or
    <= 0) or no positive Current Value are excluded, and the weights of the
    remaining holdings are renormalized over just that subset — a missing
    Market-sheet row for one holding shouldn't null out the whole portfolio's
    headline number, unlike the "any missing input -> NA" convention used by
    the universe screens (e.g. metric_moat_passes).
    """
    usable = holdings.dropna(subset=["PE", "Current Value"])
    usable = usable[(usable["PE"] > 0) & (usable["Current Value"] > 0)]

    total_value = usable["Current Value"].sum()
    if usable.empty or total_value == 0:
        return float("nan")

    return float((usable["Current Value"] * usable["PE"]).sum() / total_value)


PORTFOLIO_INDUSTRY_COLUMNS = ["Industry", "Holdings", "Current Value", "Weight (%)", "Gain (%)"]


def portfolio_industry_exposure(holdings: pd.DataFrame) -> pd.DataFrame:
    """One row per Industry across the portfolio: number of holdings, summed
    Current Value, that Industry's share of the portfolio's total Current Value
    (`Weight (%)`), and its combined `Gain (%)` (summed Gain/Loss over summed
    Invested — not an average of each holding's own Gain (%)). Sorted by
    Current Value descending. Empty (with PORTFOLIO_INDUSTRY_COLUMNS) if
    `holdings` is empty.
    """
    if holdings.empty:
        return pd.DataFrame(columns=PORTFOLIO_INDUSTRY_COLUMNS)

    grouped = holdings.groupby("Industry", as_index=False).agg(
        Holdings=("Symbol", "count"),
        **{
            "Current Value": ("Current Value", "sum"),
            "Invested": ("Invested", "sum"),
            "Gain/Loss": ("Gain/Loss", "sum"),
        },
    )

    total_value = grouped["Current Value"].sum()
    if pd.notna(total_value) and total_value != 0:
        grouped["Weight (%)"] = (grouped["Current Value"] / total_value * 100).round(2)
    else:
        grouped["Weight (%)"] = float("nan")
    grouped["Gain (%)"] = (_safe_divide(grouped["Gain/Loss"], grouped["Invested"]) * 100).round(2)

    grouped = grouped.sort_values("Current Value", ascending=False).reset_index(drop=True)
    return grouped[PORTFOLIO_INDUSTRY_COLUMNS]


PORTFOLIO_FUNDAMENTAL_METRICS = [
    ("Returns", "Nalanda's F (ROCE ex-cash)", "ROCEExCash Y1 (%)"),
    ("Returns", "ROCE", "ROCE Y1 (%)"),
    ("Returns", "ROE", "ROE Y1 (%)"),
    ("Margins", "OPM", "OPM Y1 (%)"),
    ("Margins", "NPM", "NPM Y1 (%)"),
    ("Growth", "Revenue 10Y CAGR", "Rev 10Y CAGR (%)"),
    ("Growth", "Net Profit 10Y CAGR", "Net 10Y CAGR (%)"),
    ("Growth", "SSGR", "SSGR (%)"),
    ("Balance sheet", "Debt/Equity", "DebtEquity Latest (%)"),
    ("Balance sheet", "Interest Coverage", "InterestCoverage Latest (x)"),
    ("Balance sheet", "Current Ratio", "CurrentRatio Latest (x)"),
]

PORTFOLIO_FUNDAMENTALS_COLUMNS = ["Group", "Metric", "Median", "Weighted Avg", "Coverage"]


def portfolio_fundamentals(holdings: pd.DataFrame, universe: pd.DataFrame) -> pd.DataFrame:
    """Aggregate each `PORTFOLIO_FUNDAMENTAL_METRICS` entry across the
    portfolio's holdings: the plain median and the Current Value-weighted
    average of that metric's latest-year value, plus a `Coverage` string
    ("7 of 9 holdings") showing how many holdings had a usable value.

    Per metric, holdings with a missing value (including a symbol absent from
    `universe`) or a non-positive Current Value are excluded, and weights are
    renormalized over the remaining subset — same convention as
    portfolio_weighted_pe, so one missing company doesn't null the whole row.
    """
    columns = [col for _, _, col in PORTFOLIO_FUNDAMENTAL_METRICS if col in universe.columns]
    merged = holdings[["Symbol", "Current Value"]].merge(
        universe[["Symbol", *columns]], on="Symbol", how="left"
    )
    merged["Current Value"] = pd.to_numeric(merged["Current Value"], errors="coerce")

    rows = []
    for group, label, col in PORTFOLIO_FUNDAMENTAL_METRICS:
        values = pd.to_numeric(merged[col], errors="coerce") if col in merged.columns else pd.Series(
            float("nan"), index=merged.index
        )
        usable = pd.DataFrame({"value": values, "weight": merged["Current Value"]}).dropna()
        usable = usable[usable["weight"] > 0]

        if usable.empty:
            median = weighted = float("nan")
        else:
            median = float(usable["value"].median())
            weighted = float((usable["value"] * usable["weight"]).sum() / usable["weight"].sum())

        rows.append({
            "Group": group,
            "Metric": label,
            "Median": median,
            "Weighted Avg": weighted,
            "Coverage": f"{len(usable)} of {len(holdings)} holdings",
        })

    return pd.DataFrame(rows, columns=PORTFOLIO_FUNDAMENTALS_COLUMNS)


def portfolio_metric_trend(holdings: pd.DataFrame, universe: pd.DataFrame, row: str, years: int = 10) -> pd.Series:
    """Current Value-weighted average of `"{row} Y1 (%)"`..`"{row}
    Y{years} (%)"` across portfolio holdings, one value per year — the
    historical counterpart to `portfolio_fundamentals()`'s latest-year-only
    rollup, so a holding's own trend (not just its latest snapshot) is
    visible at the portfolio level. Per year, holdings missing a value
    (including a symbol absent from `universe`) or with non-positive Current
    Value are excluded and weights renormalized over the remaining subset —
    same convention as `portfolio_fundamentals`/`portfolio_weighted_pe`.
    Returns a Series indexed `"Y1"`..`"Y{years}"` (`Y1` = latest).
    """
    year_cols = [f"{row} Y{y} (%)" for y in range(1, years + 1)]
    merged = holdings[["Symbol", "Current Value"]].merge(universe[["Symbol", *year_cols]], on="Symbol", how="left")
    merged["Current Value"] = pd.to_numeric(merged["Current Value"], errors="coerce")

    result = {}
    for y, col in enumerate(year_cols, start=1):
        values = pd.to_numeric(merged[col], errors="coerce")
        usable = pd.DataFrame({"value": values, "weight": merged["Current Value"]}).dropna()
        usable = usable[usable["weight"] > 0]
        result[f"Y{y}"] = (
            float((usable["value"] * usable["weight"]).sum() / usable["weight"].sum())
            if not usable.empty
            else float("nan")
        )

    return pd.Series(result)


def industry_metric_thresholds(
    universe: pd.DataFrame,
    row: str,
    percentile: float,
    min_companies: int = 5,
    fallback: float = 0.0,
    consistency: str = "all_years",
    group_col: str = "Industry",
) -> pd.Series:
    """Per-row (aligned to `universe.index`) threshold: the `percentile`th
    percentile of `row`'s value among companies sharing that row's
    `group_col` (defaults to the "Industry" classification level; pass e.g.
    "Basic Industry" for a tighter peer group), or `fallback` when that group
    has fewer than `min_companies` companies with a usable value. The basis
    is `row`'s latest-year value ("{row} Y1 (%)") for `consistency="all_years"`,
    or each company's median across `Y1`..`Y10` for `consistency="median"` —
    matching whichever window `metric_moat_passes` screens on, so the
    industry bar reflects the same lens.
    """
    if consistency == "median":
        cols = [f"{row} Y{y} (%)" for y in range(1, 11)]
        basis = universe[cols].median(axis=1)
    else:
        basis = universe[f"{row} Y1 (%)"]
    grouped = basis.groupby(universe[group_col])
    counts = grouped.transform("count")
    thresholds = grouped.transform(lambda s: s.quantile(percentile))
    return thresholds.where(counts >= min_companies, fallback)


def industry_scalar_thresholds(
    universe: pd.DataFrame,
    column: str,
    percentile: float,
    min_companies: int = 5,
    fallback: float = 0.0,
    group_col: str = "Industry",
) -> pd.Series:
    """Per-company (aligned to universe.index) threshold: the `percentile`th
    percentile of `column`'s value among companies sharing that row's
    `group_col` (defaults to "Industry"; pass e.g. "Basic Industry" for a
    tighter peer group), or `fallback` when that group has fewer than
    `min_companies` companies with a usable value. The scalar-column
    counterpart of industry_metric_thresholds — for an already-computed
    single value per company (e.g. a 10Y CAGR) rather than a Y1..Y10
    consistency history, so there's no "median" vs "all_years" basis to
    choose between.
    """
    values = pd.to_numeric(universe[column], errors="coerce")
    grouped = values.groupby(universe[group_col])
    counts = grouped.transform("count")
    thresholds = grouped.transform(lambda s: s.quantile(percentile))
    return thresholds.where(counts >= min_companies, fallback)


def industry_metric_heatmap_frame(
    universe: pd.DataFrame, metrics: list[tuple[str, str, str]], min_companies: int = 5, group_col: str = "Industry"
) -> pd.DataFrame:
    """Industry x metric frame for a heatmap: for each `(row, label,
    direction)` in `metrics`, the group's median of that row's latest-year
    value (`"{row} Y1 (%)"` if that column family exists, else `row` read
    directly — so an already-scalar column like `"SSGR (%)"` works too,
    passed as `row` itself). Grouped by `group_col` (defaults to "Industry";
    pass e.g. "Basic Industry" or "Sector" for a different classification
    level — the output column is always labeled "Industry" regardless, so
    callers/chart helpers never need to know which level was used). Groups
    with fewer than `min_companies` usable values are dropped, same
    reliability bar as `industry_metric_thresholds`.

    Each metric's values are then min-max normalized to 0-1 *within that
    metric's own column*, flipped for `direction="lower"` so `1.0` always
    means "best in class" regardless of the metric's natural direction —
    letting one sequential color scale span the whole grid meaningfully
    despite the metrics having different units/scales.

    Returns a long-format frame: Industry, Metric, Value (the real median,
    for a tooltip), Normalized (for color) — ready for `render_heatmap_chart`.
    """
    groups = universe[group_col].rename("Industry")
    rows = []
    for row, label, direction in metrics:
        y1_col = f"{row} Y1 (%)"
        col = y1_col if y1_col in universe.columns else row
        values = pd.to_numeric(universe[col], errors="coerce")
        grouped = values.groupby(groups)
        counts = grouped.transform("count")
        medians = grouped.transform("median")

        usable = pd.DataFrame({"Industry": groups, "Median": medians, "Count": counts})
        usable = usable[usable["Count"] >= min_companies].drop_duplicates("Industry")
        if usable.empty:
            continue

        lo, hi = usable["Median"].min(), usable["Median"].max()
        span = hi - lo
        if span == 0:
            normalized = pd.Series(0.5, index=usable.index)
        else:
            normalized = (usable["Median"] - lo) / span
            if direction == "lower":
                normalized = 1 - normalized

        for industry, value, norm in zip(usable["Industry"], usable["Median"], normalized):
            rows.append({"Industry": industry, "Metric": label, "Value": round(float(value), 2), "Normalized": float(norm)})

    return pd.DataFrame(rows, columns=["Industry", "Metric", "Value", "Normalized"])


def industry_metric_spread_frame(
    universe: pd.DataFrame, row: str, min_companies: int = 5, group_col: str = "Industry"
) -> pd.DataFrame:
    """Symbol/Industry/Value for every company with a usable `"{row} Y1 (%)"`
    value, restricted to groups (by `group_col`, defaults to "Industry") with
    at least `min_companies` such companies (same reliability bar as
    `industry_metric_thresholds`/`industry_metric_heatmap_frame` — a single
    company can't look like "divergence"). The output column is always
    labeled "Industry" regardless of `group_col`. Raw, one row per company
    (not pre-aggregated into quartiles) — ready for a box plot, whose
    composite mark computes its own median/IQR/whiskers from these per-row
    values grouped by Industry.
    """
    col = f"{row} Y1 (%)"
    frame = pd.DataFrame(
        {
            "Symbol": universe["Symbol"],
            "Industry": universe[group_col],
            "Value": pd.to_numeric(universe[col], errors="coerce"),
        }
    ).dropna(subset=["Value"])

    counts = frame.groupby("Industry")["Value"].transform("count")
    return frame[counts >= min_companies].reset_index(drop=True)


def _pooled_median(universe: pd.DataFrame, industries: pd.Series, columns: list[str], min_companies: int) -> pd.Series:
    """Median of every (company, column) value in `columns`, pooled together
    and grouped by `industries` — e.g. every company's RevGrowth Y1/Y2/Y3
    treated as one combined sample per industry, not three separate medians.
    `NaN` for an industry with fewer than `min_companies` *distinct companies*
    contributing a usable value anywhere in the window (not fewer than
    `min_companies` pooled values — pooling 3 years can manufacture enough
    raw values from just 1-2 companies to clear a value-count bar, which lets
    a couple of outlier-prone companies in a thin industry dominate the
    median; counting distinct companies matches the reliability bar used
    everywhere else in this module, e.g. industry_metric_thresholds).
    """
    pooled = pd.concat(
        [
            pd.DataFrame({"Industry": industries, "Symbol": universe["Symbol"], "Value": pd.to_numeric(universe[col], errors="coerce")})
            for col in columns
        ],
        ignore_index=True,
    ).dropna(subset=["Value"])
    counts = pooled.groupby("Industry")["Symbol"].nunique()
    medians = pooled.groupby("Industry")["Value"].median()
    return medians.where(counts >= min_companies)


def industry_overview(universe: pd.DataFrame, min_companies: int = 5, group_col: str = "Industry") -> pd.DataFrame:
    """One row per group (by `group_col`, defaults to "Industry" — pass e.g.
    "Basic Industry", "Sector" or "Macro-economic Sector" for a different
    classification level; the output column is always labeled "Industry"
    regardless), treating the group itself (not any one company) as the unit
    of analysis: relative size, growth momentum, and competitive intensity.
    Requires `universe` already merged with Market Cap/PE (`merge_market_data`).

    - `Companies`: every company in that Industry, regardless of data
      completeness (how fragmented the universe itself is).
    - `Market Cap (Cr)` / `Market Cap Share (%)`: relative size — the
      industry's share of total universe Market Cap (sums to 100 across the
      table). `sum(min_count=1)` so an industry with no Market Cap data at
      all comes back `NaN`, not a misleading `0`.
    - `HHI`: Herfindahl-Hirschman Index of *within-industry* market-cap
      concentration (each company's share of its own industry's Market Cap,
      squared, summed; 0-10,000 scale — one dominant player pushes this
      toward 10,000, many similarly-sized players toward 0). The chosen proxy
      for competitive intensity: independent of margins, so paired with
      `Median OPM (%)` below it's a genuinely separate lens from the
      Insights tab's margin-dispersion views, not a repeat of them.
    - `Median OPM (%)` / `Median Rev Growth (%)`: latest-year margin level and
      YoY revenue growth, industry-wide.
    - `Growth Δ (pp)`: momentum — pooled median of `RevGrowth Y1-Y3 (%)`
      (recent) minus pooled median of `RevGrowth Y4-Y6 (%)` (prior); positive
      means accelerating, negative means decelerating. `NaN` when either
      window is underpopulated (e.g. a recently-listed company can't have a
      prior-window figure at all) via `_pooled_median`'s own `min_companies`
      bar.
    - `Median PE`: non-positive PE masked first, same convention as
      `relative_valuation_passes`.
    """
    industries = universe[group_col]
    mcap = pd.to_numeric(universe["Market Cap (Cr)"], errors="coerce")

    companies = industries.value_counts()
    market_cap = mcap.groupby(industries).sum(min_count=1)
    total_market_cap = market_cap.sum(min_count=1)
    market_cap_share = (market_cap / total_market_cap * 100).round(2)

    industry_total = mcap.groupby(industries).transform(lambda s: s.sum(min_count=1))
    share_of_industry = mcap / industry_total * 100
    hhi = (share_of_industry**2).groupby(industries).sum(min_count=1).round(1)

    opm = pd.to_numeric(universe["OPM Y1 (%)"], errors="coerce")
    median_opm = opm.groupby(industries).median().round(2)

    rev_growth = pd.to_numeric(universe["RevGrowth Y1 (%)"], errors="coerce")
    median_rev_growth = rev_growth.groupby(industries).median().round(2)

    recent = _pooled_median(universe, industries, [f"RevGrowth Y{y} (%)" for y in (1, 2, 3)], min_companies)
    prior = _pooled_median(universe, industries, [f"RevGrowth Y{y} (%)" for y in (4, 5, 6)], min_companies)
    growth_delta = (recent - prior).round(2)

    pe = pd.to_numeric(universe["PE"], errors="coerce")
    pe = pe.where(pe > 0)
    median_pe = pe.groupby(industries).median().round(2)

    overview = pd.DataFrame(
        {
            "Companies": companies,
            "Market Cap (Cr)": market_cap,
            "Market Cap Share (%)": market_cap_share,
            "HHI": hhi,
            "Median OPM (%)": median_opm,
            "Median Rev Growth (%)": median_rev_growth,
            "Growth Δ (pp)": growth_delta,
            "Median PE": median_pe,
        }
    )
    return overview.rename_axis("Industry").reset_index()


def industry_revenue_concentration_trend(
    universe: pd.DataFrame, group_col: str, group_value: str, years: int = 10
) -> pd.Series:
    """10-year trend of revenue-share HHI for one specific group (e.g. one
    Basic Industry) — the Industries page scorecard's HHI is market-cap-based
    but only ever a current snapshot (the `Market` sheet has no history), so
    this is the closest available proxy for "how has concentration evolved":
    each year, every company's share of *that year's* group-wide revenue,
    squared and summed, 0-10,000 scale (same formula/scale as the snapshot
    HHI, just revenue- instead of market-cap-based, and one value per year
    instead of one value today).

    `sum(min_count=1)` for both the yearly total and the squared-share sum —
    same "NaN, not a misleading 0, when nobody in the group has data that
    year" guard `industry_overview`'s own HHI column already uses. Returns a
    `Y1`..`Y{years}` Series (Y1 = latest), same convention as every other
    cached trend (`portfolio_metric_trend`, `aggregate_universe_by_year`) —
    callers reverse it to chronological order before charting.
    """
    subset = universe[universe[group_col] == group_value]
    result = {}
    for y in range(1, years + 1):
        rev = pd.to_numeric(subset[f"Rev Y{y} (Cr)"], errors="coerce")
        total = rev.sum(min_count=1)
        if pd.isna(total) or total == 0:
            result[f"Y{y}"] = float("nan")
            continue
        shares = rev / total * 100
        result[f"Y{y}"] = round(float((shares**2).sum(min_count=1)), 1)
    return pd.Series(result)


def company_market_share_trend(
    universe: pd.DataFrame, group_col: str, group_value: str, years: int = 10
) -> pd.DataFrame:
    """Long-format `Symbol`/`Year`/`Share (%)` for every company in one
    specific group (e.g. one Basic Industry) across up to `years` fiscal
    years — the same per-year "company revenue / group-wide revenue that
    year" computation `industry_revenue_concentration_trend` already does
    internally, except that function only keeps the squared-sum HHI; this
    keeps each company's own share, raw (not pre-aggregated), for a
    per-company trend chart to plot directly.
    """
    subset = universe[universe[group_col] == group_value]
    rows = []
    for y in range(1, years + 1):
        rev = pd.to_numeric(subset[f"Rev Y{y} (Cr)"], errors="coerce")
        total = rev.sum(min_count=1)
        if pd.isna(total) or total == 0:
            continue
        share = rev / total * 100
        for symbol, value in zip(subset["Symbol"], share):
            if pd.notna(value):
                rows.append({"Symbol": symbol, "Year": f"Y{y}", "Share (%)": round(float(value), 2)})
    return pd.DataFrame(rows, columns=["Symbol", "Year", "Share (%)"])


def company_market_share_summary(
    universe: pd.DataFrame, group_col: str = "Basic Industry", min_companies: int = 5
) -> pd.DataFrame:
    """One row per company (whose `group_col` group has at least
    `min_companies` peers — others are dropped entirely, same "don't show an
    unreliable row" convention as the Magic Formula/CCP ranking tables, not
    shown with `NaN`): `Symbol`, `group_col`, `Current Share (%)` (its
    revenue as a % of its group's total revenue, latest year), and
    `Share Δ (pp)` — the median of its own share across `Y1`-`Y3` minus the
    median across `Y4`-`Y6`, the per-company analog of `industry_overview`'s
    pooled `Growth Δ` (same recent-vs-prior-3-years momentum window), just
    computed per company instead of pooled across a whole group.

    Fully vectorized across the whole universe in one pass (`groupby(...).
    transform(...)` per year, not a per-group Python loop) — same style as
    `industry_overview`'s own `HHI` column. Default `group_col="Basic
    Industry"` is the point of this function (the tightest, truest peer
    group), kept as a parameter only for testing/flexibility, same
    convention as every other `group_col` parameter in this module.
    """
    groups = universe[group_col]
    group_sizes = groups.map(groups.value_counts())

    shares = {}
    for y in range(1, 7):
        rev = pd.to_numeric(universe[f"Rev Y{y} (Cr)"], errors="coerce")
        total = rev.groupby(groups).transform(lambda s: s.sum(min_count=1))
        shares[y] = rev / total * 100

    current_share = shares[1].round(2)
    recent = pd.concat([shares[1], shares[2], shares[3]], axis=1).median(axis=1, skipna=True)
    prior = pd.concat([shares[4], shares[5], shares[6]], axis=1).median(axis=1, skipna=True)
    share_delta = (recent - prior).round(2)

    result = pd.DataFrame(
        {
            "Symbol": universe["Symbol"],
            group_col: groups,
            "Current Share (%)": current_share,
            "Share Δ (pp)": share_delta,
        }
    )
    return result[group_sizes >= min_companies].reset_index(drop=True)


def market_share_movement_passes(
    universe: pd.DataFrame,
    group_col: str = "Basic Industry",
    min_companies: int = 5,
    growing_threshold: float = 1.0,
    declining_threshold: float = -1.0,
) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Tri-state pass/fail for the Market Share screen's two companion
    lists — Growing and Declining — built on `company_market_share_summary`'s
    `Share Δ (pp)`. Unlike Moats/Relative Valuation, this uses a fixed
    absolute pp threshold rather than an industry percentile: `Share Δ` is
    already industry-relative by construction (it's a share of that
    company's own group's revenue), so a flat pp bar is the right lens —
    same reasoning CCP/Vijay Malik/Net-Net/Magic Formula already use for
    their own fixed thresholds.

    `company_market_share_summary` only returns rows for companies whose
    group cleared `min_companies`, so its `Share Δ (pp)` column is first
    reindexed onto the *full* `universe` (via a Symbol -> value map, which
    preserves `universe`'s own index) before `scalar_metric_passes` is
    applied — every other screen function returns a Series aligned 1:1 to
    `universe.index`, and this one must too for
    `compute_universe_screens`/`evaluate_screens_for_company`/
    `portfolio_screen_overlay` to slice it the same way as every other
    screen. A company missing from the summary (too-thin group, or too
    little revenue history) gets `pd.NA` for both Growing and Declining.

    Returns `(growing_passes, declining_passes, delta)`.
    """
    summary = company_market_share_summary(universe, group_col, min_companies)
    # drop_duplicates guards against a duplicate Symbol in `universe` itself —
    # e.g. a Market sheet with the same Symbol pasted in twice, which
    # merge_market_data's left join otherwise turns into two identical rows
    # in-memory. Share Δ is computed from the once-a-year fundamentals cache,
    # not the Market sheet, so both duplicate rows already carry the same
    # value — keep="first" loses nothing, it just makes the Symbol index
    # unique enough for .map() to use (which raises InvalidIndexError on a
    # non-unique mapper index otherwise).
    delta_by_symbol = summary.drop_duplicates(subset="Symbol", keep="first").set_index("Symbol")["Share Δ (pp)"]
    delta = universe["Symbol"].map(delta_by_symbol)
    growing_passes = scalar_metric_passes(delta, growing_threshold, "higher")
    declining_passes = scalar_metric_passes(delta, declining_threshold, "lower")
    return growing_passes, declining_passes, delta


def portfolio_market_share(holdings: pd.DataFrame, universe: pd.DataFrame) -> pd.DataFrame:
    """Each portfolio holding's current Basic Industry revenue share and
    momentum — the portfolio-level counterpart to the Industries page's
    market share leaderboard and Data Explorer's per-company Market share
    section. Left-merges `holdings` onto `universe`'s own `Basic Industry`
    column first (so every holding shows its Basic Industry even if it's
    excluded from the share computation below), then left-merges
    `company_market_share_summary(universe)`'s `Current Share (%)`/
    `Share Δ (pp)` on top — a holding in a too-thin Basic Industry still
    gets a row, with those two columns `NaN` rather than being silently
    dropped (same "always show the row, explain why it's blank" convention
    as `portfolio_fundamentals`).
    """
    base = holdings[["Symbol"]].merge(universe[["Symbol", "Basic Industry"]], on="Symbol", how="left")
    summary = company_market_share_summary(universe)
    merged = base.merge(summary[["Symbol", "Current Share (%)", "Share Δ (pp)"]], on="Symbol", how="left")
    return merged[["Symbol", "Basic Industry", "Current Share (%)", "Share Δ (pp)"]]


def portfolio_price_returns(
    sheets: dict[str, pd.DataFrame],
    symbols: list[str],
    lookback_years: int = 5,
    min_coverage: float = 0.8,
) -> tuple[pd.DataFrame, list[str]]:
    """Weekly simple returns for the given `symbols`, read from the optional
    `Portfolio price history` sheet (Date + one column per symbol, pasted
    from a vendor the same way the `Market` sheet is) — the data behind the
    Efficient Frontier section on the Portfolio page.

    Only the columns that are both in the sheet and in `symbols` are read —
    every other column (a benchmark index, a stray blank/duplicate column
    from pasting) is ignored by construction. Trims to the last
    `lookback_years` years of the sheet's own date range, masks non-positive
    prices to NaN (a listed stock's price is never <= 0 — the same "0 is a
    vendor/paste artifact, not a real value" convention as
    `merge_market_data`'s Market Cap masking; here it typically means the
    stock hadn't listed yet as of that week). A symbol whose non-NaN
    coverage in that window falls below `min_coverage`, or that never had a
    column in the sheet at all, is dropped and reported in `excluded_symbols`
    instead of being forced into the computation with too little history.

    Returns `(returns, excluded_symbols)` — `returns` is Date-indexed, one
    column per included symbol, `pct_change()` of the trimmed/masked prices
    with the leading all-NaN row dropped. Returns `(empty, symbols)` if the
    sheet doesn't exist, so callers can degrade gracefully.
    """
    price_sheet = sheets.get("Portfolio price history")
    if price_sheet is None or price_sheet.empty:
        return pd.DataFrame(), sorted(set(symbols))

    present = [s for s in symbols if s in price_sheet.columns]
    excluded = sorted(set(symbols) - set(present))

    prices = price_sheet[["Date", *present]].copy()
    prices["Date"] = pd.to_datetime(prices["Date"], errors="coerce")
    prices = prices.dropna(subset=["Date"]).sort_values("Date").set_index("Date")

    cutoff = prices.index.max() - pd.DateOffset(years=lookback_years)
    prices = prices.loc[prices.index > cutoff]

    for col in present:
        prices[col] = pd.to_numeric(prices[col], errors="coerce")
    prices = prices.mask(prices <= 0)

    coverage = prices.notna().mean()
    thin = coverage[coverage < min_coverage].index.tolist()
    excluded = sorted(set(excluded) | set(thin))
    prices = prices.drop(columns=thin)

    # fill_method=None: pct_change's default forward-fills a gap before diffing, which would
    # turn a masked 0.0 (missing week) into a silent 0% return instead of a NaN.
    returns = prices.pct_change(fill_method=None).dropna(how="all")
    return returns, excluded


FRONTIER_COLUMNS = ["Return (%)", "Volatility (%)"]


def _portfolio_optimization_constraints(
    n: int, max_weight: float, sector_by_symbol: pd.Series | None, max_sector_weight: float
) -> tuple[list[tuple[float, float]], list[dict]]:
    """Shared bounds/constraints for every long-only portfolio optimizer in
    this module (the mean-variance frontier, Minimum Variance, Risk Parity)
    so caps behave identically everywhere rather than being reimplemented
    three times: one budget equality constraint (`sum(w) == 1`), one upper
    bound per asset (`max_weight`, auto-raised to `1/n` if the caller's
    chosen cap would otherwise make the budget constraint infeasible), and
    — if `sector_by_symbol` is given (a `pd.Series` indexed in the *same
    order* as the assets being optimized) — **one** inequality constraint
    (not one per sector) whose `fun` returns a whole array, one slot per
    distinct sector, each capped at `max_sector_weight`. scipy's SLSQP
    accepts a vector-valued `fun` for a single constraint dict exactly like
    this; at ~40 sectors over ~115 assets, one array-returning Python
    callback per solver iteration instead of 40 separate ones is roughly
    4-5x faster per solve (confirmed empirically) — real-world portfolios
    this size were taking over a minute end-to-end before this change, from
    Python-call overhead alone, not the actual linear-algebra cost. An
    infeasible sector cap isn't auto-corrected; it just causes the solve to
    fail to converge, which every caller already handles (skip a frontier
    point, or return all-NaN for a single-portfolio optimizer) rather than
    crashing.
    """
    max_weight = max(max_weight, 1.0 / n)
    bounds = [(0.0, max_weight)] * n
    constraints = [{"type": "eq", "fun": lambda w: w.sum() - 1.0}]
    if sector_by_symbol is not None:
        sectors = sector_by_symbol.to_numpy()
        sector_matrix = np.array([sectors == sector for sector in pd.unique(sectors)], dtype=float)
        constraints.append({"type": "ineq", "fun": lambda w, m=sector_matrix: max_sector_weight - m @ w})
    return bounds, constraints


def shrink_covariance_to_diagonal(sigma: np.ndarray, shrinkage: float) -> np.ndarray:
    """Shrinks `sigma`'s off-diagonal (correlation) entries toward 0 by
    `shrinkage` (clamped to `[0, 1]`; `0` = unchanged, `1` = fully
    diagonal/zero correlation), leaving the diagonal (each asset's own
    variance) exactly as-is. The simplest, most directly testable of the
    standard Ledoit-Wolf-style shrinkage targets, and the one most relevant
    when the problem is specifically "too many correlated names, noisy
    correlation estimates" rather than noisy variances.
    """
    shrinkage = min(max(shrinkage, 0.0), 1.0)
    diagonal = np.diag(np.diag(sigma))
    return diagonal + (1.0 - shrinkage) * (sigma - diagonal)


def optimal_shrinkage_intensity(returns: pd.DataFrame) -> float:
    """The Ledoit-Wolf asymptotic-optimal shrinkage intensity toward the
    diagonal target used by `shrink_covariance_to_diagonal` — not applied
    anywhere automatically; this only computes a sensible *default*, which
    `pages/portfolio.py` pre-fills into an adjustable slider.

    For each off-diagonal pair (i, j), `pi_ij` is the estimated sampling
    variance of that sample covariance entry across periods
    (`mean_t((x_ti * x_tj - s_ij)^2)`, period-demeaned `x`); the intensity
    is the ratio of total estimation noise to total squared off-diagonal
    magnitude, divided by the number of periods — the standard Ledoit-Wolf
    closed form for a diagonal target — clipped to `[0, 1]`. Returns `0.0`
    with fewer than 3 usable periods or fewer than 2 assets (not enough to
    estimate the noise term).
    """
    clean = returns.dropna(axis=1, how="all").dropna(how="any")
    t, n = clean.shape
    if t < 3 or n < 2:
        return 0.0

    x = clean.to_numpy() - clean.to_numpy().mean(axis=0)
    s = (x.T @ x) / t

    off_diag_mask = ~np.eye(n, dtype=bool)
    outer_products = np.einsum("ti,tj->tij", x, x)  # x_t @ x_t.T for every period t
    pi_matrix = ((outer_products - s) ** 2).mean(axis=0)

    numerator = pi_matrix[off_diag_mask].sum()
    denominator = (s[off_diag_mask] ** 2).sum()
    if denominator == 0:
        return 0.0

    return float(np.clip(numerator / denominator / t, 0.0, 1.0))


def annualized_mean_covariance(
    returns: pd.DataFrame, periods_per_year: int = 52, shrinkage: float = 0.0
) -> tuple[np.ndarray, np.ndarray]:
    """The one place every optimizer in this module gets its annualized
    `mu`/`sigma` from. `shrinkage` (`0.0` default — a no-op, so every
    existing caller is unaffected unless it opts in) applies
    `shrink_covariance_to_diagonal` to the annualized covariance only; the
    mean is never shrunk, since shrinkage is a covariance-only concept.
    """
    mu = returns.mean().to_numpy() * periods_per_year
    sigma = returns.cov().to_numpy() * periods_per_year
    if shrinkage:
        sigma = shrink_covariance_to_diagonal(sigma, shrinkage)
    return mu, sigma


def minimum_variance_weights(
    returns: pd.DataFrame,
    periods_per_year: int = 52,
    max_weight: float = 1.0,
    sector_by_symbol: pd.Series | None = None,
    max_sector_weight: float = 1.0,
    shrinkage: float = 0.0,
) -> pd.Series:
    """The single long-only global-minimum-variance portfolio — a "Risk
    Based" alternative to the full mean-variance frontier: it ignores
    expected return entirely (the noisiest input to mean-variance
    optimization) and optimizes purely on the covariance matrix, which is
    far more stable. Same long-only budget/cap constraints as every other
    optimizer in this module (`_portfolio_optimization_constraints`).

    Returns a 0-1 weight `pd.Series` indexed by `returns.columns`; empty if
    fewer than 2 assets have usable returns, all-NaN if the solve doesn't
    converge (e.g. an infeasible sector cap) — never a silent equal-weight
    fallback, which could itself violate the caller's own caps.
    """
    returns = returns.dropna(axis=1, how="all")
    if returns.shape[1] < 2:
        return pd.Series(dtype=float)

    _, sigma = annualized_mean_covariance(returns, periods_per_year, shrinkage)
    n = sigma.shape[0]
    bounds, constraints = _portfolio_optimization_constraints(n, max_weight, sector_by_symbol, max_sector_weight)

    equal_weight = np.full(n, 1.0 / n)
    result = minimize(lambda w: w @ sigma @ w, equal_weight, method="SLSQP", bounds=bounds, constraints=constraints)
    weights = result.x if result.success else np.full(n, float("nan"))
    return pd.Series(weights, index=returns.columns)


def risk_parity_weights(
    returns: pd.DataFrame,
    periods_per_year: int = 52,
    max_weight: float = 1.0,
    sector_by_symbol: pd.Series | None = None,
    max_sector_weight: float = 1.0,
    shrinkage: float = 0.0,
) -> pd.Series:
    """Equal Risk Contribution — a genuinely different objective from
    Minimum Variance (which just minimizes total variance, typically
    concentrating into the least-correlated-away names): minimizes the
    spread between each asset's own risk contribution
    (`w_i * (sigma @ w)_i`) and the equal-contribution target (total
    portfolio variance / n), under the same long-only budget/cap
    constraints as every other optimizer here. Also ignores expected
    return entirely, same rationale as Minimum Variance.

    Returns a 0-1 weight `pd.Series` indexed by `returns.columns`; empty if
    fewer than 2 assets have usable returns, all-NaN if the solve doesn't
    converge.
    """
    returns = returns.dropna(axis=1, how="all")
    if returns.shape[1] < 2:
        return pd.Series(dtype=float)

    _, sigma = annualized_mean_covariance(returns, periods_per_year, shrinkage)
    n = sigma.shape[0]
    bounds, constraints = _portfolio_optimization_constraints(n, max_weight, sector_by_symbol, max_sector_weight)

    def risk_contribution_spread(w: np.ndarray) -> float:
        portfolio_variance = w @ sigma @ w
        if portfolio_variance <= 0:
            return 0.0
        # Normalized to each asset's *share* of total variance (summing to 1, target 1/n)
        # rather than raw contributions — raw variance-scale values (~1e-4 here) give SLSQP
        # too flat a gradient near the equal-weight starting point to actually move.
        contributions = w * (sigma @ w) / portfolio_variance
        target = 1.0 / n
        return float(np.sum((contributions - target) ** 2))

    equal_weight = np.full(n, 1.0 / n)
    result = minimize(
        risk_contribution_spread, equal_weight, method="SLSQP", bounds=bounds, constraints=constraints
    )
    weights = result.x if result.success else np.full(n, float("nan"))
    return pd.Series(weights, index=returns.columns)


def _max_achievable_return(
    mu: np.ndarray, bounds: list[tuple[float, float]], constraints: list[dict], warm_start: np.ndarray
) -> float:
    """The actual highest return achievable under the given long-only
    budget/cap constraints — the correct upper end for the frontier's
    target-return sweep. `mu.max()` (one best asset's own return) is only
    reachable when nothing caps how much of that single asset can be held;
    once a `max_weight`/sector cap is in effect it's almost always
    unreachable, and sweeping targets above the true achievable maximum
    just wastes time — `scipy.optimize.minimize` burns its full iteration
    budget failing to satisfy an impossible target, for every such point.
    A plain *linear* objective (`-w @ mu`) inside the same constraint set
    converges in a handful of iterations (no quadratic curvature to search,
    the optimum sits at a constraint-set vertex), so this stays cheap even
    at 100+ assets.
    """
    result = minimize(lambda w: -w @ mu, warm_start, method="SLSQP", bounds=bounds, constraints=constraints)
    return float(result.x @ mu) if result.success else float(mu.max())


def efficient_frontier_from_returns(
    returns: pd.DataFrame,
    periods_per_year: int = 52,
    num_points: int = 20,
    max_weight: float = 1.0,
    sector_by_symbol: pd.Series | None = None,
    max_sector_weight: float = 1.0,
    shrinkage: float = 0.0,
) -> pd.DataFrame:
    """The long-only minimum-variance efficient frontier for `returns`
    (one column per asset, one row per period) — weights constrained to
    `0 <= w <= max_weight` and `sum(w) == 1`, realistic for a retail equity
    portfolio that can't actually short most of these names (no
    short-selling toggle). `max_weight`/`sector_by_symbol`/
    `max_sector_weight`/`shrinkage` default to no-ops (`1.0`/`None`/`1.0`/
    `0.0`), so an unchanged call behaves exactly as before any of these were
    added — see `_portfolio_optimization_constraints`/
    `annualized_mean_covariance` for what each one does.

    Annualizes the period mean/covariance via `annualized_mean_covariance`
    (`* periods_per_year` — variance scales linearly with time under the
    i.i.d. assumption this classic Markowitz setup already relies on), gets
    its sweep-starting point from `minimum_variance_weights` (not
    re-solved inline — this is the one place both are needed together),
    then sweeps a target-return grid from that point's own return up to the
    actual highest return achievable under the same constraints
    (`_max_achievable_return` — **not** `mu.max()`, the single best asset's
    own return, which is almost never reachable once `max_weight`/sector
    caps are in effect, and sweeping past it is what made this function
    pathologically slow before this was fixed: dozens of genuinely
    infeasible target points, each burning scipy's full iteration budget
    trying to hit an impossible target). Each target is one small quadratic
    program — `scipy.optimize.minimize` (SLSQP) minimizing `w @ sigma @ w`
    subject to the target-return and shared budget/cap constraints —
    warm-started from the previous point's weights for speed and stability.
    A target that fails to converge is skipped rather than
    raised.

    Returns a `Return (%)`/`Volatility (%)` row per achieved point, sorted
    by volatility, plus one additional column per asset (named for its
    symbol) holding that point's own weight (0-1, summing to 1 across those
    asset columns) — so a caller can show *which* holdings a given point on
    the curve actually means, not just its return/risk. Empty (with
    FRONTIER_COLUMNS, no asset columns) if fewer than 2 assets have usable
    returns, or if the Minimum Variance starting point itself can't be
    found (e.g. an infeasible sector cap).
    """
    returns = returns.dropna(axis=1, how="all")
    if returns.shape[1] < 2:
        return pd.DataFrame(columns=FRONTIER_COLUMNS)

    mu, sigma = annualized_mean_covariance(returns, periods_per_year, shrinkage)
    n = len(mu)
    bounds, base_constraints = _portfolio_optimization_constraints(
        n, max_weight, sector_by_symbol, max_sector_weight
    )

    min_var_weights_series = minimum_variance_weights(
        returns, periods_per_year, max_weight, sector_by_symbol, max_sector_weight, shrinkage
    )
    if min_var_weights_series.isna().any():
        return pd.DataFrame(columns=FRONTIER_COLUMNS)
    min_var_weights = min_var_weights_series.to_numpy()
    min_var_return = float(min_var_weights @ mu)

    def min_variance_for_target(target: float, warm_start: np.ndarray) -> np.ndarray | None:
        constraints = base_constraints + [{"type": "eq", "fun": lambda w, t=target: w @ mu - t}]
        result = minimize(
            lambda w: w @ sigma @ w, warm_start, method="SLSQP", bounds=bounds, constraints=constraints
        )
        return result.x if result.success else None

    max_return = _max_achievable_return(mu, bounds, base_constraints, min_var_weights)
    targets = np.linspace(min_var_return, max_return, num_points)
    points = []
    warm_start = min_var_weights
    for target in targets:
        weights = min_variance_for_target(target, warm_start)
        if weights is None:
            continue
        warm_start = weights
        point = {
            "Return (%)": float(weights @ mu) * 100,
            "Volatility (%)": float(np.sqrt(weights @ sigma @ weights)) * 100,
        }
        point.update(zip(returns.columns, weights))
        points.append(point)

    columns = FRONTIER_COLUMNS + list(returns.columns)
    return pd.DataFrame(points, columns=columns).sort_values("Volatility (%)").reset_index(drop=True)


def portfolio_current_weights(returns: pd.DataFrame, holdings: pd.DataFrame) -> pd.Series:
    """Each `returns.columns` symbol's current weight in the portfolio —
    Current Value renormalized over only the symbols with a column in
    `returns` (same "exclude and renormalize" convention as
    `portfolio_fundamentals`/`portfolio_weighted_pe`) — as a 0-1 fraction
    indexed by symbol, same shape as one `efficient_frontier_from_returns`
    row's asset-weight columns, so the two are directly comparable
    (suggested vs. current). All zero if no holding matches a `returns`
    column or there's no usable Current Value.
    """
    included = holdings[holdings["Symbol"].isin(returns.columns)]
    included_value = included["Current Value"].sum()
    if included.empty or not included_value:
        return pd.Series(0.0, index=returns.columns)
    return (included.set_index("Symbol")["Current Value"] / included_value).reindex(returns.columns, fill_value=0.0)


def portfolio_frontier_point(
    returns: pd.DataFrame, holdings: pd.DataFrame, periods_per_year: int = 52, shrinkage: float = 0.0
) -> dict:
    """Where the portfolio's own actual (Current-Value-weighted) holdings
    sit on the Return/Volatility plane implied by `returns`'s annualized
    mean/covariance — the point plotted alongside the frontier curve from
    `efficient_frontier_from_returns`. `shrinkage` (default `0.0`, a no-op)
    should be passed the same value given to the frontier call it's plotted
    against — same `annualized_mean_covariance`, so the two are measured on
    an apples-to-apples covariance basis rather than the point silently
    using the raw sample covariance while the curve uses a shrunk one.

    Weights are each included symbol's Current Value renormalized over only
    the symbols with a column in `returns` (a holding missing/excluded from
    `returns` can't contribute a return/risk estimate) — same "exclude and
    renormalize" convention as `portfolio_fundamentals`/`portfolio_weighted_pe`.
    `weight_covered_pct` reports how much of the portfolio's total Current
    Value that subset represents, for the page's disclosure caption.

    Returns `{"return_pct", "volatility_pct", "weight_covered_pct"}`, all
    NaN if `returns` has no usable columns or no holding matches one.
    """
    total_value = holdings["Current Value"].sum()
    included = holdings[holdings["Symbol"].isin(returns.columns)]
    included_value = included["Current Value"].sum()

    if included.empty or not included_value:
        return {"return_pct": float("nan"), "volatility_pct": float("nan"), "weight_covered_pct": 0.0}

    weights = portfolio_current_weights(returns, holdings).to_numpy()
    mu, sigma = annualized_mean_covariance(returns, periods_per_year, shrinkage)

    return {
        "return_pct": float(weights @ mu) * 100,
        "volatility_pct": float(np.sqrt(weights @ sigma @ weights)) * 100,
        "weight_covered_pct": float(included_value / total_value * 100) if total_value else 0.0,
    }


def industry_metric_median_trend(
    universe: pd.DataFrame, group_col: str, group_value: str, row: str, years: int = 10
) -> pd.Series:
    """10-year trend of the per-year median of `"{row} Y{y} (%)"` across every
    company in one specific group (e.g. one Basic Industry) — generic enough
    to serve a margin trend (`row="OPM"`/`"NPM"`) or a growth trajectory
    (`row="RevGrowth"`) with one function, since all three are already cached
    in this exact `Y1..Y10 (%)` shape. Returns a `Y1`..`Y{years}` Series
    (Y1 = latest), same convention as `industry_revenue_concentration_trend`.
    """
    subset = universe[universe[group_col] == group_value]
    cols = [f"{row} Y{y} (%)" for y in range(1, years + 1)]
    medians = subset[cols].apply(pd.to_numeric, errors="coerce").median()
    medians.index = [f"Y{y}" for y in range(1, years + 1)]
    return medians.round(2)


LIFECYCLE_PHASES = ["Emergent", "Growth", "Mature", "Decline"]

# The 4 classification levels, coarsest-last — the one place this list
# lives; pages/industries.py's "Classification level" selectbox and the
# Life Cycle Summary section both import this rather than each keeping
# their own copy of the literal.
LIFECYCLE_LEVELS = ["Basic Industry", "Industry", "Sector", "Macro-economic Sector"]


def industry_lifecycle_trend(
    universe: pd.DataFrame,
    group_col: str,
    group_value: str,
    years: int = 10,
    mature_growth_threshold: float = 8.0,
) -> pd.DataFrame:
    """Classic industry-life-cycle read for one specific group: a 10-year
    revenue S-curve (`Revenue (Cr)`), its own YoY growth rate (`Growth (%)`),
    a smoothed revenue-share `HHI`, and a per-year `Phase` classification
    (`LIFECYCLE_PHASES`) derived from just those two signals.

    `Revenue (Cr)` reuses `aggregate_universe_by_year(subset, "Rev", "Cr",
    years)` unmodified — it already sums whatever subset of `universe` it's
    given, so filtering to `group_col == group_value` first is all that's
    needed. `Growth (%)` is this summed series' *own* `.pct_change()` — the
    S-curve's own slope — deliberately not a median of each company's own
    growth rate (`industry_metric_median_trend(..., "RevGrowth")`, used
    elsewhere on this page), since a median-of-individual-companies is
    exactly the shape of thing a single outlier-prone small company can skew
    (the same class of bug already fixed once this session for the
    scorecard's `Growth Δ`). `HHI` reuses
    `industry_revenue_concentration_trend` unmodified, smoothed with a
    3-year trailing rolling mean before its own direction is read, to damp
    the year-to-year noise a thin group's revenue-share HHI can otherwise
    show (same concern, same fix shape as that earlier bug).

    Phase rule, per year (chronological, oldest first):
    - `Growth < 0` -> Decline
    - `0 <= Growth < mature_growth_threshold` -> Mature
    - `Growth >= mature_growth_threshold` and smoothed-HHI flat/falling
      (fragmenting -- new entrants still piling in) -> Growth
    - `Growth >= mature_growth_threshold` and smoothed-HHI rising (still
      concentrated among early movers) -> Emergent
    - No prior year to compute `Growth` from (the oldest year) -> `pd.NA`

    `mature_growth_threshold` is the one judgment call made an adjustable
    knob (a page slider), same "make the threshold a control, not a
    hardcoded constant" convention as every other screen in this app.
    """
    subset = universe[universe[group_col] == group_value]
    revenue = aggregate_universe_by_year(subset, "Rev", "Cr", years).iloc[::-1]
    growth = revenue.pct_change() * 100

    hhi = industry_revenue_concentration_trend(universe, group_col, group_value, years).iloc[::-1]
    hhi_smooth = hhi.rolling(3, min_periods=1).mean()
    hhi_delta = hhi_smooth.diff()

    phases = []
    for g, hd in zip(growth, hhi_delta):
        if pd.isna(g):
            phases.append(pd.NA)
        elif g < 0:
            phases.append("Decline")
        elif g < mature_growth_threshold:
            phases.append("Mature")
        elif pd.isna(hd) or hd <= 0:
            phases.append("Growth")
        else:
            phases.append("Emergent")

    return pd.DataFrame(
        {
            "Revenue (Cr)": revenue.round(2),
            "Growth (%)": growth.round(2),
            "HHI": hhi.round(1),
            "Phase": phases,
        }
    )


def industry_lifecycle_points(lifecycle_frame: pd.DataFrame) -> dict[str, str | None]:
    """First chronological year of each named phase transition in
    `lifecycle_frame["Phase"]` (from `industry_lifecycle_trend`) --
    Emergent->Growth is the "Annealing point," Growth->Mature the "Shakeout
    point," Mature->Decline the "Disruption point." `None` for a transition
    that never occurs in the window (e.g. an industry that was already
    Mature for the whole 10 years has no Annealing or Shakeout point to
    find) -- callers show "Not observed in this window," never a guess.
    Only the *first* occurrence of each transition is kept, scanning
    oldest-to-latest, even if the phase sequence flips back and forth.
    """
    transition_names = {
        ("Emergent", "Growth"): "Annealing",
        ("Growth", "Mature"): "Shakeout",
        ("Mature", "Decline"): "Disruption",
    }
    points: dict[str, str | None] = {"Annealing": None, "Shakeout": None, "Disruption": None}
    prev_phase = None
    for year, phase in lifecycle_frame["Phase"].items():
        if pd.isna(phase):
            continue
        if prev_phase is not None:
            name = transition_names.get((prev_phase, phase))
            if name is not None and points[name] is None:
                points[name] = year
        prev_phase = phase
    return points


def industry_lifecycle_summary(
    universe: pd.DataFrame,
    levels: list[str] = LIFECYCLE_LEVELS,
    years: int = 10,
    mature_growth_threshold: float = 8.0,
    min_companies: int = 5,
) -> pd.DataFrame:
    """One row per classification level in `levels`, counting how many of
    that level's groups are *currently* (their latest year) in each
    `LIFECYCLE_PHASES` phase — the cross-tab answer to "how many Basic
    Industries/Industries/Sectors/Macro-economic Sectors are in which
    stage," across all 4 levels in one shot.

    Reuses `industry_lifecycle_trend` exactly as-is, once per group (not a
    new classification formula) — a group with fewer than `min_companies`
    companies (same reliability bar as every other industry-level stat in
    this app) or whose entire `Phase` history is `NaN` (not enough year-over-
    year history to classify even one year) is tallied under its own
    `Not Classified` column instead of silently dropped, so a level's row
    always sums to its real group count.
    """
    rows = []
    for level in levels:
        counts = {phase: 0 for phase in LIFECYCLE_PHASES}
        counts["Not Classified"] = 0
        for group_value, group_universe in universe.groupby(level):
            if len(group_universe) < min_companies:
                counts["Not Classified"] += 1
                continue
            lifecycle = industry_lifecycle_trend(
                universe, level, group_value, years=years, mature_growth_threshold=mature_growth_threshold
            )
            current_phase = lifecycle["Phase"].dropna()
            if current_phase.empty:
                counts["Not Classified"] += 1
            else:
                counts[current_phase.iloc[-1]] += 1
        rows.append({"Level": level, **counts})
    return pd.DataFrame(rows).set_index("Level")


def metric_moat_passes(
    universe: pd.DataFrame,
    row: str,
    thresholds: pd.Series,
    direction: str = "higher",
    consistency: str = "all_years",
    years: int = 10,
    unit: str = "%",
    inclusive: bool = False,
) -> pd.Series:
    """Tri-state (True/False/pd.NA) verdict for one screen reading IS row `row`.

    `consistency="all_years"`: every one of the last `years` completed-FY
    values must clear the (per-row) threshold — above it for
    `direction="higher"`, below it for `"lower"`. `consistency="median"`: the
    *median* of the last `years` years must clear it instead — a "typical
    year" rather than "every year" bar. Either way, NA if any of the `years`
    years is missing (not enough history for a real verdict), matching the
    SSGR screen's None-for-insufficient-data convention — a median still needs
    the full window to mean that. `years` defaults to 10 (every screen so far
    uses the full window the universe cache stores; CCP is the first to let
    the user shrink it). `unit` selects which cached `Y1..Y10` column family
    to read (`"{row} Y{y} ({unit})"`) — every screen so far uses the default
    `"%"`; Vijay Malik Pro's "CFO every year positive" check is the first to
    pass `unit="Cr"`, reusing the already-cached `CFO Y1..Y10 (Cr)` columns.
    `inclusive=True` clears the bar at an exact tie too (`>=`/`<=` instead of
    `>`/`<`) — every screen before Underestimated is written in strict
    `>`/`<` terms, so the default keeps them byte-for-byte unaffected.
    """
    cols = [f"{row} Y{y} ({unit})" for y in range(1, years + 1)]
    has_full_history = universe[cols].notna().all(axis=1)
    if consistency == "median":
        value = universe[cols].median(axis=1)
        if direction == "higher":
            meets_bar = value.ge(thresholds) if inclusive else value.gt(thresholds)
        else:
            meets_bar = value.le(thresholds) if inclusive else value.lt(thresholds)
    elif direction == "higher":
        meets_bar = (
            universe[cols].ge(thresholds, axis=0).all(axis=1)
            if inclusive
            else universe[cols].gt(thresholds, axis=0).all(axis=1)
        )
    else:
        meets_bar = (
            universe[cols].le(thresholds, axis=0).all(axis=1)
            if inclusive
            else universe[cols].lt(thresholds, axis=0).all(axis=1)
        )
    result = pd.Series(pd.NA, index=universe.index, dtype=object)
    result[has_full_history] = meets_bar[has_full_history]
    return result


def scalar_metric_passes(
    values: pd.Series, threshold, direction: str = "higher", inclusive: bool = False
) -> pd.Series:
    """Tri-state (True/False/pd.NA) verdict for a single-scalar-per-company
    column (not a `Y1..Y10` history) — e.g. an already-computed 10Y CAGR, a
    latest-year ratio, or Market Cap. The scalar equivalent of
    `metric_moat_passes`, used by the Vijay Malik screen where each of the 5
    checks is one column, not a 10-year series. `threshold` may be a scalar
    or a per-row Series (e.g. a per-company peer-relative bar). `inclusive=True`
    clears the bar at an exact tie too (`>=`/`<=`) — every screen before
    Underestimated is strict `>`/`<`, so the default leaves them unaffected.
    """
    if direction == "higher":
        meets_bar = values.ge(threshold) if inclusive else values.gt(threshold)
    else:
        meets_bar = values.le(threshold) if inclusive else values.lt(threshold)
    result = pd.Series(pd.NA, index=values.index, dtype=object)
    has_value = values.notna()
    result[has_value] = meets_bar[has_value]
    return result


# The Vijay Malik screen: 5 fixed-threshold checks, each reading one
# already-computed scalar column (never a Y1..Y10 history) — "direction"
# controls both the default sense of the comparison and how a failure reads
# ("above"/"below" the threshold); "unit" is just for display/failure text.
VIJAY_MALIK_CHECKS = [
    {"key": "sales_cagr", "label": "Sales CAGR (10Y)", "column": "Rev 10Y CAGR (%)", "direction": "higher", "unit": "%", "default": 15.0},
    {"key": "net_cagr", "label": "Net Profit CAGR (10Y)", "column": "Net 10Y CAGR (%)", "direction": "higher", "unit": "%", "default": 30.0},
    {"key": "debt_equity", "label": "Debt/Equity", "column": "DebtEquity Latest (%)", "direction": "lower", "unit": "%", "default": 100.0},
    {"key": "cfo", "label": "CFO (Latest Year)", "column": "CFO Latest (Cr)", "direction": "higher", "unit": " Cr", "default": 10.0},
    {"key": "market_cap", "label": "Market Cap", "column": "Market Cap (Cr)", "direction": "higher", "unit": " Cr", "default": 500.0},
]


def vijay_malik_passes(universe: pd.DataFrame, thresholds: dict) -> tuple[dict[str, pd.Series], pd.Series]:
    """Tri-state pass/fail for each of the 5 VIJAY_MALIK_CHECKS (`thresholds`
    keyed by each check's "key", falling back to its "default"), plus the
    combined AND of all 5 (via and_tri_state, folded pairwise).
    """
    per_check = {
        check["key"]: scalar_metric_passes(
            pd.to_numeric(universe[check["column"]], errors="coerce"),
            thresholds.get(check["key"], check["default"]),
            check["direction"],
        )
        for check in VIJAY_MALIK_CHECKS
    }
    combined = reduce(and_tri_state, per_check.values())
    return per_check, combined


# Vijay Malik Pro: a more detailed, 9-check version of the checklist above,
# scored (0-9, one point per check cleared via moat_score) rather than
# AND-ed into a single pass/fail — same shape as the Moats tab's 7 distinct
# traits. Unlike VIJAY_MALIK_CHECKS, this mixes three kinds of check:
# "scalar" (a single already-computed column vs. a fixed threshold, same as
# VIJAY_MALIK_CHECKS), "consistency" (every one of the last 10 years must
# clear a bar, via metric_moat_passes), and "range" (two thresholds, both
# sides must clear, via and_tri_state — same shape as Vantage's Multiple
# range). "unit" is display-only for scalar/range checks; for "consistency"
# checks it also selects which cached Y1..Y10 column family to read.
VIJAY_MALIK_PRO_CHECKS = [
    {"key": "sales_cagr", "type": "scalar", "label": "Sales CAGR (10Y)", "column": "Rev 10Y CAGR (%)", "direction": "higher", "unit": "%", "default": 15.0},
    {"key": "npm", "type": "consistency", "label": "NPM (every year)", "row": "NPM", "direction": "higher", "unit": "%", "default": 8.0},
    {"key": "net_cagr", "type": "scalar", "label": "Net Profit CAGR (10Y)", "column": "Net 10Y CAGR (%)", "direction": "higher", "unit": "%", "default": 30.0},
    {"key": "debt_equity", "type": "scalar", "label": "Debt/Equity", "column": "DebtEquity Latest (%)", "direction": "lower", "unit": "%", "default": 50.0},
    {"key": "cfo", "type": "consistency", "label": "CFO (every year positive)", "row": "CFO", "direction": "higher", "unit": "Cr", "default": 10.0},
    {"key": "market_cap", "type": "scalar", "label": "Market Cap", "column": "Market Cap (Cr)", "direction": "higher", "unit": " Cr", "default": 25.0},
    {"key": "tax_payout", "type": "range", "label": "Tax Payout Ratio", "column": "TaxPayoutRatio Latest (%)", "unit": "%", "default_min": 20.0, "default_max": 35.0},
    {"key": "interest_coverage", "type": "scalar", "label": "Interest Coverage", "column": "InterestCoverage Latest (x)", "direction": "higher", "unit": "x", "default": 3.0},
    {"key": "current_ratio", "type": "scalar", "label": "Current Ratio", "column": "CurrentRatio Latest (x)", "direction": "higher", "unit": "x", "default": 1.25},
]


def vijay_malik_pro_passes(universe: pd.DataFrame, thresholds: dict) -> dict[str, pd.Series]:
    """Tri-state pass/fail for each of the 9 VIJAY_MALIK_PRO_CHECKS
    (`thresholds` keyed by each check's "key" — a "range" check reads
    "{key}_min"/"{key}_max" instead — falling back to the check's own
    default(s)). Unlike vijay_malik_passes, does *not* AND these into one
    combined verdict — callers score them with moat_score() instead, and
    evaluate_screens_for_company shows each check as its own Filters row.
    """
    per_check: dict[str, pd.Series] = {}
    for check in VIJAY_MALIK_PRO_CHECKS:
        key = check["key"]
        if check["type"] == "scalar":
            values = pd.to_numeric(universe[check["column"]], errors="coerce")
            per_check[key] = scalar_metric_passes(values, thresholds.get(key, check["default"]), check["direction"])
        elif check["type"] == "consistency":
            threshold = thresholds.get(key, check["default"])
            threshold_series = pd.Series(threshold, index=universe.index)
            per_check[key] = metric_moat_passes(
                universe, check["row"], threshold_series, check["direction"], "all_years", 10, check["unit"]
            )
        else:  # "range"
            values = pd.to_numeric(universe[check["column"]], errors="coerce")
            min_threshold = thresholds.get(f"{key}_min", check["default_min"])
            max_threshold = thresholds.get(f"{key}_max", check["default_max"])
            above_min = scalar_metric_passes(values, min_threshold, "higher")
            below_max = scalar_metric_passes(values, max_threshold, "lower")
            per_check[key] = and_tri_state(above_min, below_max)
    return per_check


def net_net_passes(universe: pd.DataFrame, ncav_column: str) -> pd.Series:
    """Tri-state pass/fail for the Net-Net (Benjamin Graham NCAV) screen:
    True if Market Cap (Cr) < `ncav_column`, False if both are present but
    the comparison fails (including a negative NCAV, which Market Cap — always
    positive — can never be below), pd.NA if either is missing. No threshold
    to configure — this is a straight comparison between two columns, not a
    scalar-vs-fixed-threshold check like scalar_metric_passes. Requires
    `universe` to already have `Market Cap (Cr)` (i.e., called after
    merge_market_data()). `ncav_column` selects which of the two asset bases
    to compare against — `"NCAV Latest (Cr)"` (Current Assets via OA) or
    `"NCAVCashInvRec Latest (Cr)"` (Cash + Inventory + Receivables only) — the
    same "one comparison, two bases" shape CCP uses for its two ROCE variants.
    """
    mcap = pd.to_numeric(universe["Market Cap (Cr)"], errors="coerce")
    ncav = pd.to_numeric(universe[ncav_column], errors="coerce")
    result = pd.Series(pd.NA, index=universe.index, dtype=object)
    has_both = mcap.notna() & ncav.notna()
    result[has_both] = (mcap < ncav)[has_both]
    return result


def weighted_average_by_year(universe: pd.DataFrame, row_prefix: str, unit: str, decay: float, years: int = 10) -> pd.Series:
    """Decay-weighted average of `{row_prefix} Y1 ({unit})`..`{row_prefix}
    Y{years} ({unit})`: weight for the i-th most recent year is `decay**(i-1)`,
    so Y1 (the latest completed FY) always weighs most and a decay < 1 fades
    older years out smoothly (decay=1 is a plain average). NaN if any of the
    `years` years is missing — same "needs the full window" convention as
    metric_moat_passes, since an average over a partial window would silently
    mean something different depending on which years happened to be present.
    """
    cols = [f"{row_prefix} Y{y} ({unit})" for y in range(1, years + 1)]
    values = universe[cols].apply(pd.to_numeric, errors="coerce")
    weights = [decay**i for i in range(years)]
    has_full_history = values.notna().all(axis=1)
    weighted_sum = sum(values[col] * w for col, w in zip(cols, weights))
    result = weighted_sum / sum(weights)
    return result.where(has_full_history)


def aggregate_universe_by_year(universe: pd.DataFrame, row: str, unit: str, years: int = 10) -> pd.Series:
    """Sum `{row} Y1 ({unit})`..`{row} Y{years} ({unit})` down each year's
    column, across every company that reports a value that year —
    sum(skipna=True), so a company missing that particular year (or with
    less than a full `years`-year history) simply doesn't contribute to it,
    rather than the year being dropped or the company excluded entirely.
    Column-wise counterpart to weighted_average_by_year()'s row-wise
    per-company average: this sums one year's column across companies,
    that averages one company's own years together. Returns a `years`-length
    Series indexed "Y1".."Y{years}" (Y1 = latest completed FY).
    """
    cols = [f"{row} Y{y} ({unit})" for y in range(1, years + 1)]
    values = universe[cols].apply(pd.to_numeric, errors="coerce")
    result = values.sum(skipna=True)
    result.index = [f"Y{y}" for y in range(1, years + 1)]
    return result


def _fy_index(period_labels: list[str], years: int) -> list[str]:
    """Chronological (oldest-first) index of `years` real FY labels, padded
    with a relative "Y{i}" placeholder if `period_labels` (from
    annual_period_labels) has fewer than `years` entries — only possible if
    the workbook itself has less than `years` years of annual data.
    """
    padded = period_labels + [f"Y{i}" for i in range(len(period_labels) + 1, years + 1)]
    return list(reversed(padded[:years]))


def bottom_up_aggregate_table(universe: pd.DataFrame, period_labels: list[str], years: int = 10) -> pd.DataFrame:
    """Universe-wide 'bottom-up macro' rollup: sum Rev/Exp/OP/Int/Dep/PBT/Net/Capex
    across every company, per fiscal year (aggregate_universe_by_year), then
    derive OPM/NPM/CapexIntensity from those summed totals — sum(OP)/sum(Rev)*100,
    sum(Net)/sum(Rev)*100, sum(Capex)/sum(Rev)*100 — NOT an average of each
    company's own OPM/NPM/CapexIntensity.
    Returns one row per fiscal year, chronological (oldest first, so a line
    chart reads left-to-right as a time trend — build_trend_frame's same
    convention), columns Rev, Exp, OP, OPM, Int, Dep, PBT, Net, NPM, Capex,
    CapexIntensity. Row labels are the real fiscal years from `period_labels`
    (see annual_period_labels) — Y1 in the cache always lines up to the same
    real FY across the whole universe, so there's no need for a relative label.
    """
    sums = {row: aggregate_universe_by_year(universe, row, "Cr", years) for row in [*BOTTOM_UP_IS_ROWS, "Int"]}
    table = pd.DataFrame(sums)
    table["OPM"] = _safe_divide(table["OP"], table["Rev"]) * 100
    table["NPM"] = _safe_divide(table["Net"], table["Rev"]) * 100
    table["CapexIntensity"] = _safe_divide(table["Capex"], table["Rev"]) * 100
    table = table[["Rev", "Exp", "OP", "OPM", "Int", "Dep", "PBT", "Net", "NPM", "Capex", "CapexIntensity"]]
    table = table.iloc[::-1]
    table.index = _fy_index(period_labels, years)
    return table


def bottom_up_borr_vs_nb(universe: pd.DataFrame, period_labels: list[str], years: int = 10) -> pd.DataFrame:
    """Aggregate Borrowings vs Net Block (Net Fixed Assets) — both BS rows,
    universe-wide, per fiscal year: the standard "how much debt vs. how much
    fixed-asset base backs it" leverage comparison. Feeds the Borr-vs-NB
    grouped bar chart. Kept separate from bottom_up_aggregate_table since both
    rows here are BS, not part of that IS-only rollup; same chronological
    real-FY-label shape (see bottom_up_aggregate_table).
    """
    table = pd.DataFrame({
        "Borr": aggregate_universe_by_year(universe, "Borr", "Cr", years),
        "NB": aggregate_universe_by_year(universe, "NB", "Cr", years),
    })
    table = table.iloc[::-1]
    table.index = _fy_index(period_labels, years)
    return table


def vantage_metrics(universe: pd.DataFrame, decay: float, rate: float, years: int = 10) -> pd.DataFrame:
    """Sanjay Bakshi's "Vantage" banker's-valuation pipeline, universe-wide:

    WA_CFO / WA_Interest = weighted_average_by_year(..., "CFO"/"Int", "Cr", decay, years)
    Cashflow = WA_CFO - WA_Interest
    InterestServiceable = Cashflow / 3      (fixed divisor — not user-configurable)
    Loan = InterestServiceable / rate       (rate as a decimal, e.g. 0.10 for 10%)
    TotalValue = Loan + Cash (latest year)
    Multiple = Market Cap (Cr) / TotalValue — via _safe_divide, which lets a
        negative TotalValue pass through as a negative Multiple rather than
        masking it, since "Multiple <= 0" (Loan swamps Cash) is exactly the
        signal callers filter out with a "> 0" lower bound.

    Requires `universe` to already have `Market Cap (Cr)` (i.e., called after
    merge_market_data()) and the `CFO`/`Int` Y1..years and `Cash Latest (Cr)`
    columns build_universe_cache() provides.
    """
    wa_cfo = weighted_average_by_year(universe, "CFO", "Cr", decay, years)
    wa_interest = weighted_average_by_year(universe, "Int", "Cr", decay, years)
    cashflow = wa_cfo - wa_interest
    interest_serviceable = cashflow / 3
    loan = interest_serviceable / rate
    cash = pd.to_numeric(universe["Cash Latest (Cr)"], errors="coerce")
    total_value = loan + cash
    mcap = pd.to_numeric(universe["Market Cap (Cr)"], errors="coerce")
    multiple = _safe_divide(mcap, total_value)

    return pd.DataFrame(
        {
            "WA CFO (Cr)": wa_cfo.round(2),
            "WA Interest (Cr)": wa_interest.round(2),
            "Cashflow (Cr)": cashflow.round(2),
            "Interest Serviceable (Cr)": interest_serviceable.round(2),
            "Loan (Cr)": loan.round(2),
            "Total Value (Cr)": total_value.round(2),
            "Multiple": multiple.round(2),
        },
        index=universe.index,
    )


def company_vantage_metrics(
    income_statement: pd.DataFrame, balance_sheet: pd.DataFrame, price: float, decay: float, rate: float, years: int = 10
) -> dict:
    """Per-company equivalent of vantage_metrics(), for Data Explorer: builds
    a one-row, universe-cache-shaped frame from this company's own tables and
    feeds it through the same vantage_metrics() pipeline (no duplicated math),
    then adds a NOS-based Value/Share and Price-based Multiple for display —
    the universe-wide screen uses Market Cap / Total Value directly and never
    needs a share count at all (see vantage_metrics' docstring on why the two
    Multiples can diverge slightly).
    """
    annual_cols = [c for c in income_statement.columns if c != "TTM"]
    annual_bs_cols = list(balance_sheet.columns)
    annual_bs_flow_cols = _annual_flow_cols(annual_bs_cols)
    int_row = _numeric_row(income_statement, "Int")
    cfo_row = _numeric_row(balance_sheet, "CFO")

    one_row = {
        "Cash Latest (Cr)": [
            balance_sheet.loc["Cash", annual_bs_cols[0]] if "Cash" in balance_sheet.index and annual_bs_cols else float("nan")
        ],
        "Market Cap (Cr)": [float("nan")],  # not used for this function's Multiple — see docstring
    }
    for y in range(years):
        one_row[f"Int Y{y + 1} (Cr)"] = [int_row[annual_cols[y]] if y < len(annual_cols) else float("nan")]
        one_row[f"CFO Y{y + 1} (Cr)"] = (
            [cfo_row[annual_bs_flow_cols[y]] if y < len(annual_bs_flow_cols) else float("nan")]
        )

    metrics = vantage_metrics(pd.DataFrame(one_row), decay, rate, years).iloc[0]

    shares_latest = (
        balance_sheet.loc["NOS", annual_bs_cols[0]] if "NOS" in balance_sheet.index and annual_bs_cols else float("nan")
    )
    shares_latest = pd.to_numeric(pd.Series([shares_latest]), errors="coerce").iloc[0]
    total_value = metrics["Total Value (Cr)"]
    value_per_share = (
        total_value * CRORE / shares_latest
        if pd.notna(total_value) and pd.notna(shares_latest) and shares_latest
        else float("nan")
    )
    multiple = price / value_per_share if pd.notna(price) and pd.notna(value_per_share) and value_per_share else float("nan")

    return {
        "wa_cfo": metrics["WA CFO (Cr)"],
        "wa_interest": metrics["WA Interest (Cr)"],
        "cashflow": metrics["Cashflow (Cr)"],
        "interest_serviceable": metrics["Interest Serviceable (Cr)"],
        "loan": metrics["Loan (Cr)"],
        "cash": one_row["Cash Latest (Cr)"][0],
        "total_value": total_value,
        "value_per_share": value_per_share,
        "multiple": multiple,
    }


def magic_formula_ranking(universe: pd.DataFrame, roc_column: str, min_market_cap: float) -> pd.DataFrame:
    """Joel Greenblatt's "Magic Formula": rank companies by Earnings Yield and
    by Return on Capital, sum the two ranks into a Total Rank, then rank that
    sum into a Magic Rank (1 = best). Returns every eligible/ranked company,
    sorted by Magic Rank — callers `.head(10)` for the usual "top 10" display;
    a single company's row can also be looked up directly to report its rank
    even when it falls outside the top 10.

    EV (Enterprise Value) = Market Cap (Cr) + TotalLiabExEquity Latest (Cr)
        (Borr + OL — the same "liabilities excluding equity" basis established
        for the Net-Net screen; adding liabilities *including* equity would
        double-count equity, since Market Cap already prices it)
    Earnings Yield (%) = PBIT Latest (Cr) / EV * 100
    ROC (%) = `roc_column` ("MagicROC Latest (%)" or "MagicROCExCash Latest (%)")

    `min_market_cap` is a pre-filter on the *eligible universe*, not a
    post-hoc filter on the results — companies below it are excluded before
    ranks are computed at all, so they can't affect anyone else's rank
    either (standard Magic Formula practice). A company missing Earnings
    Yield or the chosen ROC (e.g. non-positive EV or capital base) is
    likewise excluded — a NaN can't be meaningfully ranked. Requires
    `universe` to already have `Market Cap (Cr)` (i.e., called after
    merge_market_data()).
    """
    mcap = pd.to_numeric(universe["Market Cap (Cr)"], errors="coerce")
    eligible = universe[mcap > min_market_cap].copy()

    ev = pd.to_numeric(eligible["Market Cap (Cr)"], errors="coerce") + pd.to_numeric(
        eligible["TotalLiabExEquity Latest (Cr)"], errors="coerce"
    )
    pbit = pd.to_numeric(eligible["PBIT Latest (Cr)"], errors="coerce")
    roc = pd.to_numeric(eligible[roc_column], errors="coerce")

    eligible["Earnings Yield (%)"] = (_safe_divide(pbit, ev) * 100).round(2)
    eligible["ROC (%)"] = roc.round(2)

    ranked = eligible.dropna(subset=["Earnings Yield (%)", "ROC (%)"]).copy()
    ranked["EY Rank"] = ranked["Earnings Yield (%)"].rank(ascending=False)
    ranked["ROC Rank"] = ranked["ROC (%)"].rank(ascending=False)
    ranked["Total Rank"] = ranked["EY Rank"] + ranked["ROC Rank"]
    ranked["Magic Rank"] = ranked["Total Rank"].rank(ascending=True, method="min")

    return ranked.sort_values("Magic Rank")


def and_tri_state(a: pd.Series, b: pd.Series) -> pd.Series:
    """Three-valued AND of two tri-state (True/False/pd.NA) Series: False
    dominates (even over the other side's NA, since AND-ing with a definite
    False can never become True); otherwise NA if either side is NA; True only
    if both sides are True.
    """
    both_true = (a == True) & (b == True)  # noqa: E712
    either_false = (a == False) | (b == False)  # noqa: E712
    result = pd.Series(pd.NA, index=a.index, dtype=object)
    result[both_true] = True
    result[either_false & ~both_true] = False
    return result


def moat_score(passes_by_metric: dict[str, pd.Series]) -> pd.Series:
    """Sum of how many of the given per-metric pass Series are exactly True,
    per row. A metric with pd.NA (not enough data) or False contributes 0.
    """
    metrics = list(passes_by_metric.values())
    index = metrics[0].index
    score = pd.Series(0, index=index, dtype="int64")
    for passes in metrics:
        score = score + (passes == True).astype("int64")  # noqa: E712 (NA/False must not match)
    return score


def failure_detail(values: pd.Series, threshold: float, direction: str, consistency: str) -> str:
    """Explain why one company's screen check failed. `values` is that
    company's already-sliced Y1..Y{years} values for the row in question,
    with no missing years (call this only when the verdict is a definite
    False, not NA — a missing year means "not enough data", a different
    message the caller already handles).
    """
    if consistency == "median":
        median = values.median()
        return f"median {median:.2f}% vs threshold {threshold:.2f}%"

    cmp = (lambda v: v > threshold) if direction == "higher" else (lambda v: v < threshold)
    failing = [(y, v) for y, v in zip(range(1, len(values) + 1), values) if not cmp(v)]
    parts = ", ".join(f"Y{y} ({v:.2f}%)" for y, v in failing)
    return f"fails in {len(failing)}/{len(values)} year(s): {parts}"


def relative_valuation_passes(
    universe: pd.DataFrame, percentile: float = 0.25, min_companies: int = 5, fallback: float = 20.0
) -> tuple[pd.Series, pd.Series]:
    """Tri-state pass/fail for "cheap vs its own peers" on P/E: True if a
    company's PE is below its Basic Industry's `percentile`th percentile
    (default bottom quartile — the peer group's own cheapest tier), pd.NA if
    PE is missing or non-positive. Grouped by **Basic Industry** (the
    tightest of the 4 classification levels), not the coarser "Industry"
    column — a deliberate choice: "cheap vs peers" is only meaningful when
    the peers are genuinely comparable, which the broader "Industry" level
    can't guarantee. Non-positive PE (a loss-making company) is masked here
    rather than in merge_market_data(), which deliberately leaves PE as the
    vendor reports it for display elsewhere (e.g. Data Explorer's Market
    metrics) — this screen is the first caller for which a negative/zero PE
    is meaningless rather than just unusual. `fallback` (default 20 — a
    commonly-cited long-run-average-market P/E) is used the same way every
    MOAT_METRIC_CONFIG screen's "default" is: a flat, sensible absolute bar
    for a Basic Industry with too few peers (`min_companies`) to have a
    meaningful percentile of its own — not "nobody passes," matching how the
    rest of the app treats a thin industry.

    No Market Cap floor here — same "one comparison, caller ANDs the floor"
    split net_net_passes() already established. Returns (passes, thresholds)
    since pass/fail alone can't explain *how* cheap a failing company's own
    peer-group bar was.
    """
    pe = pd.to_numeric(universe["PE"], errors="coerce")
    pe = pe.where(pe > 0)
    temp = universe[["Basic Industry"]].assign(_PE=pe)
    thresholds = industry_scalar_thresholds(temp, "_PE", percentile, min_companies, fallback, group_col="Basic Industry")
    passes = scalar_metric_passes(pe, thresholds, "lower")
    return passes, thresholds


def relative_valuation_scatter_frame(
    universe: pd.DataFrame, quality_row: str, max_pe: float | None = None
) -> pd.DataFrame:
    """Symbol/Industry/quality-metric/PE/Market Cap, ready for a quality-vs-
    valuation scatter — pairs a quality screen's own metric against P/E, a
    comparison no single screen makes today (Relative Valuation and the
    quality screens never look at each other). Non-positive PE is masked to
    NaN, same convention as relative_valuation_passes() (a loss-making
    company has no meaningful P/E). `max_pe` (`None`/`0` = no cap) is a
    display-only ceiling to declutter extreme P/E outliers, same "0 = off"
    convention as every other Max field in the app.
    """
    quality_col = f"{quality_row} Y1 (%)"
    pe = pd.to_numeric(universe["PE"], errors="coerce")
    pe = pe.where(pe > 0)

    frame = pd.DataFrame({
        "Symbol": universe["Symbol"],
        "Industry": universe["Industry"],
        quality_col: pd.to_numeric(universe[quality_col], errors="coerce"),
        "PE": pe,
        "Market Cap (Cr)": pd.to_numeric(universe["Market Cap (Cr)"], errors="coerce"),
    })
    frame = frame.dropna(subset=[quality_col, "PE"])
    if max_pe:
        frame = frame[frame["PE"] <= max_pe]
    return frame


# Underestimated screen (SPEC - Underestimated screen.md): gated, then ranked.
# Every gate must pass (strict 7-year window, pd.NA if the window isn't full —
# no 5-year fallback) before a company is ranked by cheapness. Two tracks —
# non-financials (gates 1-14) and financials (gates 1-7 shared, then F8-F10
# instead of 8-14, since cash flow/ROCE/debt/operating-margin checks aren't
# meaningful for lenders). Config lists below carry only the gates that have
# an adjustable threshold — gates with no threshold (history-availability and
# "not stalled" checks) are pure code, driven by UNDERESTIMATED_GATE_LABELS
# for display instead.
UNDERESTIMATED_CHECKS = [
    {"key": "mcap_floor", "label": "Market Cap floor", "unit": "Cr", "default": 500.0, "direction": "higher"},
    {"key": "rev_growth", "label": "Revenue growth (7Y CAGR)", "unit": "%", "default": 10.0, "direction": "higher"},
    {"key": "net_growth", "label": "Profit growth (7Y CAGR)", "unit": "%", "default": 12.0, "direction": "higher"},
    {
        "key": "rev_consistency", "label": "Revenue consistency (years up, of 7)", "unit": "x", "default": 5.0,
        "direction": "higher",
    },
    {
        "key": "profit_consistency", "label": "Profit consistency (years up, of 7)", "unit": "x", "default": 4.0,
        "direction": "higher",
    },
    {"key": "cash_backing", "label": "Cash backing (7Y CFO / Net)", "unit": "x", "default": 0.70, "direction": "higher"},
    {
        "key": "roce", "label": "Return on capital (ROCE ex-cash, 7Y median)", "unit": "%", "default": 20.0,
        "direction": "higher",
    },
    {"key": "low_debt", "label": "Low debt (Borrowings / NetWorth)", "unit": "x", "default": 1.0, "direction": "lower"},
    {"key": "fresh_equity_nonfin", "label": "Little fresh equity", "unit": "%", "default": 20.0, "direction": "lower"},
    {
        "key": "cyclical_multiple", "label": "Not a cyclical peak (x of 10Y median OPM)", "unit": "x", "default": 1.3,
        "direction": "lower",
    },
    {
        "key": "one_off", "label": "Not a one-off (Other income / (Op. Profit + Other income))", "unit": "%",
        "default": 25.0, "direction": "lower",
    },
]

UNDERESTIMATED_FIN_CHECKS = [
    {"key": "roe", "label": "Return on equity (7Y median)", "unit": "%", "default": 12.0, "direction": "higher"},
    {"key": "fresh_equity_fin", "label": "Little fresh equity", "unit": "%", "default": 30.0, "direction": "lower"},
]

# Gate evaluation order per track, matching the spec's own table order — used
# both for the combined AND (reduce(and_tri_state, ...)) and for the funnel's
# remaining-count-per-gate and "first failing gate" detail text. Gates 1-7
# are shared verbatim between the two tracks (same underlying Series, not
# recomputed) — the two lists simply both name those 7 keys.
NONFIN_GATE_ORDER = [
    "mcap_floor", "history_window", "rev_growth", "net_growth", "rev_consistency",
    "always_profitable", "profit_consistency", "growth_not_stalled", "cash_backing",
    "roce", "low_debt", "fresh_equity_nonfin", "cyclical_multiple", "one_off",
]
FIN_GATE_ORDER = [
    "mcap_floor", "history_window", "rev_growth", "net_growth", "rev_consistency",
    "always_profitable", "profit_consistency", "profit_not_stalled_fin", "roe", "fresh_equity_fin",
]

UNDERESTIMATED_GATE_LABELS = {
    "mcap_floor": "1. Market Cap floor",
    "history_window": "2. 7-year history",
    "rev_growth": "3. Revenue growth",
    "net_growth": "4. Profit growth",
    "rev_consistency": "5. Revenue consistency",
    "always_profitable": "6. Always profitable",
    "profit_consistency": "7. Profit consistency",
    "growth_not_stalled": "8. Growth not stalled",
    "cash_backing": "9. Cash backing",
    "roce": "10. Return on capital",
    "low_debt": "11. Low debt",
    "fresh_equity_nonfin": "12. Little fresh equity",
    "cyclical_multiple": "13. Not a cyclical peak",
    "one_off": "14. Not a one-off",
    "profit_not_stalled_fin": "F8. Profit not stalled",
    "roe": "F9. Return on equity",
    "fresh_equity_fin": "F10. Little fresh equity",
}


def _fresh_equity_pct(universe: pd.DataFrame, years: int = 7) -> pd.Series:
    """max(0, (NetWorth Y1 - NetWorth Y{years+1}) - sum(Net Y1..Y{years})) /
    NetWorth Y1 * 100 — how much of a company's equity growth over the window
    came from fresh capital raised rather than retained profit (spec gates 12
    and F10 — same formula, different threshold). NaN unless NetWorth Y1,
    NetWorth Y{years+1} and every one of Net Y1..Y{years} are present.
    """
    net_cols = [f"Net Y{y} (Cr)" for y in range(1, years + 1)]
    net_worth1 = pd.to_numeric(universe["NetWorth Y1 (Cr)"], errors="coerce")
    net_worth_base = pd.to_numeric(universe[f"NetWorth Y{years + 1} (Cr)"], errors="coerce")
    net_sum = universe[net_cols].apply(pd.to_numeric, errors="coerce").sum(axis=1, min_count=years)
    fresh_equity = ((net_worth1 - net_worth_base) - net_sum).clip(lower=0)
    return _safe_divide(fresh_equity, net_worth1) * 100


def _consistency_gate(universe: pd.DataFrame, row: str, threshold, unit: str = "Cr", years: int = 7) -> pd.Series:
    """Tri-state: count of k in 1..years where `row` Yk > Y(k+1) is >=
    `threshold` (spec gates 5/7 — "count ... >= N of 7"). NA unless
    Y1..Y{years+1} are all present.
    """
    cols = [f"{row} Y{y} ({unit})" for y in range(1, years + 2)]
    has_full = universe[cols].notna().all(axis=1)
    count = pd.Series(0, index=universe.index, dtype="int64")
    for k in range(1, years + 1):
        count = count + (universe[f"{row} Y{k} ({unit})"] > universe[f"{row} Y{k + 1} ({unit})"]).astype("int64")
    meets = count.ge(threshold)
    result = pd.Series(pd.NA, index=universe.index, dtype=object)
    result[has_full] = meets[has_full]
    return result


def underestimated_passes(universe: pd.DataFrame, thresholds: dict) -> dict:
    """Tri-state (True/False/pd.NA) verdict for every gate of the
    "Underestimated" screen, for both tracks. Gates 1-7 are identical for
    both tracks (computed once, shared); gates 8-14 only apply to
    non-financials, F8-F10 only to financials — a financial-track company is
    simply never evaluated against 9/10/11/13/14 (excluded from
    FIN_GATE_ORDER), not computed-and-ignored. `thresholds` is keyed by
    UNDERESTIMATED_CHECKS'/UNDERESTIMATED_FIN_CHECKS' "key", falling back to
    each check's own "default" for a missing key.

    Returns {"nonfin": {gate_key: Series}, "fin": {gate_key: Series},
    "nonfin_combined": Series, "fin_combined": Series}.
    """

    def thresh(key: str, checks: list[dict]) -> float:
        if key in thresholds:
            return thresholds[key]
        return next(c["default"] for c in checks if c["key"] == key)

    mcap = pd.to_numeric(universe["Market Cap (Cr)"], errors="coerce")
    gate1 = scalar_metric_passes(mcap, thresh("mcap_floor", UNDERESTIMATED_CHECKS), "higher", inclusive=True)

    rev_y1 = pd.to_numeric(universe["Rev Y1 (Cr)"], errors="coerce")
    rev_y8 = pd.to_numeric(universe["Rev Y8 (Cr)"], errors="coerce")
    net_y1 = pd.to_numeric(universe["Net Y1 (Cr)"], errors="coerce")
    net_y8 = pd.to_numeric(universe["Net Y8 (Cr)"], errors="coerce")
    cagr7_rev = cagr_series(rev_y1, rev_y8, 7)
    cagr7_net = cagr_series(net_y1, net_y8, 7)

    gate2 = pd.Series(pd.NA, index=universe.index, dtype=object)
    gate2[cagr7_rev.notna() & cagr7_net.notna()] = True

    gate3 = scalar_metric_passes(cagr7_rev, thresh("rev_growth", UNDERESTIMATED_CHECKS), "higher", inclusive=True)
    gate4 = scalar_metric_passes(cagr7_net, thresh("net_growth", UNDERESTIMATED_CHECKS), "higher", inclusive=True)
    gate5 = _consistency_gate(universe, "Rev", thresh("rev_consistency", UNDERESTIMATED_CHECKS))
    gate6 = metric_moat_passes(
        universe, "Net", pd.Series(0.0, index=universe.index), "higher", "all_years", years=7, unit="Cr"
    )
    gate7 = _consistency_gate(universe, "Net", thresh("profit_consistency", UNDERESTIMATED_CHECKS))

    rev_ttm = pd.to_numeric(universe["Rev TTM (Cr)"], errors="coerce")
    net_ttm = pd.to_numeric(universe["Net TTM (Cr)"], errors="coerce")
    exp_ttm = pd.to_numeric(universe["Exp TTM (Cr)"], errors="coerce")
    rev_prior_ttm = pd.to_numeric(universe["Rev Prior TTM (Cr)"], errors="coerce")
    net_prior_ttm = pd.to_numeric(universe["Net Prior TTM (Cr)"], errors="coerce")

    # Gate 8/F8: when all four TTM/Prior-TTM values exist but Prior TTM Net
    # <= 0, this is a definite FAIL, not NA — the precondition exists to stop
    # a loss-to-profit turnaround trivially satisfying "growth not stalled";
    # since the data to evaluate it exists, the answer is real, not missing.
    gate8 = pd.Series(pd.NA, index=universe.index, dtype=object)
    has_gate8 = rev_ttm.notna() & net_ttm.notna() & rev_prior_ttm.notna() & net_prior_ttm.notna()
    condition8 = (rev_ttm > rev_prior_ttm) & (net_ttm > net_prior_ttm) & (net_prior_ttm > 0)
    gate8[has_gate8] = condition8[has_gate8]

    gate_f8 = pd.Series(pd.NA, index=universe.index, dtype=object)
    has_f8 = net_ttm.notna() & net_prior_ttm.notna()
    condition_f8 = (net_ttm > net_prior_ttm) & (net_prior_ttm > 0)
    gate_f8[has_f8] = condition_f8[has_f8]

    cfo_cols7 = [f"CFO Y{y} (Cr)" for y in range(1, 8)]
    net_cols7 = [f"Net Y{y} (Cr)" for y in range(1, 8)]
    cfo_sum7 = universe[cfo_cols7].apply(pd.to_numeric, errors="coerce").sum(axis=1, min_count=7)
    net_sum7 = universe[net_cols7].apply(pd.to_numeric, errors="coerce").sum(axis=1, min_count=7)
    cash_backing_ratio = _safe_divide(cfo_sum7, net_sum7)
    gate9 = scalar_metric_passes(
        cash_backing_ratio, thresh("cash_backing", UNDERESTIMATED_CHECKS), "higher", inclusive=True
    )

    gate10 = metric_moat_passes(
        universe, "ROCEExCash", pd.Series(thresh("roce", UNDERESTIMATED_CHECKS), index=universe.index),
        "higher", "median", years=7, inclusive=True,
    )

    debt_equity = pd.to_numeric(universe["DebtEquity Latest (%)"], errors="coerce")
    gate11 = scalar_metric_passes(
        debt_equity, thresh("low_debt", UNDERESTIMATED_CHECKS) * 100, "lower", inclusive=True
    )

    # Same formula for both tracks (fresh_equity_pct), just a different
    # threshold key/default per track (gate 12 vs F10).
    fresh_equity_pct = _fresh_equity_pct(universe, years=7)
    gate12 = scalar_metric_passes(
        fresh_equity_pct, thresh("fresh_equity_nonfin", UNDERESTIMATED_CHECKS), "lower", inclusive=True
    )

    opm_cols10 = [f"OPM Y{y} (%)" for y in range(1, 11)]
    opm_median10 = universe[opm_cols10].apply(pd.to_numeric, errors="coerce").median(axis=1)
    ttm_opm = _safe_divide(rev_ttm - exp_ttm, rev_ttm) * 100
    cyclical_threshold = thresh("cyclical_multiple", UNDERESTIMATED_CHECKS) * opm_median10
    gate13 = scalar_metric_passes(ttm_opm, cyclical_threshold, "lower", inclusive=True)

    # Gate 14: the one explicit house-convention exception — the spec says
    # "fail if the denominator is <= 0", not "insufficient data" — so this is
    # hand-written rather than routed through _safe_divide (which would mask
    # a <=0 denominator to NaN) + scalar_metric_passes (which would read that
    # NaN as pd.NA).
    op_y1 = pd.to_numeric(universe["OP Y1 (Cr)"], errors="coerce")
    oi_y1 = pd.to_numeric(universe["OI Y1 (Cr)"], errors="coerce")
    denom14 = op_y1 + oi_y1
    has_inputs14 = op_y1.notna() & oi_y1.notna()
    gate14 = pd.Series(pd.NA, index=universe.index, dtype=object)
    non_positive14 = has_inputs14 & (denom14 <= 0)
    gate14[non_positive14] = False
    positive14 = has_inputs14 & (denom14 > 0)
    gate14[positive14] = (oi_y1[positive14] / denom14[positive14] * 100).le(thresh("one_off", UNDERESTIMATED_CHECKS))

    gate_f9 = metric_moat_passes(
        universe, "ROE", pd.Series(thresh("roe", UNDERESTIMATED_FIN_CHECKS), index=universe.index),
        "higher", "median", years=7, inclusive=True,
    )
    gate_f10 = scalar_metric_passes(
        fresh_equity_pct, thresh("fresh_equity_fin", UNDERESTIMATED_FIN_CHECKS), "lower", inclusive=True
    )

    nonfin = {
        "mcap_floor": gate1, "history_window": gate2, "rev_growth": gate3, "net_growth": gate4,
        "rev_consistency": gate5, "always_profitable": gate6, "profit_consistency": gate7,
        "growth_not_stalled": gate8, "cash_backing": gate9, "roce": gate10, "low_debt": gate11,
        "fresh_equity_nonfin": gate12, "cyclical_multiple": gate13, "one_off": gate14,
    }
    fin = {
        "mcap_floor": gate1, "history_window": gate2, "rev_growth": gate3, "net_growth": gate4,
        "rev_consistency": gate5, "always_profitable": gate6, "profit_consistency": gate7,
        "profit_not_stalled_fin": gate_f8, "roe": gate_f9, "fresh_equity_fin": gate_f10,
    }
    nonfin_combined = reduce(and_tri_state, (nonfin[k] for k in NONFIN_GATE_ORDER))
    fin_combined = reduce(and_tri_state, (fin[k] for k in FIN_GATE_ORDER))

    return {"nonfin": nonfin, "fin": fin, "nonfin_combined": nonfin_combined, "fin_combined": fin_combined}


def underestimated_funnel(universe: pd.DataFrame, thresholds: dict) -> pd.DataFrame:
    """One row per gate (spec order, non-financial gates first then the 3
    financial-only replacements appended), with the count of companies in
    each track still eligible after that gate and every gate before it —
    shows which rule is doing the cutting. Gates 1-7 are shared by both
    tracks (identical Series, restricted to each track's own companies), so
    they appear once with both tracks' counts side by side rather than being
    duplicated across two separate funnel tables.
    """
    gates = underestimated_passes(universe, thresholds)
    is_financial = universe["Sector"] == "Financial Services"

    def remaining_counts(gate_dict: dict, order: list[str], mask: pd.Series) -> dict[str, int]:
        cumulative = None
        counts: dict[str, int] = {}
        for key in order:
            gate = gate_dict[key][mask]
            cumulative = gate if cumulative is None else and_tri_state(cumulative, gate)
            counts[key] = int((cumulative == True).sum())  # noqa: E712 (NA/False must not match)
        return counts

    nonfin_counts = remaining_counts(gates["nonfin"], NONFIN_GATE_ORDER, ~is_financial)
    fin_counts = remaining_counts(gates["fin"], FIN_GATE_ORDER, is_financial)

    ordered_keys = list(dict.fromkeys(NONFIN_GATE_ORDER + FIN_GATE_ORDER))
    rows = [
        {
            "Gate": UNDERESTIMATED_GATE_LABELS[key],
            "Non-financials remaining": nonfin_counts.get(key),
            "Financials remaining": fin_counts.get(key),
        }
        for key in ordered_keys
    ]
    return pd.DataFrame(rows)


def peer_median_with_fallback(universe: pd.DataFrame, value_col: str, min_companies: int = 5) -> pd.Series:
    """Median of `value_col` among peers sharing the company's Basic
    Industry, if that group has >= min_companies usable (non-NaN) values;
    else its Industry; else its Sector (which almost always clears
    min_companies). Computed over the WHOLE universe — every company with a
    usable value counts, not just gate survivors — so a caller that wants
    this only for survivors should slice the *result*, not `universe` itself.
    `industry_scalar_thresholds` can't be reused for this: it hides its own
    count-vs-min_companies decision internally (one level, a percentile, a
    flat fallback), so there's no way to tell from outside whether a row used
    the real quantile or its fallback — which is exactly what chaining a
    3-level cascade needs to know.
    """
    values = pd.to_numeric(universe[value_col], errors="coerce")

    def _median_and_count(group_col: str) -> tuple[pd.Series, pd.Series]:
        grouped = values.groupby(universe[group_col])
        return grouped.transform("median"), grouped.transform("count")

    bi_median, bi_count = _median_and_count("Basic Industry")
    industry_median, industry_count = _median_and_count("Industry")
    sector_median, _sector_count = _median_and_count("Sector")

    return bi_median.where(
        bi_count >= min_companies, industry_median.where(industry_count >= min_companies, sector_median)
    )


def underestimated_ranking(universe: pd.DataFrame, thresholds: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Valuation + Cheapness ranking for every gate survivor, one frame per
    track (non-financials use P/E, financials use P/B — different enough
    valuation bases that a single combined frame would need awkward column
    handling, and the UI shows them as two separate tables anyway).

    Own P/E = Market Cap / Net TTM (only when Net TTM > 0) — not the Market
    sheet's own PE, so every company is measured the same, TTM-anchored way.
    Growth for PEG = min(CAGR7(Net), CAGR3(Net)) (falling back to whichever
    side is non-NaN), NaN if the result is <= 0. Cheapness = rank(PEG) +
    rank(Relative measure), both with na_option="bottom" — a NaN PEG *or* a
    NaN Relative P/E (no peer group at any of the 3 levels has 5+ companies)
    ranks last, by the same logic.
    """
    gates = underestimated_passes(universe, thresholds)
    # underestimated_passes() computes both tracks' gates for every company
    # (so compute_universe_screens can pick the right one per company's own
    # Sector) — a company's *_combined verdict is only meaningful for its own
    # track, so the Sector mask below is what actually keeps e.g. a
    # non-financial company that happens to also clear every financial-track
    # gate out of the Financials table.
    is_financial = universe["Sector"] == "Financial Services"

    mcap = pd.to_numeric(universe["Market Cap (Cr)"], errors="coerce")
    net_ttm = pd.to_numeric(universe["Net TTM (Cr)"], errors="coerce")
    net_worth1 = pd.to_numeric(universe["NetWorth Y1 (Cr)"], errors="coerce")
    own_pe = _safe_divide(mcap, net_ttm).where(net_ttm > 0)
    own_pb = _safe_divide(mcap, net_worth1).where(net_worth1 > 0)

    rev_y1 = pd.to_numeric(universe["Rev Y1 (Cr)"], errors="coerce")
    rev_y8 = pd.to_numeric(universe["Rev Y8 (Cr)"], errors="coerce")
    net_y1 = pd.to_numeric(universe["Net Y1 (Cr)"], errors="coerce")
    net_y4 = pd.to_numeric(universe["Net Y4 (Cr)"], errors="coerce")
    net_y8 = pd.to_numeric(universe["Net Y8 (Cr)"], errors="coerce")
    cagr7_rev = cagr_series(rev_y1, rev_y8, 7)
    cagr7_net = cagr_series(net_y1, net_y8, 7)
    cagr3_net = cagr_series(net_y1, net_y4, 3)
    growth_for_peg = pd.concat([cagr7_net, cagr3_net], axis=1).min(axis=1, skipna=True)
    growth_for_peg = growth_for_peg.where(growth_for_peg > 0)
    peg = _safe_divide(own_pe, growth_for_peg)

    peer_frame = universe.assign(_OwnPE=own_pe, _OwnPB=own_pb)
    relative_pe = _safe_divide(own_pe, peer_median_with_fallback(peer_frame, "_OwnPE"))
    relative_pb = _safe_divide(own_pb, peer_median_with_fallback(peer_frame, "_OwnPB"))

    cfo_cols7 = [f"CFO Y{y} (Cr)" for y in range(1, 8)]
    net_cols7 = [f"Net Y{y} (Cr)" for y in range(1, 8)]
    cfo_sum7 = universe[cfo_cols7].apply(pd.to_numeric, errors="coerce").sum(axis=1, min_count=7)
    net_sum7 = universe[net_cols7].apply(pd.to_numeric, errors="coerce").sum(axis=1, min_count=7)
    cash_backing_pct = _safe_divide(cfo_sum7, net_sum7) * 100

    roce_median7 = universe[[f"ROCEExCash Y{y} (%)" for y in range(1, 8)]].apply(
        pd.to_numeric, errors="coerce"
    ).median(axis=1)
    roe_median7 = universe[[f"ROE Y{y} (%)" for y in range(1, 8)]].apply(
        pd.to_numeric, errors="coerce"
    ).median(axis=1)

    base = pd.DataFrame(
        {
            "Symbol": universe["Symbol"],
            "Basic Industry": universe["Basic Industry"],
            "Market Cap (Cr)": mcap,
            "Rev 7Y CAGR (%)": cagr7_rev,
            "Net 7Y CAGR (%)": cagr7_net,
            "CFO/Net (%)": cash_backing_pct,
            "PEG": peg,
            # A plain `<=`/`<` comparison against a NaN value evaluates to a
            # real False in pandas/numpy, not NaN — explicitly masking back to
            # NaN here is what makes style_tri_state show "—" instead of a
            # misleading "✗ Fail" for a company with no computable PEG.
            "PEG ≤ 1": (peg <= 1).where(peg.notna()),
        },
        index=universe.index,
    )

    def _finish(frame: pd.DataFrame, relative: pd.Series, relative_label: str) -> pd.DataFrame:
        frame = frame.copy()
        frame["Relative"] = relative.loc[frame.index]
        frame["Below peer median"] = (frame["Relative"] < 1).where(frame["Relative"].notna())
        frame["PEG Rank"] = frame["PEG"].rank(ascending=True, na_option="bottom")
        frame["Relative Rank"] = frame["Relative"].rank(ascending=True, na_option="bottom")
        frame["Cheapness"] = frame["PEG Rank"] + frame["Relative Rank"]
        frame["Rank"] = frame["Cheapness"].rank(ascending=True, method="min")
        frame = frame.rename(columns={"Relative": relative_label})
        return frame.sort_values("Rank")

    nonfin_frame = base.loc[(gates["nonfin_combined"] == True) & ~is_financial].copy()  # noqa: E712
    nonfin_frame["ROCE ex-cash 7Y median (%)"] = roce_median7.loc[nonfin_frame.index]
    nonfin_frame["Own P/E"] = own_pe.loc[nonfin_frame.index]
    nonfin_frame = _finish(nonfin_frame, relative_pe, "Relative P/E")
    nonfin_frame = nonfin_frame[
        ["Symbol", "Basic Industry", "Market Cap (Cr)", "Rev 7Y CAGR (%)", "Net 7Y CAGR (%)",
         "ROCE ex-cash 7Y median (%)", "CFO/Net (%)", "Own P/E", "Relative P/E", "PEG",
         "Below peer median", "PEG ≤ 1", "Rank"]
    ]

    fin_frame = base.loc[(gates["fin_combined"] == True) & is_financial].copy()  # noqa: E712
    fin_frame["ROE 7Y median (%)"] = roe_median7.loc[fin_frame.index]
    fin_frame["Own P/B"] = own_pb.loc[fin_frame.index]
    fin_frame = _finish(fin_frame, relative_pb, "Relative P/B")
    fin_frame = fin_frame[
        ["Symbol", "Basic Industry", "Market Cap (Cr)", "Rev 7Y CAGR (%)", "Net 7Y CAGR (%)",
         "ROE 7Y median (%)", "CFO/Net (%)", "Own P/B", "Relative P/B", "PEG",
         "Below peer median", "PEG ≤ 1", "Rank"]
    ]

    return nonfin_frame, fin_frame


# Every screen evaluate_screens_for_company()/portfolio_screen_overlay() report,
# in emission order — (Filter label, Group). A single source of truth so the
# "symbol not in cache" branch and the portfolio overlay's column list can't
# drift from each other or from the real per-screen logic below.
SCREEN_LABELS = (
    [("SSGR", "SSGR")]
    + [(cfg["label"], "Moats" if cfg["group"] == "moats" else "Nalanda's F") for cfg in MOAT_METRIC_CONFIG.values()]
    + [("CCP – Regular ROCE", "CCP"), ("CCP – Nalanda's F", "CCP"), ("Vijay Malik", "Vijay Malik")]
    + [(cfg["label"], "Vijay Malik Pro") for cfg in VIJAY_MALIK_PRO_CHECKS]
    + [("Net-Net – Full Current Assets", "Net-Net"), ("Net-Net – Cash+Inv+Rec", "Net-Net")]
    + [("Vantage", "Vantage")]
    + [("Magic Formula – Plain WC", "Magic Formula"), ("Magic Formula – Ex Cash", "Magic Formula")]
    + [("Relative Valuation (P/E)", "Valuation")]
    + [("Market Share – Growing", "Market Share"), ("Market Share – Declining", "Market Share")]
    + [("Underestimated", "Underestimated")]
)


def compute_universe_screens(universe: pd.DataFrame, overrides: dict) -> dict:
    """Universe-wide pass/fail Series (plus whatever intermediate objects
    each screen's failure-detail text needs) for every screen in
    SCREEN_LABELS, computed once. Originally extracted out of
    evaluate_screens_for_company() so a caller needing many companies'
    verdicts in one page render (portfolio_screen_overlay()) doesn't redo
    this ~2080-row computation once per company — every one of the
    functions called below (industry_metric_thresholds, metric_moat_passes,
    vijay_malik_passes, vijay_malik_pro_passes, net_net_passes,
    vantage_metrics, magic_formula_ranking, relative_valuation_passes) takes
    the *whole* universe and returns a full-length result, so this should
    only ever run once per rerun, not once per company. Public (not a
    leading-underscore helper) since `pages/screens.py`'s Insights tab also
    reuses it directly, for the same reason — e.g. Moats/Vijay Malik Pro
    Score for the score-distribution histogram, via moat_score() on
    `result["moat"]`/`result["vijay_malik_pro"]["per_check"]`.
    """
    result: dict = {}

    moat = {}
    for key, config in MOAT_METRIC_CONFIG.items():
        row_name = config["row"]
        override = overrides.get(key, {})
        use_industry = override.get("use_industry", True)
        manual = override.get("manual", config["default"])
        if use_industry:
            thresholds = industry_metric_thresholds(
                universe, row_name, config["percentile"], fallback=manual, consistency=config["consistency"]
            )
        else:
            thresholds = pd.Series(manual, index=universe.index)
        passes_all = metric_moat_passes(universe, row_name, thresholds, config["direction"], config["consistency"])
        moat[key] = (thresholds, passes_all)
    result["moat"] = moat

    ccp_overrides = overrides.get("ccp", {})
    roce_threshold = ccp_overrides.get("roce", 15)
    growth_threshold = ccp_overrides.get("growth", 10)
    years = ccp_overrides.get("years", 10)
    roce_thresh_s = pd.Series(roce_threshold, index=universe.index)
    growth_thresh_s = pd.Series(growth_threshold, index=universe.index)
    growth_passes_all = metric_moat_passes(universe, "RevGrowth", growth_thresh_s, "higher", "all_years", years)
    ccp = {
        "growth_passes_all": growth_passes_all,
        "roce_threshold": roce_threshold,
        "growth_threshold": growth_threshold,
        "years": years,
        "lists": {},
    }
    for label, roce_row in [("CCP – Regular ROCE", "ROCE"), ("CCP – Nalanda's F", "ROCEExCash")]:
        roce_passes_all = metric_moat_passes(universe, roce_row, roce_thresh_s, "higher", "all_years", years)
        combined = and_tri_state(roce_passes_all, growth_passes_all)
        ccp["lists"][label] = (combined, roce_passes_all, roce_row)
    result["ccp"] = ccp

    vm_thresholds = overrides.get("vijay_malik", {})
    vm_per_check, vm_combined = vijay_malik_passes(universe, vm_thresholds)
    result["vijay_malik"] = {"per_check": vm_per_check, "combined": vm_combined, "thresholds": vm_thresholds}

    vmp_thresholds = overrides.get("vijay_malik_pro", {})
    vmp_per_check = vijay_malik_pro_passes(universe, vmp_thresholds)
    result["vijay_malik_pro"] = {"per_check": vmp_per_check, "thresholds": vmp_thresholds}

    net_net_overrides = overrides.get("net_net", {})
    min_mcap = net_net_overrides.get("min_mcap", 0.0)
    mcap_series = pd.to_numeric(universe["Market Cap (Cr)"], errors="coerce")
    mcap_floor_passes = scalar_metric_passes(mcap_series, min_mcap, "higher")
    net_net = {"mcap_floor_passes": mcap_floor_passes, "min_mcap": min_mcap, "lists": {}}
    for label, ncav_column in [
        ("Net-Net – Full Current Assets", "NCAV Latest (Cr)"),
        ("Net-Net – Cash+Inv+Rec", "NCAVCashInvRec Latest (Cr)"),
    ]:
        core_passes = net_net_passes(universe, ncav_column)
        combined = and_tri_state(core_passes, mcap_floor_passes)
        net_net["lists"][label] = (combined, core_passes, ncav_column)
    result["net_net"] = net_net

    vantage_overrides = overrides.get("vantage", {})
    decay = vantage_overrides.get("decay", 0.85)
    rate = vantage_overrides.get("rate", 0.10)
    vantage_min_threshold = vantage_overrides.get("min_threshold", 0.0)
    vantage_max_threshold = vantage_overrides.get("max_threshold", 1.0)
    vantage_frame = vantage_metrics(universe, decay, rate)
    multiple = vantage_frame["Multiple"]
    above_min = scalar_metric_passes(multiple, vantage_min_threshold, "higher")
    below_max = scalar_metric_passes(multiple, vantage_max_threshold, "lower")
    result["vantage"] = {
        "passes": and_tri_state(above_min, below_max),
        "above_min": above_min,
        "below_max": below_max,
        "frame": vantage_frame,
        "min_threshold": vantage_min_threshold,
        "max_threshold": vantage_max_threshold,
    }

    magic_formula_overrides = overrides.get("magic_formula", {})
    min_market_cap = magic_formula_overrides.get("min_market_cap", 5000.0)
    magic_formula = {"min_market_cap": min_market_cap, "lists": {}}
    for label, roc_column in [
        ("Magic Formula – Plain WC", "MagicROC Latest (%)"),
        ("Magic Formula – Ex Cash", "MagicROCExCash Latest (%)"),
    ]:
        magic_formula["lists"][label] = magic_formula_ranking(universe, roc_column, min_market_cap)
    result["magic_formula"] = magic_formula

    relval_overrides = overrides.get("relative_valuation", {})
    relval_percentile = relval_overrides.get("percentile", 0.25)
    relval_min_mcap = relval_overrides.get("min_market_cap", 0.0)
    relval_core_passes, relval_thresholds = relative_valuation_passes(universe, relval_percentile)
    relval_mcap_floor_passes = scalar_metric_passes(mcap_series, relval_min_mcap, "higher")
    result["relative_valuation"] = {
        "passes": and_tri_state(relval_core_passes, relval_mcap_floor_passes),
        "core_passes": relval_core_passes,
        "mcap_floor_passes": relval_mcap_floor_passes,
        "thresholds": relval_thresholds,
        "percentile": relval_percentile,
        "min_market_cap": relval_min_mcap,
    }

    ms_overrides = overrides.get("market_share", {})
    ms_growing_threshold = ms_overrides.get("growing_threshold", 1.0)
    ms_declining_threshold = ms_overrides.get("declining_threshold", -1.0)
    ms_growing, ms_declining, ms_delta = market_share_movement_passes(
        universe, growing_threshold=ms_growing_threshold, declining_threshold=ms_declining_threshold
    )
    result["market_share"] = {
        "growing": ms_growing,
        "declining": ms_declining,
        "delta": ms_delta,
        "growing_threshold": ms_growing_threshold,
        "declining_threshold": ms_declining_threshold,
    }

    ue_overrides = overrides.get("underestimated", {})
    ue_thresholds = {
        check["key"]: ue_overrides.get(check["key"], check["default"])
        for check in UNDERESTIMATED_CHECKS + UNDERESTIMATED_FIN_CHECKS
    }
    ue_gates = underestimated_passes(universe, ue_thresholds)
    ue_is_financial = universe["Sector"] == "Financial Services"
    ue_combined = ue_gates["nonfin_combined"].where(~ue_is_financial, ue_gates["fin_combined"])
    result["underestimated"] = {
        "gates": ue_gates,
        "combined": ue_combined,
        "thresholds": ue_thresholds,
        "is_financial": ue_is_financial,
    }

    return result


def _underestimated_failure_detail(key: str, urow: pd.Series, thresholds: dict) -> str:
    """Short human-readable reason one gate of the Underestimated screen
    failed for one company, read from that company's own cached row. Most
    gates are a single value-vs-threshold comparison; a handful (consistency
    counts, the TTM-vs-prior-TTM checks, fresh equity, the cyclical-peak and
    one-off checks) need their own phrasing since the failure isn't just that.
    Only called when the gate's own tri-state verdict is a definite False —
    every value this reads is therefore already known to be present.
    """

    def num(col: str) -> float:
        return pd.to_numeric(pd.Series([urow[col]]), errors="coerce").iloc[0]

    def thresh(k: str, checks: list[dict]) -> float:
        if k in thresholds:
            return thresholds[k]
        return next(c["default"] for c in checks if c["key"] == k)

    if key == "mcap_floor":
        value, t = num("Market Cap (Cr)"), thresh(key, UNDERESTIMATED_CHECKS)
        return f"Market Cap ₹{value:.2f} Cr is below the floor ₹{t:.2f} Cr"

    if key in ("rev_growth", "net_growth"):
        row = "Rev" if key == "rev_growth" else "Net"
        cagr = _cagr_pct(num(f"{row} Y1 (Cr)"), num(f"{row} Y8 (Cr)"), 7)
        label = "Revenue" if row == "Rev" else "Profit"
        return f"{label} 7Y CAGR {cagr:.2f}% is below the threshold {thresh(key, UNDERESTIMATED_CHECKS):.2f}%"

    if key in ("rev_consistency", "profit_consistency"):
        row = "Rev" if key == "rev_consistency" else "Net"
        values = [num(f"{row} Y{y} (Cr)") for y in range(1, 9)]
        count = sum(1 for k in range(7) if values[k] > values[k + 1])
        label = "Revenue" if row == "Rev" else "Profit"
        return f"{label} rose in {count}/7 years, below the threshold {int(thresh(key, UNDERESTIMATED_CHECKS))}/7"

    if key == "always_profitable":
        losing_years = [y for y in range(1, 8) if not (num(f"Net Y{y} (Cr)") > 0)]
        return f"Net Profit was not positive in year(s): {', '.join(f'Y{y}' for y in losing_years)}"

    if key in ("growth_not_stalled", "profit_not_stalled_fin"):
        net_ttm, net_prior = num("Net TTM (Cr)"), num("Net Prior TTM (Cr)")
        if net_prior <= 0:
            return f"Prior-year TTM Net Profit ₹{net_prior:.2f} Cr was not positive"
        if key == "growth_not_stalled":
            rev_ttm, rev_prior = num("Rev TTM (Cr)"), num("Rev Prior TTM (Cr)")
            if not (rev_ttm > rev_prior):
                return f"TTM Revenue ₹{rev_ttm:.2f} Cr is not above the prior TTM ₹{rev_prior:.2f} Cr"
        return f"TTM Net Profit ₹{net_ttm:.2f} Cr is not above the prior TTM ₹{net_prior:.2f} Cr"

    if key == "cash_backing":
        cfo_sum = sum(num(f"CFO Y{y} (Cr)") for y in range(1, 8))
        net_sum = sum(num(f"Net Y{y} (Cr)") for y in range(1, 8))
        ratio = cfo_sum / net_sum if net_sum else float("nan")
        return f"7Y CFO/Net {ratio:.2f} is below the threshold {thresh(key, UNDERESTIMATED_CHECKS):.2f}"

    if key == "roce":
        values = pd.to_numeric(urow[[f"ROCEExCash Y{y} (%)" for y in range(1, 8)]], errors="coerce")
        return failure_detail(values, thresh(key, UNDERESTIMATED_CHECKS), "higher", "median")

    if key == "low_debt":
        value, t = num("DebtEquity Latest (%)"), thresh(key, UNDERESTIMATED_CHECKS) * 100
        return f"Debt/Equity {value:.2f}% is above the threshold {t:.2f}%"

    if key in ("fresh_equity_nonfin", "fresh_equity_fin"):
        checks = UNDERESTIMATED_CHECKS if key == "fresh_equity_nonfin" else UNDERESTIMATED_FIN_CHECKS
        net_worth1, net_worth8 = num("NetWorth Y1 (Cr)"), num("NetWorth Y8 (Cr)")
        net_sum = sum(num(f"Net Y{y} (Cr)") for y in range(1, 8))
        fresh_equity = max(0.0, (net_worth1 - net_worth8) - net_sum)
        pct = fresh_equity / net_worth1 * 100 if net_worth1 else float("nan")
        return f"Fresh equity {pct:.2f}% of NetWorth is above the threshold {thresh(key, checks):.2f}%"

    if key == "cyclical_multiple":
        opm_median = pd.Series([num(f"OPM Y{y} (%)") for y in range(1, 11)]).median()
        rev_ttm, exp_ttm = num("Rev TTM (Cr)"), num("Exp TTM (Cr)")
        ttm_opm = (rev_ttm - exp_ttm) / rev_ttm * 100 if rev_ttm else float("nan")
        multiple = thresh(key, UNDERESTIMATED_CHECKS)
        return (
            f"TTM OPM {ttm_opm:.2f}% is above {multiple:.2f}x the 10Y median OPM "
            f"{opm_median:.2f}% ({multiple * opm_median:.2f}%)"
        )

    if key == "one_off":
        op_y1, oi_y1 = num("OP Y1 (Cr)"), num("OI Y1 (Cr)")
        denom = op_y1 + oi_y1
        if denom <= 0:
            return f"Op. Profit + Other Income ₹{denom:.2f} Cr is not positive"
        ratio = oi_y1 / denom * 100
        return (
            f"Other income is {ratio:.2f}% of (Op. Profit + Other Income), "
            f"above the threshold {thresh(key, UNDERESTIMATED_CHECKS):.2f}%"
        )

    if key == "roe":
        values = pd.to_numeric(urow[[f"ROE Y{y} (%)" for y in range(1, 8)]], errors="coerce")
        return failure_detail(values, thresh(key, UNDERESTIMATED_FIN_CHECKS), "higher", "median")

    return "fails"


def evaluate_screens_for_company(universe: pd.DataFrame, symbol: str, overrides: dict) -> pd.DataFrame:
    """Evaluate every screen in SCREEN_LABELS for one company, using the same
    formulas `pages/screens.py` uses for the whole universe (via
    compute_universe_screens(), computed once per call). `overrides`
    (resolved by the caller from st.session_state, kept out of this function
    to stay UI-free): {config_key: {"use_industry": bool, "manual": float}}
    for every MOAT_METRIC_CONFIG key, plus "ccp": {"roce": float, "growth":
    float, "years": int}, "vijay_malik": {check["key"]: float, ...} for each
    of VIJAY_MALIK_CHECKS, "vijay_malik_pro": {check["key"]: float, ...} for
    each of VIJAY_MALIK_PRO_CHECKS (plus "tax_payout_min"/"tax_payout_max"
    for its one range check), "net_net": {"min_mcap": float} (the shared
    Market Cap floor both Net-Net lists apply on top of their own
    Mcap<NCAV comparison — mirrors how CCP's two ROCE variants share one
    revenue-growth check), "vantage": {"decay": float, "rate": float,
    "min_threshold": float, "max_threshold": float}, "magic_formula":
    {"min_market_cap": float} (the pre-ranking eligibility floor shared by
    both Magic Formula rankings), and "relative_valuation": {"percentile":
    float, "min_market_cap": float}. Returns one row per screen — Vijay Malik
    Pro's 9 checks each get their own row (not AND-ed into one, unlike Vijay
    Malik/CCP — same "each trait is its own row" convention as the Moats
    checks; the combined 0-9 Score is a Screens-page ranking concept only,
    never shown here): Filter, Group, Passes (True/False/pd.NA), Detail
    ("—" if passing, "not enough history"/"not enough data" if NA, else a
    failure explanation).
    """
    columns = ["Filter", "Group", "Passes", "Detail"]
    match = universe.loc[universe["Symbol"] == symbol]
    if match.empty:
        rows = [
            (label, group, pd.NA, "not in Screens cache — click Refresh on the Screens page")
            for label, group in SCREEN_LABELS
        ]
        return pd.DataFrame(rows, columns=columns)

    idx = match.index[0]
    urow = match.iloc[0]
    rows = []
    shared = compute_universe_screens(universe, overrides)

    ssgr_pct, rev_cagr = urow["SSGR (%)"], urow["Rev 10Y CAGR (%)"]
    ssgr_passes = urow["SSGR Passes"]
    if pd.isna(ssgr_passes):
        ssgr_detail = "not enough history"
    elif ssgr_passes:
        ssgr_detail = "—"
    else:
        ssgr_detail = f"SSGR {ssgr_pct:.2f}% is not above the 10-year revenue CAGR {rev_cagr:.2f}%"
    rows.append(("SSGR", "SSGR", ssgr_passes, ssgr_detail))

    for key, config in MOAT_METRIC_CONFIG.items():
        row_name = config["row"]
        thresholds, passes_all = shared["moat"][key]
        passes = passes_all.loc[idx]
        threshold_value = thresholds.loc[idx]

        if pd.isna(passes):
            detail = "not enough history"
        elif passes:
            detail = "—"
        else:
            values = pd.to_numeric(urow[[f"{row_name} Y{y} (%)" for y in range(1, 11)]], errors="coerce")
            detail = failure_detail(values, threshold_value, config["direction"], config["consistency"])

        group = "Moats" if config["group"] == "moats" else "Nalanda's F"
        rows.append((config["label"], group, passes, detail))

    ccp = shared["ccp"]
    growth_passes_all = ccp["growth_passes_all"]
    roce_threshold = ccp["roce_threshold"]
    growth_threshold = ccp["growth_threshold"]
    years = ccp["years"]
    for label, roce_row in [("CCP – Regular ROCE", "ROCE"), ("CCP – Nalanda's F", "ROCEExCash")]:
        combined, roce_passes_all, _ = ccp["lists"][label]
        passes = combined.loc[idx]

        if pd.isna(passes):
            detail = "not enough history"
        elif passes:
            detail = "—"
        else:
            reasons = []
            if roce_passes_all.loc[idx] is False:
                values = pd.to_numeric(urow[[f"{roce_row} Y{y} (%)" for y in range(1, years + 1)]], errors="coerce")
                reasons.append(f"ROCE: {failure_detail(values, roce_threshold, 'higher', 'all_years')}")
            if growth_passes_all.loc[idx] is False:
                values = pd.to_numeric(urow[[f"RevGrowth Y{y} (%)" for y in range(1, years + 1)]], errors="coerce")
                reasons.append(f"Revenue growth: {failure_detail(values, growth_threshold, 'higher', 'all_years')}")
            detail = "; ".join(reasons) if reasons else "not enough history"

        rows.append((label, "CCP", passes, detail))

    vm_thresholds = shared["vijay_malik"]["thresholds"]
    vm_per_check = shared["vijay_malik"]["per_check"]
    vm_passes = shared["vijay_malik"]["combined"].loc[idx]

    if pd.isna(vm_passes):
        vm_detail = "not enough data"
    elif vm_passes:
        vm_detail = "—"
    else:
        reasons = []
        for check in VIJAY_MALIK_CHECKS:
            if vm_per_check[check["key"]].loc[idx] is False:
                value = pd.to_numeric(pd.Series([urow[check["column"]]]), errors="coerce").iloc[0]
                threshold = vm_thresholds.get(check["key"], check["default"])
                cmp_word = "above" if check["direction"] == "higher" else "below"
                reasons.append(
                    f"{check['label']}: {value:.2f}{check['unit']} is not {cmp_word} the threshold {threshold:.2f}{check['unit']}"
                )
        vm_detail = "; ".join(reasons) if reasons else "not enough data"

    rows.append(("Vijay Malik", "Vijay Malik", vm_passes, vm_detail))

    vmp_thresholds = shared["vijay_malik_pro"]["thresholds"]
    vmp_per_check = shared["vijay_malik_pro"]["per_check"]
    for check in VIJAY_MALIK_PRO_CHECKS:
        key = check["key"]
        passes = vmp_per_check[key].loc[idx]

        if pd.isna(passes):
            detail = "not enough history" if check["type"] == "consistency" else "not enough data"
        elif passes:
            detail = "—"
        elif check["type"] == "range":
            value = pd.to_numeric(pd.Series([urow[check["column"]]]), errors="coerce").iloc[0]
            min_threshold = vmp_thresholds.get(f"{key}_min", check["default_min"])
            max_threshold = vmp_thresholds.get(f"{key}_max", check["default_max"])
            if value < min_threshold:
                detail = f"{check['label']} {value:.2f}{check['unit']} is not above {min_threshold:.2f}{check['unit']}"
            else:
                detail = f"{check['label']} {value:.2f}{check['unit']} is not below {max_threshold:.2f}{check['unit']}"
        elif check["type"] == "consistency":
            threshold = vmp_thresholds.get(key, check["default"])
            values = pd.to_numeric(
                urow[[f"{check['row']} Y{y} ({check['unit']})" for y in range(1, 11)]], errors="coerce"
            )
            detail = failure_detail(values, threshold, check["direction"], "all_years")
        else:  # scalar
            value = pd.to_numeric(pd.Series([urow[check["column"]]]), errors="coerce").iloc[0]
            threshold = vmp_thresholds.get(key, check["default"])
            cmp_word = "above" if check["direction"] == "higher" else "below"
            detail = (
                f"{check['label']} {value:.2f}{check['unit']} is not {cmp_word} "
                f"the threshold {threshold:.2f}{check['unit']}"
            )

        rows.append((check["label"], "Vijay Malik Pro", passes, detail))

    net_net = shared["net_net"]
    min_mcap = net_net["min_mcap"]
    mcap_floor_passes = net_net["mcap_floor_passes"]
    for label, ncav_column in [
        ("Net-Net – Full Current Assets", "NCAV Latest (Cr)"),
        ("Net-Net – Cash+Inv+Rec", "NCAVCashInvRec Latest (Cr)"),
    ]:
        combined, core_passes, _ = net_net["lists"][label]
        passes = combined.loc[idx]

        if pd.isna(passes):
            detail = "not enough data"
        elif passes:
            detail = "—"
        else:
            reasons = []
            if core_passes.loc[idx] is False:
                mcap_val, ncav_val = urow["Market Cap (Cr)"], urow[ncav_column]
                reasons.append(f"Market Cap ₹{mcap_val:.2f} Cr is not below NCAV ₹{ncav_val:.2f} Cr")
            if mcap_floor_passes.loc[idx] is False:
                mcap_val = urow["Market Cap (Cr)"]
                reasons.append(f"Market Cap ₹{mcap_val:.2f} Cr is not above the floor ₹{min_mcap:.2f} Cr")
            detail = "; ".join(reasons) if reasons else "not enough data"

        rows.append((label, "Net-Net", passes, detail))

    vantage = shared["vantage"]
    vantage_frame = vantage["frame"]
    above_min = vantage["above_min"]
    below_max = vantage["below_max"]
    vantage_min_threshold = vantage["min_threshold"]
    vantage_max_threshold = vantage["max_threshold"]
    vantage_passes = vantage["passes"].loc[idx]

    if pd.isna(vantage_passes):
        vantage_detail = "not enough data"
    elif vantage_passes:
        vantage_detail = "—"
    else:
        multiple_val = vantage_frame.loc[idx, "Multiple"]
        mcap_val, tv_val = urow["Market Cap (Cr)"], vantage_frame.loc[idx, "Total Value (Cr)"]
        reasons = []
        if above_min.loc[idx] is False:
            reasons.append(
                f"Multiple {multiple_val:.2f} (Market Cap ₹{mcap_val:.2f} Cr / Total Value ₹{tv_val:.2f} Cr) "
                f"is not above {vantage_min_threshold:.2f} (Total Value is negative — Loan swamps Cash)"
                if tv_val < 0
                else f"Multiple {multiple_val:.2f} is not above {vantage_min_threshold:.2f}"
            )
        if below_max.loc[idx] is False:
            reasons.append(f"Multiple {multiple_val:.2f} is not below {vantage_max_threshold:.2f}")
        vantage_detail = "; ".join(reasons) if reasons else "not enough data"

    rows.append(("Vantage", "Vantage", vantage_passes, vantage_detail))

    magic_formula = shared["magic_formula"]
    min_market_cap = magic_formula["min_market_cap"]
    for label, roc_column in [
        ("Magic Formula – Plain WC", "MagicROC Latest (%)"),
        ("Magic Formula – Ex Cash", "MagicROCExCash Latest (%)"),
    ]:
        ranked = magic_formula["lists"][label]

        if idx in ranked.index:
            magic_rank = ranked.loc[idx, "Magic Rank"]
            if magic_rank <= 10:
                mf_passes, mf_detail = True, "—"
            else:
                ey_val, roc_val = ranked.loc[idx, "Earnings Yield (%)"], ranked.loc[idx, "ROC (%)"]
                mf_passes = False
                mf_detail = (
                    f"Ranked #{int(magic_rank)} of {len(ranked)} (EY {ey_val:.2f}%, ROC {roc_val:.2f}%) "
                    "— outside the top 10"
                )
        else:
            mf_passes = pd.NA
            mcap_val = pd.to_numeric(pd.Series([urow["Market Cap (Cr)"]]), errors="coerce").iloc[0]
            if pd.notna(mcap_val) and mcap_val <= min_market_cap:
                mf_detail = f"Market Cap ₹{mcap_val:.2f} Cr is not above the floor ₹{min_market_cap:.2f} Cr"
            else:
                mf_detail = "not enough data"

        rows.append((label, "Magic Formula", mf_passes, mf_detail))

    relval = shared["relative_valuation"]
    relval_passes = relval["passes"].loc[idx]
    if pd.isna(relval_passes):
        relval_detail = "not enough data"
    elif relval_passes:
        relval_detail = "—"
    else:
        reasons = []
        if relval["core_passes"].loc[idx] is False:
            pe_val = pd.to_numeric(pd.Series([urow["PE"]]), errors="coerce").iloc[0]
            threshold_val = relval["thresholds"].loc[idx]
            reasons.append(
                f"PE {pe_val:.2f} is not below the industry's {int(relval['percentile'] * 100)}th "
                f"percentile {threshold_val:.2f}"
            )
        if relval["mcap_floor_passes"].loc[idx] is False:
            mcap_val = urow["Market Cap (Cr)"]
            reasons.append(f"Market Cap ₹{mcap_val:.2f} Cr is not above the floor ₹{relval['min_market_cap']:.2f} Cr")
        relval_detail = "; ".join(reasons) if reasons else "not enough data"

    rows.append(("Relative Valuation (P/E)", "Valuation", relval_passes, relval_detail))

    ms = shared["market_share"]
    ms_delta_val = ms["delta"].loc[idx]
    for label, key, threshold, cmp_word in [
        ("Market Share – Growing", "growing", ms["growing_threshold"], "above"),
        ("Market Share – Declining", "declining", ms["declining_threshold"], "below"),
    ]:
        ms_passes = ms[key].loc[idx]
        if pd.isna(ms_passes):
            ms_detail = "not enough peer data in this Basic Industry"
        elif ms_passes:
            ms_detail = "—"
        else:
            ms_detail = f"Share Δ {ms_delta_val:+.2f}pp is not {cmp_word} the threshold {threshold:+.2f}pp"
        rows.append((label, "Market Share", ms_passes, ms_detail))

    ue = shared["underestimated"]
    ue_passes = ue["combined"].loc[idx]
    if pd.isna(ue_passes):
        ue_detail = "not enough history"
    elif ue_passes:
        ue_detail = "—"
    else:
        ue_is_financial = ue["is_financial"].loc[idx]
        order = FIN_GATE_ORDER if ue_is_financial else NONFIN_GATE_ORDER
        gate_dict = ue["gates"]["fin"] if ue_is_financial else ue["gates"]["nonfin"]
        first_failed = next(key for key in order if gate_dict[key].loc[idx] is False)
        ue_detail = (
            f"{UNDERESTIMATED_GATE_LABELS[first_failed]}: "
            f"{_underestimated_failure_detail(first_failed, urow, ue['thresholds'])}"
        )
    rows.append(("Underestimated", "Underestimated", ue_passes, ue_detail))

    return pd.DataFrame(rows, columns=columns)


def portfolio_screen_overlay(
    universe: pd.DataFrame, holdings: pd.DataFrame, overrides: dict | None = None, shared: dict | None = None
) -> pd.DataFrame:
    """Every screen's pass/fail for every portfolio holding — one row per
    holding, one column per screen (the same labels SCREEN_LABELS/
    evaluate_screens_for_company use), plus a "Screens Passed" count (reuses
    moat_score() — True cells only, pd.NA/False both contribute 0).

    Calls compute_universe_screens() once (not once per holding) and slices
    each precomputed Series per holding — looping evaluate_screens_for_company
    itself here would redo its full universe-wide computation once per
    holding, which for a few dozen holdings is dozens of Screens-page-equivalent
    reruns in a single page render. A holding symbol not present in `universe`
    gets pd.NA for every screen, mirroring evaluate_screens_for_company's own
    not-found branch.

    `shared` lets a caller that already ran compute_universe_screens() (with
    the same `overrides`) pass its result in rather than recomputing it — the
    screen-history snapshot (history.build_screen_snapshot) needs both this
    matrix and the scores/ranks in that same result.
    """
    overrides = overrides or {}
    if shared is None:
        shared = compute_universe_screens(universe, overrides)
    screen_columns = [label for label, _ in SCREEN_LABELS]

    # First universe row per Symbol, built once — a per-holding boolean scan
    # would be O(n^2) when `holdings` is the whole universe (the snapshot).
    first_index: dict = {}
    for idx, symbol in universe["Symbol"].items():
        first_index.setdefault(symbol, idx)

    rows = []
    for symbol in holdings["Symbol"]:
        if symbol not in first_index:
            rows.append({"Symbol": symbol, **{label: pd.NA for label in screen_columns}})
            continue

        idx = first_index[symbol]
        row: dict = {"Symbol": symbol, "SSGR": universe.loc[idx, "SSGR Passes"]}

        for key, config in MOAT_METRIC_CONFIG.items():
            _, passes_all = shared["moat"][key]
            row[config["label"]] = passes_all.loc[idx]

        for label in ["CCP – Regular ROCE", "CCP – Nalanda's F"]:
            combined, _, _ = shared["ccp"]["lists"][label]
            row[label] = combined.loc[idx]

        row["Vijay Malik"] = shared["vijay_malik"]["combined"].loc[idx]

        for check in VIJAY_MALIK_PRO_CHECKS:
            row[check["label"]] = shared["vijay_malik_pro"]["per_check"][check["key"]].loc[idx]

        for label in ["Net-Net – Full Current Assets", "Net-Net – Cash+Inv+Rec"]:
            combined, _, _ = shared["net_net"]["lists"][label]
            row[label] = combined.loc[idx]

        row["Vantage"] = shared["vantage"]["passes"].loc[idx]

        for label in ["Magic Formula – Plain WC", "Magic Formula – Ex Cash"]:
            ranked = shared["magic_formula"]["lists"][label]
            row[label] = bool(ranked.loc[idx, "Magic Rank"] <= 10) if idx in ranked.index else pd.NA

        row["Relative Valuation (P/E)"] = shared["relative_valuation"]["passes"].loc[idx]

        row["Market Share – Growing"] = shared["market_share"]["growing"].loc[idx]
        row["Market Share – Declining"] = shared["market_share"]["declining"].loc[idx]

        row["Underestimated"] = shared["underestimated"]["combined"].loc[idx]

        rows.append(row)

    result = pd.DataFrame(rows, columns=["Symbol", *screen_columns])
    result["Screens Passed"] = moat_score({label: result[label] for label in screen_columns})
    return result


def load_universe_cache(path: str = UNIVERSE_CACHE_FILE) -> pd.DataFrame | None:
    """Persisted universe-wide screen results, or None if never computed yet."""
    if not os.path.exists(path):
        return None
    return pd.read_csv(path)


def save_universe_cache(df: pd.DataFrame, path: str = UNIVERSE_CACHE_FILE) -> None:
    df.to_csv(path, index=False)


CPI_BASKET_CATEGORIES = [
    "Food and beverages",
    "Pan, tobacco and intoxicants",
    "Clothing and footwear",
    "Housing, water, electricity, gas, and other fuels",
    "Furnishings, household equipment and routine household maintenance",
    "Health",
    "Transport",
    "Information and communication",
    "Recreation, sport and culture",
    "Education services",
    "Restaurants and accomodation services",
    "Personal care, social protection and miscellaneous goods and services",
]


def macro_table(sheets: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Macro sheet transposed so parameters are columns and dates are rows."""
    df = sheets["Macro"].set_index("Parameter")
    return df.T


def _numeric_column(table: pd.DataFrame, name: str) -> pd.Series:
    """Numeric version of one column of a macro_table-shaped frame (date-indexed
    rows, most-recent-first), or all-NaN (indexed like `table`) if the
    parameter is absent — the column-oriented counterpart to _numeric_row.
    """
    if name not in table.columns:
        return pd.Series(float("nan"), index=table.index, dtype="float64")
    return pd.to_numeric(table[name], errors="coerce")


def macro_trend_frame(table: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    """Select columns from a macro_table-shaped frame and reverse to
    chronological (oldest-first) order for a line chart — the column-oriented
    analogue of build_trend_frame (which reverses IS/BS's *columns*/periods;
    here it's macro_table's *rows*/dates that get reversed, since the shape is
    transposed relative to IS/BS). A column absent from `table` comes back
    all-NaN rather than raising, same convention as build_trend_frame.
    """
    chronological = list(reversed(table.index))
    data = {col: _numeric_column(table, col).reindex(chronological) for col in columns}
    return pd.DataFrame(data, index=chronological)


def macro_yoy_frame(table: pd.DataFrame, columns: list[str], periods_back: int = 12) -> pd.DataFrame:
    """Year-over-year (or, for a different `periods_back`, N-period) % change
    of selected macro_table columns, in chronological (oldest-first) order for
    a line chart — the % analogue of macro_trend_frame. Each date's value is
    compared to the reading `periods_back` rows earlier in this monthly sheet
    (12 = a year ago); NaN wherever that earlier reading doesn't exist yet — a
    gap that closes on its own as more months are appended to the Macro sheet.
    """
    chronological = list(reversed(table.index))
    data = {}
    for col in columns:
        values = _numeric_column(table, col).reindex(chronological)
        prior = values.shift(periods_back)
        data[col] = _safe_divide(values - prior, prior) * 100
    return pd.DataFrame(data, index=chronological)


MACRO_SNAPSHOT_COLUMNS = [
    "Parameter", "Latest Date", "Latest Value", "Prior Date", "Prior Value", "Change", "Change (%)",
]


def macro_latest_snapshot(table: pd.DataFrame) -> pd.DataFrame:
    """One row per parameter (table's columns) summarizing its two most recent
    non-null readings, found independently per parameter since different
    parameters can have different numbers of non-null readings (e.g. GDP is
    quarterly, so its most-recent column is often NaN while monthly
    parameters are current — "Latest" means the newest non-null reading, not
    just table's first row).

    Latest Value / Latest Date = the newest non-null reading and its date
    Prior Value / Prior Date = the next-newest non-null reading before that
    Change = Latest Value - Prior Value
    Change (%) = Change / Prior Value * 100

    A parameter needs >=1 non-null reading for Latest, >=2 for
    Prior/Change/Change (%); short of that, those fields are NaN.
    """
    rows = []
    for param in table.columns:
        non_null = _numeric_column(table, param).dropna()  # table's row order: most-recent-first

        latest_date = non_null.index[0] if len(non_null) >= 1 else float("nan")
        latest_value = non_null.iloc[0] if len(non_null) >= 1 else float("nan")
        prior_date = non_null.index[1] if len(non_null) >= 2 else float("nan")
        prior_value = non_null.iloc[1] if len(non_null) >= 2 else float("nan")

        if len(non_null) >= 2:
            change = round(latest_value - prior_value, 2)
            change_pct = round(change / prior_value * 100, 2) if prior_value != 0 else float("nan")
        else:
            change = float("nan")
            change_pct = float("nan")

        rows.append({
            "Parameter": param, "Latest Date": latest_date, "Latest Value": latest_value,
            "Prior Date": prior_date, "Prior Value": prior_value, "Change": change, "Change (%)": change_pct,
        })

    return pd.DataFrame(rows, columns=MACRO_SNAPSHOT_COLUMNS)


CPI_BASKET_RANKING_COLUMNS = [
    "Category", "Earliest Date", "Earliest Value", "Latest Date", "Latest Value", "Change (%)",
]


def cpi_basket_ranking(table: pd.DataFrame) -> pd.DataFrame:
    """CPI_BASKET_CATEGORIES ranked by cumulative % change from each
    category's earliest available reading to its latest (independently per
    category, like macro_latest_snapshot) — descending, biggest mover first.
    With only a handful of months of history, earliest-to-latest is more
    meaningful than a single month-over-month change.

    Change (%) = (Latest Value - Earliest Value) / Earliest Value * 100
    NaN (sorted last) for a category with fewer than 2 non-null readings, or
    absent from `table` entirely.
    """
    rows = []
    for category in CPI_BASKET_CATEGORIES:
        non_null = _numeric_column(table, category).dropna()  # most-recent-first order

        if len(non_null) >= 2:
            latest_date, latest_value = non_null.index[0], non_null.iloc[0]
            earliest_date, earliest_value = non_null.index[-1], non_null.iloc[-1]
            change_pct = (
                round((latest_value - earliest_value) / earliest_value * 100, 2)
                if earliest_value != 0 else float("nan")
            )
        else:
            latest_date = non_null.index[0] if len(non_null) == 1 else float("nan")
            latest_value = non_null.iloc[0] if len(non_null) == 1 else float("nan")
            earliest_date, earliest_value, change_pct = float("nan"), float("nan"), float("nan")

        rows.append({
            "Category": category, "Earliest Date": earliest_date, "Earliest Value": earliest_value,
            "Latest Date": latest_date, "Latest Value": latest_value, "Change (%)": change_pct,
        })

    result = pd.DataFrame(rows, columns=CPI_BASKET_RANKING_COLUMNS)
    return result.sort_values("Change (%)", ascending=False, na_position="last").reset_index(drop=True)


def pmi_status(value: float) -> str:
    """Translate a PMI diffusion-index reading into its industry-standard
    status: "Expansion" (>50), "Contraction" (<50), "No Change" (==50), or
    "—" if `value` is NaN.
    """
    if pd.isna(value):
        return "—"
    if value > 50:
        return "Expansion"
    if value < 50:
        return "Contraction"
    return "No Change"
