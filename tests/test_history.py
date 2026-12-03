"""Tests for screen history (history.py) and the shared overrides resolver
(overrides.py). Synthetic universes only, as in test_data_loader.py."""

from datetime import date

import numpy as np
import pandas as pd
import pytest

from data_loader import (
    MOAT_METRIC_CONFIG,
    SCREEN_LABELS,
    UNDERESTIMATED_CHECKS,
    UNDERESTIMATED_FIN_CHECKS,
    VIJAY_MALIK_CHECKS,
    VIJAY_MALIK_PRO_CHECKS,
)
from history import (
    DEFAULT_BENCHMARK_FLOOR,
    SCREEN_COLUMNS,
    SNAPSHOT_COLUMNS,
    build_list_definitions,
    build_screen_snapshot,
    find_horizon_snapshot,
    list_mask,
    list_market_cap_floor,
    list_snapshots,
    load_snapshot,
    measure_list,
    pick_returns,
    save_screen_snapshot,
    snapshot_problem,
    summarize_track_record,
    track_record,
)
from overrides import resolve_overrides
from test_data_loader import make_universe_df


# --- resolve_overrides: identical to the dicts the pages built inline ------------

def _data_explorer_inline_overrides(session_state) -> dict:
    """Verbatim copy of pages/data_explorer.py's inline block before
    resolve_overrides existed (vantage values came from page-level locals
    read from the same keys)."""
    vantage_decay = session_state.get("vantage_decay_saved", 0.85)
    vantage_rate = session_state.get("vantage_rate_saved", 0.10)
    vantage_min_threshold = session_state.get("vantage_min_threshold_saved", 0.0)
    vantage_max_threshold = session_state.get("vantage_max_threshold_saved", 1.0)
    overrides = {
        key: {
            "use_industry": session_state.get(f"{key}_use_industry_saved", True),
            "manual": session_state.get(f"{key}_manual_saved", int(config["default"])),
        }
        for key, config in MOAT_METRIC_CONFIG.items()
    }
    overrides["ccp"] = {
        "roce": session_state.get("ccp_roce_threshold_saved", 15),
        "growth": session_state.get("ccp_growth_threshold_saved", 10),
        "years": session_state.get("ccp_years_saved", 10),
    }
    overrides["vijay_malik"] = {
        check["key"]: session_state.get(f"vm_{check['key']}_saved", check["default"])
        for check in VIJAY_MALIK_CHECKS
    }
    overrides["vijay_malik_pro"] = {}
    for check in VIJAY_MALIK_PRO_CHECKS:
        key = check["key"]
        if check["type"] == "range":
            overrides["vijay_malik_pro"][f"{key}_min"] = session_state.get(f"vmpro_{key}_min_saved", check["default_min"])
            overrides["vijay_malik_pro"][f"{key}_max"] = session_state.get(f"vmpro_{key}_max_saved", check["default_max"])
        else:
            overrides["vijay_malik_pro"][key] = session_state.get(f"vmpro_{key}_saved", check["default"])
    overrides["net_net"] = {"min_mcap": session_state.get("net_net_min_mcap_saved", 0.0)}
    overrides["vantage"] = {
        "decay": vantage_decay,
        "rate": vantage_rate,
        "min_threshold": vantage_min_threshold,
        "max_threshold": vantage_max_threshold,
    }
    overrides["magic_formula"] = {"min_market_cap": session_state.get("magic_formula_min_market_cap_saved", 2000.0)}
    overrides["relative_valuation"] = {
        "percentile": session_state.get("relval_percentile_saved", 0.25),
        "min_market_cap": session_state.get("relval_min_market_cap_saved", 0.0),
    }
    overrides["market_share"] = {
        "growing_threshold": session_state.get("market_share_growing_threshold_saved", 1.0),
        "declining_threshold": session_state.get("market_share_declining_threshold_saved", -1.0),
    }
    return overrides


