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

# Absolute paths, so they work whatever folder the app or a script is started from
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_FOLDER = os.path.join(PROJECT_ROOT, "data")  # generated files: the universe cache and screen history
RAW_FILE = os.path.join(PROJECT_ROOT, "Raw data.xlsx")
UNIVERSE_CACHE_FILE = os.path.join(DATA_FOLDER, "universe_cache.csv")

WIDE_SHEETS = ("Quarter", "IS", "BS")
COL_RE = re.compile(r"^([A-Za-z]+)-(.+)$")
YEAR_RE = re.compile(r"(\d{2})$")
INTERIM_PERIOD_RE = re.compile(r"H[12]$")

# Net Profit ("Net") is reported in crores; NOS (BS) is an absolute share
# count. 1 crore = 1e7, so this converts crores to rupees for EPS.
CRORE = 10_000_000

# Return ratios (ROCE, ROCEExCash, MagicROC, MagicROCExCash, ROE) are bounded
# to [FLOOR, CAP] %. A zero/negative capital base gives CAP when profit is
# positive (the business runs on other people's money) and FLOOR when it isn't
# (a negative / negative ratio would otherwise read as a positive return). See
# _bounded_return_ratio and "SPEC 1 - Return ratios when capital is tiny or
# negative.md".
RETURN_RATIO_CAP = 200.0     # %: highest value any return ratio is reported as
RETURN_RATIO_FLOOR = -100.0  # %: lowest value

# The Sector value (and Macro-economic Sector value) for lenders and insurers.
FINANCIAL_SECTOR = "Financial Services"
# Sectors the Magic Formula never ranks (Greenblatt excludes financials and utilities).
MAGIC_FORMULA_EXCLUDED_SECTORS = (FINANCIAL_SECTOR, "Power", "Utilities")
# Treat Invest as excess cash in the Magic Formula EV too (off: the workbook
# doesn't separate liquid from strategic investments).
MAGIC_FORMULA_SUBTRACT_INVEST = False
# Default Market Cap floor (₹ Cr) for the Magic Formula ranking.
MAGIC_FORMULA_DEFAULT_MIN_MARKET_CAP = 2000.0

# Ratio row -> (profit row, capital-base row, base label, ratio label), for the
# three ratios Data Explorer explains year by year. MagicROC/MagicROCExCash are
# bounded the same way but their base isn't kept as its own row.
RETURN_RATIO_EXPLAINED = {
    "ROE": ("Net", "NetWorth", "net worth", "ROE"),
    "ROCE": ("PBIT", "CapitalEmployed", "capital employed", "ROCE"),
    "ROCEExCash": ("PBIT", "CapitalEmployedExCash", "capital employed ex-cash", "ROCE ex-cash"),
}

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
    OpEBIT = OP - Dep      (operating EBIT: PBIT without other income, which can
                            carry one-off gains; used by the Magic Formula)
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
    table.loc["OpEBIT"] = op - dep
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
    flow_metrics = ("Rev", "Exp", "OI", "Int", "Dep", "Net", "OP", "PBIT", "OpEBIT", "PBT")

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


QUARTER_CORE_ROWS = ("Rev", "Exp", "OI", "Dep", "Net")


def _quarter_is_empty(quarterly_table: pd.DataFrame, column) -> bool:
    """A quarter with no results: every core P&L line blank or zero (the
    workbook zero-fills some unfiled quarters rather than leaving them blank)."""
    values = [_numeric_row(quarterly_table, row).get(column, np.nan) for row in QUARTER_CORE_ROWS]
    return all(pd.isna(v) or v == 0 for v in values)


def op_ebit_ttm(quarterly_table: pd.DataFrame) -> float:
    """Operating EBIT (OP - Dep) summed over the 4 most recent quarters with
    results. A leading empty quarter (results not filed yet) is skipped; the 4
    quarters after it must all have results, else NaN (the caller then falls
    back to the latest annual figure)."""
    if quarterly_table.empty:
        return float("nan")
    columns = list(quarterly_table.columns)
    if columns and _quarter_is_empty(quarterly_table, columns[0]):
        columns = columns[1:]
    window = columns[:4]
    if len(window) < 4 or any(_quarter_is_empty(quarterly_table, c) for c in window):
        return float("nan")
    values = _numeric_row(quarterly_table, "OpEBIT").reindex(window)
    return float(values.sum(min_count=4))


def _safe_divide(numerator: pd.Series, denominator: pd.Series) -> pd.Series:
    """Elementwise numerator/denominator, NaN where the denominator is NaN or 0.

    Negative denominators pass through unchanged — unlike CAGR's root operation,
    a plain ratio with a negative denominator is still mathematically meaningful.
    """
    result = numerator / denominator
    return result.mask(denominator.isna() | (denominator == 0))


def _bounded_return_ratio(profit: pd.Series, base: pd.Series) -> tuple[pd.Series, pd.Series]:
    """A return ratio (profit / capital base, %) bounded to
    [RETURN_RATIO_FLOOR, RETURN_RATIO_CAP]. Returns (bounded, raw).

    base > 0           -> profit / base * 100, clipped to the bounds
    base <= 0, profit > 0  -> CAP   (negative capital, profitable)
    base <= 0, profit <= 0 -> FLOOR (negative capital, loss-making)
    either missing     -> NaN
    both exactly 0     -> NaN (an empty, zero-filled year, not a real result)

    `raw` is the unclipped profit / base * 100, NaN wherever base <= 0 (there
    is no meaningful raw figure there). Capping rather than NaN-ing keeps a
    strong negative-capital company passing "every year above X" checks,
    instead of turning it into "not enough history".
    """
    profit = pd.to_numeric(profit, errors="coerce")
    base = pd.to_numeric(base, errors="coerce")
    # A year where both are exactly 0 is an empty year (the workbook zero-fills
    # years before a company's data starts), not a loss on zero capital.
    empty_year = (profit == 0) & (base == 0)
    known = profit.notna() & base.notna() & ~empty_year
    non_positive_base = known & (base <= 0)

    raw = (profit / base.where(base > 0)) * 100
    raw = raw.mask(empty_year)
    bounded = raw.clip(lower=RETURN_RATIO_FLOOR, upper=RETURN_RATIO_CAP)
    bounded = bounded.mask(non_positive_base & (profit > 0), RETURN_RATIO_CAP)
    bounded = bounded.mask(non_positive_base & (profit <= 0), RETURN_RATIO_FLOOR)
    return bounded.astype("float64"), raw.astype("float64")


def return_ratio_flags(is_table: pd.DataFrame, ratio: str) -> pd.Series:
    """Per-column flag for a bounded return ratio on an IS table: "" (none),
    "capped", "negative capital, profitable" or "negative capital, loss-making".
    Derived from the ratio's profit/base rows (RETURN_RATIO_EXPLAINED) and its
    `{ratio}Raw` row, so nothing extra needs storing.
    """
    profit_row, base_row, _, _ = RETURN_RATIO_EXPLAINED[ratio]
    profit = _numeric_row(is_table, profit_row)
    base = _numeric_row(is_table, base_row)
    raw = _numeric_row(is_table, f"{ratio}Raw")
    flags = pd.Series("", index=is_table.columns, dtype="object")
    known = profit.notna() & base.notna() & ~((profit == 0) & (base == 0))
    flags[known & (base <= 0) & (profit > 0)] = "negative capital, profitable"
    flags[known & (base <= 0) & (profit <= 0)] = "negative capital, loss-making"
    flags[(base > 0) & ((raw > RETURN_RATIO_CAP) | (raw < RETURN_RATIO_FLOOR))] = "capped"
    return flags


def _fy_label(period) -> str:
    period = str(period)
    return period if period == "TTM" else f"FY{period}"


def return_ratio_notes(is_table: pd.DataFrame, ratios: list[str] | None = None) -> list[str]:
    """One plain-language sentence per bounded cell of `ratios` (default: every
    RETURN_RATIO_EXPLAINED ratio), newest year first, for Data Explorer's
    caption under the Returns table.
    """
    notes = []
    for ratio in ratios or list(RETURN_RATIO_EXPLAINED):
        if ratio not in is_table.index:
            continue
        profit_row, base_row, base_label, ratio_label = RETURN_RATIO_EXPLAINED[ratio]
        flags = return_ratio_flags(is_table, ratio)
        base = _numeric_row(is_table, base_row)
        raw = _numeric_row(is_table, f"{ratio}Raw")
        profit_name = "net profit" if profit_row == "Net" else profit_row
        for col, flag in flags.items():
            if not flag:
                continue
            fy = _fy_label(col)
            if flag == "capped":
                bound = RETURN_RATIO_CAP if raw[col] > RETURN_RATIO_CAP else RETURN_RATIO_FLOOR
                notes.append(f"{fy}: raw {ratio_label} {raw[col]:,.0f}%, shown as {bound:,.0f}%.")
                continue
            state = "negative" if base[col] < 0 else "zero"
            if flag == "negative capital, profitable":
                notes.append(
                    f"{fy}: {base_label} was {state} ({base[col]:,.0f} Cr) while {profit_name} was positive, "
                    f"so {ratio_label} is shown as {RETURN_RATIO_CAP:,.0f}% (the cap)."
                )
            else:
                notes.append(
                    f"{fy}: {base_label} was {state} ({base[col]:,.0f} Cr) and {profit_name} was not positive, "
                    f"so {ratio_label} is shown as {RETURN_RATIO_FLOOR:,.0f}% (the floor)."
                )
    return notes


def return_ratio_display_table(is_table: pd.DataFrame, ratios: list[str] | None = None) -> pd.DataFrame:
    """Ratio x fiscal-year text table for Data Explorer (TTM dropped, newest
    first): the bounded value to 1 decimal, with "▲" on a cell shown at the cap
    and "▼" on one shown at the floor. Missing values are "—".
    """
    ratios = [r for r in (ratios or list(RETURN_RATIO_EXPLAINED)) if r in is_table.index]
    columns = [c for c in is_table.columns if c != "TTM"]
    rows = {}
    for ratio in ratios:
        values = _numeric_row(is_table, ratio).reindex(columns)
        flags = return_ratio_flags(is_table, ratio).reindex(columns)
        cells = []
        for col in columns:
            value = values[col]
            if pd.isna(value):
                cells.append("—")
            elif flags[col] and value >= RETURN_RATIO_CAP:
                cells.append(f"{RETURN_RATIO_CAP:.0f} ▲")
            elif flags[col] and value <= RETURN_RATIO_FLOOR:
                cells.append(f"{RETURN_RATIO_FLOOR:.0f} ▼".replace("-", "−"))
            else:
                cells.append(f"{value:.1f}")
        rows[RETURN_RATIO_EXPLAINED[ratio][3]] = cells
    return pd.DataFrame.from_dict(rows, orient="index", columns=[_fy_label(c) for c in columns])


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
    ROE = Net / NetWorth * 100, bounded via _bounded_return_ratio (ROERaw keeps
        the unclipped value; NaN where NetWorth <= 0)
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
    roe, roe_raw = _bounded_return_ratio(net, net_worth)
    is_table.loc["ROE"] = roe.round(2)
    is_table.loc["ROERaw"] = roe_raw.round(2)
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
    ROCE, ROCEExCash, MagicROC and MagicROCExCash are all bounded to
        [RETURN_RATIO_FLOOR, RETURN_RATIO_CAP] via _bounded_return_ratio, with
        the unclipped value kept as a "{ratio}Raw" row (NaN where base <= 0)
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
    roce, roce_raw = _bounded_return_ratio(pbit, capital_employed)
    is_table.loc["ROCE"] = roce.round(2)
    is_table.loc["ROCERaw"] = roce_raw.round(2)
    is_table.loc["CapitalEmployedExCash"] = capital_employed_ex_cash.round(2)
    roce_ex, roce_ex_raw = _bounded_return_ratio(pbit, capital_employed_ex_cash)
    is_table.loc["ROCEExCash"] = roce_ex.round(2)
    is_table.loc["ROCEExCashRaw"] = roce_ex_raw.round(2)
    is_table.loc["NCAV"] = (wc - borr).round(2)
    is_table.loc["NCAVCashInvRec"] = ((cash + inv + rec) - (borr + ol)).round(2)
    magic_roc, magic_roc_raw = _bounded_return_ratio(pbit, nb + wc)
    magic_ex, magic_ex_raw = _bounded_return_ratio(pbit, nb + wc - cash)
    is_table.loc["MagicROC"] = magic_roc.round(2)
    is_table.loc["MagicROCRaw"] = magic_roc_raw.round(2)
    is_table.loc["MagicROCExCash"] = magic_ex.round(2)
    is_table.loc["MagicROCExCashRaw"] = magic_ex_raw.round(2)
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


CSCORE_COMPONENTS = ["C1", "C2", "C3", "C4", "C5", "C6"]
CSCORE_LABELS = {
    "C1": "Earnings outrunning cash",
    "C2": "Receivable days rising",
    "C3": "Inventory days rising",
    "C4": "Other current assets rising vs revenue",
    "C5": "Depreciation falling vs fixed assets",
    "C6": "Rapid asset growth",
}
# How many years of C-score components the universe cache stores (Y1..Y3,
# each comparing year Yk against Y(k+1), so Y1..Y4 of data are needed).
CSCORE_CACHE_YEARS = 3


def cscore_components(is_table: pd.DataFrame, bs_table: pd.DataFrame) -> pd.DataFrame:
    """Montier's C-score red flags, one tri-state (True = red flag present /
    False / pd.NA) value per component per completed fiscal year, comparing
    each year Yk with the year before it, Y(k+1). Rows CSCORE_COMPONENTS,
    columns the IS table's annual columns (most recent first, no TTM).

    C1 (Net - CFO) rose;  C2 Rec/Rev rose;  C3 Inv/Exp rose (Exp stands in
    for COGS, which the workbook doesn't have);  C4 OtherCA/Rev rose, where
    OtherCA = OA - Rec - Inv - Cash (Rec/Inv/Cash are sub-breakdowns already
    folded into OA — see add_bs_totals);  C5 Dep/NB fell;  C6 TA grew > 10%.

    A component is pd.NA if any input is missing, or a ratio's denominator
    (Rev, Exp, NB, or the earlier year's TA for C6) is <= 0. Rec = 0 or
    Inv = 0 are real zeros. Every BS row is aligned to the IS years by
    column label (like add_roce), so an interim "27H1" BS column never
    enters the comparison; CFO is additionally read through
    _annual_flow_cols() since it's a flow.
    """
    annual = [c for c in is_table.columns if c != "TTM"]
    result = pd.DataFrame(pd.NA, index=CSCORE_COMPONENTS, columns=annual, dtype=object)
    if is_table.empty or bs_table.empty or len(annual) < 2:
        return result

    def is_row(name):
        return _numeric_row(is_table, name).reindex(annual)

    def bs_row(name):
        return _numeric_row(bs_table, name).reindex(annual)

    rev, exp, net, dep = is_row("Rev"), is_row("Exp"), is_row("Net"), is_row("Dep")
    cfo = _numeric_row(bs_table[_annual_flow_cols(bs_table.columns)], "CFO").reindex(annual)
    rec, inv, oa, cash, nb = bs_row("Rec"), bs_row("Inv"), bs_row("OA"), bs_row("Cash"), bs_row("NB")
    if "TA" in bs_table.index:
        ta = bs_row("TA")
    else:
        ta = bs_row("NB") + bs_row("WIP") + bs_row("Invest") + bs_row("OA")

    def rose(series: pd.Series) -> pd.Series:
        """Tri-state: this year's value > the prior year's (shift(-1) — the
        columns are most-recent-first)."""
        prior = series.shift(-1)
        out = pd.Series(pd.NA, index=annual, dtype=object)
        ok = series.notna() & prior.notna()
        out[ok] = (series > prior)[ok]
        return out

    def ratio(numerator: pd.Series, denominator: pd.Series) -> pd.Series:
        return (numerator / denominator).where(denominator > 0)

    result.loc["C1"] = rose(net - cfo)
    result.loc["C2"] = rose(ratio(rec, rev))
    result.loc["C3"] = rose(ratio(inv, exp))
    result.loc["C4"] = rose(ratio(oa - rec - inv - cash, rev))
    result.loc["C5"] = rose(-ratio(dep, nb))  # "fell" == the negative rose
    growth = (ta / ta.shift(-1) - 1).where(ta.shift(-1) > 0)
    c6 = pd.Series(pd.NA, index=annual, dtype=object)
    c6[growth.notna()] = (growth > 0.10)[growth.notna()]
    result.loc["C6"] = c6
    return result


