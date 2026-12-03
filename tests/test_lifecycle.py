"""Specs 5-7: life-cycle method v2, industry map and timeline helpers.
Synthetic universes only; every expected value is exact."""

import numpy as np
import pandas as pd
import pytest

import lifecycle as lc

LABELS = [f"FY{26 - i}" for i in range(10)]  # Y1 = FY26 ... Y6 = FY21 ... Y10 = FY17


def company(symbol, group, revs, sector="Chemicals", basic=None, industry=None, roce=15.0, roe=15.0, **extra):
    """`revs` is a list of revenues oldest-first (Y10 .. Y1); shorter lists fill the latest years."""
    row = {
        "Symbol": symbol,
        "Industry": industry or group,
        "Basic Industry": basic or group,
        "Sector": sector,
        "Macro-economic Sector": sector,
    }
    padded = [np.nan] * (10 - len(revs)) + list(revs)
    for i, value in enumerate(padded):
        row[f"Rev Y{10 - i} (Cr)"] = value
    for y in range(1, 11):
        row[f"ROCE Y{y} (%)"] = roce
        row[f"ROE Y{y} (%)"] = roe
    row.update(extra)
    return row


def steady_group(name, n=5, start=100.0, rate=0.05, **kw):
    revs = [start * (1 + rate) ** i for i in range(10)]
    return [company(f"{name}{i}", name, revs, **kw) for i in range(n)]


def growth_at(panel, group, year_index):
    return panel[(panel["Industry"] == group) & (panel["Year Index"] == year_index)].iloc[0]


# --- Spec 5: like-for-like growth -----------------------------------------------------

def test_lfl_growth_excludes_new_and_zero_base_companies_and_needs_minimum():
    rows = [company(f"A{i}", "G", [100.0, 110.0]) for i in range(3)]
    rows.append(company("NEW", "G", [np.nan, 5000.0]))   # only in the later year
    rows.append(company("ZERO", "G", [0.0, 5000.0]))     # zero revenue in the base year
    universe = pd.DataFrame(rows)
    rev = lc._year_frame(universe, "Rev", "Cr")
    growth = lc.lfl_growth(rev, universe["Industry"], 1, 1, min_companies=3)
    assert growth["G"] == pytest.approx(10.0)
    assert pd.isna(lc.lfl_growth(rev, universe["Industry"], 1, 1, min_companies=4)["G"])


def test_lfl_growth_annualises_over_the_window():
    universe = pd.DataFrame(steady_group("G", rate=0.10))
    rev = lc._year_frame(universe, "Rev", "Cr")
    assert lc.lfl_growth(rev, universe["Industry"], 1, 3, 5)["G"] == pytest.approx(10.0)


# --- Spec 5: phase rule -----------------------------------------------------------------

@pytest.mark.parametrize(
    "growth, ret, uni, share, expected",
    [
        (-0.1, 5, 10, 0.5, "Decline"),
        (0.0, 5, 10, 0.5, "Mature"),
        (9.9, 5, 10, 0.5, "Mature"),
        (10.0, 5, 10, 0.5, "Growth"),
        (20.0, 5, 10, 0.5, "Emergent"),
        (19.9, 5, 10, 0.5, "Growth"),    # growth below ref + margin
        (20.0, 10, 10, 0.5, "Growth"),   # return not below the universe median
        (20.0, 5, 10, 1.0, "Growth"),    # revenue share not under 1%
        (np.nan, 5, 10, 0.5, None),
    ],
)
def test_classify_phase_boundaries(growth, ret, uni, share, expected):
    assert lc.classify_phase(growth, ret, uni, share, ref=10.0, emergent_margin=10.0) == expected


def test_financial_group_uses_roe_for_emergent_check():
    rows = steady_group("Lender", rate=0.25, start=1.0, sector="Financial Services", roce=50.0, roe=5.0)
    rows += steady_group("Big", rate=0.05, start=100000.0, sector="Chemicals", roce=20.0, roe=20.0)
    panel = lc.lifecycle_panel(pd.DataFrame(rows), "Industry", period_labels=LABELS)
    latest = growth_at(panel, "Lender", 1)
    assert latest["Financial"]
    assert latest["Median Return (%)"] == 5.0
    assert latest["Phase"] == "Emergent"