def _portfolio_inline_overrides(session_state) -> dict:
    """Verbatim copy of pages/portfolio.py's inline block before
    resolve_overrides existed."""
    overrides = {
        key: {
            "use_industry": session_state.get(f"{key}_use_industry_saved", True),
            "manual": session_state.get(f"{key}_manual_saved", int(config["default"])),
        }
        for key, config in MOAT_METRIC_CONFIG.items()
    }
    overrides["ccp"] = {
        "roce": session_state.get("ccp_roce_threshold_saved", 15),
        "growth": session_state.get("ccp_growth_threshold_saved", 10),
        "years": session_state.get("ccp_years_saved", 10),
    }
    overrides["vijay_malik"] = {
        check["key"]: session_state.get(f"vm_{check['key']}_saved", check["default"])
        for check in VIJAY_MALIK_CHECKS
    }
    overrides["vijay_malik_pro"] = {}
    for check in VIJAY_MALIK_PRO_CHECKS:
        vmp_key = check["key"]
        if check["type"] == "range":
            overrides["vijay_malik_pro"][f"{vmp_key}_min"] = session_state.get(
                f"vmpro_{vmp_key}_min_saved", check["default_min"]
            )
            overrides["vijay_malik_pro"][f"{vmp_key}_max"] = session_state.get(
                f"vmpro_{vmp_key}_max_saved", check["default_max"]
            )
        else:
            overrides["vijay_malik_pro"][vmp_key] = session_state.get(f"vmpro_{vmp_key}_saved", check["default"])
    overrides["net_net"] = {"min_mcap": session_state.get("net_net_min_mcap_saved", 0.0)}
    overrides["vantage"] = {
        "decay": session_state.get("vantage_decay_saved", 0.85),
        "rate": session_state.get("vantage_rate_saved", 0.10),
        "min_threshold": session_state.get("vantage_min_threshold_saved", 0.0),
        "max_threshold": session_state.get("vantage_max_threshold_saved", 1.0),
    }
    overrides["magic_formula"] = {"min_market_cap": session_state.get("magic_formula_min_market_cap_saved", 2000.0)}
    overrides["relative_valuation"] = {
        "percentile": session_state.get("relval_percentile_saved", 0.25),
        "min_market_cap": session_state.get("relval_min_market_cap_saved", 0.0),
    }
    overrides["market_share"] = {
        "growing_threshold": session_state.get("market_share_growing_threshold_saved", 1.0),
        "declining_threshold": session_state.get("market_share_declining_threshold_saved", -1.0),
    }
    return overrides


def _customized_session() -> dict:
    """A session where every `_saved` key is set to a non-default value."""
    state = {}
    for key in MOAT_METRIC_CONFIG:
        state[f"{key}_use_industry_saved"] = False
        state[f"{key}_manual_saved"] = 33
    state.update({"ccp_roce_threshold_saved": 18, "ccp_growth_threshold_saved": 12, "ccp_years_saved": 7})
    for check in VIJAY_MALIK_CHECKS:
        state[f"vm_{check['key']}_saved"] = 99.0
    for check in VIJAY_MALIK_PRO_CHECKS:
        if check["type"] == "range":
            state[f"vmpro_{check['key']}_min_saved"] = 21.0
            state[f"vmpro_{check['key']}_max_saved"] = 31.0
        else:
            state[f"vmpro_{check['key']}_saved"] = 77.0
    state.update({
        "net_net_min_mcap_saved": 50.0,
        "vantage_decay_saved": 0.7, "vantage_rate_saved": 0.12,
        "vantage_min_threshold_saved": 0.1, "vantage_max_threshold_saved": 0.9,
        "magic_formula_min_market_cap_saved": 2000.0,
        "relval_percentile_saved": 0.3, "relval_min_market_cap_saved": 100.0,
        "market_share_growing_threshold_saved": 2.0, "market_share_declining_threshold_saved": -2.0,
    })
    for check in UNDERESTIMATED_CHECKS + UNDERESTIMATED_FIN_CHECKS:
        state[f"underestimated_{check['key']}_saved"] = 42.0
    return state


def _without_funnel(overrides: dict) -> dict:
    """The Nalanda Funnel section is newer than the inline dicts below; every
    other section must still match them exactly."""
    return {k: v for k, v in overrides.items() if k != "nalanda_funnel"}


@pytest.mark.parametrize("session", [{}, _customized_session()], ids=["defaults", "customized"])
def test_resolve_overrides_matches_data_explorer_inline_dict(session):
    assert _without_funnel(resolve_overrides(session)) == _data_explorer_inline_overrides(session)


@pytest.mark.parametrize("session", [{}, _customized_session()], ids=["defaults", "customized"])
def test_resolve_overrides_matches_portfolio_inline_dict(session):
    assert _without_funnel(resolve_overrides(session)) == _portfolio_inline_overrides(session)