# Extra IS rows the CCP screen needs cached, beyond whatever MOAT_METRIC_CONFIG
# already requires (ROCE/ROCEExCash are already covered via the Nalanda's F entries).
CCP_EXTRA_CACHE_ROWS = {"RevGrowth"}
# Same idea for the Nalanda Funnel's D1 "every year" debt check.
NALANDA_FUNNEL_EXTRA_CACHE_ROWS = {"DebtEquity"}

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


def _latest_bs_value(balance_sheet: pd.DataFrame, row: str) -> float:
    """A point-in-time BS row's value in the latest column, interim H1/H2
    included (same basis as `Cash Latest (Cr)`)."""
    if balance_sheet.empty or row not in balance_sheet.index:
        return float("nan")
    return float(pd.to_numeric(pd.Series([balance_sheet.loc[row, balance_sheet.columns[0]]]), errors="coerce").iloc[0])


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
    rows_needed = (
        {config["row"] for config in MOAT_METRIC_CONFIG.values()} | CCP_EXTRA_CACHE_ROWS | NALANDA_FUNNEL_EXTRA_CACHE_ROWS
    )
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
            # Magic Formula inputs: operating EBIT (TTM, else latest annual)
            # and the latest balance sheet, interim H1/H2 column included.
            "OpEBIT TTM (Cr)": op_ebit_ttm(quarterly),
            "OpEBIT Latest (Cr)": income_statement.loc["OpEBIT", annual_cols[0]]
            if "OpEBIT" in income_statement.index and annual_cols else float("nan"),
            "Borr Latest (Cr)": _latest_bs_value(balance_sheet, "Borr"),
            "NB Latest (Cr)": _latest_bs_value(balance_sheet, "NB"),
            "WC Latest (Cr)": _latest_bs_value(balance_sheet, "OA") - _latest_bs_value(balance_sheet, "OL"),
            "Invest Latest (Cr)": _latest_bs_value(balance_sheet, "Invest"),
        }
        if pd.notna(row["OpEBIT TTM (Cr)"]):
            row["OpEBIT Basis"] = "TTM"
        elif pd.notna(row["OpEBIT Latest (Cr)"]):
            row["OpEBIT Basis"] = f"Annual FY{annual_cols[0]}"
        else:
            row["OpEBIT Basis"] = ""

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

        # NetWorth Y1..Y10 (Cr) — the Nalanda Funnel's D1 "every year" debt
        # check fails a year with NetWorth <= 0. Overwrites the narrower
        # NetWorth Y1/Y8 (Cr) values above with the same numbers.
        net_worth_values = _numeric_row(income_statement, "NetWorth")
        for y in range(10):
            row[f"NetWorth Y{y + 1} (Cr)"] = (
                net_worth_values[annual_cols[y]] if y < len(annual_cols) else float("nan")
            )

        # Montier's C-score components (Nalanda Funnel gate O5): no
        # adjustable thresholds, so the per-year flags themselves are cached.
        components = cscore_components(income_statement, balance_sheet)
        for k in range(1, CSCORE_CACHE_YEARS + 1):
            for comp in CSCORE_COMPONENTS:
                row[f"CScore {comp} Y{k}"] = (
                    components.loc[comp, annual_cols[k - 1]] if k <= len(annual_cols) else pd.NA
                )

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
    result = pd.DataFrame(rows)
    for col in cscore_cache_columns():
        if col in result.columns:
            result[col] = result[col].astype("boolean")
    return result


def cscore_cache_columns() -> list[str]:
    """`CScore C1 Y1` .. `CScore C6 Y3` — the cached C-score component flags."""
    return [f"CScore {c} Y{k}" for k in range(1, CSCORE_CACHE_YEARS + 1) for c in CSCORE_COMPONENTS]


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


# Ownership columns Nachiket maintains in the `Industry` sheet (Nalanda
# Funnel risk gates O1-O4). Edited far more often than fundamentals, so they
# are merged fresh on every page load like Market data, never cached.
OWNERSHIP_TEXT_COLUMNS = ["Owner type", "Group", "Diversified / holdco"]
OWNERSHIP_NUMERIC_COLUMNS = ["Promoter holding", "Pledged percentage", "Change in promoter holding"]
OWNERSHIP_COLUMNS = OWNERSHIP_TEXT_COLUMNS + OWNERSHIP_NUMERIC_COLUMNS
OWNER_TYPES = [
    "Government",
    "MNC subsidiary",
    "Indian promoter",
    "No promoter",
    "PE / financial investor",
    "Foreign promoter (non-MNC)",
]
PROMOTER_OWNER_TYPES = {"Indian promoter", "Foreign promoter (non-MNC)"}


def _clean_text(series: pd.Series) -> pd.Series:
    """Stripped text as an object Series, pd.NA for blank/missing."""
    def clean(value):
        if value is None or (not isinstance(value, str) and pd.isna(value)):
            return pd.NA
        text = str(value).strip()
        return text if text else pd.NA

    return series.map(clean).astype(object)


