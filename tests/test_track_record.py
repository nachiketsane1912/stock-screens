"""Track Record: monthly groups of picks priced from the Market data store. Made-up figures only."""
from datetime import date

import pandas as pd
import pytest

from history import (
    JUDGE_AFTER_MONTHS,
    OVERVIEW_SCREENS,
    build_screen_snapshot,
    cohort_picks,
    cohort_record,
    fixed_horizons,
    load_snapshot,
    monthly_cohorts,
    price_returns,
    save_screen_snapshot,
    screen_available,
    screen_scoreboard,
    track_record_headline,
)
from overrides import resolve_overrides
from test_history import _small_universe


def test_monthly_cohorts_take_the_first_of_each_month():
    days = [date(2026, 12, 21), date(2026, 11, 20), date(2026, 11, 30), date(2026, 12, 3), date(2027, 1, 2)]
    assert monthly_cohorts(days) == [date(2026, 11, 20), date(2026, 12, 3), date(2027, 1, 2)]
    assert monthly_cohorts([]) == []


def test_snapshot_saved_before_the_funnel_counts_as_not_measured(tmp_path):
    frame, meta = build_screen_snapshot(_small_universe(), resolve_overrides({}), snapshot_date=date(2026, 11, 20),
                                        raw_modified="x", git_commit="abc")
    old = frame.drop(columns=["Nalanda Risk Gates", "Nalanda Final"])
    del meta["overrides"]["nalanda_funnel"]
    save_screen_snapshot(old, meta, str(tmp_path))
    loaded, _ = load_snapshot(date(2026, 11, 20), str(tmp_path))
    available = screen_available(loaded)
    assert available["Nalanda's F"] is False and available["Vantage"] and available["Moats"]
    assert screen_available(frame)["Nalanda's F"]


def _closes():
    days = pd.to_datetime(["2026-11-19", "2026-11-20", "2026-11-23", "2026-12-21", "2026-12-22"])
    return pd.DataFrame({
        "UP": [9, 10, 10, 12, 13], "DOWN": [10, 10, 9, 8, 9], "FLAT": [10, 10, 10, 10, 10],
        "LATE": [None, None, None, 5, 5], "BIG": [100, 100, 100, 100, 110],
    }, index=days, dtype=float)


def test_price_returns_use_the_close_on_or_before_each_end():
    r = price_returns(_closes(), date(2026, 11, 21))  # a Saturday: Friday's close
    assert r.round(6).to_dict() == {"UP": 30.0, "DOWN": -10.0, "FLAT": 0.0, "LATE": pytest.approx(float("nan"), nan_ok=True), "BIG": 10.0}
    assert price_returns(_closes(), date(2026, 11, 20), date(2026, 12, 21))["UP"] == pytest.approx(20.0)
    assert price_returns(_closes(), date(2026, 1, 1)).isna().all()  # no price before the start
    assert price_returns(pd.DataFrame(), date(2026, 11, 20)).empty


def _snapshot(passing: dict, caps: dict | None = None) -> pd.DataFrame:
    """passing: symbol -> screens it passes (by OVERVIEW_SCREENS name, column screens only)."""
    caps = caps or {}
    symbols = ["UP", "DOWN", "FLAT", "LATE", "BIG"]
    frame = pd.DataFrame({"Symbol": symbols, "Basic Industry": "BI", "Market Cap (Cr)": [caps.get(s, 1000.0) for s in symbols],
                          "Moats Score": 0, "Vijay Malik Pro Score": 0})
    for name, rule in OVERVIEW_SCREENS.items():
        for column in rule.get("columns", []):
            frame[column] = [name in passing.get(s, ()) for s in symbols]
    return frame