def test_resolve_overrides_include_underestimated_adds_that_section_only():
    session = _customized_session()
    full = resolve_overrides(session, include_underestimated=True)
    assert set(full) - set(resolve_overrides(session)) == {"underestimated"}
    assert full["underestimated"] == {c["key"]: 42.0 for c in UNDERESTIMATED_CHECKS + UNDERESTIMATED_FIN_CHECKS}
    defaults = resolve_overrides({}, include_underestimated=True)["underestimated"]
    assert defaults == {c["key"]: c["default"] for c in UNDERESTIMATED_CHECKS + UNDERESTIMATED_FIN_CHECKS}


# --- Snapshot build / save / load ---------------------------------------------------

def _small_universe() -> pd.DataFrame:
    universe = make_universe_df([
        {"Symbol": "PASSER", "Industry": "Ind X"},
        {"Symbol": "SMALL", "Industry": "Ind Y", "market_cap": 5.0},
        {"Symbol": "NA", "Industry": "Ind Z"},  # a symbol literally spelled "NA" must survive CSV
    ])
    universe["Price"] = [100.0, 10.0, 50.0]
    return universe


def test_snapshot_has_one_row_per_company_and_one_column_per_screen():
    universe = _small_universe()
    frame, meta = build_screen_snapshot(
        universe, resolve_overrides({}), snapshot_date=date(2026, 11, 20), raw_modified="x", git_commit="abc"
    )
    assert len(frame) == len(universe)
    assert list(frame.columns) == SNAPSHOT_COLUMNS
    assert all(label in frame.columns for label, _ in SCREEN_LABELS)
    assert len(SCREEN_COLUMNS) == len(SCREEN_LABELS)
    assert list(frame["Symbol"]) == ["PASSER", "SMALL", "NA"]
    assert list(frame["CMP"]) == [100.0, 10.0, 50.0]
    assert (frame["Snapshot Date"] == "2026-11-20").all()
    assert meta["universe_size"] == 3 and meta["git_commit"] == "abc"


def test_snapshot_csv_round_trips_na_as_empty_and_back(tmp_path):
    universe = _small_universe()
    frame, meta = build_screen_snapshot(
        universe, resolve_overrides({}), snapshot_date=date(2026, 11, 20), raw_modified="x", git_commit="abc"
    )
    # Single-company "industries" -> the Market Share rows are pd.NA for everyone.
    assert frame["Market Share – Growing"].isna().all()

    csv_path, _ = save_screen_snapshot(frame, meta, str(tmp_path))
    raw_text = open(csv_path, encoding="utf-8").read().splitlines()
    header = raw_text[0].split(",")
    growing_col = header.index("Market Share – Growing")
    assert raw_text[1].split(",")[growing_col] == ""  # pd.NA written as an empty cell

    loaded, _ = load_snapshot(date(2026, 11, 20), str(tmp_path))
    assert list(loaded["Symbol"]) == ["PASSER", "SMALL", "NA"]
    for label in SCREEN_COLUMNS:
        for original, back in zip(frame[label], loaded[label]):
            if pd.isna(original):
                assert back is pd.NA
            else:
                assert back is bool(original)


def test_snapshot_json_round_trips_overrides_unchanged(tmp_path):
    overrides = resolve_overrides(_customized_session(), include_underestimated=True)
    frame, meta = build_screen_snapshot(
        _small_universe(), overrides, snapshot_date=date(2026, 11, 20), raw_modified="2026-11-01T10:00:00",
        git_commit="abc1234",
    )
    save_screen_snapshot(frame, meta, str(tmp_path))
    _, loaded_meta = load_snapshot(date(2026, 11, 20), str(tmp_path))
    assert loaded_meta["overrides"] == overrides
    assert loaded_meta["raw_data_modified"] == "2026-11-01T10:00:00"
    assert loaded_meta["git_commit"] == "abc1234"
    assert loaded_meta["universe_size"] == 3


def test_list_snapshots_sorted_and_ignores_other_files(tmp_path):
    for name in ["snapshot_2026-12-01.csv", "snapshot_2026-11-01.csv", "notes.csv", "snapshot_2026-11-01.json"]:
        (tmp_path / name).write_text("x")
    assert list_snapshots(str(tmp_path)) == [date(2026, 11, 1), date(2026, 12, 1)]
    assert list_snapshots(str(tmp_path / "missing")) == []