def merge_ownership_data(universe: pd.DataFrame, sheets: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Left-merge the six OWNERSHIP_COLUMNS from the `Industry` sheet onto
    `universe` by Symbol — uncached, like merge_market_data, since this data
    changes far more often than the once-a-year fundamentals cache.

    A missing sheet or column comes back as an all-NA column (the gates that
    need it then return pd.NA) rather than raising. Text is stripped;
    `Owner type` is matched to OWNER_TYPES case-insensitively (an unknown
    value is kept as typed, so gate O1 can report it); `Diversified /
    holdco` becomes "Y" if it reads y/Y, "N" for anything else, NA if blank;
    the three numeric columns go through pd.to_numeric(errors="coerce").
    """
    result = universe.drop(columns=[c for c in OWNERSHIP_COLUMNS if c in universe.columns])
    industry = sheets.get("Industry")
    present = [c for c in OWNERSHIP_COLUMNS if industry is not None and c in industry.columns]
    if industry is not None and "Symbol" in industry.columns and present:
        source = industry[["Symbol", *present]].drop_duplicates(subset="Symbol", keep="first")
        result = result.merge(source, on="Symbol", how="left")
    for col in OWNERSHIP_COLUMNS:
        if col not in result.columns:
            result[col] = pd.NA

    canonical = {owner.lower(): owner for owner in OWNER_TYPES}
    owner = _clean_text(result["Owner type"])
    result["Owner type"] = owner.map(lambda v: canonical.get(v.lower(), v) if isinstance(v, str) else pd.NA).astype(object)
    result["Group"] = _clean_text(result["Group"])
    diversified = _clean_text(result["Diversified / holdco"])
    result["Diversified / holdco"] = diversified.map(
        lambda v: ("Y" if v.upper() == "Y" else "N") if isinstance(v, str) else pd.NA
    ).astype(object)
    for col in OWNERSHIP_NUMERIC_COLUMNS:
        stripped = result[col].map(lambda v: v.strip() if isinstance(v, str) else v)
        result[col] = pd.to_numeric(stripped, errors="coerce").astype("float64")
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


def portfolio_earnings_pe(holdings):
    """(PE, holdings used, % of portfolio value they cover).

    Portfolio PE = total value ÷ total earnings, each holding's earnings being
    Current Value ÷ PE. Holdings with PE missing or <= 0 are left out of both
    sides (the Market sheet gives loss-makers a PE of 0, so their losses aren't known).
    """
    usable = holdings.dropna(subset=["PE", "Current Value"])
    usable = usable[(usable["PE"] > 0) & (usable["Current Value"] > 0)]
    if usable.empty:
        return float("nan"), 0, 0.0
    value = usable["Current Value"].sum()
    earnings = (usable["Current Value"] / usable["PE"]).sum()
    return float(value / earnings), len(usable), float(value / holdings["Current Value"].sum() * 100)


def portfolio_gain_split(holdings, drivers=3, top=10):
    """The biggest gainers one row each, then "Rest of top N" (by value), then "Other N"."""
    h = holdings.sort_values("Current Value", ascending=False, kind="stable").reset_index(drop=True)
    total_value, total_gain = h["Current Value"].sum(), h["Gain/Loss"].sum()
    best = h[h["Gain/Loss"] > 0].sort_values("Gain/Loss", ascending=False, kind="stable").head(drivers)
    rest = h.drop(best.index)
    rest_top, other = rest[rest.index < top], rest[rest.index >= top]
    rows = [(r["Symbol"], "driver", 1, r["Current Value"], r["Gain/Loss"]) for _, r in best.iterrows()]
    rows += [
        (label, kind, len(g), g["Current Value"].sum(), g["Gain/Loss"].sum())
        for label, kind, g in ((f"Rest of top {top}", "top", rest_top), (f"Other {len(other)}", "other", other))
        if len(g)
    ]
    out = pd.DataFrame(rows, columns=["Group", "Kind", "Holdings", "Current Value", "Gain/Loss"])
    out["Value share (%)"] = out["Current Value"] / total_value * 100 if total_value else float("nan")
    out["Gain share (%)"] = out["Gain/Loss"] / total_gain * 100 if total_gain > 0 else float("nan")
    return out


SIZE_BANDS = ["Top 10", "1% and above", "Under 1%"]


def portfolio_size_band(holdings, top=10, cutoff=1.0):
    """Each holding's SIZE_BANDS label: the `top` largest, then split at `cutoff`% of portfolio value."""
    value = holdings["Current Value"]
    total = value.sum()
    rank = value.rank(method="first", ascending=False)
    weight = value / total * 100 if total else value * float("nan")
    labels = [
        SIZE_BANDS[0] if r <= top else SIZE_BANDS[1] if w >= cutoff else SIZE_BANDS[2]
        for r, w in zip(rank, weight)
    ]
    return pd.Series(labels, index=holdings.index)


def portfolio_size_summary(holdings, top=10, cutoff=1.0):
    """One row per non-empty size band, with its share of portfolio value and of net gain."""
    total_value, total_gain = holdings["Current Value"].sum(), holdings["Gain/Loss"].sum()
    grouped = holdings.groupby(portfolio_size_band(holdings, top, cutoff)).agg(**{
        "Holdings": ("Symbol", "count"),
        "Current Value": ("Current Value", "sum"),
        "Invested": ("Invested", "sum"),
        "Gain/Loss": ("Gain/Loss", "sum"),
    })
    grouped = grouped.reindex([band for band in SIZE_BANDS if band in grouped.index])
    grouped["Value share (%)"] = grouped["Current Value"] / total_value * 100 if total_value else float("nan")
    grouped["Gain share (%)"] = grouped["Gain/Loss"] / total_gain * 100 if total_gain > 0 else float("nan")
    grouped["Gain (%)"] = grouped["Gain/Loss"] / grouped["Invested"].where(grouped["Invested"] != 0) * 100
    return grouped.rename_axis("Size").reset_index()


# label, universe column, higher is better, number format, shown for financials too.
# ROCE, margins before interest, debt and liquidity ratios don't mean anything for a lender.
PORTFOLIO_QUALITY_METRICS = [
    ("ROCE", "ROCE Y1 (%)", True, "{:.1f}%", False),
    ("Nalanda's F", "ROCEExCash Y1 (%)", True, "{:.1f}%", False),
    ("ROE", "ROE Y1 (%)", True, "{:.1f}%", True),
    ("Operating margin", "OPM Y1 (%)", True, "{:.1f}%", False),
    ("Net margin", "NPM Y1 (%)", True, "{:.1f}%", True),
    ("Revenue growth, 10Y", "Rev 10Y CAGR (%)", True, "{:.1f}%", True),
    ("Profit growth, 10Y", "Net 10Y CAGR (%)", True, "{:.1f}%", True),
    ("SSGR", "SSGR (%)", True, "{:.1f}%", False),
    ("Debt to equity", "DebtEquity Latest (%)", False, "{:.1f}%", False),
    ("Interest coverage", "InterestCoverage Latest (x)", True, "{:.1f}×", False),
    ("Current ratio", "CurrentRatio Latest (x)", True, "{:.1f}", False),
]

ROCE_BANDS = ["20% and above", "10% to 20%", "Below 10%", "Financials", "No ROCE"]


def value_weighted_median(values: pd.Series, weights: pd.Series) -> float:
    """The value at which half of `weights` sits at or below it. Unlike a weighted
    average, one extreme value can't move it. NaN values and non-positive weights
    are left out; NaN if nothing is left."""
    usable = pd.DataFrame({"value": values, "weight": weights}).dropna()
    usable = usable[usable["weight"] > 0].sort_values("value", kind="stable")
    if usable.empty:
        return float("nan")
    return float(usable.loc[usable["weight"].cumsum() >= usable["weight"].sum() / 2, "value"].iloc[0])


def mask_negative_net_worth(universe: pd.DataFrame) -> pd.DataFrame:
    """A copy of `universe` with ROE (each year) and Debt/Equity blanked where net worth
    was zero or negative: ROE is then only a ±cap, and a negative Debt/Equity would
    otherwise look like "less debt"."""
    result = universe.copy()
    for y in range(1, 11):
        worth, roe = f"NetWorth Y{y} (Cr)", f"ROE Y{y} (%)"
        if worth in result.columns and roe in result.columns:
            result[roe] = result[roe].mask(result[worth] <= 0)
    if "DebtEquity Latest (%)" in result.columns and "NetWorth Y1 (Cr)" in result.columns:
        result["DebtEquity Latest (%)"] = result["DebtEquity Latest (%)"].mask(result["NetWorth Y1 (Cr)"] <= 0)
    return result


def portfolio_quality_frame(holdings: pd.DataFrame, universe: pd.DataFrame) -> pd.DataFrame:
    """One row per holding: Symbol, Industry, Current Value, Weight (%), every universe
    column the Quality tab reads, `Financial` (bool) and `Band` (ROCE_BANDS). Pass a
    `universe` already run through mask_negative_net_worth(). A holding that isn't in
    the universe is kept, with no figures, in the "No ROCE" band."""
    years = [f"{row} Y{y} (%)" for row in ("ROCE", "ROCEExCash", "ROE", "OPM", "NPM") for y in range(1, 11)]
    wanted = dict.fromkeys(["Symbol", "Macro-economic Sector", *(m[1] for m in PORTFOLIO_QUALITY_METRICS), *years])
    frame = holdings[["Symbol", "Industry", "Current Value", "Weight (%)"]].merge(
        universe[[c for c in wanted if c in universe.columns]].drop_duplicates("Symbol"), on="Symbol", how="left"
    )
    frame["Financial"] = frame["Macro-economic Sector"].eq(FINANCIAL_SECTOR)
    roce = frame["ROCE Y1 (%)"]
    frame["Band"] = "No ROCE"
    frame.loc[roce < 10, "Band"] = "Below 10%"
    frame.loc[(roce >= 10) & (roce < 20), "Band"] = "10% to 20%"
    frame.loc[roce >= 20, "Band"] = "20% and above"
    frame.loc[frame["Financial"], "Band"] = "Financials"
    return frame


def portfolio_roce_bands(quality: pd.DataFrame) -> pd.DataFrame:
    """Holdings, share of portfolio value, and largest holding per non-empty ROCE band."""
    total = quality["Current Value"].sum()
    rows = []
    for band in ROCE_BANDS:
        group = quality[quality["Band"] == band]
        if len(group):
            largest = group.loc[group["Current Value"].idxmax()]
            rows.append({
                "Band": band,
                "Holdings": len(group),
                "Value share (%)": group["Current Value"].sum() / total * 100 if total else float("nan"),
                "Largest": largest["Symbol"],
                "Largest share (%)": largest["Current Value"] / total * 100 if total else float("nan"),
            })
    return pd.DataFrame(rows, columns=["Band", "Holdings", "Value share (%)", "Largest", "Largest share (%)"])


def portfolio_quality_table(quality: pd.DataFrame, universe: pd.DataFrame, financial: bool) -> pd.DataFrame:
    """The portfolio against every listed company of the same kind (financial or not).

    Yours = value-weighted median of the holdings; All listed = plain median of the
    universe; Ahead (%) = share of the value with a figure that is strictly better than
    that median. Holdings with no figure are left out per metric (see Coverage).
    """
    mine = quality[quality["Financial"] == financial]
    peers = universe[universe["Macro-economic Sector"].eq(FINANCIAL_SECTOR) == financial]
    rows = []
    for label, column, higher, fmt, for_financials in PORTFOLIO_QUALITY_METRICS:
        if financial and not for_financials:
            continue
        have = mine[mine[column].notna() & (mine["Current Value"] > 0)]
        typical = peers[column].median()
        ahead = have[column] > typical if higher else have[column] < typical
        value = have["Current Value"].sum()
        rows.append({
            "Measure": label,
            "Yours": value_weighted_median(have[column], have["Current Value"]),
            "All listed": typical,
            "Ahead (%)": have.loc[ahead, "Current Value"].sum() / value * 100 if value else float("nan"),
            "Coverage": f"{len(have)} of {len(mine)}",
            "Format": fmt,
        })
    return pd.DataFrame(rows)


def portfolio_quality_trend(
    quality: pd.DataFrame, universe: pd.DataFrame, row: str, period_labels: list[str], years: int = 10
) -> pd.DataFrame:
    """Yours vs All listed for one ratio, financials left out, oldest year first, indexed
    by real fiscal years. Uses today's holdings at today's weights for every year."""
    mine = quality[~quality["Financial"]]
    peers = universe[~universe["Macro-economic Sector"].eq(FINANCIAL_SECTOR)]
    columns = [f"{row} Y{y} (%)" for y in range(years, 0, -1)]
    return pd.DataFrame(
        {
            "Yours": [value_weighted_median(mine[c], mine["Current Value"]) for c in columns],
            "All listed": [peers[c].median() for c in columns],
        },
        index=pd.Index(_fy_index(period_labels, years), name="Year"),
    )


def screen_family_scores(overlay: pd.DataFrame) -> pd.DataFrame:
    """Screens passed within the three multi-check families, from portfolio_screen_overlay()."""
    result = overlay[["Symbol"]].copy()
    for family in ("Moats", "Nalanda's F", "Vijay Malik Pro"):
        labels = [label for label, group in SCREEN_LABELS if group == family]
        result[family] = moat_score({label: overlay[label] for label in labels})
    return result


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


HEATMAP_COLUMNS = [
    "Industry", "Metric", "Value", "Normalized", "Rank", "Of", "Count", "Status", "Label", "Note",
    "Universe Median", "Universe Label",
]


def _heatmap_metric_config(metric) -> dict:
    """Accept either a plain `(row, label, direction)` tuple or a dict with
    those keys plus optional `skip_financials` (bool) and `fmt` ("pct")."""
    if isinstance(metric, dict):
        config = dict(metric)
    else:
        row, label, direction = metric
        config = {"row": row, "label": label, "direction": direction}
    config.setdefault("skip_financials", False)
    config.setdefault("fmt", "pct")
    return config


def format_heatmap_value(value, fmt: str = "pct") -> str:
    """A heatmap cell's text: "18%" (no decimals), or one decimal when the
    absolute value is under 10 ("4.5%"). Missing -> ""."""
    if value is None or pd.isna(value):
        return ""
    value = float(value)
    text = f"{value:.1f}" if abs(value) < 10 else f"{value:.0f}"
    text = text.replace("-", "−")
    return f"{text}%" if fmt == "pct" else text


def _metric_values(universe: pd.DataFrame, row: str) -> pd.Series:
    y1_col = f"{row} Y1 (%)"
    col = y1_col if y1_col in universe.columns else row
    return pd.to_numeric(universe[col], errors="coerce")


def industry_metric_heatmap_frame(
    universe: pd.DataFrame, metrics: list, min_companies: int = 5, group_col: str = "Industry"
) -> pd.DataFrame:
    """Industry x metric frame for the Industries page heatmap: for each metric
    (a `(row, label, direction)` tuple or a dict that can also carry
    `skip_financials`/`fmt`), the group's median of that row's latest-year value
    (`"{row} Y1 (%)"` if that column family exists, else `row` read directly,
    so an already-scalar column like `"SSGR (%)"` works too). Grouped by
    `group_col`; the output column is always labeled "Industry".

    Every cell has a Status:
      "ok"  - at least `min_companies` companies with a value
      "few" - fewer than that (Value/Normalized NaN)
      "n/a" - the metric has `skip_financials` and the group is a financial one
              (is_financial_group); takes priority over "few"
    A group with no "ok" cell at all is dropped.

    Colour is a percentile rank within each metric's column, over the "ok"
    cells only: `(rank - 1) / (n - 1)` with average ranks for ties (0.5 when
    only one group is eligible), flipped for direction="lower" so 1.0 is always
    best. Unlike min-max scaling, one extreme group can't squash the rest into
    one end of the scale. `Rank` (1 = best, ties share the better rank) and
    `Of` (eligible groups) are for the tooltip, `Universe Median` is the
    median across every company (financial companies excluded for
    `skip_financials` metrics), a fixed reference point.

    Ranks are computed on every eligible group, so filtering the result for
    display (a Sector filter, a Rows limit) never changes a cell's colour.
    """
    columns = HEATMAP_COLUMNS
    if group_col not in universe.columns or universe.empty:
        return pd.DataFrame(columns=columns)
    groups = universe[group_col]
    all_groups = sorted(groups.dropna().unique())
    financial_groups = is_financial_group(universe, group_col)
    company_is_financial = groups.map(financial_groups).fillna(False).astype(bool)

    rows = []
    for metric in metrics:
        config = _heatmap_metric_config(metric)
        values = _metric_values(universe, config["row"])
        grouped = values.groupby(groups)
        counts = grouped.count().reindex(all_groups).fillna(0).astype(int)
        medians = grouped.median().reindex(all_groups)

        status = pd.Series("ok", index=all_groups, dtype="object")
        status[counts < min_companies] = "few"
        if config["skip_financials"]:
            status[financial_groups.reindex(all_groups).fillna(False).astype(bool)] = "n/a"

        ok = status == "ok"
        ok_medians = medians[ok]
        n = len(ok_medians)
        normalized = pd.Series(np.nan, index=all_groups)
        rank = pd.Series(np.nan, index=all_groups)
        if n == 1:
            normalized[ok] = 0.5
            rank[ok] = 1
        elif n > 1:
            ascending_rank = ok_medians.rank(method="average")
            norm = (ascending_rank - 1) / (n - 1)
            if config["direction"] == "lower":
                norm = 1 - norm
            normalized[ok] = norm
            rank[ok] = ok_medians.rank(method="min", ascending=config["direction"] == "lower")

        if config["skip_financials"]:
            universe_values = values[~company_is_financial]
        else:
            universe_values = values
        universe_median = universe_values.median()

        for group in all_groups:
            cell_status = status[group]
            value = medians[group] if cell_status == "ok" else np.nan
            if cell_status == "ok":
                label = format_heatmap_value(value, config["fmt"])
                note = f"Rank {int(rank[group])} of {n} (1 = best)"
            elif cell_status == "n/a":
                label = "n/a"
                note = "Doesn't apply to lenders and insurers"
            else:
                label = "few"
                note = f"Only {counts[group]} companies with data (minimum {min_companies})"
            rows.append({
                "Industry": group,
                "Metric": config["label"],
                "Value": round(float(value), 2) if pd.notna(value) else np.nan,
                "Normalized": float(normalized[group]) if pd.notna(normalized[group]) else np.nan,
                "Rank": rank[group],
                "Of": n,
                "Count": int(counts[group]),
                "Status": cell_status,
                "Label": label,
                "Note": note,
                "Universe Median": universe_median,
                "Universe Label": format_heatmap_value(universe_median, config["fmt"]),
            })

    frame = pd.DataFrame(rows, columns=columns)
    if frame.empty:
        return frame
    keep = frame.groupby("Industry")["Status"].transform(lambda s: (s == "ok").any())
    return frame[keep].reset_index(drop=True)


def heatmap_sort_order(frame: pd.DataFrame, sort_by: str | None = None) -> list[str]:
    """Group order for the heatmap, best first. `sort_by=None` (or "Overall")
    is the mean of each group's Normalized over its "ok" cells; a metric label
    sorts by that metric's Normalized (already flipped so higher is better),
    with groups that are "n/a"/"few" there going last. Ties by name."""
    if frame.empty:
        return []
    groups = sorted(frame["Industry"].unique())
    ok = frame[frame["Status"] == "ok"]
    if sort_by in (None, "Overall", "Overall (average rank)"):
        score = ok.groupby("Industry")["Normalized"].mean()
    else:
        score = ok[ok["Metric"] == sort_by].set_index("Industry")["Normalized"]
    order = pd.DataFrame({"Industry": groups})
    order["Score"] = order["Industry"].map(score)
    order["Missing"] = order["Score"].isna()
    order = order.sort_values(["Missing", "Score", "Industry"], ascending=[True, False, True])
    return order["Industry"].tolist()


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


# --- Industries page: shared Show controls (Spec 2) ----------------------------

LEVEL_PLURALS = {
    "Basic Industry": "basic industries",
    "Industry": "industries",
    "Sector": "sectors",
    "Macro-economic Sector": "macro-economic sectors",
}


def level_plural(level: str) -> str:
    """The level's name lower-cased and pluralised, e.g. "basic industries"."""
    return LEVEL_PLURALS.get(level, f"{level.lower()}s")


def group_parent_sector(universe: pd.DataFrame, group_col: str) -> pd.Series:
    """group -> its most common Sector among the group's companies (ties go to
    the alphabetically first sector, so the result is deterministic). Indexed
    by group name. At group_col="Sector" each group maps to itself."""
    if "Sector" not in universe.columns or group_col not in universe.columns:
        return pd.Series(dtype="object")
    if group_col == "Sector":
        sectors = sorted(universe["Sector"].dropna().unique())
        return pd.Series(sectors, index=sectors, dtype="object")
    pairs = universe[[group_col, "Sector"]].dropna()
    if pairs.empty:
        return pd.Series(dtype="object")
    counts = pairs.groupby([group_col, "Sector"]).size().reset_index(name="n")
    counts = counts.sort_values([group_col, "n", "Sector"], ascending=[True, False, True])
    parent = counts.drop_duplicates(group_col).set_index(group_col)["Sector"]
    parent.index.name = None
    return parent


def is_financial_group(universe: pd.DataFrame, group_col: str) -> pd.Series:
    """group -> True if it is a lender/insurer group: its parent sector
    (group_parent_sector) is FINANCIAL_SECTOR, or, at Macro-economic Sector
    level, the group's own name is. Indexed by group name."""
    if group_col not in universe.columns:
        return pd.Series(dtype="bool")
    groups = pd.Index(sorted(universe[group_col].dropna().unique()))
    if group_col == "Macro-economic Sector":
        return pd.Series(groups == FINANCIAL_SECTOR, index=groups, dtype="bool")
    parent = group_parent_sector(universe, group_col).reindex(groups)
    return (parent == FINANCIAL_SECTOR).astype("bool")


def select_display_rows(ordered_groups: list, n: int | None) -> tuple[list, int]:
    """Which already-sorted groups to draw under a Rows limit of `n`: the first
    ceil(n/2) and the last floor(n/2), so both the best and the worst show.
    `n=None` (All) or n >= the group count shows everything. Returns
    (shown, hidden_count)."""
    ordered_groups = list(ordered_groups)
    if n is None or n >= len(ordered_groups):
        return ordered_groups, 0
    top = -(-n // 2)
    bottom = n // 2
    shown = ordered_groups[:top] + (ordered_groups[-bottom:] if bottom else [])
    return shown, len(ordered_groups) - n


def gap_row_label(hidden_count: int) -> str:
    return f"··· {hidden_count} more ···"


def display_order_with_gap(ordered_groups: list, n: int | None) -> tuple[list, str | None]:
    """select_display_rows plus the non-data gap row placed between the top and
    bottom halves. Returns (order, gap_label or None)."""
    shown, hidden = select_display_rows(ordered_groups, n)
    if not hidden:
        return shown, None
    top = -(-n // 2)
    gap = gap_row_label(hidden)
    return shown[:top] + [gap] + shown[top:], gap


# --- Industries page: spread range chart (Spec 4) --------------------------------

SPREAD_SUMMARY_COLUMNS = [
    "Industry", "Count", "P10", "P25", "Median", "P75", "P90", "IQR",
    "Lowest", "Lowest Value", "Highest", "Highest Value",
]


def metric_direction(row: str) -> str:
    """"higher" or "lower" for an IS row, read from MOAT_METRIC_CONFIG (the
    first config using that row); "higher" if no config mentions it."""
    for config in MOAT_METRIC_CONFIG.values():
        if config["row"] == row:
            return config["direction"]
    return "higher"


def industry_metric_spread_summary(
    universe: pd.DataFrame, row: str, min_companies: int = 5, group_col: str = "Industry"
) -> pd.DataFrame:
    """One row per group (column labeled "Industry" whatever the level) with
    at least `min_companies` usable `"{row} Y1 (%)"` values: Count, the
    10/25/50/75/90th percentiles, IQR, and the lowest/highest company (symbol
    and value). Quantiles use every company in the group, never clipped."""
    frame = industry_metric_spread_frame(universe, row, min_companies=min_companies, group_col=group_col)
    if frame.empty:
        return pd.DataFrame(columns=SPREAD_SUMMARY_COLUMNS)
    grouped = frame.groupby("Industry")["Value"]
    summary = pd.DataFrame({
        "Count": grouped.count(),
        "P10": grouped.quantile(0.10),
        "P25": grouped.quantile(0.25),
        "Median": grouped.median(),
        "P75": grouped.quantile(0.75),
        "P90": grouped.quantile(0.90),
    })
    summary["IQR"] = summary["P75"] - summary["P25"]
    lowest = frame.loc[grouped.idxmin()].set_index("Industry")
    highest = frame.loc[grouped.idxmax()].set_index("Industry")
    summary["Lowest"] = lowest["Symbol"]
    summary["Lowest Value"] = lowest["Value"]
    summary["Highest"] = highest["Symbol"]
    summary["Highest Value"] = highest["Value"]
    summary.index.name = "Industry"
    return summary.reset_index()[SPREAD_SUMMARY_COLUMNS]


def spread_axis_domain(values, lo_pct: float = 0.02, hi_pct: float = 0.98) -> tuple[float, float]:
    """Axis domain covering the bulk of companies: the lo_pct..hi_pct quantiles
    of `values` (pass the whole universe, so the axis doesn't move when the
    display is filtered), rounded outward to a multiple of 5 (10 when the
    range is wider than 60) and always including 0."""
    values = pd.to_numeric(pd.Series(values), errors="coerce").dropna()
    if values.empty:
        return (0.0, 100.0)
    lo, hi = float(values.quantile(lo_pct)), float(values.quantile(hi_pct))
    lo, hi = min(lo, 0.0), max(hi, 0.0)
    step = 5.0 if hi - lo <= 60 else 10.0
    lo = float(np.floor(lo / step) * step)
    hi = float(np.ceil(hi / step) * step)
    if lo == hi:
        hi = lo + step
    return (lo + 0.0, hi + 0.0)


EDGE_COUNT_COLUMNS = ["Industry", "Below", "Above", "Below Detail", "Above Detail"]


def _format_pct(value: float) -> str:
    return f"{value:.0f}%".replace("-", "−")


def edge_counts(frame: pd.DataFrame, domain: tuple[float, float], max_symbols: int = 5) -> pd.DataFrame:
    """Per group, how many companies (rows of industry_metric_spread_frame) lie
    beyond each edge of `domain`, with a tooltip text listing up to
    `max_symbols` of them, most extreme first, e.g. "3 companies above 120%:
    ABC 340%, DEF 210%, GHI 150%". Only groups with at least one such company."""
    lo, hi = domain

    def detail(part: pd.DataFrame, word: str, edge: float) -> str:
        if part.empty:
            return ""
        noun = "company" if len(part) == 1 else "companies"
        head = part.head(max_symbols)
        listed = ", ".join(f"{sym} {_format_pct(val)}" for sym, val in zip(head["Symbol"], head["Value"]))
        return f"{len(part)} {noun} {word} {_format_pct(edge)}: {listed}"

    rows = []
    for group, sub in frame.groupby("Industry"):
        below = sub[sub["Value"] < lo].sort_values("Value")
        above = sub[sub["Value"] > hi].sort_values("Value", ascending=False)
        if below.empty and above.empty:
            continue
        rows.append({
            "Industry": group,
            "Below": len(below),
            "Above": len(above),
            "Below Detail": detail(below, "below", lo),
            "Above Detail": detail(above, "above", hi),
        })
    return pd.DataFrame(rows, columns=EDGE_COUNT_COLUMNS)


SPREAD_SORT_OPTIONS = ["Median, best first", "Spread (IQR), widest first", "Name"]


def spread_sort_order(summary: pd.DataFrame, sort_by: str, direction: str = "higher") -> list[str]:
    """Group order for the range chart. "Median, best first" (highest median
    first, or lowest first when `direction="lower"`), "Spread (IQR), widest
    first", or "Name". Ties broken by name."""
    if summary.empty:
        return []
    frame = summary[["Industry", "Median", "IQR"]].copy()
    if sort_by.startswith("Median"):
        frame = frame.sort_values(["Median", "Industry"], ascending=[direction == "lower", True])
    elif sort_by.startswith("Spread"):
        frame = frame.sort_values(["IQR", "Industry"], ascending=[False, True])
    else:
        frame = frame.sort_values("Industry")
    return frame["Industry"].tolist()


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
    cached trend (`aggregate_universe_by_year`) —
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
    used across the Portfolio page).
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
    `returns` (holdings without a column are left out and the rest
    renormalized) — as a 0-1 fraction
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


def portfolio_swings(returns: pd.DataFrame, holdings: pd.DataFrame, market: pd.Series | None = None) -> dict | None:
    """How much today's portfolio would have moved, from weekly `returns` (portfolio_price_returns()).

    "Swing" = annualized standard deviation, in %. Today's weights are applied to past weeks, and covariances use every
    week a pair of holdings has in common. Returns None with no usable returns, else:
      curve     - frame: Holdings (1..n, largest first), Swing (%) of the k largest on their own
      swing     - the whole portfolio's
      sources   - frame: Symbol, Weight (%), Share of swings (%), largest source first (shares add up to 100)
      covered   - % of the portfolio's value these holdings make up
      market_swing, market_share - the market index's own swing, and the % of the portfolio's variance that moves with
                  it (R²); NaN without `market` (weekly closes)
    """
    weights = portfolio_current_weights(returns, holdings)
    weights = weights[weights > 0].sort_values(ascending=False, kind="stable")
    if weights.empty:
        return None
    moves = returns[weights.index]
    cov = moves.cov() * 52
    cov = cov.fillna(0.0)  # two holdings with no common weeks
    matrix, w = cov.to_numpy(), weights.to_numpy()

    swings = []
    for k in range(1, len(w) + 1):
        part = w[:k] / w[:k].sum()
        swings.append(max(float(part @ matrix[:k, :k] @ part), 0.0) ** 0.5 * 100)
    variance = float(w @ matrix @ w)
    share = w * (matrix @ w) / variance * 100 if variance > 0 else w * float("nan")

    market_swing = market_share = float("nan")
    if market is not None:
        index = market.pct_change(fill_method=None).reindex(moves.index)
        if index.notna().sum() > 2 and index.var() > 0 and variance > 0:
            market_swing = float((index.var() * 52) ** 0.5 * 100)
            beta = float((moves.apply(lambda col: col.cov(index)).fillna(0.0).to_numpy() * w).sum() / index.var())
            market_share = min(beta ** 2 * index.var() * 52 / variance * 100, 100.0)

    total = holdings["Current Value"].sum()
    return {
        "curve": pd.DataFrame({"Holdings": range(1, len(w) + 1), "Swing (%)": swings}),
        "swing": swings[-1],
        "sources": pd.DataFrame({"Symbol": weights.index, "Weight (%)": w * 100, "Share of swings (%)": share})
        .sort_values("Share of swings (%)", ascending=False).reset_index(drop=True),
        "covered": float(holdings.loc[holdings["Symbol"].isin(weights.index), "Current Value"].sum() / total * 100),
        "market_swing": market_swing,
        "market_share": market_share,
    }


def equal_holdings(values: pd.Series) -> float:
    """How many equal-sized holdings would be as spread out as `values` (1 / sum of squared weights)."""
    values = values[values > 0]
    return float(values.sum() ** 2 / (values ** 2).sum()) if len(values) else float("nan")


def add_macro_sector(holdings: pd.DataFrame, industry_sheet: pd.DataFrame) -> pd.DataFrame:
    """`holdings` plus its `Macro-economic Sector`, from the Industry sheet ("Unknown" if unmatched)."""
    lookup = industry_sheet.drop_duplicates("Symbol").set_index("Symbol")["Macro-economic Sector"]
    return holdings.assign(**{"Macro-economic Sector": holdings["Symbol"].map(lookup).fillna("Unknown")})


def portfolio_sector_exposure(holdings: pd.DataFrame, universe: pd.DataFrame) -> pd.DataFrame:
    """Per macro sector: Holdings, You (%), Market (%) (share of all listed companies' market cap), Difference (pp).
    Sectors not held are included when they are at least 1% of the market. Largest of yours first.
    `holdings` comes from add_macro_sector(), `universe` from merge_market_data()."""
    column = "Macro-economic Sector"
    caps = universe.groupby(column)["Market Cap (Cr)"].sum()
    caps = caps / caps.sum() * 100 if caps.sum() else caps * float("nan")
    grouped = holdings.groupby(column).agg(Holdings=("Symbol", "count"), value=("Current Value", "sum"))
    total = grouped["value"].sum()
    result = pd.DataFrame({
        "Holdings": grouped["Holdings"],
        "You (%)": grouped["value"] / total * 100 if total else float("nan"),
        "Market (%)": caps,
    })
    result["Holdings"] = result["Holdings"].fillna(0).astype(int)
    result["You (%)"] = result["You (%)"].fillna(0.0)
    result["Market (%)"] = result["Market (%)"].fillna(0.0)
    result["Difference (pp)"] = result["You (%)"] - result["Market (%)"]
    result = result[(result["Holdings"] > 0) | (result["Market (%)"] >= 1)]
    return result.sort_values("You (%)", ascending=False).rename_axis("Sector").reset_index()


PORTFOLIO_INDUSTRY_COLUMNS = ["Industry", "Sector", "Holdings", "Current Value", "Weight (%)", "Gain/Loss", "Gain (%)"]


def portfolio_industry_exposure(holdings: pd.DataFrame) -> pd.DataFrame:
    """One row per Industry: its macro sector, number of holdings, summed Current Value and Gain/Loss, share of the
    portfolio (`Weight (%)`) and combined `Gain (%)` (summed Gain/Loss over summed Invested, not an average of each
    holding's own). Largest first. `holdings` comes from add_macro_sector()."""
    if holdings.empty:
        return pd.DataFrame(columns=PORTFOLIO_INDUSTRY_COLUMNS)
    grouped = holdings.groupby("Industry", as_index=False).agg(**{
        "Sector": ("Macro-economic Sector", "first"),
        "Holdings": ("Symbol", "count"),
        "Current Value": ("Current Value", "sum"),
        "Invested": ("Invested", "sum"),
        "Gain/Loss": ("Gain/Loss", "sum"),
    })
    total = grouped["Current Value"].sum()
    grouped["Weight (%)"] = grouped["Current Value"] / total * 100 if pd.notna(total) and total != 0 else float("nan")
    grouped["Gain (%)"] = _safe_divide(grouped["Gain/Loss"], grouped["Invested"]) * 100
    return grouped.sort_values("Current Value", ascending=False).reset_index(drop=True)[PORTFOLIO_INDUSTRY_COLUMNS]


MARKET_SHARE_BANDS = ["Gaining", "Steady", "Losing", "No figure"]


def market_share_band(change: pd.Series, gaining: float = 1.0, losing: float = -1.0) -> pd.Series:
    """MARKET_SHARE_BANDS label per `Share Δ (pp)`: above `gaining`, below `losing`, or in between."""
    band = pd.Series("Steady", index=change.index)
    band[change > gaining] = "Gaining"
    band[change < losing] = "Losing"
    band[change.isna()] = "No figure"
    return band


def portfolio_band_summary(frame: pd.DataFrame, order: list[str]) -> pd.DataFrame:
    """Holdings and share of value per non-empty `Band`, in `order`."""
    total = frame["Current Value"].sum()
    grouped = frame.groupby("Band").agg(Holdings=("Symbol", "count"), value=("Current Value", "sum"))
    grouped = grouped.reindex([band for band in order if band in grouped.index])
    grouped["Value share (%)"] = grouped["value"] / total * 100 if total else float("nan")
    return grouped[["Holdings", "Value share (%)"]].rename_axis("Band").reset_index()


CALMER_MIN_TRADE = 0.0025  # trades smaller than this share of the portfolio are left out


def _calmer_solve(
    sigma: np.ndarray, start: np.ndarray, move: float, selling: bool, max_weight: float,
    groups: np.ndarray, max_group: float, tradable: np.ndarray,
) -> np.ndarray | None:
    """One pass of calmer_portfolio(): the change in each weight that minimizes variance, trading only `tradable`
    holdings. None if the amount can't be placed inside the caps or the solver fails."""
    index = np.flatnonzero(tradable)
    m, total = len(index), 1.0 if selling else 1.0 + move
    room = np.maximum(max_weight * total - start, 0.0)[index]
    if m == 0 or room.sum() < move or (selling and start[index].sum() < move):
        return None

    buys = np.zeros((len(start), m))
    buys[index, np.arange(m)] = 1.0
    change = np.hstack([buys, -buys]) if selling else buys  # variables: amounts bought, then amounts sold
    codes, names = pd.factorize(groups)
    member = np.zeros((len(names), len(start)))
    member[codes, np.arange(len(start))] = 1.0
    # A group already above the cap may stay there, but not grow.
    group_limit = np.maximum(member @ start, max_group) * total

    def after(z):
        return (start + change @ z) / total

    bounds = [(0.0, r) for r in room] + ([(0.0, s) for s in start[index]] if selling else [])
    constraints = [
        {"type": "eq", "fun": lambda z: z[:m].sum() - move},
        {"type": "ineq", "fun": lambda z: group_limit - member @ (start + change @ z)},
    ]
    first = room / room.sum() * move
    if selling:
        constraints.append({"type": "eq", "fun": lambda z: z[m:].sum() - move})
        first = np.concatenate([first, start[index] / start[index].sum() * move])
    result = minimize(
        lambda z: after(z) @ sigma @ after(z) * 100, first,
        jac=lambda z: 2 * change.T @ (sigma @ after(z)) * 100 / total,
        method="SLSQP", bounds=bounds, constraints=constraints, options={"maxiter": 400, "ftol": 1e-9},
    )
    return change @ result.x if result.success else None


def past_yearly_return(returns: pd.DataFrame, weights: np.ndarray) -> float:
    """Compound yearly return (%) these fixed `weights` would have earned over `returns` (weekly, same column order).
    A week without a price counts as no change. History only: nothing uses it to choose weights."""
    weekly = returns.fillna(0.0).to_numpy() @ weights
    return float((np.prod(1 + weekly) ** (52 / len(weekly)) - 1) * 100)


def calmer_portfolio(
    returns: pd.DataFrame, holdings: pd.DataFrame, move: float, selling: bool = True, max_weight: float = 0.05,
    max_industry: float = 0.25, min_trade: float = CALMER_MIN_TRADE,
) -> dict | None:
    """The changes that would have cut the portfolio's swings most for a fixed amount moved.

    `move` is a share of the value measured (0.10 = 10%). selling=True sells that much and buys the same amount of other
    holdings; selling=False adds it as new money and sells nothing. Only covariances are used, never past returns. No
    holding is bought above `max_weight`, nor any Industry above `max_industry`; one already above can stay but not grow.
    Trades under `min_trade` are dropped and the rest solved again, so the list stays short.

    Returns None if it can't be solved, else `now` and `after` (yearly swing in %, unshrunk, so `now` equals
    portfolio_swings()'s), `past_now` and `past_after` (compound yearly return in %, over the same weeks, at today's
    weights and after; information only, never used to choose), `weights` (after, by symbol) and `trades` (frame: Symbol, Change, Amount, Shares,
    Weight now (%), Weight after (%), Gain booked; sales first, largest first).
    """
    held = holdings[holdings["Symbol"].isin(returns.columns) & (holdings["Current Value"] > 0)].drop_duplicates("Symbol")
    if len(held) < 2 or move <= 0:
        return None
    moves = returns[held["Symbol"].tolist()]
    _, sigma = annualized_mean_covariance(moves, shrinkage=optimal_shrinkage_intensity(moves))
    sigma = np.nan_to_num(sigma)
    raw = np.nan_to_num(annualized_mean_covariance(moves)[1])
    value = held["Current Value"].sum()
    start = held["Current Value"].to_numpy(dtype=float) / value
    groups = held["Industry"].to_numpy()

    def solve(tradable):
        return _calmer_solve(sigma, start, move, selling, max_weight, groups, max_industry, tradable)

    change = solve(np.ones(len(start), dtype=bool))
    if change is None:
        return None
    for _ in range(6):
        size = np.abs(change)
        if not ((size > 1e-6) & (size < min_trade)).any():
            break
        shorter = solve(size >= min_trade)
        if shorter is None:
            break
        change = shorter
    change = np.where(np.abs(change) < 1e-6, 0.0, change)
    weights = (start + change) / (1.0 if selling else 1.0 + move)

    trades = pd.DataFrame({
        "Symbol": held["Symbol"].to_numpy(),
        "Change": np.where(change > 0, "Buy", np.where(weights < 1e-4, "Sell all", "Sell")),
        "Amount": np.abs(change) * value,
        "Shares": np.abs(change) * value / held["CMP"].to_numpy(dtype=float),
        "Weight now (%)": start * 100,
        "Weight after (%)": weights * 100,
        # The sold part's share of that holding's gain. NaN for purchases.
        "Gain booked": np.where(change < 0, -change / start * held["Gain/Loss"].to_numpy(dtype=float), np.nan),
    })[change != 0]
    trades = trades.assign(buy=trades["Change"] == "Buy").sort_values(["buy", "Amount"], ascending=[True, False])
    return {
        "now": float(np.sqrt(start @ raw @ start)) * 100,
        "after": float(np.sqrt(weights @ raw @ weights)) * 100,
        "past_now": past_yearly_return(moves, start),
        "past_after": past_yearly_return(moves, weights),
        "weights": pd.Series(weights, index=held["Symbol"].to_numpy()),
        "trades": trades.drop(columns="buy").reset_index(drop=True),
        "value": float(value),
    }


def calmer_backtest(
    price_history: pd.DataFrame, holdings: pd.DataFrame, move: float = 0.10, tests: int = 8, years: int = 3,
    max_weight: float = 0.05, max_industry: float = 0.25, min_holdings: int = 10,
) -> pd.DataFrame:
    """Would it have worked? Once a year back from the last price: choose weights from the `years` years before that date
    only, then measure the 12 months after it. One row per test, oldest first:

      Start
      Swing left alone (%), Swing after moving (%)    - calmer_portfolio(move) against today's weights
      Return left alone (%), Return after moving (%)
      Promised, high returns (%), Delivered, high returns (%)  - middle of the efficient frontier under the same caps
      Promised, equal amounts (%), Delivered, equal amounts (%)

    Promised = the yearly mean return in the window used to choose; delivered = the actual return in the year after.
    Always today's holdings, so every return is flattered by hindsight. Tests with too few holdings are left out.
    """
    prices = price_history.assign(Date=pd.to_datetime(price_history["Date"], errors="coerce"))
    prices = prices.dropna(subset=["Date"]).sort_values("Date")
    rows = []
    for back in range(tests, 0, -1):
        start = prices["Date"].max() - pd.DateOffset(years=back)
        known = prices[prices["Date"] <= start]
        if known.empty or (start - prices["Date"].min()).days < years * 365 - 7:
            continue
        returns, _ = portfolio_price_returns({"Portfolio price history": known}, holdings["Symbol"].tolist(), years)
        if returns.shape[1] < min_holdings:
            continue
        symbols = returns.columns.tolist()
        later = prices[(prices["Date"] >= known["Date"].max()) & (prices["Date"] <= start + pd.DateOffset(years=1))]
        later = later.set_index("Date")[symbols].apply(pd.to_numeric, errors="coerce")
        actual = later.mask(later <= 0).pct_change(fill_method=None).iloc[1:].fillna(0.0)

        def outcome(weights):
            weekly = actual @ weights.reindex(symbols).fillna(0.0)
            return float(weekly.std() * 52 ** 0.5 * 100), float(((1 + weekly).prod() - 1) * 100)

        current = portfolio_current_weights(returns, holdings)
        plan = calmer_portfolio(returns, holdings, move, True, max_weight, max_industry)
        if plan is None:
            continue
        industry = holdings.drop_duplicates("Symbol").set_index("Symbol")["Industry"].reindex(symbols)
        frontier = efficient_frontier_from_returns(
            returns, num_points=8, max_weight=max_weight, sector_by_symbol=industry, max_sector_weight=max_industry,
            shrinkage=optimal_shrinkage_intensity(returns),
        ).sort_values("Return (%)")
        equal = pd.Series(1 / len(symbols), index=symbols)
        expected = returns.mean() * 52 * 100
        row = {"Start": start}
        row["Swing left alone (%)"], row["Return left alone (%)"] = outcome(current)
        row["Swing after moving (%)"], row["Return after moving (%)"] = outcome(plan["weights"])
        row["Promised, equal amounts (%)"], row["Delivered, equal amounts (%)"] = float(expected @ equal), outcome(equal)[1]
        row["Promised, high returns (%)"] = row["Delivered, high returns (%)"] = float("nan")
        if not frontier.empty:
            middle = frontier.iloc[len(frontier) // 2][symbols].astype(float)
            row["Promised, high returns (%)"], row["Delivered, high returns (%)"] = float(expected @ middle), outcome(middle)[1]
        rows.append(row)
    return pd.DataFrame(rows)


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
    `returns` can't contribute a return/risk estimate) — holdings without
    a column are left out and the remaining weights renormalized.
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


# The industry life-cycle method (trend, transition points, summary) lives in
# lifecycle.py since Spec 5 replaced it.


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


# Stored in snapshots; bumped whenever ranks change. 2: operating TTM EBIT, real EV.
# 3: ROC ranked uncapped; capital ≤ 0 excluded ("SPEC - Magic Formula ROC ranking.md").
MAGIC_FORMULA_VERSION = 3
MAGIC_FORMULA_BASES = {"plain": "Plain WC", "ex_cash": "Ex Cash"}
MAGIC_FORMULA_LISTS = {"Magic Formula – Plain WC": "plain", "Magic Formula – Ex Cash": "ex_cash"}
MAGIC_FORMULA_OI_FLAG_SHARE = 50.0  # % of PBIT
MAGIC_FORMULA_HIGH_ROC_FLAG = 200.0  # %: above this, flag a very small capital base (no effect on rank)
MAGIC_FORMULA_EXCLUSION_REASONS = [
    "Financial, power or utility sector",
    "Missing data",
    "Net cash exceeds market cap",
    "EBIT ≤ 0",
    "Capital ≤ 0 (ROC not meaningful)",
]


def magic_formula_inputs(universe: pd.DataFrame, basis: str) -> pd.DataFrame:
    """The Magic Formula's inputs for every company (index = universe.index).

    EBIT used        = OpEBIT TTM (OP - Dep over the last 4 quarters with
                       results), else the latest annual OpEBIT. Other income
                       is left out: it carries one-off gains.
    Net Debt         = Borr - Cash (latest BS, interim included; minus Invest
                       too if MAGIC_FORMULA_SUBTRACT_INVEST)
    EV               = Market Cap + Net Debt   (operating liabilities like
                       payables are not debt, and cash is credited)
    Earnings Yield   = EBIT used / EV * 100
    Capital          = NB + WC, minus Cash for basis="ex_cash" (latest BS)
    ROC              = EBIT used / Capital * 100, uncapped (a ranking only
                       uses order, so the Spec 1 cap would just create ties);
                       undefined for Capital <= 0, which is excluded instead.
                       `ROC Raw (%)` is the unrounded value the rank reads;
                       `ROC (%)` is it rounded for display.
    OI share (%)     = latest annual OI / PBIT * 100, for display only

    `Exclusion` is the first reason a company above the market-cap floor
    can't be ranked (MAGIC_FORMULA_EXCLUSION_REASONS), or "".
    """
    column = lambda name: _numeric_column_or_nan(universe, name)  # noqa: E731
    mcap = column("Market Cap (Cr)")
    ttm, annual = column("OpEBIT TTM (Cr)"), column("OpEBIT Latest (Cr)")
    ebit = ttm.where(ttm.notna(), annual)
    basis_text = _text_column_or_blank(universe, "OpEBIT Basis")
    cash = column("Cash Latest (Cr)")
    net_debt = column("Borr Latest (Cr)") - cash
    if MAGIC_FORMULA_SUBTRACT_INVEST:
        net_debt = net_debt - column("Invest Latest (Cr)")
    ev = mcap + net_debt
    capital = column("NB Latest (Cr)") + column("WC Latest (Cr)")
    if basis == "ex_cash":
        capital = capital - cash
    roc = ebit / capital.where(capital > 0) * 100
    pbit, oi = column("PBIT Latest (Cr)"), column("OI Y1 (Cr)")
    oi_share = (oi / pbit.where(pbit > 0)) * 100

    frame = pd.DataFrame(index=universe.index)
    frame["EBIT Used (Cr)"] = ebit
    frame["EBIT Basis"] = basis_text
    frame["Net Debt (Cr)"] = net_debt
    frame["EV (Cr)"] = ev
    frame["Capital (Cr)"] = capital
    frame["Earnings Yield (%)"] = (ebit / ev.where(ev > 0) * 100).round(2)
    frame["ROC Raw (%)"] = roc
    frame["ROC (%)"] = roc.round(2)
    frame["OI share (%)"] = oi_share.round(1)

    flags = []
    for r, text, share, p, o in zip(roc, basis_text, oi_share, pbit, oi):
        parts = []
        if pd.notna(r) and r > MAGIC_FORMULA_HIGH_ROC_FLAG:
            parts.append(f"Very small capital base (ROC {r:,.0f}%)")
        if isinstance(text, str) and text.startswith("Annual"):
            parts.append("Annual EBIT (no TTM)")
        # Other income above half of PBIT, or all of it when PBIT itself isn't positive.
        if (pd.notna(share) and share > MAGIC_FORMULA_OI_FLAG_SHARE) or (pd.notna(p) and p <= 0 and pd.notna(o) and o > 0):
            parts.append(f"OI > {MAGIC_FORMULA_OI_FLAG_SHARE:.0f}% of PBIT")
        flags.append("; ".join(parts))
    frame["Flag"] = flags

    sector = _text_column_or_blank(universe, "Sector")
    reason = pd.Series("", index=universe.index, dtype="object")
    reason[(reason == "") & sector.isin(MAGIC_FORMULA_EXCLUDED_SECTORS)] = MAGIC_FORMULA_EXCLUSION_REASONS[0]
    reason[(reason == "") & (ebit.isna() | ev.isna() | capital.isna())] = MAGIC_FORMULA_EXCLUSION_REASONS[1]
    reason[(reason == "") & (ev <= 0)] = MAGIC_FORMULA_EXCLUSION_REASONS[2]
    reason[(reason == "") & (ebit <= 0)] = MAGIC_FORMULA_EXCLUSION_REASONS[3]
    reason[(reason == "") & (capital <= 0)] = MAGIC_FORMULA_EXCLUSION_REASONS[4]
    frame["Exclusion"] = reason
    return frame


def _magic_formula_candidates(universe: pd.DataFrame, basis: str, min_market_cap: float) -> pd.DataFrame:
    """Companies above the market-cap floor, with their inputs attached."""
    if basis not in MAGIC_FORMULA_BASES:
        raise ValueError(f"basis must be one of {list(MAGIC_FORMULA_BASES)}, got {basis!r}")
    mcap = _numeric_column_or_nan(universe, "Market Cap (Cr)")
    above = universe[mcap > min_market_cap]
    return above.join(magic_formula_inputs(above, basis))


def magic_formula_ranking(universe: pd.DataFrame, basis: str, min_market_cap: float) -> pd.DataFrame:
    """Joel Greenblatt's "Magic Formula": rank Earnings Yield and Return on
    Capital (both descending, average rank for ties), add the two ranks into a
    Total Rank, then rank that sum ascending (`method="min"`) into the Magic
    Rank (1 = best). `basis` is "plain" (capital = NB + WC) or "ex_cash"
    (capital also minus cash); inputs per magic_formula_inputs().

    Eligibility is decided before any rank (so an excluded company can't move
    anyone else's rank): Market Cap above `min_market_cap`, not in
    MAGIC_FORMULA_EXCLUDED_SECTORS, EBIT/EV/capital all present, EV > 0,
    EBIT > 0 and capital > 0. ROC is ranked uncapped. Returns every ranked company sorted by Magic Rank; callers take
    `.head(10)` for the usual top 10, or look one company up to report its
    rank. magic_formula_excluded() lists the rest above the floor.
    """
    candidates = _magic_formula_candidates(universe, basis, min_market_cap)
    ranked = candidates[candidates["Exclusion"] == ""].copy()
    ranked["EY Rank"] = ranked["Earnings Yield (%)"].rank(ascending=False)
    ranked["ROC Rank"] = ranked["ROC Raw (%)"].rank(ascending=False)
    ranked["Total Rank"] = ranked["EY Rank"] + ranked["ROC Rank"]
    ranked["Magic Rank"] = ranked["Total Rank"].rank(ascending=True, method="min")
    return ranked.sort_values("Magic Rank")


def magic_formula_excluded(universe: pd.DataFrame, basis: str, min_market_cap: float) -> pd.DataFrame:
    """Companies above the market-cap floor that weren't ranked, with the reason."""
    candidates = _magic_formula_candidates(universe, basis, min_market_cap)
    return candidates[candidates["Exclusion"] != ""]


def magic_formula_exclusion_detail(urow: pd.Series, basis: str, min_market_cap: float) -> str:
    """Why one company has no Magic Rank (for Data Explorer's Filters row)."""
    mcap = pd.to_numeric(pd.Series([urow.get("Market Cap (Cr)")]), errors="coerce").iloc[0]
    if pd.isna(mcap):
        return "not enough data"
    if mcap <= min_market_cap:
        return f"Market Cap ₹{mcap:.2f} Cr is not above the floor ₹{min_market_cap:.2f} Cr"
    inputs = magic_formula_inputs(urow.to_frame().T, basis).iloc[0]
    reason = inputs["Exclusion"]
    if reason == MAGIC_FORMULA_EXCLUSION_REASONS[0]:
        return f"excluded: {urow.get('Sector')} sector (financials, power and utilities aren't ranked)"
    if reason == MAGIC_FORMULA_EXCLUSION_REASONS[2]:
        return f"excluded: net cash exceeds market cap (EV ₹{inputs['EV (Cr)']:,.0f} Cr)"
    if reason == MAGIC_FORMULA_EXCLUSION_REASONS[3]:
        return f"excluded: operating EBIT ₹{inputs['EBIT Used (Cr)']:,.0f} Cr is not positive"
    if reason == MAGIC_FORMULA_EXCLUSION_REASONS[4]:
        formula = "Net Block + Working Capital" + (" − Cash" if basis == "ex_cash" else "")
        return (
            f"excluded: capital ({formula}) is ₹{inputs['Capital (Cr)']:,.0f} Cr, not positive, "
            "so return on capital isn't meaningful"
        )
    return "not enough data"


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


def failure_detail(
    values: pd.Series, threshold: float, direction: str, consistency: str, short_label: str | None = None
) -> str:
    """Explain why one company's screen check failed. `values` is that
    company's already-sliced Y1..Y{years} values for the row in question,
    with no missing years (call this only when the verdict is a definite
    False, not NA — a missing year means "not enough data", a different
    message the caller already handles).

    `short_label` (e.g. "ROCE ex-cash") switches to a compact one-phrase form
    for the Nalanda Funnel's "Failed because" column, e.g. "ROCE ex-cash
    median 14.0%" or "ROCE ex-cash not above 20% in 3/10 yrs (low 11.2%)".
    """
    if short_label is not None:
        if consistency == "median":
            return f"{short_label} median {values.median():.1f}%"
        cmp = (lambda v: v > threshold) if direction == "higher" else (lambda v: v < threshold)
        n_failing = sum(1 for v in values if not cmp(v))
        word = "above" if direction == "higher" else "below"
        worst = values.min() if direction == "higher" else values.max()
        return f"{short_label} not {word} {threshold:g}% in {n_failing}/{len(values)} yrs ({'low' if direction == 'higher' else 'high'} {worst:.1f}%)"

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
    is_financial = universe["Sector"] == FINANCIAL_SECTOR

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
    is_financial = universe["Sector"] == FINANCIAL_SECTOR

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


# --------------------------------------------------------------------------
# Nalanda Funnel (SPEC - Nalanda's F risk gates (owners and accounts).md):
# Pulak Prasad's "avoid big risks" gates first, then the existing ROCE test.
# --------------------------------------------------------------------------

# Every setting the funnel reads, flat, with its default. Widget keys on the
# Screens page are f"nalanda_funnel_{key}" and their shadow copies
# f"nalanda_funnel_{key}_saved" (see overrides.resolve_overrides). The ROCE
# threshold is the one exception: it's per filter, saved under
# f"nalanda_funnel_{filter_key}_manual_saved" by render_threshold_controls,
# and resolved into "roce_threshold".
NALANDA_FUNNEL_DEFAULTS = {
    "o1_enabled": True, "o1_government": True, "o1_mnc": True, "o1_diversified": True,
    "o2_enabled": True, "o2_min_holding": 26.0,
    "o3_enabled": True, "o3_max_pledge": 5.0,
    "o4_enabled": True, "o4_max_selling": 5.0,
    "o5_enabled": True, "o5_use_c6": False, "o5_cutoff": 4, "o5_min_flagged": 2, "o5_years": 3,
    "d1_enabled": True, "d1_mode": "D/E", "d1_max_de": 30.0, "d1_every_year": False, "d1_every_year_n": 5,
    "roce_filter": "NalandaFAllYears",
}
D1_MODES = ["D/E", "Net cash"]
# The funnel's Stage 2 choices, in the spec's order; None = risk gates only.
NALANDA_FUNNEL_ROCE_FILTERS = ["NalandaFAllYears", "NalandaFMedian", "ROCEAllYears", "ROCEMedian", None]
NALANDA_FUNNEL_NO_ROCE_LABEL = "None (risk gates only)"
_ROCE_SHORT_LABELS = {"ROCE": "ROCE", "ROCEExCash": "ROCE ex-cash"}
NALANDA_FUNNEL_SHOW_OPTIONS = [
    "Final list", "Failed risk gates", "Passed risk gates, failed ROCE", "Not enough data", "All",
]


def _numeric_column_or_nan(universe: pd.DataFrame, name: str) -> pd.Series:
    if name not in universe.columns:
        return pd.Series(np.nan, index=universe.index, dtype="float64")
    return pd.to_numeric(universe[name], errors="coerce")


def _text_column_or_blank(universe: pd.DataFrame, name: str) -> pd.Series:
    """Plain str Series ("" for missing) — safe for ==/isin comparisons."""
    if name not in universe.columns:
        return pd.Series("", index=universe.index, dtype=object)
    return universe[name].map(lambda v: v if isinstance(v, str) else "").astype(object)


def _to_tri_state(value):
    """True/False/pd.NA from a cached flag (bool, "True"/"False" text from a
    CSV round-trip, 1.0/0.0, or missing)."""
    if value is True or value is np.True_ or (isinstance(value, str) and value == "True"):
        return True
    if value is False or value is np.False_ or (isinstance(value, str) and value == "False"):
        return False
    if isinstance(value, (int, float)) and not pd.isna(value):
        return bool(value)
    return pd.NA


def _tri_state_series(index) -> pd.Series:
    return pd.Series(pd.NA, index=index, dtype=object)


def _is_financial(universe: pd.DataFrame) -> pd.Series:
    return _text_column_or_blank(universe, "Sector") == FINANCIAL_SECTOR


def _gate_unaligned_owner(universe: pd.DataFrame, s: dict) -> tuple[pd.Series, pd.Series]:
    """O1 (the book's rule): Government, MNC subsidiary, or a diversified
    company / holdco. pd.NA for a blank or unknown Owner type."""
    owner = _text_column_or_blank(universe, "Owner type")
    diversified = _text_column_or_blank(universe, "Diversified / holdco")
    reasons = {
        "Government": (owner == "Government") & bool(s["o1_government"]),
        "MNC subsidiary": (owner == "MNC subsidiary") & bool(s["o1_mnc"]),
        "Diversified / holdco": (diversified == "Y") & bool(s["o1_diversified"]),
    }
    fails = reasons["Government"] | reasons["MNC subsidiary"] | reasons["Diversified / holdco"]
    known = owner.isin(OWNER_TYPES)

    passes = _tri_state_series(universe.index)
    passes[known & ~fails] = True
    passes[fails] = False
    detail = pd.Series("—", index=universe.index, dtype=object)
    detail[owner == ""] = "owner type missing"
    unknown = (owner != "") & ~known
    detail[unknown] = owner[unknown].map(lambda v: f"unknown owner type '{v}'")
    detail[fails] = [
        "; ".join(name for name, mask in reasons.items() if mask.loc[i]) for i in universe.index[fails]
    ]
    return passes, detail


def _gate_promoter_holding(universe: pd.DataFrame, s: dict) -> tuple[pd.Series, pd.Series]:
    """O2 (proxy, not from the book): a promoter-run company's promoters must
    own at least the threshold. Other owner types: not applicable (True)."""
    threshold = float(s["o2_min_holding"])
    owner = _text_column_or_blank(universe, "Owner type")
    holding = _numeric_column_or_nan(universe, "Promoter holding")
    applies = owner.isin(PROMOTER_OWNER_TYPES)
    not_applicable = owner.isin(OWNER_TYPES) & ~applies

    passes = _tri_state_series(universe.index)
    detail = pd.Series("owner type missing or unknown", index=universe.index, dtype=object)
    passes[not_applicable] = True
    detail[not_applicable] = "n/a (" + owner[not_applicable] + ")"
    detail[applies & holding.isna()] = "promoter holding missing"
    ok = applies & holding.notna() & (holding >= threshold)
    bad = applies & holding.notna() & (holding < threshold)
    passes[ok] = True
    detail[ok] = "—"
    passes[bad] = False
    detail[bad] = holding[bad].map(lambda v: f"Promoter holding {v:.1f}% (< {threshold:g}%)")
    return passes, detail


def _promoter_behaviour_gate(
    universe: pd.DataFrame, value_col: str, ok_fn, fail_text_fn, missing_text: str
) -> tuple[pd.Series, pd.Series]:
    """Shared shape of O3/O4: applies only when Promoter holding > 0."""
    holding = _numeric_column_or_nan(universe, "Promoter holding")
    value = _numeric_column_or_nan(universe, value_col)
    passes = _tri_state_series(universe.index)
    detail = pd.Series("promoter holding missing", index=universe.index, dtype=object)
    no_promoter = holding.notna() & (holding <= 0)
    passes[no_promoter] = True
    detail[no_promoter] = "n/a (no promoter holding)"
    applies = holding.notna() & (holding > 0)
    detail[applies & value.isna()] = missing_text
    meets = ok_fn(value)
    ok = applies & value.notna() & meets
    bad = applies & value.notna() & ~meets
    passes[ok] = True
    detail[ok] = "—"
    passes[bad] = False
    detail[bad] = value[bad].map(fail_text_fn)
    return passes, detail


def _gate_pledging(universe: pd.DataFrame, s: dict) -> tuple[pd.Series, pd.Series]:
    """O3 (proxy, not from the book): pledged % of promoter holding <= threshold."""
    threshold = float(s["o3_max_pledge"])
    return _promoter_behaviour_gate(
        universe, "Pledged percentage", lambda v: v <= threshold,
        lambda v: f"Pledge {v:.1f}%", "pledged percentage missing",
    )


def _gate_promoter_selling(universe: pd.DataFrame, s: dict) -> tuple[pd.Series, pd.Series]:
    """O4 (proxy, not from the book): promoters sold no more than the
    threshold (percentage points) over about a year."""
    threshold = float(s["o4_max_selling"])
    return _promoter_behaviour_gate(
        universe, "Change in promoter holding", lambda v: v >= -threshold,
        lambda v: f"Promoter selling {v:+.1f}pp", "change in promoter holding missing",
    )


def cscore_year_scores(universe: pd.DataFrame, use_c6: bool = False) -> pd.DataFrame:
    """C-score per year, Y1..Y3: how many enabled components (C1-C5, plus
    C6 if switched on) flag a red flag that year. pd.NA if any enabled
    component is pd.NA (or the cache predates C-score — click Refresh)."""
    components = CSCORE_COMPONENTS if use_c6 else CSCORE_COMPONENTS[:5]
    scores = {}
    for k in range(1, CSCORE_CACHE_YEARS + 1):
        flags = pd.DataFrame({
            c: (universe[f"CScore {c} Y{k}"].map(_to_tri_state).astype(object)
                if f"CScore {c} Y{k}" in universe.columns else _tri_state_series(universe.index))
            for c in components
        }, index=universe.index)
        any_missing = flags.isna().any(axis=1)
        count = (flags == True).sum(axis=1).astype("Int64")  # noqa: E712
        scores[f"C-score Y{k}"] = count.mask(any_missing)
    return pd.DataFrame(scores, index=universe.index)


def cscore_verdict(scores: pd.DataFrame, cutoff: int, min_flagged: int, years: int) -> pd.Series:
    """O5 verdict from cscore_year_scores(): over the last `years` years,
    with F flagged years (score >= cutoff) and U unknown years, fail if
    F >= min_flagged, pass if F + U < min_flagged, otherwise pd.NA."""
    window = scores.iloc[:, :years]
    flagged = (window >= cutoff).fillna(False).astype(bool).sum(axis=1)
    unknown = window.isna().sum(axis=1)
    passes = _tri_state_series(scores.index)
    passes[flagged + unknown < min_flagged] = True
    passes[flagged >= min_flagged] = False
    return passes


def _gate_cscore(universe: pd.DataFrame, s: dict) -> tuple[pd.Series, pd.Series]:
    """O5: Montier's C-score over several years. Financials: n/a (True)."""
    use_c6 = bool(s["o5_use_c6"])
    n_components = 6 if use_c6 else 5
    cutoff = min(int(s["o5_cutoff"]), n_components)
    years = max(1, min(int(s["o5_years"]), CSCORE_CACHE_YEARS))
    min_flagged = max(1, min(int(s["o5_min_flagged"]), years))
    scores = cscore_year_scores(universe, use_c6)
    passes = cscore_verdict(scores, cutoff, min_flagged, years)

    def describe(i):
        parts = ", ".join(
            f"Y{k} {'?' if pd.isna(scores.loc[i, f'C-score Y{k}']) else int(scores.loc[i, f'C-score Y{k}'])}"
            for k in range(1, years + 1)
        )
        return f"C-score ≥ {cutoff} in {min_flagged}+ of {years} yrs ({parts})"

    detail = pd.Series("—", index=universe.index, dtype=object)
    detail[passes.isna()] = "C-score: not enough data"
    failing = passes == False  # noqa: E712
    detail[failing] = [describe(i) for i in universe.index[failing]]
    financial = _is_financial(universe)
    passes[financial] = True
    detail[financial] = "n/a (financial)"
    return passes, detail


def _gate_debt(universe: pd.DataFrame, s: dict) -> tuple[pd.Series, pd.Series]:
    """D1 (the book's rule): little or no debt, non-financials only. Fails
    on NetWorth Y1 <= 0 whatever the debt. "D/E" mode: DebtEquity Latest
    (%) <= threshold; "Net cash" mode: Borr Y1 <= Cash Latest. The optional
    every-year check (D/E mode only) also requires D/E <= threshold, and
    NetWorth > 0, in each of the last N years. Borr is whatever the vendor
    reports as borrowings (lease liabilities may be included)."""
    threshold = float(s["d1_max_de"])
    net_worth = _numeric_column_or_nan(universe, "NetWorth Y1 (Cr)")
    passes = _tri_state_series(universe.index)
    detail = pd.Series("debt data missing", index=universe.index, dtype=object)

    if s["d1_mode"] == "Net cash":
        borr = _numeric_column_or_nan(universe, "Borr Y1 (Cr)")
        cash = _numeric_column_or_nan(universe, "Cash Latest (Cr)")
        known = borr.notna() & cash.notna()
        ok = known & (borr <= cash)
        bad = known & (borr > cash)
        passes[ok] = True
        passes[bad] = False
        detail[ok] = "—"
        detail[bad] = [f"Borrowings ₹{borr[i]:,.0f} Cr > cash ₹{cash[i]:,.0f} Cr" for i in universe.index[bad]]
    else:
        de = _numeric_column_or_nan(universe, "DebtEquity Latest (%)")
        ok = de.notna() & (de <= threshold)
        bad = de.notna() & (de > threshold)
        passes[ok] = True
        passes[bad] = False
        detail[ok] = "—"
        detail[bad] = de[bad].map(lambda v: f"D/E {v / 100:.2f}x (> {threshold / 100:.2f}x)")

        if s["d1_every_year"]:
            n = max(1, min(int(s["d1_every_year_n"]), 10))
            bad_years: dict = {i: [] for i in universe.index}
            any_missing = pd.Series(False, index=universe.index)
            for y in range(1, n + 1):
                nw_y = _numeric_column_or_nan(universe, f"NetWorth Y{y} (Cr)")
                de_y = _numeric_column_or_nan(universe, f"DebtEquity Y{y} (%)")
                year_bad = (nw_y.notna() & (nw_y <= 0)) | (de_y.notna() & (de_y > threshold))
                any_missing |= ~year_bad & (nw_y.isna() | de_y.isna())
                for i in universe.index[year_bad]:
                    bad_years[i].append(f"Y{y}")
            has_bad = pd.Series([bool(bad_years[i]) for i in universe.index], index=universe.index)
            every = _tri_state_series(universe.index)
            every[~has_bad & ~any_missing] = True
            every[has_bad] = False
            combined = and_tri_state(passes, every)
            newly_failed = (combined == False) & (passes != False)  # noqa: E712
            newly_failed = newly_failed.fillna(False).astype(bool)
            detail[newly_failed] = [
                f"D/E above {threshold / 100:.2f}x (or net worth ≤ 0) in {', '.join(bad_years[i])}"
                for i in universe.index[newly_failed]
            ]
            detail[combined.isna() & passes.notna()] = "debt data missing in some years"
            passes = combined

    negative = net_worth.notna() & (net_worth <= 0)
    passes[negative] = False
    detail[negative] = "Net worth ≤ 0"
    financial = _is_financial(universe)
    passes[financial] = True
    detail[financial] = "n/a (financial)"
    return passes, detail


# The risk-gate registry. A later gate is one more entry here (plus its
# defaults above and a control row in render_nalanda_funnel_tab's expander):
# the AND, the per-gate counts, the table columns and "Failed because" all
# loop over this list. `evaluate(universe, settings) -> (passes, detail)`
# returns the tri-state verdict and the per-company detail text together
# ("—" for a pass, "n/a (...)" for not applicable, otherwise why it failed or
# what's missing).
NALANDA_RISK_GATES = [
    {"key": "O1", "label": "Unaligned owner", "enabled_key": "o1_enabled", "evaluate": _gate_unaligned_owner},
    {"key": "O2", "label": "Promoter skin in the game", "enabled_key": "o2_enabled", "evaluate": _gate_promoter_holding},
    {"key": "O3", "label": "Promoter pledging", "enabled_key": "o3_enabled", "evaluate": _gate_pledging},
    {"key": "O4", "label": "Promoter selling", "enabled_key": "o4_enabled", "evaluate": _gate_promoter_selling},
    {"key": "O5", "label": "Accounting red flags (C-score)", "enabled_key": "o5_enabled", "evaluate": _gate_cscore},
    {"key": "D1", "label": "Debt", "enabled_key": "d1_enabled", "evaluate": _gate_debt},
]


def nalanda_gate_column(gate: dict) -> str:
    """Result-table column name for one gate, e.g. "O1 Unaligned owner"."""
    return f"{gate['key']} {gate['label']}"


def nalanda_funnel_roce_label(filter_key: str | None) -> str:
    return MOAT_METRIC_CONFIG[filter_key]["label"] if filter_key else NALANDA_FUNNEL_NO_ROCE_LABEL


def nalanda_funnel(universe: pd.DataFrame, settings: dict | None = None) -> dict:
    """Run the Nalanda Funnel: every enabled risk gate (NALANDA_RISK_GATES,
    AND-ed; a disabled gate is True for everyone), then the chosen ROCE
    filter (`roce_filter`, a MOAT_METRIC_CONFIG key or None) at this
    funnel's own `roce_threshold` (that config's default if absent — it
    never reads the Nalanda's F tab's settings). `universe` should already
    have Market and ownership data merged (merge_ownership_data()); missing
    ownership/C-score columns make the gates that need them pd.NA.

    Returns {"gates": {key: (passes, detail)}, "risk", "risk_detail",
    "roce_filter", "roce_config", "roce_threshold", "roce", "roce_detail",
    "roce_value", "final", "failed_because", "cscore_scores", "settings"}.
    `roce` is None when no ROCE filter is chosen (Final == risk gates).
    """
    s = {**NALANDA_FUNNEL_DEFAULTS, **(settings or {})}
    index = universe.index

    gates = {}
    for gate in NALANDA_RISK_GATES:
        if s[gate["enabled_key"]]:
            gates[gate["key"]] = gate["evaluate"](universe, s)
        else:
            gates[gate["key"]] = (
                pd.Series(True, index=index, dtype=object),
                pd.Series("gate off", index=index, dtype=object),
            )
    risk = reduce(and_tri_state, [passes for passes, _ in gates.values()])

    filter_key = s["roce_filter"]
    roce_config = MOAT_METRIC_CONFIG.get(filter_key) if filter_key else None
    roce_threshold = None
    roce = None
    roce_value = pd.Series(np.nan, index=index, dtype="float64")
    roce_detail = pd.Series("", index=index, dtype=object)
    if roce_config is not None:
        roce_threshold = s.get("roce_threshold")
        if roce_threshold is None:
            roce_threshold = roce_config["default"]
        row = roce_config["row"]
        cols = [f"{row} Y{y} (%)" for y in range(1, 11)]
        roce = metric_moat_passes(
            universe, row, pd.Series(roce_threshold, index=index), roce_config["direction"], roce_config["consistency"]
        )
        values = universe[cols].apply(pd.to_numeric, errors="coerce")
        roce_value = values.median(axis=1) if roce_config["consistency"] == "median" else values.min(axis=1)
        roce_value = roce_value.where(values.notna().all(axis=1))
        failing = (roce == False).fillna(False).astype(bool)  # noqa: E712
        short = _ROCE_SHORT_LABELS.get(row, row)
        roce_detail[failing] = [
            failure_detail(values.loc[i], roce_threshold, roce_config["direction"], roce_config["consistency"], short)
            for i in index[failing]
        ]
        final = and_tri_state(risk, roce)
    else:
        final = risk.copy()

    risk_detail = pd.Series("", index=index, dtype=object)
    failed_because = pd.Series("", index=index, dtype=object)
    for i in index:
        fails = [detail.loc[i] for passes, detail in gates.values() if passes.loc[i] is False]
        missing = [key for key, (passes, _) in gates.items() if pd.isna(passes.loc[i])]
        if fails:
            risk_detail.loc[i] = "; ".join(fails)
        elif missing:
            risk_detail.loc[i] = f"not enough data: {', '.join(missing)}"
        roce_failed = roce is not None and roce.loc[i] is False
        roce_missing = roce is not None and pd.isna(roce.loc[i])
        all_fails = fails + ([roce_detail.loc[i]] if roce_failed else [])
        if all_fails:
            failed_because.loc[i] = "; ".join(all_fails)
        elif missing or roce_missing:
            failed_because.loc[i] = f"not enough data: {', '.join(missing + (['ROCE'] if roce_missing else []))}"

    return {
        "gates": gates,
        "risk": risk,
        "risk_detail": risk_detail,
        "roce_filter": filter_key if roce_config is not None else None,
        "roce_config": roce_config,
        "roce_threshold": roce_threshold,
        "roce": roce,
        "roce_detail": roce_detail,
        "roce_value": roce_value,
        "final": final,
        "failed_because": failed_because,
        "cscore_scores": cscore_year_scores(universe, bool(s["o5_use_c6"])),
        "settings": s,
    }


def nalanda_funnel_counts(funnel: dict) -> dict:
    """The funnel line's numbers: total, passing risk gates, passing both
    stages, failing risk gates, risk-gate verdict unknown, and per-gate
    failure counts (a company failing several gates counts under each)."""
    risk = funnel["risk"]
    return {
        "total": int(len(risk)),
        "risk_pass": int((risk == True).sum()),  # noqa: E712
        "risk_fail": int((risk == False).sum()),  # noqa: E712
        "risk_unknown": int(risk.isna().sum()),
        "final_pass": int((funnel["final"] == True).sum()),  # noqa: E712
        "final_unknown": int(funnel["final"].isna().sum()),
        "gate_fails": {key: int((passes == False).sum()) for key, (passes, _) in funnel["gates"].items()},  # noqa: E712
    }


def nalanda_funnel_roce_columns(funnel: dict) -> tuple[str | None, str | None, list[str]]:
    """(verdict column, summary value column, Y1..Y10 columns) the result
    table shows for the funnel's chosen ROCE filter — all None/[] with no
    filter. The summary value is the median for a median filter, the lowest
    of the 10 years for an every-year filter (the number that decides it)."""
    config = funnel["roce_config"]
    if config is None:
        return None, None, []
    row = config["row"]
    value_col = f"{config['label']} – {'median' if config['consistency'] == 'median' else 'lowest year'} (%)"
    return config["label"], value_col, [f"{row} Y{y} (%)" for y in range(1, 11)]


def nalanda_funnel_table(universe: pd.DataFrame, funnel: dict) -> pd.DataFrame:
    """The Nalanda Funnel tab's result table, one row per company (aligned to
    `universe.index`): ownership columns, C-score Y1..Y3, one tri-state column
    per risk gate, "Risk gates passed", the chosen ROCE filter's value(s) and
    verdict, "Final" and "Failed because"."""
    table = pd.DataFrame(index=universe.index)
    for col in ["Symbol", "Industry", *OWNERSHIP_COLUMNS]:
        table[col] = universe[col] if col in universe.columns else pd.NA
    table = table.drop(columns=["Diversified / holdco"])
    for col in funnel["cscore_scores"].columns:
        table[col] = funnel["cscore_scores"][col]
    for gate in NALANDA_RISK_GATES:
        table[nalanda_gate_column(gate)] = funnel["gates"][gate["key"]][0]
    table["Risk gates passed"] = funnel["risk"]
    verdict_col, value_col, year_cols = nalanda_funnel_roce_columns(funnel)
    if verdict_col is not None:
        table[value_col] = funnel["roce_value"].round(2)
        for col in year_cols:
            table[col] = pd.to_numeric(universe[col], errors="coerce")
        table[verdict_col] = funnel["roce"]
    table["Final"] = funnel["final"]
    table["Failed because"] = funnel["failed_because"]
    return table


def nalanda_company_summary(universe: pd.DataFrame, symbol: str, settings: dict | None = None) -> dict | None:
    """Data Explorer's "Ownership and accounts" row for one company, or None
    if it isn't in `universe`. Every gate and the ROCE filter are per-company
    (no peer percentiles), so running nalanda_funnel() on the one row gives
    exactly the verdict the full-universe run does."""
    match = universe.loc[universe["Symbol"] == symbol]
    if match.empty:
        return None
    one = match.iloc[[0]]
    funnel = nalanda_funnel(one, settings)
    idx = one.index[0]
    row = one.iloc[0]

    def field(col):
        return row[col] if col in one.columns else pd.NA

    return {
        **{col: field(col) for col in OWNERSHIP_COLUMNS},
        **{col: funnel["cscore_scores"].loc[idx, col] for col in funnel["cscore_scores"].columns},
        "risk": funnel["risk"].loc[idx],
        "final": funnel["final"].loc[idx],
        "failed_because": funnel["failed_because"].loc[idx],
    }


def nalanda_funnel_view_mask(funnel: dict, show: str) -> pd.Series:
    """Rows for the result table's "Show" radio (NALANDA_FUNNEL_SHOW_OPTIONS)."""
    risk, final = funnel["risk"], funnel["final"]
    roce = funnel["roce"] if funnel["roce"] is not None else pd.Series(True, index=risk.index, dtype=object)

    def as_bool(mask):
        return mask.fillna(False).astype(bool)

    if show == "Final list":
        return as_bool(final == True)  # noqa: E712
    if show == "Failed risk gates":
        return as_bool(risk == False)  # noqa: E712
    if show == "Passed risk gates, failed ROCE":
        return as_bool((risk == True) & (roce == False))  # noqa: E712
    if show == "Not enough data":
        return final.isna()
    return pd.Series(True, index=risk.index)


# Every screen evaluate_screens_for_company()/portfolio_screen_overlay() report,
# in emission order — (Filter label, Group). A single source of truth so the
# "symbol not in cache" branch and the portfolio overlay's column list can't
# drift from each other or from the real per-screen logic below.
SCREEN_LABELS = (
    [("SSGR", "SSGR")]
    + [(cfg["label"], "Moats" if cfg["group"] == "moats" else "Nalanda's F") for cfg in MOAT_METRIC_CONFIG.values()]
    + [("Nalanda Risk Gates", "Nalanda Funnel"), ("Nalanda Final", "Nalanda Funnel")]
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
    min_market_cap = magic_formula_overrides.get("min_market_cap", MAGIC_FORMULA_DEFAULT_MIN_MARKET_CAP)
    magic_formula = {"min_market_cap": min_market_cap, "lists": {}}
    for label, basis in MAGIC_FORMULA_LISTS.items():
        magic_formula["lists"][label] = magic_formula_ranking(universe, basis, min_market_cap)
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
    ue_is_financial = universe["Sector"] == FINANCIAL_SECTOR
    ue_combined = ue_gates["nonfin_combined"].where(~ue_is_financial, ue_gates["fin_combined"])
    result["underestimated"] = {
        "gates": ue_gates,
        "combined": ue_combined,
        "thresholds": ue_thresholds,
        "is_financial": ue_is_financial,
    }

    result["nalanda_funnel"] = nalanda_funnel(universe, overrides.get("nalanda_funnel", {}))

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

    funnel = shared["nalanda_funnel"]
    for label, passes_all, detail_all in [
        ("Nalanda Risk Gates", funnel["risk"], funnel["risk_detail"]),
        ("Nalanda Final", funnel["final"], funnel["failed_because"]),
    ]:
        passes = passes_all.loc[idx]
        detail = "—" if passes is True else (detail_all.loc[idx] or "not enough data")
        rows.append((label, "Nalanda Funnel", passes, detail))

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
    for label, basis in MAGIC_FORMULA_LISTS.items():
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
            mf_detail = magic_formula_exclusion_detail(urow, basis, min_market_cap)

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

        row["Nalanda Risk Gates"] = shared["nalanda_funnel"]["risk"].loc[idx]
        row["Nalanda Final"] = shared["nalanda_funnel"]["final"].loc[idx]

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
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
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


# ---------------------------------------------------------------- Macro page

MACRO_LOOKBACK = 6  # months: "rates are up", "the rupee is weaker" and "reserves are down" compare with this long ago
PRICE_LIMIT = 6.0  # % a year: the top of the RBI's target range
RUPEE_FALL = 3.0  # % weaker over the lookback counts as weakening
RESERVES_FALL = 5.0  # % below the lookback's peak counts as falling
YIELD_RISE = 0.5  # points: a 10-year yield up this much over the lookback counts as dearer borrowing
THIN_MARGIN = 10.0  # operating margin, %
LOW_COVER = 3.0  # interest cover, times
EXPORT_INDUSTRIES = {"IT - Software", "Pharmaceuticals & Biotechnology"}
OFFICIAL_INFLATION = "CPI inflation (% YoY)"  # optional row in the Macro sheet
RUPEE, REPO, BOND_YIELD = "USD/INR", "Repo rate (%)", "10-year bond yield (%)"


def add_store_macro(table: pd.DataFrame, monthly: pd.DataFrame) -> pd.DataFrame:
    """macro_table() plus the Market data store's monthly rupee and rates (prices.macro_monthly), newest month first.
    Where the sheet has a row of the same name, the store's values win and the sheet's fill the gaps."""
    if monthly.empty:
        return table
    out = table.copy()
    out.index = pd.to_datetime(out.index)
    out = out.reindex(out.index.union(monthly.index).sort_values(ascending=False))
    for column in monthly.columns:
        ours = pd.to_numeric(monthly[column], errors="coerce").reindex(out.index)
        out[column] = ours.combine_first(_numeric_column(out, column))
    return out


def macro_values(table: pd.DataFrame, name: str) -> pd.Series:
    """One parameter's readings, oldest first, without blanks."""
    values = _numeric_column(table, name).dropna()
    values.index = pd.to_datetime(values.index)
    return values.astype(float).sort_index()


def _months_ago(values: pd.Series, months: int) -> float:
    """The reading `months` before the latest one; NaN when that month is missing."""
    return float(values.get(values.index[-1] - pd.DateOffset(months=months), float("nan"))) if len(values) else float("nan")


def price_rise(table: pd.DataFrame) -> dict | None:
    """How fast consumer prices are rising, % a year. The official yearly figure if the sheet has it for the latest CPI
    month, else the index against a year earlier, else the last three months at a yearly pace (not seasonally adjusted).
    {"value", "official" (bool: a true yearly rate), "month"}, or None with under four months."""
    index, official = macro_values(table, "CPI"), macro_values(table, OFFICIAL_INFLATION)
    if len(official) and (index.empty or official.index[-1] >= index.index[-1]):
        return {"value": float(official.iloc[-1]), "official": True, "month": official.index[-1]}
    if index.empty:
        return None
    for months, power in ((12, 1), (3, 4)):
        before = _months_ago(index, months)
        if before > 0:
            return {"value": ((index.iloc[-1] / before) ** power - 1) * 100, "official": months == 12, "month": index.index[-1]}
    return None


def reserves_fall(table: pd.DataFrame) -> dict | None:
    """Foreign reserves against their highest month of the last MACRO_LOOKBACK + 1: latest, peak, peak_month, fall (%)."""
    values = macro_values(table, "FX reserves - USD Bn")
    if values.empty:
        return None
    recent = values[values.index >= values.index[-1] - pd.DateOffset(months=MACRO_LOOKBACK)]
    return {"latest": float(values.iloc[-1]), "peak": float(recent.max()), "peak_month": recent.idxmax(),
            "fall": float((1 - values.iloc[-1] / recent.max()) * 100)}


def macro_signals(table: pd.DataFrame) -> dict[str, dict]:
    """Four pressures -> {"on": True, False or None (no data), "why"}: prices, rates, rupee, activity."""
    unknown = {"on": None, "why": "No figures"}
    out = dict.fromkeys(["prices", "rates", "rupee", "activity"], unknown)

    rise = price_rise(table)
    if rise:
        out["prices"] = {"on": bool(rise["value"] > PRICE_LIMIT), "why": (
            f"Prices up {rise['value']:.1f}% in a year" if rise["official"] else f"Prices rising at {rise['value']:.1f}% a year")}

    repo, bond = macro_values(table, REPO), macro_values(table, BOND_YIELD)
    moves = {name: s.iloc[-1] - _months_ago(s, MACRO_LOOKBACK) for name, s in (("repo", repo), ("bond", bond)) if len(s)}
    if pd.notna(moves.get("repo", float("nan"))):
        move = moves["repo"]
        since = f"{repo.index[-1] - pd.DateOffset(months=MACRO_LOOKBACK):%B}"
        out["rates"] = {"on": bool(move > 0), "why": f"RBI rate {repo.iloc[-1]:.2f}%, " + (
            f"{'up' if move > 0 else 'down'} {abs(move):.2f} points since {since}" if abs(move) > 1e-9 else f"unchanged since {since}")}
    if moves.get("bond", 0) >= YIELD_RISE and not out["rates"]["on"]:
        out["rates"] = {"on": True, "why": f"10-year bond yield up {moves['bond']:.1f} points in six months"}

    rupee, reserves = macro_values(table, RUPEE), reserves_fall(table)
    weaker = (rupee.iloc[-1] / _months_ago(rupee, MACRO_LOOKBACK) - 1) * 100 if len(rupee) else float("nan")
    thinner = reserves is not None and reserves["fall"] >= RESERVES_FALL
    parts = []
    if pd.notna(weaker):
        parts.append("Rupee steady over six months" if abs(weaker) < 0.5 else
                     f"Rupee {'down' if weaker > 0 else 'up'} {abs(weaker):.1f}% in six months")
    if thinner:
        joiner = ", but reserves" if parts and weaker < RUPEE_FALL else ", and reserves" if parts else "Reserves"
        parts.append(f"{joiner} down {reserves['fall']:.0f}%" + ("" if parts else f" since {reserves['peak_month']:%B}"))
    if parts or reserves:
        out["rupee"] = {"on": bool(weaker >= RUPEE_FALL or thinner), "why": "".join(parts) or "Reserves holding up"}

    pmis = {n: macro_values(table, f"{n} PMI") for n in ("Manufacturing", "Services")}
    pmis = {n: s.iloc[-1] for n, s in pmis.items() if len(s)}
    if pmis:
        low = [n for n, v in pmis.items() if v < 50]
        out["activity"] = {"on": bool(low), "why": f"{' and '.join(low)} PMI below 50" if low else
                           "Both PMIs above 50" if len(pmis) == 2 else f"{next(iter(pmis))} PMI above 50"}
    return out


def macro_headline(signals: dict[str, dict], table: pd.DataFrame) -> str:
    """One sentence: activity first, then whatever is going the wrong way."""
    on = lambda key: signals[key]["on"]  # noqa: E731
    reserves, rupee = reserves_fall(table), macro_values(table, RUPEE)
    weaker = len(rupee) and rupee.iloc[-1] / _months_ago(rupee, MACRO_LOOKBACK) - 1 >= RUPEE_FALL / 100
    worries = [text for flag, text in (
        (on("prices"), "prices are rising fast"), (on("rates"), "interest rates are going up"),
        (weaker, "the rupee is weakening"),
        (reserves is not None and reserves["fall"] >= RESERVES_FALL, "foreign reserves are falling")) if flag]
    start = {True: "Activity is slowing", False: "Activity is growing", None: ""}[on("activity")]
    listed = " and ".join([", ".join(worries[:-1]), worries[-1]] if len(worries) > 1 else worries)
    if not worries:
        return f"{start}, with no warning signs elsewhere" if start else "No warning signs in the figures here"
    if not start:
        return listed[0].upper() + listed[1:]
    return f"{start}, {'and' if on('activity') else 'but'} {listed}"


def macro_readings(table: pd.DataFrame) -> list[dict]:
    """The page's tiles, in order; a parameter with no readings is left out.
    name, value, reading, alert (bool), note, month, series (last 12, oldest first), mark (a reference level or None)."""
    tiles = []

    def add(name, values, value, reading, note, alert=False, mark=None):
        tiles.append({"name": name, "value": value, "reading": reading, "alert": alert, "note": note,
                      "month": values.index[-1], "series": values.tail(12), "mark": mark})

    def before(values):
        return values.iloc[-2] if len(values) > 1 else float("nan")

    gdp = macro_values(table, "GDP") * 100  # kept as a fraction, repeated for each month of the quarter
    if len(gdp):
        last = _months_ago(gdp, 3)
        move = gdp.iloc[-1] - last
        add("Economic growth", gdp, f"{gdp.iloc[-1]:.1f}%",
            "" if pd.isna(move) else "Steady" if abs(move) < 0.3 else "Faster" if move > 0 else "Slower",
            "GDP against a year earlier." + (f" The quarter before was {last:.1f}%." if pd.notna(last) else ""), alert=bool(move <= -1))
    for label, name in (("Factory activity", "Manufacturing PMI"), ("Services activity", "Services PMI")):
        pmi = macro_values(table, name)
        if len(pmi):
            prior = before(pmi)
            change = "" if pd.isna(prior) else f", {'up from' if pmi.iloc[-1] > prior else 'down from' if pmi.iloc[-1] < prior else 'same as'} {prior:.1f}"
            add(label, pmi, f"{pmi.iloc[-1]:.1f}", {"Expansion": "Expanding", "Contraction": "Shrinking"}.get(pmi_status(pmi.iloc[-1]), "Flat"),
                f"{name}{change}. Above 50 means growing.", alert=pmi.iloc[-1] < 50, mark=50)
    iip = macro_values(table, "IIP")
    if len(iip):
        year, month = (iip.iloc[-1] / _months_ago(iip, 12) - 1) * 100, (iip.iloc[-1] / before(iip) - 1) * 100
        move, span = (year, "in a year") if pd.notna(year) else (month, "in the month")
        add("Industrial output", iip, f"{iip.iloc[-1]:.1f}", "" if pd.isna(move) else "Rising" if move > 0 else "Falling" if move < 0 else "Flat",
            "IIP index" + (f", {'up' if move >= 0 else 'down'} {abs(move):.1f}% {span}." if pd.notna(move) else "."), alert=bool(year < 0))
    cpi, rise = macro_values(table, "CPI"), price_rise(table)
    if rise:
        fast = rise["value"] > PRICE_LIMIT
        add("Consumer prices", cpi if len(cpi) else macro_values(table, OFFICIAL_INFLATION), f"{rise['value']:+.1f}%".replace("-", "−"),
            "Rising fast" if fast else "In range" if rise["value"] >= 2 else "Low",
            ("CPI against a year earlier." if rise["official"] else "CPI over the last three months, as a yearly pace.") + " The RBI's limit is 6%.", alert=fast)
    repo, bond = macro_values(table, REPO), macro_values(table, BOND_YIELD)
    if len(repo):
        move = repo.iloc[-1] - _months_ago(repo, MACRO_LOOKBACK)
        add("RBI repo rate", repo, f"{repo.iloc[-1]:.2f}%", "" if pd.isna(move) else "Rising" if move > 0 else "Falling" if move < 0 else "Unchanged",
            ("" if pd.isna(move) or not move else f"{'Up' if move > 0 else 'Down'} {abs(move):.2f} points in six months. ")
            + (f"The 10-year bond yields {bond.iloc[-1]:.2f}% ({bond.index[-1]:%b})." if len(bond) else ""), alert=bool(move > 0))
    rupee = macro_values(table, RUPEE)
    if len(rupee):
        move = (rupee.iloc[-1] / _months_ago(rupee, MACRO_LOOKBACK) - 1) * 100
        year = (rupee.iloc[-1] / _months_ago(rupee, 12) - 1) * 100
        add("Rupees per dollar", rupee, f"₹{rupee.iloc[-1]:.2f}",
            "" if pd.isna(move) else "Steady" if abs(move) < 0.5 else "Rupee weaker" if move > 0 else "Rupee stronger",
            " ".join(f"{abs(v):.1f}% {'weaker' if v > 0 else 'stronger'} {span}." for v, span in ((move, "in six months"), (year, "in a year")) if pd.notna(v)),
            alert=bool(move >= RUPEE_FALL))
    reserves = reserves_fall(table)
    if reserves:
        values = macro_values(table, "FX reserves - USD Bn")
        falling, prior = reserves["fall"] >= RESERVES_FALL, before(values)
        add("Foreign reserves", values, f"${reserves['latest']:.0f} bn",
            "Falling" if falling else "" if pd.isna(prior) else "Rising" if values.iloc[-1] > prior else "Steady",
            (f"Down ${reserves['peak'] - reserves['latest']:.0f} bn from {reserves['peak_month']:%B}. " if falling else "") + "A cushion for the rupee.", alert=falling)
    return tiles


def macro_exposures(holdings: pd.DataFrame, universe: pd.DataFrame, industry_sheet: pd.DataFrame, cyclical: set[str]) -> dict[str, pd.DataFrame]:
    """The holdings most open to each pressure in macro_signals(), plus "exporters" (who may gain from a weaker rupee).
    Each frame has Symbol and Weight (%), largest first. Margin and interest cover leave out financials, whose accounts
    don't work that way, and holdings with no figure."""
    figures = universe.drop_duplicates("Symbol").set_index("Symbol")
    lookup = industry_sheet.drop_duplicates("Symbol").set_index("Symbol")
    h = holdings.drop_duplicates("Symbol").set_index("Symbol")[["Weight (%)"]]
    company = h.index.to_series().map(lookup["Macro-economic Sector"]) != FINANCIAL_SECTOR
    industry = h.index.to_series().map(lookup["Industry"])
    masks = {
        "prices": company & (figures["OPM Y1 (%)"].reindex(h.index) < THIN_MARGIN),
        "rates": company & (figures["InterestCoverage Latest (x)"].reindex(h.index) < LOW_COVER),
        "rupee": industry == "Petroleum Products",
        "activity": industry.isin(cyclical),
        "exporters": industry.isin(EXPORT_INDUSTRIES),
    }
    return {key: h[mask].sort_values("Weight (%)", ascending=False).reset_index() for key, mask in masks.items()}


def quarter_label(code: str) -> str:
    """'Q227' -> 'Q2 FY27'."""
    return f"Q{code[1]} FY{code[2:]}"


def quarter_months(code: str) -> str:
    """'Q227' -> 'July to September 2026'."""
    quarter, year = int(code[1]), 2000 + int(code[2:])
    months = {1: "April to June", 2: "July to September", 3: "October to December", 4: "January to March"}[quarter]
    return f"{months} {year if quarter == 4 else year - 1}"


def _year_before(code: str) -> str:
    return f"{code[:2]}{int(code[2:]) - 1:02d}"


def quarter_growth(quarter_sheet: pd.DataFrame, code: str) -> pd.DataFrame:
    """Companies that reported sales in `code` (e.g. "Q227") and a year earlier, indexed by Symbol: Before and Now (net
    profit, Cr), Grew (profit is higher), Sales growth (%). Zero sales means not reported."""
    q = quarter_sheet.drop_duplicates("Symbol").set_index("Symbol")
    old = _year_before(code)
    columns = [f"Rev-{code}", f"Rev-{old}", f"Net-{code}", f"Net-{old}"]
    if any(c not in q.columns for c in columns):
        return pd.DataFrame(columns=["Before", "Now", "Grew", "Sales growth (%)"])
    f = q[columns].apply(pd.to_numeric, errors="coerce").set_axis(["rev", "rev_old", "now", "before"], axis=1).dropna()
    f = f[(f["rev"] > 0) & (f["rev_old"] > 0)]
    return pd.DataFrame({"Before": f["before"], "Now": f["now"], "Grew": f["now"] > f["before"],
                         "Sales growth (%)": (f["rev"] / f["rev_old"] - 1) * 100})


def quarter_codes(quarter_sheet: pd.DataFrame, reported: float = 0.5) -> list[str]:
    """Quarters that can be compared with a year earlier, newest first. The newest is skipped until at least `reported` of
    the companies that reported a year earlier have reported again (early in a results season the few that have mislead)."""
    codes = [c[4:] for c in quarter_sheet.columns if str(c).startswith("Rev-Q")]
    codes = sorted((c for c in codes if _year_before(c) in codes), key=lambda c: (int(c[2:]), int(c[1])), reverse=True)
    while codes:
        old = pd.to_numeric(quarter_sheet[f"Rev-{_year_before(codes[0])}"], errors="coerce") > 0
        new = pd.to_numeric(quarter_sheet[f"Rev-{codes[0]}"], errors="coerce") > 0
        if old.any() and (new & old).sum() / old.sum() >= reported:
            break
        codes = codes[1:]
    return codes


def profit_breadth(quarter_sheet: pd.DataFrame, holdings: pd.DataFrame, quarters: int = 12) -> pd.DataFrame:
    """Share of companies whose profit grew on a year earlier, oldest quarter first: Quarter, Code, Yours (%) (by value, at
    today's weights, over holdings with figures), All listed (%) (by number)."""
    weights = holdings.drop_duplicates("Symbol").set_index("Symbol")["Weight (%)"]
    rows = []
    for code in quarter_codes(quarter_sheet)[:quarters]:
        g = quarter_growth(quarter_sheet, code)
        mine = weights.reindex(g.index).dropna()
        rows.append({"Quarter": quarter_label(code), "Code": code,
                     "Yours (%)": mine[g.loc[mine.index, "Grew"]].sum() / mine.sum() * 100 if mine.sum() else float("nan"),
                     "All listed (%)": g["Grew"].mean() * 100 if len(g) else float("nan")})
    return pd.DataFrame(rows[::-1], columns=["Quarter", "Code", "Yours (%)", "All listed (%)"])


def profit_fell(growth: pd.DataFrame, holdings: pd.DataFrame) -> pd.DataFrame:
    """Your holdings whose profit fell, largest first: Symbol, Weight (%), Before, Now."""
    f = holdings.drop_duplicates("Symbol")[["Symbol", "Weight (%)"]].merge(growth.rename_axis("Symbol").reset_index(), on="Symbol")
    return f[~f["Grew"].astype(bool)].sort_values("Weight (%)", ascending=False)[["Symbol", "Weight (%)", "Before", "Now"]].reset_index(drop=True)


def sector_growth(growth: pd.DataFrame, holdings: pd.DataFrame, industry_sheet: pd.DataFrame) -> pd.DataFrame:
    """Per macro sector you hold, largest first: Sector, Weight (%), Sales growth (%) (median of all listed), Listed grew (%),
    Yours grew (%) (by value, NaN with no figures)."""
    sector = industry_sheet.drop_duplicates("Symbol").set_index("Symbol")["Macro-economic Sector"]
    weights = holdings.drop_duplicates("Symbol").set_index("Symbol")["Weight (%)"]
    rows = []
    for name, weight in weights.groupby(weights.index.map(sector)).sum().sort_values(ascending=False).items():
        g = growth[growth.index.map(sector) == name]
        mine = weights.reindex(g.index).dropna()
        rows.append({"Sector": name, "Weight (%)": weight, "Sales growth (%)": g["Sales growth (%)"].median(),
                     "Listed grew (%)": g["Grew"].mean() * 100 if len(g) else float("nan"),
                     "Yours grew (%)": mine[g.loc[mine.index, "Grew"]].sum() / mine.sum() * 100 if mine.sum() else float("nan")})
    return pd.DataFrame(rows, columns=["Sector", "Weight (%)", "Sales growth (%)", "Listed grew (%)", "Yours grew (%)"])


CPI_SHORT_NAMES = dict(zip(CPI_BASKET_CATEGORIES, [
    "Food and drinks", "Tobacco and alcohol", "Clothing and footwear", "Housing, water and power", "Household goods", "Health",
    "Transport", "Phones and internet", "Recreation and culture", "Education", "Restaurants and hotels", "Personal care"]))


def cpi_category_changes(table: pd.DataFrame) -> tuple[pd.DataFrame, pd.Timestamp | None, bool]:
    """(Category and Change (%), largest first; the month compared with; True when that is a year earlier).
    A year earlier once the sheet has it, else the sheet's first CPI month. Categories without both readings are left out."""
    series = {c: macro_values(table, c) for c in CPI_BASKET_CATEGORIES}
    dates = [s.index for s in series.values() if len(s)]
    if not dates:
        return pd.DataFrame(columns=["Category", "Change (%)"]), None, False
    latest, first = max(d[-1] for d in dates), min(d[0] for d in dates)
    year_ago = latest - pd.DateOffset(months=12)
    yearly = first <= year_ago
    base = year_ago if yearly else first
    rows = [{"Category": CPI_SHORT_NAMES[c], "Change (%)": (s[latest] / s[base] - 1) * 100}
            for c, s in series.items() if latest in s.index and base in s.index and s[base] and latest > base]
    return pd.DataFrame(rows, columns=["Category", "Change (%)"]).sort_values("Change (%)", ascending=False).reset_index(drop=True), base, yearly


def listed_ten_years(universe: pd.DataFrame, period_labels: list[str]) -> pd.DataFrame:
    """Per fiscal year, all listed companies except financials added together: Operating margin, Net margin, Capex (% of
    sales) and Debt (% of fixed assets)."""
    companies = universe[universe["Macro-economic Sector"] != FINANCIAL_SECTOR]
    totals, debt = bottom_up_aggregate_table(companies, period_labels), bottom_up_borr_vs_nb(companies, period_labels)
    return pd.DataFrame({
        "Operating margin": totals["OPM"], "Net margin": totals["NPM"], "Capex, % of sales": totals["CapexIntensity"],
        "Debt, % of fixed assets": _safe_divide(debt["Borr"], debt["NB"]) * 100,
    })


def holding_groups(holdings: pd.DataFrame, industry_sheet: pd.DataFrame, level: str) -> pd.Series:
    """Your weight (%) in each group at `level`, largest first. Holdings missing from the Industry sheet are left out."""
    if holdings.empty or level not in industry_sheet.columns:
        return pd.Series(dtype=float)
    groups = industry_sheet.drop_duplicates("Symbol").set_index("Symbol")[level]
    weights = holdings.drop_duplicates("Symbol").set_index("Symbol")["Weight (%)"]
    return weights.groupby(weights.index.map(groups)).sum().sort_values(ascending=False)


def largest_companies(universe: pd.DataFrame, level: str, groups: list[str], count: int = 3) -> pd.Series:
    """The `count` largest companies by market cap in each group, as "A, B, C"."""
    members = universe[universe[level].isin(groups)].sort_values("Market Cap (Cr)", ascending=False)
    return members.groupby(level)["Symbol"].apply(lambda s: ", ".join(s.astype(str).head(count))).reindex(groups)