def test_cohort_record_leads_against_the_equal_weighted_market():
    frame = _snapshot({"UP": ["Vantage", "CCP"], "DOWN": ["Vantage"], "LATE": ["CCP"]}, caps={"FLAT": 100.0})
    record = cohort_record(frame, _closes(), date(2026, 11, 20)).set_index("Screen")
    market = (30 - 10 + 10) / 3  # UP, DOWN, BIG: FLAT is under the floor, LATE has no start price
    vantage = record.loc["Vantage"]
    assert vantage["Picks"] == 2 and vantage["Priced"] == 2 and vantage["Average (%)"] == pytest.approx(10.0)
    assert vantage["Market (%)"] == pytest.approx(market) and vantage["Lead (pp)"] == pytest.approx(0.0)
    assert vantage["Ahead (%)"] == 50
    assert record.loc["CCP", ["Picks", "Priced"]].tolist() == [2, 1]
    assert record.loc["Magic Formula", "Picks"] == 0 and pd.isna(record.loc["Magic Formula", "Lead (pp)"])


def test_scoreboard_counts_each_month_once_and_gives_verdicts():
    per = pd.DataFrame([
        {"Screen": "CCP", "Cohort": date(2026, 11, 1), "Lead (pp)": 6.0, "Ahead (%)": 100.0, "Priced": 2},
        {"Screen": "CCP", "Cohort": date(2026, 12, 1), "Lead (pp)": 2.0, "Ahead (%)": 50.0, "Priced": 3},
        {"Screen": "Vantage", "Cohort": date(2026, 12, 1), "Lead (pp)": -1.0, "Ahead (%)": 20.0, "Priced": 40},
        {"Screen": "Moats", "Cohort": date(2026, 12, 1), "Lead (pp)": 0.5, "Ahead (%)": 50.0, "Priced": 5},
        {"Screen": "Net-Net", "Cohort": date(2026, 12, 1), "Lead (pp)": None, "Ahead (%)": None, "Priced": None},
    ])
    board = screen_scoreboard(per).set_index("Screen")
    assert board.loc["CCP", ["Cohorts", "Lead (pp)", "Ahead (%)", "Picks", "Verdict"]].tolist() == [2, 4.0, 75.0, 2.5, "Ahead"]
    assert board.loc["Vantage", "Verdict"] == "Behind" and board.loc["Moats", "Verdict"] == "Level"
    assert board.loc["Net-Net", "Verdict"] == "—" and list(board.index[:3]) == ["CCP", "Moats", "Vantage"]
    assert track_record_headline(board.reset_index(), 2) == (
        f"CCP is ahead of the market; Vantage is behind. Too early to judge: 2 of {JUDGE_AFTER_MONTHS} months")
    level = board.reset_index().assign(Verdict="Level")
    assert track_record_headline(level, JUDGE_AFTER_MONTHS) == "Every screen is level with the market"


def test_cohort_picks_best_first_with_unpriced_last():
    frame = _snapshot({"UP": ["Vantage"], "DOWN": ["Vantage"], "LATE": ["Vantage"], "GONE": ["Vantage"]})
    frame = pd.concat([frame, frame.iloc[[0]].assign(Symbol="GONE")], ignore_index=True)
    picks = cohort_picks(frame, _closes(), date(2026, 11, 20), "Vantage")
    assert picks["Symbol"].tolist()[:2] == ["UP", "DOWN"] and set(picks["Symbol"].iloc[2:]) == {"LATE", "GONE"}
    assert picks.loc[0, ["Price then", "Price now", "Return (%)"]].tolist() == [10.0, 13.0, pytest.approx(30.0)]
    assert picks["Return (%)"].iloc[2:].isna().all()
    assert cohort_picks(frame, pd.DataFrame(), date(2026, 11, 20), "Vantage")["Return (%)"].isna().all()


def test_fixed_horizons_only_for_cohorts_old_enough():
    snaps = {date(2026, 11, 20): _snapshot({"UP": ["Vantage"]}), date(2026, 12, 21): _snapshot({"DOWN": ["Vantage"]})}
    out = fixed_horizons(snaps, _closes(), pd.Timestamp("2026-12-22")).set_index("Screen")
    assert [c for c in out.columns if not c.endswith("cohorts")] == ["1 month"]
    assert out.loc["Vantage", "1 month cohorts"] == 1
    # One month after 20 Nov is 20 Dec, so the end is the 23 Nov close: UP 0%, market (UP, DOWN, FLAT, BIG) -2.5%
    assert out.loc["Vantage", "1 month"] == pytest.approx(2.5)
    assert fixed_horizons(snaps, _closes(), pd.Timestamp("2026-12-01")).columns.tolist() == ["Screen"]