def test_snapshot_problem_refuses_missing_cache_and_bad_prices():
    assert snapshot_problem(None) is not None
    universe = pd.DataFrame({"Symbol": list("ABCDEFGHIJ"), "Market Cap (Cr)": [100.0] * 7 + [np.nan] * 3})
    assert snapshot_problem(universe) is None  # exactly 30% missing is allowed
    universe.loc[6, "Market Cap (Cr)"] = np.nan
    assert "40%" in snapshot_problem(universe)


# --- Returns -----------------------------------------------------------------------

def _snap(rows: list[tuple]) -> pd.DataFrame:
    """rows: (Symbol, Market Cap, CMP, passes 'Vantage'?)"""
    frame = pd.DataFrame(rows, columns=["Symbol", "Market Cap (Cr)", "CMP", "Vantage"])
    frame["Basic Industry"] = "BI"
    frame["Vantage"] = frame["Vantage"].astype(object)
    return frame


VANTAGE = {"name": "Vantage", "kind": "screen", "column": "Vantage", "floor": None}


def test_market_cap_return_ignores_a_split():
    start = _snap([("SPLIT", 1000.0, 1000.0, True)])
    end = _snap([("SPLIT", 1000.0, 100.0, True)])  # 1:10 split: CMP -90%, Market Cap unchanged
    picks = pick_returns(start, end, list_mask(start, VANTAGE))
    assert picks.loc[0, "Return (%)"] == pytest.approx(0.0)


def test_pick_missing_at_end_is_counted_and_excluded():
    start = _snap([("UP", 1000.0, 1.0, True), ("GONE", 1000.0, 1.0, True), ("ZERO", 1000.0, 1.0, True)])
    end = _snap([("UP", 1500.0, 1.0, True), ("ZERO", np.nan, 1.0, True)])  # GONE dropped; ZERO lost its price
    stats, picks = measure_list(start, end, VANTAGE, {})
    assert stats["Picks"] == 3
    assert stats["Missing at end"] == 2
    assert stats["Measured"] == 1
    assert stats["Average Return (%)"] == pytest.approx(50.0)  # not (50 - 100 - 100)/3, not (50 + 0 + 0)/3
    assert picks.set_index("Symbol").loc["GONE", "Missing at end"]


def test_benchmark_respects_the_list_market_cap_floor():
    start = _snap([
        ("BIG_PICK", 6000.0, 1.0, True),
        ("BIG_OTHER", 8000.0, 1.0, False),
        ("SMALL", 100.0, 1.0, False),  # below the 5,000 Cr floor -> not in the benchmark
    ])
    end = _snap([("BIG_PICK", 6600.0, 1.0, True), ("BIG_OTHER", 8800.0, 1.0, False), ("SMALL", 1000.0, 1.0, False)])
    magic_like = {"name": "x", "kind": "screen", "column": "Vantage", "floor": "magic_formula"}
    meta = {"overrides": {"magic_formula": {"min_market_cap": 5000.0}}}
    stats, _ = measure_list(start, end, magic_like, meta)
    assert stats["Benchmark Floor (Cr)"] == 5000.0
    assert stats["Benchmark Companies"] == 2
    assert stats["Benchmark Return (%)"] == pytest.approx(10.0)  # SMALL's +900% excluded
    assert stats["Excess Return (pp)"] == pytest.approx(0.0)


def test_list_without_floor_or_with_floor_off_uses_500_cr():
    assert list_market_cap_floor({"floor": None}, {}) == DEFAULT_BENCHMARK_FLOOR
    net_net = {"floor": "net_net"}
    assert list_market_cap_floor(net_net, {"overrides": {"net_net": {"min_mcap": 0.0}}}) == DEFAULT_BENCHMARK_FLOOR
    assert list_market_cap_floor(net_net, {"overrides": {"net_net": {"min_mcap": 800.0}}}) == 800.0
    # Missing from the saved overrides -> that screen's own default (Magic Formula: 2,000 Cr).
    assert list_market_cap_floor({"floor": "magic_formula"}, {"overrides": {}}) == 2000.0


