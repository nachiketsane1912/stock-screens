import os
from datetime import date

import pandas as pd
import streamlit as st

from charts import render_pick_returns, render_screen_scoreboard
from history import (
    JUDGE_AFTER_MONTHS,
    LEAD_MARGIN_PP,
    MAIN_SCREENS,
    MARKET_FLOOR_CR,
    OVERVIEW_SCREENS,
    SNAPSHOT_FOLDER,
    cohort_picks,
    cohort_record,
    fixed_horizons,
    list_snapshots,
    load_snapshot,
    magic_formula_version_note,
    monthly_cohorts,
    screen_available,
    screen_scoreboard,
    screen_verdicts,
    track_record_headline,
)
from layout import section
from prices import close_panel, index_closes, store_available
from tables import style_diverging, style_tri_state, tri_state_column_config

st.title("Track Record")

snapshot_dates = list_snapshots()
if not snapshot_dates:
    st.info("No screen snapshots yet. Save one at the bottom of the Overview tab on the Screens page.")
    st.stop()
if not store_available():
    st.info("This page prices picks from the `Market data` folder, which wasn't found. Run `fetch_india.bat` there.")
    st.stop()

cohorts = monthly_cohorts(snapshot_dates)


def signed(value: float) -> str:
    return f"{value:+.1f}%".replace("-", "−")


def _mtime(path: str) -> float:
    return os.path.getmtime(path) if os.path.exists(path) else 0.0


@st.cache_data(show_spinner="Loading screen snapshots…")
def load_cohorts(signature: tuple) -> dict:
    """The first snapshot of each month, as (frame, meta). `signature` (dates + file times) only refreshes the cache."""
    return {day: load_snapshot(day) for day, _ in signature}


@st.cache_data(show_spinner="Reading prices…")
def load_closes(symbols: tuple, start: date, token: float) -> pd.DataFrame:
    """Daily closes for every symbol any cohort picked, from a little before the first cohort."""
    return close_panel(list(symbols), start=pd.Timestamp(start) - pd.Timedelta(days=10))


signature = tuple((d, _mtime(os.path.join(SNAPSHOT_FOLDER, f"snapshot_{d.isoformat()}.csv"))) for d in cohorts)
loaded = load_cohorts(signature)
snapshots = {day: frame for day, (frame, _) in loaded.items()}
symbols = tuple(sorted(pd.concat([f["Symbol"].astype(str) for f in snapshots.values()]).unique()))
closes = load_closes(symbols, cohorts[0], _mtime(os.path.join(SNAPSHOT_FOLDER, "..")))
if closes.empty:
    st.info("No prices found for the snapshots' companies in the `Market data` folder.")
    st.stop()
last_price_day = closes.index[-1]

per_cohort = pd.concat([cohort_record(snapshots[d], closes, d) for d in cohorts], ignore_index=True)
board = screen_scoreboard(per_cohort)
oldest = (last_price_day.date() - cohorts[0]).days

# --- Headline and scoreboard ---------------------------------------------------------
st.subheader(track_record_headline(board, len(cohorts)))
st.caption(
    f"{len(cohorts)} monthly {'group' if len(cohorts) == 1 else 'groups'} of picks ("
    + ", ".join(f"{d.day} {d:%b %Y}" for d in cohorts)
    + f"), priced to {last_price_day:%d %b %Y}; the oldest is {oldest} days old. "
    f"A screen's record starts to mean something after {JUDGE_AFTER_MONTHS} months."
)
render_screen_scoreboard(board, per_cohort, LEAD_MARGIN_PP)
nifty = index_closes("NIFTY 500")
nifty_note = ""
if len(nifty):
    moves = [(nifty.iloc[-1] / nifty[nifty.index <= pd.Timestamp(d)].iloc[-1] - 1) * 100 for d in cohorts if (nifty.index <= pd.Timestamp(d)).any()]
    nifty_note = " For reference, the Nifty 500 moved " + ", ".join(f"{m:+.1f}%" for m in moves) + " over the same months."
st.caption(
    f"Each bar is a screen's average lead over the market, each month counting once; the dots are the months. "
    f"\"The market\" is the average return of every company worth ₹{MARKET_FLOOR_CR:,.0f} Cr or more in that "
    f"month's snapshot, which suits screens that pick smaller companies. Within ±{LEAD_MARGIN_PP:.0f} point counts "
    "as level." + nifty_note
)
older_magic = [d for d in cohorts if magic_formula_version_note(loaded[d][1], None)]
if older_magic:
    st.caption(
        magic_formula_version_note(loaded[older_magic[-1]][1], None).rstrip(".").replace("earlier picks", "picks from "
        + " and ".join(f"{d:%B}" for d in older_magic)) + ". They still count in Magic Formula's record."
    )
missing = board[board["Cohorts"].isna()]["Screen"].tolist()
if missing:
    st.caption("Not measured yet: " + ", ".join(missing) + ".")

