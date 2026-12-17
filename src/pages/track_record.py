import json
from datetime import date
import os

import pandas as pd
import streamlit as st

from charts import render_trend_chart
from data_loader import (
    UNIVERSE_CACHE_FILE,
    RAW_FILE,
    load_raw,
    load_universe_cache,
    merge_market_data,
    merge_ownership_data,
)
from history import (
    HORIZON_TOLERANCE_DAYS,
    HORIZONS,
    LIVE_HORIZON,
    SNAPSHOT_FOLDER,
    build_list_definitions,
    build_screen_snapshot,
    list_mask,
    list_snapshots,
    load_snapshot,
    magic_formula_version_note,
    measure_list,
    resolve_end_point,
    summarize_track_record,
    track_record,
)
from layout import section
from tables import style_diverging, style_tri_state, tri_state_column_config

st.title("Track Record")

snapshot_dates = list_snapshots()
st.caption(
    f"**{len(snapshot_dates)} snapshot(s) saved.** Fewer than 12 monthly snapshots is too little data to judge a "
    "screen. Don't change thresholds based on a few months of results."
)

if not snapshot_dates:
    st.info("No screen snapshots yet. Save one with **Save monthly snapshot** on the Screens page.")
    st.stop()


def _mtime(path: str) -> float:
    return os.path.getmtime(path) if os.path.exists(path) else 0.0


@st.cache_data(show_spinner="Loading screen snapshots…")
def load_all_snapshots(signature: tuple) -> dict:
    """Every saved snapshot. `signature` (dates + file mtimes) only exists to
    invalidate the cache when a snapshot is added or overwritten."""
    return {snapshot_date: load_snapshot(snapshot_date) for snapshot_date, _ in signature}


signature = tuple(
    (d, _mtime(os.path.join(SNAPSHOT_FOLDER, f"snapshot_{d.isoformat()}.csv"))) for d in snapshot_dates
)
snapshots = load_all_snapshots(signature)

# Live end point ("to today"): the current Market sheet, for every symbol any
# snapshot ever held — so a pick that has since dropped out of the universe
# cache is still priced if the Market sheet has it.
live_frame = None
sheets = None
try:
    sheets = load_raw()
except RuntimeError as exc:
    st.warning(f"Live returns unavailable: {exc}")
if sheets is not None:
    all_symbols = pd.concat([frame["Symbol"] for frame, _ in snapshots.values()]).drop_duplicates()
    live_frame = merge_market_data(pd.DataFrame({"Symbol": all_symbols}), sheets)[["Symbol", "Market Cap (Cr)"]]

# --- Controls -----------------------------------------------------------------
range_col, horizon_col = st.columns(2)
if len(snapshot_dates) > 1:
    range_start, range_end = range_col.select_slider(
        "Snapshot range",
        options=snapshot_dates,
        value=(snapshot_dates[0], snapshot_dates[-1]),
        format_func=lambda d: d.strftime("%d %b %Y"),
    )
else:
    range_start = range_end = snapshot_dates[0]
    range_col.markdown(f"**Snapshot range**  \nOnly one snapshot so far: {range_start:%d %b %Y}")
start_dates = [d for d in snapshot_dates if range_start <= d <= range_end]

horizon_options = list(HORIZONS) + [LIVE_HORIZON]
horizon = horizon_col.selectbox(
    "Horizon",
    horizon_options,
    index=len(horizon_options) - 1 if len(snapshot_dates) < 2 else 0,
    help=f"Fixed horizons use the first later snapshot within ±{HORIZON_TOLERANCE_DAYS} days of the start date "
    "plus that many months — never an estimate. 'To today' prices picks with the current Market sheet.",
)

n1, n2, n3, n4 = st.columns(4)
moats_n = n1.number_input("Moats Score ≥", min_value=0, max_value=7, value=6, step=1)
vmp_n = n2.number_input("Vijay Malik Pro Score ≥", min_value=0, max_value=9, value=8, step=1)
magic_n = n3.number_input("Magic Formula top N", min_value=1, max_value=100, value=10, step=1)
ue_n = n4.number_input("Underestimated top N", min_value=1, max_value=100, value=10, step=1)
list_defs = build_list_definitions(int(moats_n), int(vmp_n), int(magic_n), int(ue_n))

if horizon == LIVE_HORIZON and live_frame is None:
    st.info("Live returns need the workbook — close it in Excel, then reload.")
    st.stop()

per_snapshot, pooled_returns = track_record(snapshots, list_defs, horizon, live_frame, start_dates)
if per_snapshot.empty:
    st.info(
        f"No snapshot in this range has a later snapshot about {horizon} after it (±{HORIZON_TOLERANCE_DAYS} days), "
        f"so there is nothing to measure yet. Pick **{LIVE_HORIZON}**, or save more monthly snapshots."
    )
    st.stop()

st.caption(
    "Returns are the change in **Market Cap**, not share price — the workbook has no split/bonus adjustment, so a "
    "split would look like a crash in CMP but leaves Market Cap unchanged. Known gaps: dividends are excluded "
    "(understates high-payout picks); fresh equity issues overstate the return slightly; buybacks understate it. "
    "Picks with no Market Cap at the end (delisted, merged, renamed or dropped) are counted under "
    "**Missing at End** and left out of the returns; picks with no Market Cap at the start can't be measured. "
    "Benchmark: equal-weighted return of every company in the same snapshot at or above the list's own Market "
    "Cap floor (₹500 Cr if the list has none)."
)

