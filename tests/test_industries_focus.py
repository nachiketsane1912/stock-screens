"""Industries page focus: Worth a look, Changing and Your industries, and the faded map. Made-up figures only."""
import pandas as pd
import pytest

import charts
from data_loader import holding_groups, largest_companies
from lifecycle import CLEAR_CHANGE_PP, WORTH_A_LOOK_RULES, phase_changes, worth_a_look

SETTINGS = {"ref": 10.0, "window": 3, "emergent_margin": 10.0, "qualifier_pp": 5.0}


def _map(rows):
    """rows: name -> (growth now, return now, companies, market cap, qualifier)."""
    return pd.DataFrame([
        {"Industry": n, "Growth Now (%)": g, "Return Now (%)": r, "Companies": c, "Market Cap (Cr)": m, "Qualifier": q}
        for n, (g, r, c, m, q) in rows.items()
    ])


def test_worth_a_look_needs_growth_return_and_no_slowing():
    frame = _map({
        "FAST_GOOD": (15, 20, 20, 100, None), "FAST_POOR": (15, 5, 20, 900, None), "SLOW_GOOD": (5, 20, 20, 800, None),
        "SLOWING": (15, 20, 20, 700, "slowing"), "SPEEDING": (12, 20, 20, 600, "speeding up"), "MIDDLE": (10, 10, 20, 50, None),
    })  # median return 20: FAST_GOOD and SPEEDING reach it; SLOWING does too, but is slowing
    assert worth_a_look([frame], 10.0) == ["SPEEDING", "FAST_GOOD"]


def test_worth_a_look_compares_each_track_with_itself():
    companies = _map({"C1": (12, 20, 9, 10, None), "C2": (12, 10, 9, 20, None)})
    lenders = _map({"L1": (12, 12, 9, 30, None), "L2": (12, 8, 9, 40, None)})  # 12% ROE wouldn't clear the companies' bar
    assert worth_a_look([companies, lenders], 10.0) == ["L1", "C1"]
    assert worth_a_look([pd.DataFrame(), lenders], 10.0) == ["L1"]
    assert worth_a_look([], 10.0) == []


def test_worth_a_look_stricter_rule():
    frame = _map({f"G{i}": (12, r, c, i, None) for i, (r, c) in enumerate([(10, 20), (12, 20), (14, 20), (16, 20), (18, 5)])})
    assert worth_a_look([frame], 10.0) == ["G4", "G3", "G2"]
    assert worth_a_look([frame], 10.0, **WORTH_A_LOOK_RULES["Basic Industry"]) == ["G3"]  # top quarter, 10+ companies


def _panel(rows):
    """rows: name -> [(phase, growth) last year, (phase, growth) this year]."""
    out = []
    for name, years in rows.items():
        for index, (phase, growth) in zip([2, 1], years):
            out.append({"Industry": name, "Year": f"FY{27 - index}", "Year Index": index, "Phase": phase, "Window Growth (%)": growth})
    return pd.DataFrame(out)


def test_phase_changes_clear_and_borderline():
    panel = _panel({
        "UP": [("Mature", 8), ("Growth", 14)], "EDGE": [("Growth", 12), ("Mature", 9)], "SAME": [("Growth", 15), ("Growth", 30)],
        "DOWN": [("Growth", 13), ("Decline", -3)], "NEW": [(None, None), ("Growth", 15)], "HOT": [("Growth", 15), ("Emergent", 21.5)],
    })
    out = phase_changes(panel, SETTINGS)
    assert out["Industry"].tolist() == ["DOWN", "UP", "EDGE", "HOT"]
    assert out["Clear"].tolist() == [True, True, False, False]
    assert out.loc[1, ["From", "To", "Growth Before (%)", "Growth Now (%)"]].tolist() == ["Mature", "Growth", 8, 14]
    assert CLEAR_CHANGE_PP == 2.0
    assert phase_changes(panel, SETTINGS, margin=0.5)["Clear"].tolist() == [True, True, True, True]


def test_phase_changes_needs_two_years():
    one = _panel({"A": [(None, None), ("Growth", 15)]})
    assert phase_changes(one[one["Year Index"] == 1], SETTINGS).empty
    assert list(phase_changes(one.iloc[:0], SETTINGS).columns)[:3] == ["Industry", "From", "To"]


def test_holding_groups_and_largest_companies():
    holdings = pd.DataFrame({"Symbol": ["A", "B", "C", "X"], "Weight (%)": [50.0, 20.0, 25.0, 5.0]})
    sheet = pd.DataFrame({"Symbol": ["A", "B", "C"], "Industry": ["Banks", "Banks", "Power"]})
    assert holding_groups(holdings, sheet, "Industry").to_dict() == {"Banks": 70.0, "Power": 25.0}
    assert holding_groups(holdings.iloc[:0], sheet, "Industry").empty
    assert holding_groups(holdings, sheet, "Sector").empty
    universe = pd.DataFrame({"Symbol": ["A", "B", "D", "E", "C"], "Industry": ["Banks"] * 4 + ["Power"], "Market Cap (Cr)": [5, 9, 7, 1, 3]})
    names = largest_companies(universe, "Industry", ["Power", "Banks", "Gone"])
    assert names.tolist()[:2] == ["C", "B, D, A"] and pd.isna(names["Gone"])


def _map_frame():
    rows = []
    for name, g, r in [("ONE", 12, 15), ("TWO", 14, 18), ("BACK", 5, 5)]:
        rows.append({
            "Industry": name, "Parent Sector": "S", "Companies": 10, "Market Cap (Cr)": 100.0, "Growth Now (%)": g,
            "Growth Then (%)": g - 2, "Return Now (%)": r, "Return Then (%)": r, "Phase": "Growth", "Qualifier": None,
            "Phase Label": "Growth", "Cyclical": False, "Dominance": "", "Window Years": "FY23–FY26",
            "Window Years Then": "FY22–FY25", "COVID Window": False,
        })
    return pd.DataFrame(rows)


def test_faded_groups_are_grey_without_labels_or_trails(monkeypatch):
    drawn = {}
    monkeypatch.setattr(charts.st, "altair_chart", lambda chart, **kw: drawn.setdefault("chart", chart))
    frame = _map_frame()
    everything = pd.Series(True, index=frame.index)
    charts.render_industry_map(frame, (0, 20), (0, 20), 10, 14, "industries", "ROCE", everything, everything, key="k",
                               faded=frame["Industry"] == "BACK")
    spec = drawn["chart"].to_dict()
    datasets = [pd.DataFrame(rows) for rows in spec["datasets"].values()]
    grey = [d for d in datasets if "Faded" in d and d["Faded"].all()]
    assert len(grey) == 1 and grey[0]["Industry"].tolist() == ["BACK"]
    labelled = [d for d in datasets if "Label" in d and d["Label"].all() and "Industry" in d]
    assert all("BACK" not in d["Industry"].tolist() for d in labelled)
    charts.render_industry_map(frame, (0, 20), (0, 20), 10, 14, "industries", "ROCE", everything, everything, key="k2")
