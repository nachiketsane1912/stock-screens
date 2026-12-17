"""prices.py, on a small fake Market data store in a temp folder (MARKET_DATA_DIR)."""
import importlib
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import prices
from data_loader import portfolio_price_returns

DAYS = pd.bdate_range("2024-01-01", "2024-03-26")  # ends on a Tuesday


def write(path: Path, days, closes):
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"date": days.strftime("%Y-%m-%d"), "open": closes, "high": closes, "low": closes, "close": closes,
                  "volume": 100}).to_csv(path, index=False)


@pytest.fixture
def fake_store(tmp_path, monkeypatch):
    """AAA rises by 1 a day from 100; NEW lists on 1 Feb 2024; GONE stops trading on 31 Jan; no file for SHEETONLY."""
    monkeypatch.setenv("MARKET_DATA_DIR", str(tmp_path))
    importlib.reload(prices.store_paths)
    india = tmp_path / "india"
    write(india / "daily" / "AAA.csv", DAYS, 100.0 + np.arange(len(DAYS)))
    new, gone = DAYS[DAYS >= "2024-02-01"], DAYS[DAYS <= "2024-01-31"]
    write(india / "daily" / "NEW.csv", new, np.full(len(new), 50.0))
    write(india / "daily" / "GONE.csv", gone, np.full(len(gone), 20.0))
    write(india / "daily" / "_nifty50.csv", DAYS, np.full(len(DAYS), 1.0))
    write(india / "indices" / "NIFTY_50.csv", DAYS, np.full(len(DAYS), 1.0))
    pd.DataFrame({"symbol": ["AAA", "NEW", "GONE", "ODD"], "status": ["active"] * 3 + ["unmatched"],
                  "first_date": ["2024-01-01", "2024-02-01", "2024-01-01", None],
                  "last_date": ["2024-03-26", "2024-03-26", "2024-01-31", None]}).to_csv(
        india / "_registry.csv", index=False)
    pd.DataFrame({"symbol": ["ODD"], "reason": ["renamed"]}).to_csv(india / "_unmatched.csv", index=False)
    yield tmp_path
    monkeypatch.undo()
    importlib.reload(prices.store_paths)


def test_price_on_uses_the_last_trading_day(fake_store):
    p = prices.price_on(["NEW", "AAA", "NOPE", "GONE"], "2024-01-07")  # a Sunday: Friday's close
    assert p.index.tolist() == ["NEW", "AAA", "NOPE", "GONE"]
    assert p["AAA"] == 104 and p["GONE"] == 20
    assert pd.isna(p["NEW"]) and pd.isna(p["NOPE"])  # not listed yet; not in the store
    assert prices.price_on(["AAA"], "2023-01-01").isna().all()


def test_returns_between(fake_store):
    r = prices.returns_between(["AAA", "NEW", "GONE"], "2024-01-05", "2024-01-12")
    assert r["AAA"] == pytest.approx(109 / 104 - 1)
    assert pd.isna(r["NEW"]) and r["GONE"] == 0
    assert prices.returns_between(["GONE"], "2024-01-05", "2024-03-01")["GONE"] == 0  # keeps its last price


def test_trading_days(fake_store):
    assert prices.trading_days("2024-01-06", "2024-01-09").strftime("%Y-%m-%d").tolist() == ["2024-01-08", "2024-01-09"]


def test_holdings_history_comes_from_the_store_with_a_per_symbol_fallback(fake_store):
    thursdays = pd.date_range("2024-01-04", "2024-03-21", freq="7D")
    sheet = pd.DataFrame({"Date": thursdays, "AAA": 1.0, "SHEETONLY": np.arange(len(thursdays)) + 10.0})
    history, fallback = prices.holdings_price_history(sheet, ["AAA", "SHEETONLY", "NOWHERE"])
    assert fallback == ["SHEETONLY"]
    assert history.columns.tolist() == ["Date", "AAA", "SHEETONLY"]
    assert history["Date"].tolist() == thursdays.tolist()  # the unfinished week (to Tue 26 Mar) is left out
    assert history["AAA"].iloc[0] == 103  # Thursday 4 Jan in the store, not the sheet's 1.0
    assert history["SHEETONLY"].tolist() == sheet["SHEETONLY"].tolist()

    returns, excluded = portfolio_price_returns({"Portfolio price history": history}, ["AAA", "SHEETONLY", "NOWHERE"], 5)
    assert excluded == ["NOWHERE"] and returns["AAA"].iloc[0] == pytest.approx(108 / 103 - 1)


def test_holdings_history_without_a_sheet_or_without_a_store(fake_store, monkeypatch):
    history, fallback = prices.holdings_price_history(None, ["AAA"])
    assert fallback == [] and history.columns.tolist() == ["Date", "AAA"]
    assert prices.holdings_price_history(None, ["NOWHERE"]) == (None, [])

    sheet = pd.DataFrame({"Date": pd.to_datetime(["2024-01-04"]), "AAA": [1.0]})
    monkeypatch.setattr(prices, "store", None)
    history, fallback = prices.holdings_price_history(sheet, ["AAA", "NEW"])
    assert history is sheet and fallback == ["AAA"]
    assert prices.price_on(["AAA"], "2024-01-05").isna().all() and prices.coverage(["AAA"]) is None
    assert len(prices.trading_days("2024-01-01", "2024-01-31")) == 0


def test_coverage(fake_store):
    c = prices.coverage(["AAA", "NEW", "ODD", "LATER", "AAA"])
    assert (c["companies"], c["with_prices"], c["since_start"]) == (4, 2, 1)
    assert c["missing"]["Symbol"].tolist() == ["ODD", "LATER"]
    assert c["missing"]["Reason"].iloc[0] == "renamed" and c["missing"]["Reason"].iloc[1].startswith("not fetched yet")
    assert c["first_date"] == pd.Timestamp("2024-01-01") and c["last_date"] == pd.Timestamp("2024-03-26")


def test_market_weekly_from_the_store_or_the_sheet(fake_store, monkeypatch):
    weekly = prices.market_weekly(None)
    assert weekly.index.tolist() == pd.date_range("2024-01-04", "2024-03-21", freq="7D").tolist()
    assert (weekly == 1.0).all()

    # Without a store: the sheet's own dates, so they match holdings_price_history() even in a holiday week.
    monkeypatch.setattr(prices, "store", None)
    dates = pd.to_datetime(["2024-01-04", "2024-01-10", "2024-01-18"])
    sheet = pd.DataFrame({"Date": dates, "NIFTY 50": [10.0, 11.0, 12.0]})
    assert prices.market_weekly(sheet).index.tolist() == dates.tolist()
    assert prices.market_weekly(sheet.drop(columns="NIFTY 50")) is None and prices.market_weekly(None) is None