@pytest.mark.parametrize(
    "now, earlier, expected",
    [(20.0, 14.0, "speeding up"), (8.0, 14.0, "slowing"), (12.0, 14.0, None), (12.0, np.nan, None)],
)
def test_qualifier(now, earlier, expected):
    assert lc.qualifier(now, earlier, 5.0) == expected


def test_phase_label():
    assert lc.phase_label("Mature", "slowing", True) == "Cyclical · Mature, slowing"
    assert lc.phase_label("Growth", None, False) == "Growth"
    assert lc.phase_label(None) == "Not enough data"


# --- Spec 5: cyclical --------------------------------------------------------------------

def test_cyclical_by_industry_basic_industry_and_override():
    rows = [
        company("S1", "x", [1, 1], industry="Oil", basic="Refining"),
        company("S2", "x", [1, 1], industry="Oil", basic="Refining"),
        company("S3", "x", [1, 1], industry="IT", basic="Software"),
        company("S4", "x", [1, 1], industry="IT", basic="Sugar"),
    ]
    universe = pd.DataFrame(rows)
    industry = lc.cyclical_groups(universe, "Industry", {"Oil"}, {})
    assert industry["Oil"] and not industry["IT"]
    basic = lc.cyclical_groups(universe, "Basic Industry", {"Oil"}, {})
    assert basic["Refining"] and not basic["Software"] and not basic["Sugar"]
    forced = lc.cyclical_groups(universe, "Basic Industry", {"Oil"}, {"Sugar": True, "Refining": False})
    assert forced["Sugar"] and not forced["Refining"]


@pytest.mark.parametrize("cyclical_rev, expected", [(49.0, False), (51.0, True)])
def test_cyclical_sector_by_revenue_majority(cyclical_rev, expected):
    rows = [
        company("C", "x", [1, cyclical_rev], industry="Oil", basic="Refining", sector="Energy"),
        company("N", "x", [1, 100 - cyclical_rev], industry="Power", basic="Utility", sector="Energy"),
    ]
    flags = lc.cyclical_groups(pd.DataFrame(rows), "Sector", {"Oil"}, {})
    assert bool(flags["Energy"]) is expected


def test_cyclical_groups_use_five_year_window():
    rows = steady_group("Oil", rate=0.10) + steady_group("Software", rate=0.10)
    universe = pd.DataFrame(rows)
    cyc = pd.Series({"Oil": True, "Software": False})
    panel = lc.lifecycle_panel(universe, "Industry", {"window": 3}, period_labels=LABELS, cyclical=cyc)
    assert growth_at(panel, "Oil", 1)["Window (y)"] == 5
    assert growth_at(panel, "Software", 1)["Window (y)"] == 3
    assert growth_at(panel, "Oil", 1)["Window Years"] == "FY21–FY26"
    # A 5-year window has phases for the latest 5 years only; a 3-year one for 7.
    assert panel[(panel["Industry"] == "Oil")]["Phase"].notna().sum() == 5
    assert panel[(panel["Industry"] == "Software")]["Phase"].notna().sum() == 7


# --- Spec 5: COVID, volatility, dominance ---------------------------------------------------

def test_covid_flag_only_for_windows_starting_or_ending_at_fy21():
    assert lc.window_has_covid(LABELS, 6, 3)       # FY18-FY21: ends at FY21
    assert lc.window_has_covid(LABELS, 3, 3)       # FY21-FY24: starts at FY21
    assert not lc.window_has_covid(LABELS, 4, 3)   # FY20-FY23: FY21 only inside
    assert not lc.window_has_covid(LABELS, 1, 3)


def test_growth_volatility_excludes_fy20_to_fy21_pair():
    # 10% a year except FY20 -> FY21 (Y7 -> Y6), which halves revenue.
    revs = [100.0]
    for label in reversed(LABELS[:-1]):  # FY18 .. FY26
        revs.append(revs[-1] * (0.5 if label == "FY21" else 1.10))
    universe = pd.DataFrame([company(f"A{i}", "G", revs) for i in range(5)])
    vol = lc.growth_volatility(universe, "Industry", 5, LABELS)
    assert vol["G"] == pytest.approx(0.0, abs=1e-9)


