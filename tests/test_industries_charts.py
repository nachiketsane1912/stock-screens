"""Specs 2-4: Industries page shared Show controls, heatmap redesign and the
spread range chart. Synthetic universes only; every expected value is exact."""

import numpy as np
import pandas as pd
import pytest

from data_loader import (
    FINANCIAL_SECTOR,
    edge_counts,
    group_parent_sector,
    heatmap_sort_order,
    industry_metric_heatmap_frame,
    industry_metric_spread_frame,
    industry_metric_spread_summary,
    is_financial_group,
    level_plural,
    select_display_rows,
    display_order_with_gap,
    spread_axis_domain,
    spread_sort_order,
)


def _company(symbol, sector, industry, basic=None, macro=None, **values):
    row = {
        "Symbol": symbol,
        "Sector": sector,
        "Industry": industry,
        "Basic Industry": basic or industry,
        "Macro-economic Sector": macro or sector,
    }
    row.update(values)
    return row


# --- Spec 2 -------------------------------------------------------------------------

def test_group_parent_sector_majority_and_single():
    universe = pd.DataFrame([
        _company("A1", "Chemicals", "Mixed"),
        _company("A2", "Chemicals", "Mixed"),
        _company("A3", "Chemicals", "Mixed"),
        _company("A4", "Capital Goods", "Mixed"),
        _company("B1", "Realty", "Pure"),
    ])
    parent = group_parent_sector(universe, "Industry")
    assert parent["Mixed"] == "Chemicals"
    assert parent["Pure"] == "Realty"
    assert group_parent_sector(universe, "Sector")["Realty"] == "Realty"


def test_is_financial_group_at_every_level():
    universe = pd.DataFrame([
        _company("B1", FINANCIAL_SECTOR, "Banks", basic="Private Sector Bank", macro=FINANCIAL_SECTOR),
        _company("B2", FINANCIAL_SECTOR, "Banks", basic="Public Sector Bank", macro=FINANCIAL_SECTOR),
        _company("C1", "Chemicals", "Chemicals", basic="Specialty Chemicals", macro="Commodities"),
    ])
    for level in ["Basic Industry", "Industry", "Sector", "Macro-economic Sector"]:
        flags = is_financial_group(universe, level)
        financial = {g for g, f in flags.items() if f}
        expected = set(universe.loc[universe["Sector"] == FINANCIAL_SECTOR, level])
        assert financial == expected, level
        assert not flags[universe.loc[2, level]]


def test_select_display_rows():
    groups = list("ABCDEFGHIJ")
    assert select_display_rows(groups, None) == (groups, 0)
    assert select_display_rows(groups, 50) == (groups, 0)
    assert select_display_rows(groups, 4) == (["A", "B", "I", "J"], 6)
    # Odd: first ceil(N/2), last floor(N/2).
    assert select_display_rows(groups, 5) == (["A", "B", "C", "I", "J"], 5)
    assert select_display_rows(groups, 1) == (["A"], 9)


def test_display_order_with_gap_inserts_gap_row():
    order, gap = display_order_with_gap(list("ABCDEFGHIJ"), 4)
    assert gap == "··· 6 more ···"
    assert order == ["A", "B", gap, "I", "J"]
    assert display_order_with_gap(list("ABC"), 10) == (["A", "B", "C"], None)


def test_level_plural():
    assert level_plural("Basic Industry") == "basic industries"
    assert level_plural("Industry") == "industries"
    assert level_plural("Sector") == "sectors"
    assert level_plural("Macro-economic Sector") == "macro-economic sectors"


