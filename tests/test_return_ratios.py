"""Spec 1: return ratios bounded to [RETURN_RATIO_FLOOR, RETURN_RATIO_CAP] when
the capital base is tiny, zero or negative."""

import numpy as np
import pandas as pd
import pytest

from data_loader import (
    RETURN_RATIO_CAP,
    RETURN_RATIO_FLOOR,
    _bounded_return_ratio,
    add_capex_and_ratios,
    add_roce,
    magic_formula_ranking,
    metric_moat_passes,
    return_ratio_display_table,
    return_ratio_flags,
    return_ratio_notes,
)


def make_table(rows: dict[str, list], columns: list[str]) -> pd.DataFrame:
    return pd.DataFrame(rows, index=columns).T


def test_bounds_are_the_agreed_values():
    assert RETURN_RATIO_CAP == 200.0
    assert RETURN_RATIO_FLOOR == -100.0


@pytest.mark.parametrize(
    "profit, base, bounded, raw",
    [
        (30.0, 100.0, 30.0, 30.0),            # normal: unchanged formula
        (500.0, 100.0, 200.0, 500.0),         # above cap -> 200, raw kept
        (-300.0, 100.0, -100.0, -300.0),      # big loss below floor -> -100
        (50.0, -40.0, 200.0, np.nan),         # negative capital, profitable -> cap
        (-50.0, -40.0, -100.0, np.nan),       # negative capital, loss-making -> floor (was +125)
        (50.0, 0.0, 200.0, np.nan),           # zero base behaves like negative
        (0.0, -10.0, -100.0, np.nan),         # zero profit on negative base -> floor
        (-5.0, 0.0, -100.0, np.nan),          # zero base, loss -> floor
        (0.0, 0.0, np.nan, np.nan),           # zero-filled empty year -> missing, not -100
        (np.nan, 100.0, np.nan, np.nan),      # missing profit
        (10.0, np.nan, np.nan, np.nan),       # missing base
    ],
)
def test_bounded_return_ratio_rule_table(profit, base, bounded, raw):
    b, r = _bounded_return_ratio(pd.Series([profit]), pd.Series([base]))
    if np.isnan(bounded):
        assert pd.isna(b.iloc[0])
    else:
        assert b.iloc[0] == pytest.approx(bounded)
    if np.isnan(raw):
        assert pd.isna(r.iloc[0])
    else:
        assert r.iloc[0] == pytest.approx(raw)


def _roce_tables():
    # 5 years, most-recent-first. CapitalEmployedExCash = NB + WIP + WC - Cash
    # (Invest is 0), chosen to hit every case.
    cols = ["26", "25", "24", "23", "22"]
    is_table = make_table({"PBIT": [100.0, 100.0, 954.0, -50.0, -300.0]}, columns=cols)
    bs_table = make_table(
        {
            "NB": [100.0, 10.0, 100.0, 10.0, 100.0],
            "WIP": [0.0] * 5,
            "Invest": [0.0] * 5,
            "OA": [100.0, 0.0, 0.0, 0.0, 100.0],
            "OL": [0.0, 60.0, 0.0, 50.0, 0.0],
            "Cash": [0.0] * 5,
            "Borr": [0.0] * 5,
            "Inv": [0.0] * 5,
            "Rec": [0.0] * 5,
        },
        columns=cols,
    )
    # Bases: 26 -> 200, 25 -> -50, 24 -> 100, 23 -> -40, 22 -> 200
    return is_table, bs_table


def test_add_roce_bounds_ex_cash_and_keeps_raw():
    is_table, bs_table = _roce_tables()
    result = add_roce(is_table, bs_table)

    assert result.loc["ROCEExCash", "26"] == 50.0
    assert result.loc["ROCEExCashRaw", "26"] == 50.0
    assert result.loc["ROCEExCash", "25"] == 200.0        # negative base, profitable
    assert pd.isna(result.loc["ROCEExCashRaw", "25"])
    assert result.loc["ROCEExCash", "24"] == 200.0        # capped
    assert result.loc["ROCEExCashRaw", "24"] == 954.0
    # Regression (spec 1): -50 / -40 used to give +125%.
    assert result.loc["ROCEExCash", "23"] == -100.0
    assert result.loc["ROCEExCash", "22"] == -100.0       # -150% clipped to the floor
    assert result.loc["ROCEExCashRaw", "22"] == -150.0

    flags = return_ratio_flags(result, "ROCEExCash")
    assert list(flags) == [
        "", "negative capital, profitable", "capped", "negative capital, loss-making", "capped",
    ]