def test_horizon_matching_within_ten_days_else_blank():
    start = date(2026, 1, 15)
    available = [start, date(2026, 2, 3), date(2026, 2, 20), date(2026, 4, 30)]
    assert find_horizon_snapshot(start, available, 1) == date(2026, 2, 20)  # target Feb 15; Feb 3 is 12 days off
    assert find_horizon_snapshot(start, available, 3) is None  # target Apr 15; Apr 30 is 15 days off
    assert find_horizon_snapshot(start, [date(2026, 4, 25)], 3) == date(2026, 4, 25)  # exactly 10 days
    assert find_horizon_snapshot(start, [start], 1) is None


def test_track_record_leaves_unmatched_horizon_blank():
    a = _snap([("X", 100.0, 1.0, True)])
    b = _snap([("X", 120.0, 1.0, True)])
    snapshots = {date(2026, 1, 1): (a, {}), date(2026, 2, 1): (b, {})}
    per_snapshot, _ = track_record(snapshots, [VANTAGE], "1 month")
    assert list(per_snapshot["Snapshot"]) == ["2026-01-01"]  # Feb 1 has no later snapshot -> no row
    assert per_snapshot.loc[0, "Average Return (%)"] == pytest.approx(20.0)
    assert per_snapshot.loc[0, "End"] == "2026-02-01"
    empty, _ = track_record(snapshots, [VANTAGE], "12 months")
    assert empty.empty


def test_track_record_live_uses_the_live_frame():
    a = _snap([("X", 100.0, 1.0, True)])
    live = pd.DataFrame({"Symbol": ["X"], "Market Cap (Cr)": [90.0]})
    per_snapshot, _ = track_record({date(2026, 1, 1): (a, {})}, [VANTAGE], "To today (live)", live_frame=live)
    assert per_snapshot.loc[0, "Average Return (%)"] == pytest.approx(-10.0)
    assert per_snapshot.loc[0, "End"] == "today (live)"


def test_magic_formula_top_n_uses_stored_rank_including_three():
    frame = pd.DataFrame({
        "Symbol": list("ABCDEF"),
        "Magic Rank – Plain WC": [1.0, 2.0, 3.0, 4.0, np.nan, 3.0],  # F ties at 3 (method="min")
    })
    top3 = next(d for d in build_list_definitions(magic_n=3) if d["name"] == "Magic Formula Plain WC – top 3")
    assert list(frame.loc[list_mask(frame, top3), "Symbol"]) == ["A", "B", "C", "F"]
    top10 = next(d for d in build_list_definitions() if d["name"] == "Magic Formula Plain WC – top 10")
    assert list(frame.loc[list_mask(frame, top10), "Symbol"]) == ["A", "B", "C", "D", "F"]


def test_score_and_underestimated_lists():
    frame = pd.DataFrame({
        "Symbol": list("ABCD"),
        "Moats Score": [7, 6, 5, 0],
        "Underestimated Track": ["Non-financial", "Non-financial", "Financial", "Non-financial"],
        "Underestimated Rank": [2.0, 1.0, 1.0, np.nan],
    })
    defs = {d["name"]: d for d in build_list_definitions(moats_n=6, ue_n=1)}
    assert list(frame.loc[list_mask(frame, defs["Moats Score ≥ 6"]), "Symbol"]) == ["A", "B"]
    assert list(frame.loc[list_mask(frame, defs["Underestimated Non-financial – all survivors"]), "Symbol"]) == ["A", "B"]
    assert list(frame.loc[list_mask(frame, defs["Underestimated Non-financial – top 1"]), "Symbol"]) == ["B"]
    assert list(frame.loc[list_mask(frame, defs["Underestimated Financial – all survivors"]), "Symbol"]) == ["C"]


def test_summary_averages_snapshots_and_pools_hits():
    a1 = _snap([("X", 100.0, 1.0, True), ("Y", 100.0, 1.0, True)])
    a2 = _snap([("X", 120.0, 1.0, True), ("Y", 80.0, 1.0, True)])
    a3 = _snap([("X", 120.0, 1.0, True), ("Y", 80.0, 1.0, False)])
    snapshots = {
        date(2026, 1, 1): (a1, {}),
        date(2026, 2, 1): (a2, {}),
        date(2026, 3, 1): (a3, {}),
    }
    per_snapshot, pooled = track_record(snapshots, [VANTAGE], "1 month")
    summary = summarize_track_record(per_snapshot, pooled)
    row = summary.iloc[0]
    # Jan->Feb: X +20, Y -20 -> avg 0. Feb->Mar: X 0, Y 0 -> avg 0.
    assert row["Snapshots"] == 2
    assert row["Average Return (%)"] == pytest.approx(0.0)
    assert row["Hit Rate (%)"] == pytest.approx(25.0)  # 1 positive of 4 measured picks
    assert row["Avg Picks"] == pytest.approx(2.0)