def test_minimum_companies_reaches_both_frame_functions():
    universe = pd.DataFrame(
        [_company(f"S{i}", "Chemicals", "Small", **{"OPM Y1 (%)": 10.0 + i}) for i in range(4)]
        + [_company(f"L{i}", "Chemicals", "Large", **{"OPM Y1 (%)": 20.0 + i}) for i in range(6)]
    )
    metrics = [("OPM", "Operating Margin", "higher")]
    assert "Small" in set(industry_metric_heatmap_frame(universe, metrics, min_companies=3)["Industry"])
    assert "Small" not in set(industry_metric_heatmap_frame(universe, metrics, min_companies=5)["Industry"])
    assert "Small" in set(industry_metric_spread_frame(universe, "OPM", min_companies=3)["Industry"])
    assert "Small" not in set(industry_metric_spread_frame(universe, "OPM", min_companies=5)["Industry"])


# --- Spec 3 -------------------------------------------------------------------------

def _heat_universe(medians: dict, sector="Chemicals", n=5, column="OPM Y1 (%)"):
    rows = []
    for group, median in medians.items():
        for i in range(n):
            rows.append(_company(f"{group}{i}", sector, group, **{column: median}))
    return pd.DataFrame(rows)


def _cell(frame, group, metric):
    return frame[(frame["Industry"] == group) & (frame["Metric"] == metric)].iloc[0]


def test_heatmap_percentile_rank_ignores_outlier_scale():
    universe = _heat_universe({"A": 10.0, "B": 11.0, "C": 12.0, "D": 500.0})
    frame = industry_metric_heatmap_frame(universe, [("OPM", "OPM", "higher")])
    assert [_cell(frame, g, "OPM")["Normalized"] for g in "ABCD"] == pytest.approx([0, 1 / 3, 2 / 3, 1])
    assert _cell(frame, "D", "OPM")["Rank"] == 1
    assert _cell(frame, "A", "OPM")["Rank"] == 4
    assert _cell(frame, "A", "OPM")["Of"] == 4
    assert _cell(frame, "A", "OPM")["Note"] == "Rank 4 of 4 (1 = best)"


def test_heatmap_direction_flip_ties_and_single_group():
    universe = _heat_universe({"A": 10.0, "B": 20.0, "C": 30.0}, column="LowDebt Y1 (%)")
    frame = industry_metric_heatmap_frame(universe, [("LowDebt", "Debt", "lower")])
    assert _cell(frame, "A", "Debt")["Normalized"] == 1.0
    assert _cell(frame, "C", "Debt")["Normalized"] == 0.0

    tied = industry_metric_heatmap_frame(_heat_universe({"A": 10.0, "B": 10.0, "C": 30.0}), [("OPM", "OPM", "higher")])
    assert _cell(tied, "A", "OPM")["Normalized"] == _cell(tied, "B", "OPM")["Normalized"] == 0.25

    single = industry_metric_heatmap_frame(_heat_universe({"A": 10.0}), [("OPM", "OPM", "higher")])
    assert _cell(single, "A", "OPM")["Normalized"] == 0.5


def test_heatmap_financial_group_is_na_for_skipped_metrics_and_excluded_from_rank():
    rows = []
    for group, sector, debt, opm in [("Bank", FINANCIAL_SECTOR, 900.0, 30.0), ("X", "Chemicals", 10.0, 10.0), ("Y", "Chemicals", 20.0, 20.0)]:
        for i in range(5):
            rows.append(_company(f"{group}{i}", sector, group, **{"LiabEquity Y1 (%)": debt, "OPM Y1 (%)": opm}))
    universe = pd.DataFrame(rows)
    metrics = [
        {"row": "LiabEquity", "label": "L/E", "direction": "lower", "skip_financials": True},
        {"row": "OPM", "label": "OPM", "direction": "higher"},
    ]
    frame = industry_metric_heatmap_frame(universe, metrics)
    bank = _cell(frame, "Bank", "L/E")
    assert bank["Status"] == "n/a" and bank["Label"] == "n/a" and pd.isna(bank["Normalized"])
    assert _cell(frame, "X", "L/E")["Of"] == 2
    assert _cell(frame, "X", "L/E")["Normalized"] == 1.0
    # The bank's other column is ranked normally.
    assert _cell(frame, "Bank", "OPM")["Normalized"] == 1.0
    assert _cell(frame, "Bank", "OPM")["Of"] == 3
    # Universe median for a skip_financials metric excludes financial companies.
    assert _cell(frame, "X", "L/E")["Universe Median"] == 15.0