# --- One screen's picks ---------------------------------------------------------------
section("How the picks are doing")
pick_col, month_col = st.columns([3, 1])
screen_order = MAIN_SCREENS + [s for s in OVERVIEW_SCREENS if s not in MAIN_SCREENS]
screen = pick_col.segmented_control("Screen", screen_order, default=MAIN_SCREENS[0], required=True, key="track_record_screen")
measured_months = [d for d in cohorts if screen_available(snapshots[d])[screen]]
if not measured_months:
    st.info(f"No snapshot has {screen} verdicts yet.")
    st.stop()
month = month_col.selectbox("Picked in", list(reversed(measured_months)), format_func=lambda d: f"{d:%B %Y}", key="track_record_month")
row = per_cohort[(per_cohort["Cohort"] == month) & (per_cohort["Screen"] == screen)].iloc[0]
picks = cohort_picks(snapshots[month], closes, month, screen)
if picks.empty:
    st.markdown(f"{screen} picked no companies on {month:%d %b %Y}.")
else:
    lead = row["Lead (pp)"]
    verdict = "level with" if abs(lead) < LEAD_MARGIN_PP else ("ahead of" if lead > 0 else "behind")
    st.markdown(
        f"**{screen}{"'" if screen.endswith("s") else "'s"} {int(row['Priced'])} picks of {month.day} {month:%b} are {verdict} the market**: "
        f"{signed(row['Average (%)'])} on average against {signed(row['Market (%)'])}, and "
        f"{row['Ahead (%)']:.0f}% of them are ahead."
    )
    render_pick_returns(picks, row["Market (%)"])

    latest = snapshot_dates[-1]
    still = screen_verdicts(load_snapshot(latest)[0])[screen] if screen_available(load_snapshot(latest)[0])[screen] else None
    table = picks.assign(**{"Still on the list": picks["Symbol"].map(lambda s: bool(still.get(s, False)) if still is not None else pd.NA).astype(object)})
    unpriced = int(table["Return (%)"].isna().sum())
    st.caption(
        f"\"Still on the list\" is from the latest snapshot ({latest:%d %b %Y}). "
        + (f"{unpriced} {'pick has' if unpriced == 1 else 'picks have'} no price in the Market data folder. " if unpriced else "")
        + "Prices are adjusted for splits and bonuses, not dividends. Click a row to open it in the Data explorer."
    )
    event = st.dataframe(
        style_diverging(style_tri_state(table, ["Still on the list"]), ["Return (%)"]),
        width="stretch", hide_index=True, on_select="rerun", selection_mode="single-row", key="track_record_picks",
        column_config={
            "Price then": st.column_config.NumberColumn(f"Price on {month.day} {month:%b}", format="₹ %,.2f"),
            "Price now": st.column_config.NumberColumn(f"Price on {last_price_day.day} {last_price_day:%b}", format="₹ %,.2f"),
            "Return (%)": st.column_config.NumberColumn("Return", format="%+.1f%%"),
            **tri_state_column_config(["Still on the list"]),
        },
    )
    if event.selection.rows:
        st.session_state["jump_to_symbol"] = table.iloc[event.selection.rows[0]]["Symbol"]
        st.switch_page("src/pages/data_explorer.py")

# --- Fixed horizons --------------------------------------------------------------------
section("After 1, 3, 6 and 12 months")
horizons = fixed_horizons(snapshots, closes, last_price_day)
lead_columns = [c for c in horizons.columns if not c.endswith("cohorts") and c != "Screen"]
if not lead_columns:
    first_ready = pd.Timestamp(cohorts[0]) + pd.DateOffset(months=1)
    st.caption(f"Each screen's lead after exactly one month shows here from {first_ready:%d %b %Y}, once prices reach it; "
               "3, 6 and 12 months follow as the groups age. These are the fair comparison: every group measured over the same time.")
else:
    st.caption("Lead over the market, in points, after exactly that long; the number of monthly groups behind each is in brackets.")
    shown = pd.DataFrame({"Screen": horizons["Screen"]})
    for column in lead_columns:
        shown[column] = [("—" if pd.isna(v) else f"{v:+.1f} ({n})") for v, n in zip(horizons[column], horizons[f"{column} cohorts"])]
    st.dataframe(shown, width="stretch", hide_index=True)

with st.expander("How this is measured"):
    st.markdown(
        f"""
- **Groups:** the first snapshot saved in each calendar month. Snapshots saved later in the month are ignored here.
- **Screens:** one verdict each, as on the Screens page's Overview: {", ".join(OVERVIEW_SCREENS)}. A month whose
  snapshot predates a screen doesn't count for it.
- **Returns:** close on the snapshot date (or the trading day before) to the latest close, from the `Market data`
  folder (Kite, adjusted for splits and bonuses, not dividends). A pick with no price is left out.
- **The market:** the average return of every company worth ₹{MARKET_FLOOR_CR:,.0f} Cr or more in that snapshot.
- **Each group counts once,** so a screen that picks 90 companies doesn't outweigh one that picks 3.
"""
    )