# --- Nalanda Funnel columns -----------------------------------------------------------

def test_snapshot_has_nalanda_funnel_columns_and_records_the_funnel_settings():
    universe = _small_universe()
    overrides = resolve_overrides({
        "nalanda_funnel_roce_filter_saved": "NalandaFMedian", "nalanda_funnel_NalandaFMedian_manual_saved": 25,
    })
    frame, meta = build_screen_snapshot(
        universe, overrides, snapshot_date=date(2026, 11, 21), raw_modified="x", git_commit="abc"
    )
    assert "Nalanda Risk Gates" in frame.columns and "Nalanda Final" in frame.columns
    assert meta["overrides"]["nalanda_funnel"]["roce_filter"] == "NalandaFMedian"
    assert meta["overrides"]["nalanda_funnel"]["roce_threshold"] == 25
    # The fixture's D/E of 40% fails D1, so both verdicts are a definite False.
    assert (frame["Nalanda Final"] == False).all()  # noqa: E712


def test_snapshot_saved_before_the_funnel_still_loads(tmp_path):
    universe = _small_universe()
    frame, meta = build_screen_snapshot(
        universe, resolve_overrides({}), snapshot_date=date(2026, 11, 20), raw_modified="x", git_commit="abc"
    )
    old = frame.drop(columns=["Nalanda Risk Gates", "Nalanda Final"])
    del meta["overrides"]["nalanda_funnel"]
    save_screen_snapshot(old, meta, str(tmp_path))

    loaded, _ = load_snapshot(date(2026, 11, 20), str(tmp_path))
    assert loaded["Nalanda Final"].isna().all() and loaded["Nalanda Risk Gates"].isna().all()
    nalanda_final = next(d for d in build_list_definitions() if d["name"] == "Nalanda Final")
    assert not list_mask(loaded, nalanda_final).any()  # no verdict -> no picks, no error


def test_track_record_can_measure_the_nalanda_final_list():
    nalanda_final = next(d for d in build_list_definitions() if d["name"] == "Nalanda Final")
    start = pd.DataFrame({
        "Symbol": ["PICK", "OTHER"], "Market Cap (Cr)": [1000.0, 1000.0], "CMP": [1.0, 1.0],
        "Basic Industry": ["BI", "BI"], "Nalanda Final": pd.Series([True, False], dtype=object),
    })
    end = start.assign(**{"Market Cap (Cr)": [1200.0, 1000.0]})
    stats, picks = measure_list(start, end, nalanda_final, {})
    assert stats["Picks"] == 1 and list(picks["Symbol"]) == ["PICK"]
    assert stats["Average Return (%)"] == pytest.approx(20.0)
    assert stats["Benchmark Floor (Cr)"] == DEFAULT_BENCHMARK_FLOOR


# --- Magic Formula definition version (SPEC - Magic Formula inputs.md) ----------------

def test_new_snapshots_record_the_magic_formula_version():
    from data_loader import MAGIC_FORMULA_VERSION

    _, meta = build_screen_snapshot(
        _small_universe(), resolve_overrides({}), snapshot_date=date(2026, 11, 23), raw_modified="x", git_commit="abc"
    )
    assert meta["magic_formula_version"] == MAGIC_FORMULA_VERSION == 3


def test_magic_formula_version_note_only_when_start_is_older_than_end():
    from history import magic_formula_version, magic_formula_version_note

    old, v2, v3 = {"snapshot_date": "2026-10-20"}, {"magic_formula_version": 2}, {"magic_formula_version": 3}
    assert magic_formula_version(old) == 1
    assert magic_formula_version(None) == 3  # live end point
    assert magic_formula_version_note(old, v2) == (
        "Magic Formula definition changed on 23 Nov 2026; earlier picks used the old definition."
    )
    # The latest change between the two versions is the one named.
    note = "Magic Formula definition changed on 03 Dec 2026; earlier picks used the old definition."
    assert magic_formula_version_note(v2, v3) == note
    assert magic_formula_version_note(old, None) == note
    assert magic_formula_version_note(v2, v2) is None
    assert magic_formula_version_note(old, old) is None