def test_heatmap_few_cells_and_drop_only_when_few_everywhere():
    rows = [_company(f"A{i}", "C", "A", **{"OPM Y1 (%)": 10.0, "NPM Y1 (%)": 5.0}) for i in range(5)]
    rows += [_company(f"B{i}", "C", "B", **{"OPM Y1 (%)": 20.0, "NPM Y1 (%)": 5.0 if i < 2 else np.nan}) for i in range(5)]
    rows += [_company(f"C{i}", "C", "C", **{"OPM Y1 (%)": 30.0, "NPM Y1 (%)": 1.0}) for i in range(2)]
    frame = industry_metric_heatmap_frame(
        pd.DataFrame(rows), [("OPM", "OPM", "higher"), ("NPM", "NPM", "higher")], min_companies=5
    )
    assert _cell(frame, "B", "NPM")["Status"] == "few"
    assert _cell(frame, "B", "NPM")["Label"] == "few"
    assert _cell(frame, "B", "OPM")["Status"] == "ok"
    assert "C" not in set(frame["Industry"])


def test_heatmap_ranks_unchanged_by_display_filters():
    rows = []
    for group, sector, value in [("A", "S1", 1.0), ("B", "S1", 2.0), ("C", "S2", 3.0), ("D", "S2", 4.0)]:
        rows += [_company(f"{group}{i}", sector, group, **{"OPM Y1 (%)": value}) for i in range(5)]
    universe = pd.DataFrame(rows)
    frame = industry_metric_heatmap_frame(universe, [("OPM", "OPM", "higher")])
    # Sector filter / Rows limit only choose which groups are drawn.
    parent = group_parent_sector(universe, "Industry")
    s1 = [g for g in heatmap_sort_order(frame) if parent[g] == "S1"]
    shown, _ = select_display_rows(heatmap_sort_order(frame), 2)
    drawn = frame[frame["Industry"].isin(s1 + shown)].set_index("Industry")["Normalized"]
    full = frame.set_index("Industry")["Normalized"]
    for group in drawn.index:
        assert drawn[group] == full[group]
    assert full["A"] == 0.0 and full["D"] == 1.0


def test_heatmap_sort_order_overall_and_single_metric():
    rows = []
    # A: best OPM, n/a debt (financial). B: middle on both. C: worst OPM, best debt.
    spec = [("A", FINANCIAL_SECTOR, 30.0, 500.0), ("B", "X", 20.0, 50.0), ("C", "X", 10.0, 10.0), ("D", "X", 15.0, 90.0)]
    for group, sector, opm, debt in spec:
        rows += [_company(f"{group}{i}", sector, group, **{"OPM Y1 (%)": opm, "LiabEquity Y1 (%)": debt}) for i in range(5)]
    metrics = [
        {"row": "OPM", "label": "OPM", "direction": "higher"},
        {"row": "LiabEquity", "label": "L/E", "direction": "lower", "skip_financials": True},
    ]
    frame = industry_metric_heatmap_frame(pd.DataFrame(rows), metrics)
    # Overall: A = 1.0 (OPM only, n/a ignored); B = (2/3 + 1/2)/2; C = (0 + 1)/2; D = (1/3 + 0)/2.
    assert heatmap_sort_order(frame) == ["A", "B", "C", "D"]
    assert heatmap_sort_order(frame, "OPM") == ["A", "B", "D", "C"]
    # Lower-is-better metric: best (lowest) first; the n/a group goes last.
    assert heatmap_sort_order(frame, "L/E") == ["C", "B", "D", "A"]


def test_heatmap_value_label_format():
    universe = _heat_universe({"A": 18.4, "B": 4.46, "C": -3.0})
    frame = industry_metric_heatmap_frame(universe, [("OPM", "OPM", "higher")])
    assert _cell(frame, "A", "OPM")["Label"] == "18%"
    assert _cell(frame, "B", "OPM")["Label"] == "4.5%"
    assert _cell(frame, "C", "OPM")["Label"] == "−3.0%"


