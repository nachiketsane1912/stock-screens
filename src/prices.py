"""Share prices from the shared Market data store (Finance\\Market data). No Streamlit calls.

Thin wrappers over `market_data.store`, for the Portfolio page, the Data health section and the screen backtests. This
is the only module here that imports the store; everything degrades to "no prices" when the store isn't there.

Prices are daily closes adjusted by Kite for splits and bonuses. Not adjusted: demergers and most dividends (Kite does
adjust for some large dividends), so a return across a demerger looks like a loss. Stocks delisted before the store was
built (Dec 2026) aren't in it, so a backtest over past years looks better than reality.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Iterable

import pandas as pd

try:
    from market_data import paths as store_paths, store
except ImportError:  # not pip-installed: use the folder next to this project
    sys.path.append(str(Path(__file__).resolve().parents[2] / "Market data" / "code"))
    try:
        from market_data import paths as store_paths, store
    except ImportError:
        store = store_paths = None

MARKET_INDEX = "NIFTY 50"  # its candles are the trading calendar


def _clean(symbols: Iterable) -> list[str]:
    return list(dict.fromkeys(str(s).strip() for s in symbols if pd.notna(s)))


def store_available() -> bool:
    return store is not None and bool(store.available_symbols())


def price_on(symbols: Iterable[str], date) -> pd.Series:
    """Each symbol's close on `date`, or on its last trading day before it. NaN with no price by then. A stock that
    stopped trading keeps its last price, however old."""
    wanted = _clean(symbols)
    if not store_available():
        return pd.Series(float("nan"), index=wanted)
    return store.price_on("close", wanted, date).reindex(wanted).astype(float)


def returns_between(symbols: Iterable[str], start, end) -> pd.Series:
    """Price return from `start` to `end` as a fraction (0.10 = +10%), both by price_on()'s rule. NaN for a stock with
    no price yet at `start`."""
    wanted = _clean(symbols)
    return price_on(wanted, end) / price_on(wanted, start) - 1


def trading_days(start, end) -> pd.DatetimeIndex:
    """NSE trading days from `start` to `end`, both included."""
    if store is None or not store_paths.index_file(MARKET_INDEX).exists():
        return pd.DatetimeIndex([])
    return store.index(MARKET_INDEX).loc[pd.Timestamp(start):pd.Timestamp(end)].index


# ---------------------------------------------------------------- Portfolio page


def _weekly(prices: pd.DataFrame) -> pd.DataFrame:
    """Last price of each week ending Thursday, the day the `Portfolio price history` sheet uses. NaN for a week without
    a price."""
    return prices.resample("W-THU").last()


def holdings_price_history(
    sheet: pd.DataFrame | None, symbols: Iterable[str]
) -> tuple[pd.DataFrame | None, list[str]]:
    """Weekly closes of `symbols` in the layout of the `Portfolio price history` sheet (Date + one column per symbol),
    which portfolio_price_returns() reads: from the store, or from `sheet` for a symbol the store doesn't have.

    Returns `(history, fallback_symbols)`. Without a store, `history` is `sheet` itself, unchanged. A symbol in neither
    has no column. The week still in progress is left out.
    """
    wanted = _clean(symbols)
    in_sheet = {} if sheet is None else {str(c).strip(): c for c in sheet.columns if c != "Date"}
    if not store_available():
        return sheet, sorted(s for s in wanted if s in in_sheet)

    daily = store.panel("close", wanted)
    fallback = sorted(s for s in wanted if s not in daily.columns and s in in_sheet)
    frames = [_weekly(daily)] if not daily.empty else []
    if fallback:
        old = sheet[["Date", *(in_sheet[s] for s in fallback)]].copy()
        old.columns = ["Date", *fallback]
        old["Date"] = pd.to_datetime(old["Date"], errors="coerce")
        old = old.dropna(subset=["Date"]).sort_values("Date").set_index("Date").apply(pd.to_numeric, errors="coerce")
        frames.append(_weekly(old))
    if not frames:
        return None, []
    weekly = pd.concat(frames, axis=1)
    last_day = daily.index.max() if not daily.empty else old.index.max()
    weekly = weekly[weekly.index <= last_day].dropna(how="all")
    return weekly.rename_axis("Date").reset_index(), fallback


def market_weekly(sheet: pd.DataFrame | None) -> pd.Series | None:
    """Weekly closes of MARKET_INDEX, on the same dates as holdings_price_history(): from the store, or from the
    `Portfolio price history` sheet's own MARKET_INDEX column. None if neither has it."""
    if store_available() and store_paths.index_file(MARKET_INDEX).exists():
        daily = store.index(MARKET_INDEX)["close"]
        weekly = _weekly(daily)
        return weekly[weekly.index <= daily.index.max()].dropna()
    if sheet is None or MARKET_INDEX not in sheet.columns:
        return None
    old = sheet[["Date", MARKET_INDEX]].copy()
    old["Date"] = pd.to_datetime(old["Date"], errors="coerce")
    old = old.dropna(subset=["Date"]).sort_values("Date").set_index("Date")[MARKET_INDEX]
    old = pd.to_numeric(old, errors="coerce")
    # Without a store, holdings_price_history() returns the sheet with its own dates (a week whose Thursday was a holiday
    # is dated another day), so the index must keep them too or those weeks won't line up.
    return (_weekly(old) if store_available() else old).dropna()


