"""The Macro page's calculations. Made-up figures only."""
import pandas as pd
import pytest

import data_loader


def _macro(**rows):
    """A macro_table() shape: month starts newest first, from values given oldest first and ending December 2026."""
    longest = max(len(v) for v in rows.values())
    months = pd.date_range(end="2026-12-01", periods=longest, freq="MS")
    frame = pd.DataFrame({k.replace("_", " "): pd.Series(v, index=months[-len(v):], dtype=object) for k, v in rows.items()}, index=months)
    return frame.iloc[::-1]


def test_add_store_macro_store_wins_and_sheet_fills_gaps():
    sheet = _macro(CPI=[100, 101]).assign(**{data_loader.RUPEE: [1.0, 80.0]})  # December 1.0, November 80.0
    monthly = pd.DataFrame({data_loader.RUPEE: [70.0, 90.0]}, index=pd.to_datetime(["2020-01-01", "2026-12-01"]))
    out = data_loader.add_store_macro(sheet, monthly)
    assert data_loader.macro_values(out, data_loader.RUPEE).tolist() == [70.0, 80.0, 90.0]
    assert data_loader.macro_values(out, "CPI").tolist() == [100.0, 101.0]
    assert out.index.is_monotonic_decreasing
    assert data_loader.add_store_macro(sheet, pd.DataFrame()) is sheet


def test_price_rise_uses_three_months_then_a_year_then_the_official_figure():
    rise = data_loader.price_rise(_macro(CPI=[100, 100, 100, 101]))
    assert rise["value"] == pytest.approx((1.01 ** 4 - 1) * 100) and rise["official"] is False
    rise = data_loader.price_rise(_macro(CPI=[100] + [200] * 11 + [105]))
    assert rise["value"] == pytest.approx(5) and rise["official"] is True
    table = _macro(CPI=[100, 100, 100, 101]).assign(**{data_loader.OFFICIAL_INFLATION: [6.17, None, None, None]})
    assert data_loader.price_rise(table)["value"] == 6.17
    stale = _macro(CPI=[100, 100, 100, 101]).assign(**{data_loader.OFFICIAL_INFLATION: [None, 6.09, None, None]})
    assert data_loader.price_rise(stale)["official"] is False  # the sheet's official figure is a month behind
    assert data_loader.price_rise(_macro(CPI=[100, 101])) is None
    assert data_loader.price_rise(_macro(IIP=[100])) is None


def _signals(**rows):
    names = {"rupee": data_loader.RUPEE, "repo": data_loader.REPO, "bond": data_loader.BOND_YIELD, "fx": "FX reserves - USD Bn",
             "make": "Manufacturing PMI", "serve": "Services PMI"}
    table = _macro(**rows).rename(columns=names)
    return data_loader.macro_signals(table), table


def test_rate_signal():
    assert _signals(repo=[5.25] * 6 + [6.0])[0]["rates"] == {"on": True, "why": "RBI rate 6.00%, up 0.75 points since June"}
    assert _signals(repo=[6.0] * 7)[0]["rates"] == {"on": False, "why": "RBI rate 6.00%, unchanged since June"}
    assert _signals(repo=[6.0] * 6 + [5.5])[0]["rates"]["on"] is False
    up = _signals(repo=[6.0] * 7, bond=[6.5] * 6 + [7.1])[0]["rates"]
    assert up["on"] is True and "bond" in up["why"]
    assert _signals(repo=[6.0] * 3)[0]["rates"]["on"] is None


def test_rupee_signal_needs_a_weaker_rupee_or_thinner_reserves():
    assert _signals(rupee=[90] * 6 + [93.6])[0]["rupee"] == {"on": True, "why": "Rupee down 4.0% in six months"}
    assert _signals(rupee=[90] * 6 + [91])[0]["rupee"]["on"] is False
    assert _signals(rupee=[90] * 6 + [88], fx=[740] * 6 + [690])[0]["rupee"] == {
        "on": True, "why": "Rupee up 2.2% in six months, but reserves down 7%"}
    assert _signals(fx=[740] * 6 + [690])[0]["rupee"]["why"] == "Reserves down 7% since June"
    assert _signals(fx=[700, 701])[0]["rupee"] == {"on": False, "why": "Reserves holding up"}


def test_activity_signal():
    assert _signals(make=[56], serve=[55])[0]["activity"] == {"on": False, "why": "Both PMIs above 50"}
    assert _signals(make=[49], serve=[55])[0]["activity"] == {"on": True, "why": "Manufacturing PMI below 50"}
    assert _signals(serve=[55])[0]["activity"]["why"] == "Services PMI above 50"


def test_macro_headline():
    say = lambda **rows: data_loader.macro_headline(*_signals(**rows))  # noqa: E731
    assert say(make=[56], serve=[55]) == "Activity is growing, with no warning signs elsewhere"
    assert say(make=[56], serve=[55], repo=[5.25] * 6 + [6], fx=[740] * 6 + [690]) == (
        "Activity is growing, but interest rates are going up and foreign reserves are falling")
    assert say(make=[49], serve=[55], repo=[5.25] * 6 + [6]) == "Activity is slowing, and interest rates are going up"
    assert say(repo=[5.25] * 6 + [6]) == "Interest rates are going up"
    assert say(fx=[700]) == "No warning signs in the figures here"