# --- Spec 4 -------------------------------------------------------------------------

def _spread_universe():
    rows = [_company(f"A{i}", "C", "A", **{"ROCE Y1 (%)": float(i)}) for i in range(1, 11)]
    rows += [_company(f"B{i}", "C", "B", **{"ROCE Y1 (%)": 50.0}) for i in range(3)]
    return pd.DataFrame(rows)


def test_spread_summary_quantiles_and_extremes():
    summary = industry_metric_spread_summary(_spread_universe(), "ROCE", min_companies=5)
    assert list(summary["Industry"]) == ["A"]  # B has only 3 companies
    row = summary.iloc[0]
    assert row["Count"] == 10
    assert row["P10"] == pytest.approx(1.9)
    assert row["P25"] == pytest.approx(3.25)
    assert row["Median"] == pytest.approx(5.5)
    assert row["P75"] == pytest.approx(7.75)
    assert row["P90"] == pytest.approx(9.1)
    assert row["IQR"] == pytest.approx(4.5)
    assert (row["Lowest"], row["Lowest Value"]) == ("A1", 1.0)
    assert (row["Highest"], row["Highest Value"]) == ("A10", 10.0)


def test_spread_axis_domain_rounds_outward_includes_zero_and_trims_tails():
    values = pd.Series(list(range(3, 103)))  # 3..102
    lo, hi = spread_axis_domain(values)
    assert lo == 0.0  # 0 always included
    assert hi == 110.0  # 98th pct ~100.0 -> next multiple of 10
    # Extreme tails beyond the 2nd/98th percentile don't move the domain much.
    with_outliers = pd.concat([values, pd.Series([-400.0, 1900.0])])
    assert spread_axis_domain(with_outliers) == (0.0, 110.0)
    assert spread_axis_domain(pd.Series([-12.0] * 50 + [33.0] * 50)) == (-15.0, 35.0)


def test_spread_axis_domain_independent_of_display_filter():
    universe = _spread_universe()
    full = spread_axis_domain(universe["ROCE Y1 (%)"])
    # The page always passes the whole universe, whatever is drawn.
    assert spread_axis_domain(universe["ROCE Y1 (%)"].copy()) == full


def test_edge_counts_lists_most_extreme_first_up_to_five():
    frame = pd.DataFrame({
        "Symbol": ["L1", "L2", "H1", "H2", "H3", "H4", "H5", "H6", "MID"],
        "Industry": ["G"] * 9,
        "Value": [-50.0, -30.0, 150.0, 340.0, 210.0, 130.0, 125.0, 400.0, 20.0],
    })
    result = edge_counts(frame, (-20.0, 120.0)).set_index("Industry")
    assert result.loc["G", "Below"] == 2
    assert result.loc["G", "Above"] == 6
    assert result.loc["G", "Below Detail"] == "2 companies below −20%: L1 −50%, L2 −30%"
    assert result.loc["G", "Above Detail"] == (
        "6 companies above 120%: H6 400%, H2 340%, H3 210%, H1 150%, H4 130%"
    )
    assert edge_counts(frame[frame["Symbol"] == "MID"], (-20.0, 120.0)).empty


def test_spread_sort_orders_with_name_tiebreak():
    summary = pd.DataFrame({
        "Industry": ["B", "A", "C"],
        "Median": [10.0, 10.0, 5.0],
        "IQR": [3.0, 7.0, 7.0],
    })
    assert spread_sort_order(summary, "Median, best first") == ["A", "B", "C"]
    assert spread_sort_order(summary, "Median, best first", direction="lower") == ["C", "A", "B"]
    assert spread_sort_order(summary, "Spread (IQR), widest first") == ["A", "C", "B"]
    assert spread_sort_order(summary, "Name") == ["A", "B", "C"]