# ---------------------------------------------------------------- Data health


def coverage(symbols: Iterable[str]) -> dict | None:
    """How many of the screener's companies have prices in the store; None without a store.

    Keys: `companies`, `with_prices`, `missing` (frame: Symbol, Reason), `first_date`, `last_date`,
    `since_start` (companies whose prices go back to the store's first day).
    """
    if not store_available():
        return None
    wanted = _clean(symbols)
    stored = set(store.available_symbols())
    reg = store.registry().drop_duplicates("symbol").set_index("symbol")
    have = [s for s in wanted if s in stored]
    missing = [s for s in wanted if s not in stored]
    reasons = store.unmatched().drop_duplicates("symbol").set_index("symbol")["reason"]
    first = pd.to_datetime(reg["first_date"].reindex(have), errors="coerce")
    last = pd.to_datetime(reg["last_date"].reindex(have), errors="coerce")
    return {
        "companies": len(wanted),
        "with_prices": len(have),
        "missing": pd.DataFrame({
            "Symbol": missing,
            "Reason": [reasons.get(s, "not fetched yet: run Market data\\fetch_india.bat") for s in missing],
        }),
        "first_date": first.min(),
        "last_date": last.max(),
        "since_start": int((first == first.min()).sum()),
    }


def macro_daily() -> dict[str, pd.Series]:
    """The store's rupee and interest rates by date: any of "USDINR", "REPO", "GSEC10Y" that have been fetched."""
    if store is None or not hasattr(store, "macro"):  # no store, or one from before fetch_macro.py
        return {}
    return {name: store.macro(name) for name in store.MACRO_SERIES if store_paths.macro_file(name).exists()}


def macro_monthly() -> pd.DataFrame:
    """The same by month, under the Macro sheet's labels (data_loader.RUPEE, REPO, BOND_YIELD). Empty when never fetched."""
    if store is None or not hasattr(store, "macro_monthly"):
        return pd.DataFrame()
    return store.macro_monthly()


def close_panel(symbols: Iterable[str], start=None) -> pd.DataFrame:
    """Daily closes, date x symbol, from `start`; symbols the store doesn't have are left out. Empty without a store."""
    wanted = _clean(symbols)
    if not store_available():
        return pd.DataFrame()
    # Read the whole panel and pick columns here: store.panel(symbols=...) re-reads the parquet schema once per symbol,
    # which took over a minute for ~2,800 symbols against well under a second for the whole file.
    panel = store.panel("close", None, start=start)
    return panel[[s for s in wanted if s in panel.columns]]


def index_closes(name: str = MARKET_INDEX) -> pd.Series:
    """One index's daily closes ('NIFTY 500', say). Empty if the store doesn't have it."""
    if store is None or not store_paths.index_file(name).exists():
        return pd.Series(dtype=float)
    return store.index(name)["close"]