@pytest.mark.parametrize("top, flagged", [(50.0, False), (51.0, True)])
def test_dominance_flag(top, flagged):
    rows = [company("TOP", "G", [1, top])] + [company(f"S{i}", "G", [1, (100 - top) / 4]) for i in range(4)]
    shares = lc.top_company_share(pd.DataFrame(rows), "Industry")
    assert shares.loc["G", "Top Company Share (%)"] == pytest.approx(top)
    text = lc.dominance_text(shares.loc["G", "Top Company Share (%)"], "TOP")
    assert bool(text) is flagged
    if flagged:
        assert text == "One company makes 51% of revenue, so this mostly reflects TOP"


def test_lfl_revenue_index_starts_at_100_and_compounds():
    rows = steady_group("G", rate=0.10)
    rows.append(company("LATE", "G", [np.nan] * 8 + [9000.0, 9900.0]))  # joins late: no jump
    index = lc.lfl_revenue_index(pd.DataFrame(rows), "Industry", "G", LABELS)
    assert list(index.index) == list(reversed(LABELS))
    assert index["FY17"] == 100.0
    assert index["FY18"] == pytest.approx(110.0)
    assert index["FY26"] == pytest.approx(100 * 1.1 ** 9, abs=0.1)


def test_panel_matches_single_group_computation():
    rows = steady_group("A", rate=0.04) + steady_group("B", rate=0.12) + steady_group("C", rate=-0.02)
    universe = pd.DataFrame(rows)
    cyc = pd.Series(False, index=["A", "B", "C"])
    panel = lc.lifecycle_panel(universe, "Industry", period_labels=LABELS, cyclical=cyc)
    for group in "ABC":
        alone = universe[universe["Industry"] == group]
        rev = lc._year_frame(alone, "Rev", "Cr")
        for y in range(1, 8):
            expected = lc.lfl_growth(rev, alone["Industry"], y, 3, 5)[group]
            assert growth_at(panel, group, y)["Window Growth (%)"] == pytest.approx(expected)
    assert growth_at(panel, "A", 1)["Phase"] == "Mature"
    assert growth_at(panel, "B", 1)["Phase"] == "Growth"
    assert growth_at(panel, "C", 1)["Phase"] == "Decline"


def test_lifecycle_summary_counts_phases_cyclical_and_thin_groups():
    rows = steady_group("A", rate=0.04) + steady_group("B", rate=0.12) + steady_group("T", n=2)
    summary = lc.industry_lifecycle_summary(pd.DataFrame(rows), period_labels=LABELS, levels=["Industry"])
    assert summary.loc["Industry", "Mature"] == 1
    assert summary.loc["Industry", "Growth"] == 1
    assert summary.loc["Industry", "Not Classified"] == 1
    assert summary.loc["Industry", "Cyclical"] == 0


# --- Spec 6: industry map ---------------------------------------------------------------------

def test_map_windows_tracks_and_exclusions():
    rows = steady_group("Oil", rate=0.10) + steady_group("Soft", rate=0.10)
    rows += steady_group("Bank", rate=0.10, sector="Financial Services")
    rows += steady_group("Thin", n=3, rate=0.10)
    universe = pd.DataFrame(rows)
    universe["Market Cap (Cr)"] = 100.0
    facts = lc.lifecycle_group_facts(universe, "Industry", {"window": 3}, 5, LABELS)
    facts.loc[facts["Industry"] == "Oil", "Window (y)"] = 5  # as a cyclical group would have
    frame, excluded = lc.industry_map_frame(universe, "Industry", {"window": 3}, 5, "non_financial", LABELS, facts)
    by = frame.set_index("Industry")
    assert set(by.index) == {"Oil", "Soft"}
    assert excluded == 1  # "Thin"
    assert by.loc["Soft", "Window Years"] == "FY23–FY26"
    assert by.loc["Soft", "Window Years Then"] == "FY20–FY23"
    assert by.loc["Oil", "Window Years"] == "FY21–FY26"
    assert by.loc["Oil", "Window Years Then"] == "FY17–FY21"  # shortened: Y11 isn't in the data
    assert by.loc["Soft", "Growth Now (%)"] == pytest.approx(10.0)
    assert by.loc["Soft", "Growth Then (%)"] == pytest.approx(10.0)
    fin, _ = lc.industry_map_frame(universe, "Industry", {"window": 3}, 5, "financial", LABELS, facts)
    assert list(fin["Industry"]) == ["Bank"]