# --- Summary ------------------------------------------------------------------
section("Summary")
summary = summarize_track_record(per_snapshot, pooled_returns)
pct_cols = [
    "Average Return (%)", "Median Return (%)", "Hit Rate (%)", "Benchmark Return (%)", "Missing at End (%)",
]
st.dataframe(
    style_diverging(summary.style, ["Excess Return (pp)"]),
    use_container_width=True,
    hide_index=True,
    column_config={
        **{c: st.column_config.NumberColumn(format="%.2f%%") for c in pct_cols},
        "Excess Return (pp)": st.column_config.NumberColumn(format="%+.2f pp"),
        "Avg Picks": st.column_config.NumberColumn(format="%.1f"),
    },
)


def _end_meta(start: date) -> dict | None:
    """The end point's meta for a start snapshot (None = live or no end point)."""
    end_point = resolve_end_point(start, snapshot_dates, horizon)
    return None if end_point in (None, "live") else snapshots[end_point][1]


magic_notes = {
    magic_formula_version_note(snapshots[start][1], _end_meta(start))
    for start in start_dates
    if resolve_end_point(start, snapshot_dates, horizon) is not None
}
magic_notes.discard(None)
if magic_notes:
    st.caption(f"Magic Formula lists: {next(iter(magic_notes))}")
st.caption(
    "Average, benchmark and excess return are the mean of each snapshot's equal-weighted figure (as if the list "
    "were bought fresh at every snapshot). Median and hit rate (share of picks with a positive return) pool every "
    "measured pick. Snapshots = snapshots in which the list had at least one measurable pick."
)

# --- Excess return per snapshot -------------------------------------------------
section("Excess return per snapshot")
list_names = [d["name"] for d in list_defs]
default_list = summary["List"].iloc[0] if not summary.empty else list_names[0]
chosen_list = st.selectbox("List", list_names, index=list_names.index(default_list), key="track_record_list")
chosen_def = next(d for d in list_defs if d["name"] == chosen_list)
chosen_rows = per_snapshot[per_snapshot["List"] == chosen_list]
excess_frame = chosen_rows.set_index("Snapshot")[["Excess Return (pp)"]]
render_trend_chart(excess_frame, x_field="Snapshot", x_type="N")
st.caption("One point per start snapshot, so a single lucky month shows up as one point, not a trend.")

# --- Picks ----------------------------------------------------------------------
section("Picks")
start_options = list(chosen_rows["Snapshot"])
chosen_start_label = st.selectbox("Snapshot", start_options, index=len(start_options) - 1, key="track_record_snapshot")
chosen_start = next(d for d in start_dates if d.isoformat() == chosen_start_label)
start_frame, start_meta = snapshots[chosen_start]
end = resolve_end_point(chosen_start, snapshot_dates, horizon)
end_frame = live_frame if end == "live" else snapshots[end][0]
stats, picks = measure_list(start_frame, end_frame, chosen_def, start_meta)


@st.cache_data(show_spinner="Checking which picks still pass today…")
def todays_snapshot(overrides_json: str, cache_mtime: float, raw_mtime: float) -> pd.DataFrame:
    """Today's verdicts under the *start snapshot's own* thresholds — "still
    passing the same screen". The mtimes only invalidate the cache."""
    universe = load_universe_cache()
    if universe is None:
        return pd.DataFrame()
    sheets_now = load_raw()
    universe = merge_ownership_data(merge_market_data(universe, sheets_now), sheets_now)
    frame, _ = build_screen_snapshot(universe, json.loads(overrides_json), raw_modified="", git_commit="")
    return frame


still_passing = pd.Series(pd.NA, index=picks.index, dtype=object)
if sheets is not None:
    today_frame = todays_snapshot(
        json.dumps(start_meta.get("overrides", {}), sort_keys=True), _mtime(UNIVERSE_CACHE_FILE), _mtime(RAW_FILE)
    )
    if not today_frame.empty:
        passing_today = set(today_frame.loc[list_mask(today_frame, chosen_def), "Symbol"])
        in_universe_today = set(today_frame["Symbol"])
        still_passing = picks["Symbol"].map(
            lambda s: (s in passing_today) if s in in_universe_today else pd.NA
        ).astype(object)
picks["Still passing today"] = still_passing

end_label = "today (live)" if end == "live" else f"{end:%d %b %Y}"
if chosen_def.get("floor") == "magic_formula":
    pick_note = magic_formula_version_note(start_meta, None if end == "live" else snapshots[end][1])
    if pick_note:
        st.caption(pick_note)
st.caption(
    f"**{chosen_list}**, {chosen_start:%d %b %Y} → {end_label}: {stats['Picks']} picks, "
    f"{stats['Missing at end']} missing at end. Click a row to open it in the Data Explorer."
)
picks = picks.sort_values("Return (%)", ascending=False, na_position="last").reset_index(drop=True)
picks_styler = style_diverging(style_tri_state(picks, ["Still passing today"]), ["Return (%)"])
event = st.dataframe(
    picks_styler,
    use_container_width=True,
    hide_index=True,
    on_select="rerun",
    selection_mode="single-row",
    key="track_record_picks",
    column_config={
        "Market Cap at A (Cr)": st.column_config.NumberColumn(format="₹ %,.2f"),
        "Market Cap at B (Cr)": st.column_config.NumberColumn(format="₹ %,.2f"),
        "Return (%)": st.column_config.NumberColumn(format="%.2f%%"),
        **tri_state_column_config(["Still passing today"]),
    },
)
if event.selection.rows:
    st.session_state["jump_to_symbol"] = picks.iloc[event.selection.rows[0]]["Symbol"]
    st.switch_page("src/pages/data_explorer.py")