def test_macro_readings_leave_out_missing_rows_and_survive_one_reading():
    assert data_loader.macro_readings(_macro(Other=[1])) == []
    _, table = _signals(rupee=[90], repo=[6], make=[50], fx=[700], GDP=[0.079], IIP=[120])
    tiles = data_loader.macro_readings(table)
    assert [t["name"] for t in tiles] == ["Economic growth", "Factory activity", "Industrial output", "RBI repo rate", "Rupees per dollar", "Foreign reserves"]
    assert tiles[0]["value"] == "7.9%" and tiles[1]["reading"] == "Flat" and not any(t["alert"] for t in tiles)


def test_macro_exposures():
    holdings = pd.DataFrame({"Symbol": ["THIN", "BANK", "FUEL", "SOFT"], "Weight (%)": [10.0, 40.0, 30.0, 20.0]})
    universe = pd.DataFrame({"Symbol": ["THIN", "BANK", "FUEL"], "OPM Y1 (%)": [5, 5, 12], "InterestCoverage Latest (x)": [9, 1, 2]})
    sheet = pd.DataFrame({"Symbol": ["THIN", "BANK", "FUEL", "SOFT"], "Industry": ["Retailing", "Banks", "Petroleum Products", "IT - Software"],
                          "Macro-economic Sector": ["Services", "Financial Services", "Energy", "Information Technology"]})
    got = {k: v["Symbol"].tolist() for k, v in data_loader.macro_exposures(holdings, universe, sheet, {"Petroleum Products"}).items()}
    assert got == {"prices": ["THIN"], "rates": ["FUEL"], "rupee": ["FUEL"], "activity": ["FUEL"], "exporters": ["SOFT"]}


def _quarters(rows):
    """rows: symbol -> (sales a year ago, sales now, profit a year ago, profit now) for Q227."""
    return pd.DataFrame([{"Symbol": s, "Rev-Q227": b, "Rev-Q226": a, "Net-Q227": d, "Net-Q226": c} for s, (a, b, c, d) in rows.items()])


def test_quarter_labels():
    assert data_loader.quarter_label("Q227") == "Q2 FY27"
    assert data_loader.quarter_months("Q227") == "July to September 2026"
    assert data_loader.quarter_months("Q427") == "January to March 2027"


def test_profit_breadth_by_value_and_by_number():
    sheet = _quarters({"A": (100, 110, 10, 12), "B": (100, 90, 10, 8), "LOSS": (100, 120, -10, -5), "NONE": (100, 0, 10, 0)})
    holdings = pd.DataFrame({"Symbol": ["A", "B", "NONE"], "Weight (%)": [30.0, 10.0, 60.0]})
    row = data_loader.profit_breadth(sheet, holdings).iloc[0]
    assert row["Quarter"] == "Q2 FY27" and row["Yours (%)"] == 75 and row["All listed (%)"] == pytest.approx(200 / 3)
    growth = data_loader.quarter_growth(sheet, "Q227")
    assert data_loader.profit_fell(growth, holdings)["Symbol"].tolist() == ["B"]
    assert data_loader.quarter_growth(sheet, "Q127").empty


def test_quarter_codes_wait_for_enough_reports():
    sheet = _quarters({s: (100, 110, 10, 12) for s in "ABCD"}).assign(**{"Rev-Q326": 100, "Net-Q326": 10, "Rev-Q327": [120, 0, 0, None], "Net-Q327": 11})
    assert data_loader.quarter_codes(sheet) == ["Q227"]
    assert data_loader.quarter_codes(sheet.assign(**{"Rev-Q327": [120, 120, 0, 0]})) == ["Q327", "Q227"]
    assert data_loader.quarter_codes(pd.DataFrame({"Symbol": ["A"], "Rev-Q227": [1]})) == []


def test_sector_growth_with_a_holding_without_figures():
    sheet = _quarters({"A": (100, 110, 10, 12), "B": (100, 130, 10, 8)})
    industry = pd.DataFrame({"Symbol": ["A", "B", "Z"], "Macro-economic Sector": ["Energy", "Energy", "Utilities"]})
    holdings = pd.DataFrame({"Symbol": ["A", "Z"], "Weight (%)": [60.0, 40.0]})
    out = data_loader.sector_growth(data_loader.quarter_growth(sheet, "Q227"), holdings, industry).set_index("Sector")
    assert out.loc["Energy"].tolist() == [60, pytest.approx(20), 50, 100]
    assert out.loc["Utilities", ["Listed grew (%)", "Yours grew (%)"]].isna().all()


def test_cpi_category_changes_switch_to_a_year():
    food, health = data_loader.CPI_BASKET_CATEGORIES[0], data_loader.CPI_BASKET_CATEGORIES[5]
    table = _macro(a=[100, 105, 110], b=[100, 100, 99]).rename(columns={"a": food, "b": health})
    changes, base, yearly = data_loader.cpi_category_changes(table)
    assert changes["Category"].tolist() == ["Food and drinks", "Health"] and changes["Change (%)"].tolist() == pytest.approx([10, -1])
    assert base == pd.Timestamp("2026-10-01") and not yearly
    _, base, yearly = data_loader.cpi_category_changes(_macro(a=[50] + [100] * 13).rename(columns={"a": food}))
    assert yearly and base == pd.Timestamp("2025-12-01")
    assert data_loader.cpi_category_changes(_macro(CPI=[1]))[0].empty
    assert data_loader.cpi_category_changes(_macro(a=[100]).rename(columns={"a": food}))[0].empty
