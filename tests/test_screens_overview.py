"""Screens page Overview: one verdict per screen, changes since a snapshot, best names, agreement. Made-up figures."""
from datetime import date

import pandas as pd

import history
from history import (
    MAIN_SCREENS,
    OVERVIEW_SCREENS,
    baseline_snapshot,
    screen_agreement,
    screen_verdicts,
    top_names,
    verdict_changes,
)


def _frame(rows):
    """rows: symbol -> dict of snapshot columns that differ from 'passes nothing'."""
    out = []
    for symbol, values in rows.items():
        row = {"Symbol": symbol, "Market Cap (Cr)": 100.0, "Moats Score": 0, "Vijay Malik Pro Score": 0,
               "Magic Rank – Plain WC": None, "Magic Rank – Ex Cash": None, "Underestimated Rank": None}
        for rule in OVERVIEW_SCREENS.values():
            for column in rule.get("columns", []):
                row[column] = False
        row.update(values)
        out.append(row)
    return pd.DataFrame(out)


def test_screen_verdicts_one_per_screen():
    frame = _frame({
        "A": {"Magic Formula – Ex Cash": True, "Vijay Malik": True},
        "B": {"Moats Score": 5, "Vijay Malik Pro Score": 7, "Net-Net – Cash+Inv+Rec": True},
        "C": {"Vijay Malik": pd.NA, "Moats Score": 4, "Vijay Malik Pro Score": 8},
    })
    v = screen_verdicts(frame)
    assert list(v.columns) == list(OVERVIEW_SCREENS)
    assert v.loc["A"][v.loc["A"]].index.tolist() == ["Magic Formula", "Vijay Malik"]
    assert v.loc["B"][v.loc["B"]].index.tolist() == ["Moats", "Net-Net"]
    assert v.loc["C"][v.loc["C"]].index.tolist() == ["Vijay Malik Pro"]


def test_screen_verdicts_older_snapshot_without_a_column():
    frame = _frame({"A": {"Vantage": True}}).drop(columns=["Vantage", "Moats Score"])
    v = screen_verdicts(frame)
    assert not v.loc["A", "Vantage"] and not v.loc["A", "Moats"]


def test_verdict_changes():
    now = screen_verdicts(_frame({"A": {"Vijay Malik": True}, "B": {"Vijay Malik": True}, "C": {}}))
    before = screen_verdicts(_frame({"B": {"Vijay Malik": True}, "C": {"Vijay Malik": True}}))
    changes = verdict_changes(now, before)
    assert changes.loc["Vijay Malik"].tolist() == [2, ["A"], ["C"]]
    assert changes.loc["CCP"].tolist() == [0, [], []]
    first = verdict_changes(now, None)
    assert first.loc["Vijay Malik", "On list"] == 2 and first.loc["Vijay Malik", "New"] is None


def test_top_names_follow_each_screens_order():
    frame = _frame({
        "BIG": {"Magic Formula – Plain WC": True, "Magic Rank – Plain WC": 3, "Market Cap (Cr)": 900.0, "Underestimated": True, "Underestimated Rank": 2},
        "TOP": {"Magic Formula – Plain WC": True, "Magic Rank – Plain WC": 1, "Underestimated": True, "Underestimated Rank": 1},
        "TIE": {"Magic Formula – Ex Cash": True, "Magic Rank – Plain WC": 1, "Magic Rank – Ex Cash": 0.5, "Underestimated": True, "Underestimated Rank": 1, "Market Cap (Cr)": 50.0},
        "OFF": {"Magic Rank – Plain WC": 0.1},
    })
    v = screen_verdicts(frame)
    assert top_names(frame, v, "Magic Formula") == ["TIE", "TOP", "BIG"]
    assert top_names(frame, v, "Underestimated", 2) == ["TOP", "TIE"]
    assert top_names(frame, v, "CCP") == []
    assert set(MAIN_SCREENS) <= set(OVERVIEW_SCREENS)


def test_screen_agreement_counts_and_order():
    frame = _frame({
        "TWO_SMALL": {"Vijay Malik": True, "Vantage": True, "Market Cap (Cr)": 10.0},
        "TWO_BIG": {"Vijay Malik": True, "Underestimated": True, "Market Cap (Cr)": 500.0},
        "THREE": {"Vijay Malik": True, "Vantage": True, "CCP – Regular ROCE": True},
        "ONE": {"Vantage": True},
    })
    out = screen_agreement(screen_verdicts(frame), frame, at_least=2)
    assert out.index.tolist() == ["THREE", "TWO_BIG", "TWO_SMALL"]
    assert out["Screens"].tolist() == [3, 2, 2] and out.loc["TWO_BIG", "Market Cap (Cr)"] == 500.0
    assert screen_agreement(screen_verdicts(frame), frame, at_least=4).empty


def test_baseline_snapshot_skips_today(tmp_path, monkeypatch):
    for day in ["2026-11-20", "2026-12-16", "2026-12-21"]:
        (tmp_path / f"snapshot_{day}.csv").write_text("Symbol\n")
        (tmp_path / f"snapshot_{day}.json").write_text("{}")
    folder = str(tmp_path)
    assert baseline_snapshot(date(2026, 12, 21), folder) == date(2026, 12, 16)
    assert baseline_snapshot(date(2026, 12, 22), folder) == date(2026, 12, 21)
    assert baseline_snapshot(date(2026, 11, 20), folder) is None
    assert history.list_snapshots(folder)