def test_add_roce_bounds_magic_roc():
    is_table, bs_table = _roce_tables()
    result = add_roce(is_table, bs_table)
    # MagicROC base = NB + WC, same values as above with no WIP/Invest/Cash.
    assert result.loc["MagicROC", "25"] == 200.0
    assert result.loc["MagicROCExCash", "23"] == -100.0
    assert result.loc["MagicROCRaw", "24"] == 954.0


def test_add_capex_and_ratios_bounds_roe():
    cols = ["26", "25", "24", "23"]
    is_table = make_table(
        {"Rev": [1000.0] * 4, "Net": [30.0, 300.0, -20.0, 40.0], "Dep": [0.0] * 4,
         "OP": [100.0] * 4, "Int": [0.0] * 4, "PBIT": [100.0] * 4, "PBT": [100.0] * 4},
        columns=cols,
    )
    bs_table = make_table(
        {"NB": [0.0] * 4, "WIP": [0.0] * 4, "Eq": [10.0] * 4,
         "Res": [90.0, 90.0, -60.0, -10.0], "Borr": [0.0] * 4, "OL": [0.0] * 4},
        columns=cols,
    )
    result = add_capex_and_ratios(is_table, bs_table)
    assert result.loc["ROE", "26"] == 30.0
    assert result.loc["ROE", "25"] == 200.0 and result.loc["ROERaw", "25"] == 300.0
    # Loss-making with negative net worth: -100, never a positive ratio.
    assert result.loc["ROE", "24"] == -100.0
    assert pd.isna(result.loc["ROERaw", "24"])
    assert result.loc["ROE", "23"] == 200.0  # net worth exactly 0, profitable


def test_negative_capital_year_now_passes_every_year_check():
    # 10 years at 30% ROCE ex-cash, except Y4 where capital ex-cash is negative
    # while PBIT is positive. Before spec 1 that year read as -60% and failed.
    cols = [str(26 - i) for i in range(10)]
    is_table = make_table({"PBIT": [30.0] * 10}, columns=cols)
    nb = [100.0] * 10
    nb[3] = -50.0
    zeros = [0.0] * 10
    bs_table = make_table(
        {"NB": nb, "WIP": zeros, "Invest": zeros, "OA": zeros, "OL": zeros,
         "Cash": zeros, "Borr": zeros, "Inv": zeros, "Rec": zeros},
        columns=cols,
    )
    result = add_roce(is_table, bs_table)
    universe = pd.DataFrame(
        {f"ROCEExCash Y{i + 1} (%)": [result.loc["ROCEExCash", col]] for i, col in enumerate(cols)}
    )
    assert universe.loc[0, "ROCEExCash Y4 (%)"] == 200.0
    passes = metric_moat_passes(universe, "ROCEExCash", pd.Series([20.0]), "higher", "all_years")
    assert passes.iloc[0] is True or passes.iloc[0] == True  # noqa: E712


def test_magic_formula_negative_capital_is_excluded_not_tied_at_cap():
    # Negative capital for A and B: excluded from the ranking ("SPEC - Magic
    # Formula ROC ranking.md"), no longer tied at the 200% cap.
    universe = pd.DataFrame(
        {
            "Symbol": ["A", "B", "C"],
            "Sector": ["X", "X", "X"],
            "Market Cap (Cr)": [1000.0, 1000.0, 1000.0],
            "OpEBIT TTM (Cr)": [100.0, 100.0, 100.0],
            "OpEBIT Latest (Cr)": [100.0, 100.0, 100.0],
            "OpEBIT Basis": ["TTM"] * 3,
            "Borr Latest (Cr)": [0.0, 0.0, 0.0],
            "Cash Latest (Cr)": [0.0, 0.0, 0.0],
            "NB Latest (Cr)": [10.0, 20.0, 200.0],
            "WC Latest (Cr)": [-50.0, -60.0, 0.0],
        }
    )
    ranked = magic_formula_ranking(universe, "plain", 0.0).set_index("Symbol")
    assert list(ranked.index) == ["C"]
    assert ranked.loc["C", "ROC Rank"] == 1.0


def test_return_ratio_notes_and_display_table():
    is_table, bs_table = _roce_tables()
    result = add_roce(is_table, bs_table)
    notes = return_ratio_notes(result, ["ROCEExCash"])
    assert notes[0] == (
        "FY25: capital employed ex-cash was negative (-50 Cr) while PBIT was positive, "
        "so ROCE ex-cash is shown as 200% (the cap)."
    )
    assert notes[1] == "FY24: raw ROCE ex-cash 954%, shown as 200%."
    assert len(notes) == 4

    table = return_ratio_display_table(result, ["ROCEExCash"])
    assert list(table.columns) == ["FY26", "FY25", "FY24", "FY23", "FY22"]
    assert list(table.loc["ROCE ex-cash"]) == ["50.0", "200 ▲", "200 ▲", "−100 ▼", "−100 ▼"]