def test_big_movers_thresholds():
    frame = pd.DataFrame({
        "Growth Now (%)": [18.0, 17.9, 10.0, 10.0],
        "Growth Then (%)": [10.0, 10.0, 10.0, 10.0],
        "Return Now (%)": [10.0, 10.0, 14.0, 13.9],
        "Return Then (%)": [10.0, 10.0, 10.0, 10.0],
    })
    assert list(lc.big_movers(frame)) == [True, False, True, False]


def test_map_axis_domain_includes_ref_and_zero_and_clips():
    values = pd.Series([5.0 + i * 0.1 for i in range(100)] + [400.0])
    lo, hi = lc.map_axis_domain(values, include=(0.0, 30.0))
    assert lo == 0.0 and hi == 30.0  # 98th percentile ~15 clipped; 30 forced in
    lo_full, hi_full = lc.map_axis_domain(values, include=(0.0, 30.0), full_range=True)
    assert hi_full >= 400.0


def test_corner_counts_add_up():
    frame = pd.DataFrame({"Growth Now (%)": [20.0, 20.0, 5.0, 5.0, 12.0], "Return Now (%)": [20.0, 5.0, 20.0, 5.0, 10.0]})
    counts = lc.map_corner_counts(frame, ref=10.0, return_line=10.0)
    assert counts == {"Compounders": 2, "Capital-hungry growth": 1, "Cash cows": 1, "Struggling": 1}
    assert sum(counts.values()) == len(frame)


# --- Spec 7: timeline and page helpers ------------------------------------------------------

def test_run_years_resets_on_change_and_blank_ends_run():
    assert lc.run_years(["Mature", "Mature", "Growth", "Mature"]) == 2
    assert lc.run_years(["Mature", None, "Mature"]) == 1
    assert lc.run_years([None, "Mature"]) == 0
    assert lc.run_years(["Decline"]) == 1


def test_timeline_sort_order():
    facts = pd.DataFrame({
        "Industry": ["M2", "M5", "D1", "G3", "E1", "Blank", "Ma"],
        "Phase": ["Mature", "Mature", "Decline", "Growth", "Emergent", None, "Mature"],
        "Run Years": [2, 5, 1, 3, 1, 0, 2],
    })
    assert lc.timeline_sort_order(facts) == ["E1", "G3", "M5", "M2", "Ma", "D1", "Blank"]
    assert lc.timeline_sort_order(facts, "Name") == sorted(facts["Industry"])
    caps = pd.Series({"M2": 5.0, "M5": 1.0, "D1": 9.0, "G3": 2.0, "E1": 3.0, "Blank": 4.0, "Ma": np.nan})
    assert lc.timeline_sort_order(facts, "Market cap", caps)[:2] == ["D1", "M2"]


def test_scorecard_gains_lifecycle_columns_matching_facts():
    rows = steady_group("A", rate=0.04) + steady_group("B", rate=0.12)
    universe = pd.DataFrame(rows)
    facts = lc.lifecycle_group_facts(universe, "Industry", None, 5, LABELS)
    overview = pd.DataFrame({"Industry": ["B", "A"], "Companies": [5, 5]})
    merged = lc.scorecard_with_lifecycle(overview, facts).set_index("Industry")
    for col in lc.SCORECARD_LIFECYCLE_COLUMNS:
        assert col in merged.columns
    assert merged.loc["A", "Phase"] == facts.set_index("Industry").loc["A", "Phase"] == "Mature"
    assert merged.loc["B", "Window Growth (%)"] == pytest.approx(12.0)


def test_deep_dive_fallback_when_level_changes():
    assert lc.resolve_deep_dive_group("Banks", ["Finance", "Banks"]) == "Banks"
    assert lc.resolve_deep_dive_group("Private Sector Bank", ["Finance", "Banks"]) == "Finance"
    assert lc.resolve_deep_dive_group(None, []) is None
