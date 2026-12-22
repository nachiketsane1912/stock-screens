"""Screen history: dated snapshots of every screen's verdicts, and how the
picks did afterwards ("SPEC - Repo fixes and screen history.md").

No Streamlit calls in here — pages/screens.py (Save button) and
pages/track_record.py (the Track Record page) are the only UI.

Returns are measured as change in **market cap**, not CMP: the workbook has
no split/bonus adjustment, so a 1:10 split makes CMP fall 90% overnight while
market cap is unchanged. Market-cap return ~= price return apart from fresh
issues and buybacks; dividends are excluded.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from datetime import date, datetime

import numpy as np
import pandas as pd

from data_loader import (
    MAGIC_FORMULA_VERSION,
    MOAT_METRIC_CONFIG,
    DATA_FOLDER,
    RAW_FILE,
    SCREEN_LABELS,
    compute_universe_screens,
    moat_score,
    portfolio_screen_overlay,
    underestimated_ranking,
)

SNAPSHOT_FOLDER = os.path.join(DATA_FOLDER, "screen_history")
SNAPSHOT_RE = re.compile(r"^snapshot_(\d{4}-\d{2}-\d{2})\.csv$")

SCREEN_COLUMNS = [label for label, _ in SCREEN_LABELS]
MAGIC_LISTS = {"Plain WC": "Magic Formula – Plain WC", "Ex Cash": "Magic Formula – Ex Cash"}
SNAPSHOT_COLUMNS = (
    ["Snapshot Date", "Symbol", "Sector", "Industry", "Basic Industry", "Market Cap (Cr)", "CMP", "PE"]
    + SCREEN_COLUMNS
    + ["Moats Score", "Vijay Malik Pro Score"]
    + [f"Magic Rank – {name}" for name in MAGIC_LISTS]
    + ["Underestimated Track", "Underestimated Rank"]
)

# A snapshot with too many missing prices would poison every later comparison.
MAX_MISSING_MARKET_CAP_SHARE = 0.30
STALE_AFTER_DAYS = 30


# --------------------------------------------------------------------------
# Snapshot build / save / load
# --------------------------------------------------------------------------

def git_commit_hash() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=10,
            cwd=os.path.dirname(os.path.abspath(__file__)),
        )
        commit = out.stdout.strip() if out.returncode == 0 else ""
        return commit or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def raw_file_modified(path: str = RAW_FILE) -> str | None:
    if not os.path.exists(path):
        return None
    return datetime.fromtimestamp(os.path.getmtime(path)).isoformat(timespec="seconds")


def snapshot_problem(universe: pd.DataFrame | None) -> str | None:
    """Why a snapshot must not be saved right now, or None if it's fine."""
    if universe is None or universe.empty:
        return "The universe cache is missing — open the Screens page (or click Refresh) first."
    if "Market Cap (Cr)" not in universe.columns:
        return "No Market Cap data — add the Market sheet to the workbook first."
    mcap = pd.to_numeric(universe["Market Cap (Cr)"], errors="coerce")
    missing_share = float(mcap.isna().mean())
    if missing_share > MAX_MISSING_MARKET_CAP_SHARE:
        return (
            f"{missing_share:.0%} of companies have no Market Cap (limit {MAX_MISSING_MARKET_CAP_SHARE:.0%}). "
            "Re-paste the Market sheet before saving — a snapshot with bad prices poisons every later comparison."
        )
    return None


def build_screen_snapshot(
    universe: pd.DataFrame,
    overrides: dict,
    snapshot_date: date | None = None,
    raw_modified: str | None = None,
    git_commit: str | None = None,
) -> tuple[pd.DataFrame, dict]:
    """One row per universe company: classification, Market Cap/CMP/PE, every
    SCREEN_LABELS verdict (True/False/pd.NA), the two composite scores, the
    full Magic Formula ranks and the Underestimated track/rank. `universe`
    must already have Market and ownership data merged (merge_market_data(),
    merge_ownership_data()).

    Returns (frame, meta); meta holds the overrides used, the workbook's
    modified time, the app's git commit and the universe size.
    """
    snapshot_date = snapshot_date or date.today()
    shared = compute_universe_screens(universe, overrides)

    # The Market sheet can carry a duplicate Symbol; keep the first row, the
    # same "first match" rule portfolio_screen_overlay uses.
    base = universe.drop_duplicates(subset="Symbol", keep="first")
    matrix = portfolio_screen_overlay(universe, base[["Symbol"]], overrides, shared=shared)

    frame = pd.DataFrame(
        {
            "Snapshot Date": snapshot_date.isoformat(),
            "Symbol": base["Symbol"].to_numpy(),
            "Sector": base["Sector"].to_numpy() if "Sector" in base else pd.NA,
            "Industry": base["Industry"].to_numpy() if "Industry" in base else pd.NA,
            "Basic Industry": base["Basic Industry"].to_numpy() if "Basic Industry" in base else pd.NA,
            "Market Cap (Cr)": pd.to_numeric(base["Market Cap (Cr)"], errors="coerce").to_numpy(),
            "CMP": pd.to_numeric(base.get("Price", pd.Series(np.nan, index=base.index)), errors="coerce").to_numpy(),
            "PE": pd.to_numeric(base.get("PE", pd.Series(np.nan, index=base.index)), errors="coerce").to_numpy(),
        },
        index=base.index,
    )
    for label in SCREEN_COLUMNS:
        frame[label] = matrix[label].to_numpy()

    moats_keys = [k for k, v in MOAT_METRIC_CONFIG.items() if v["group"] == "moats"]
    frame["Moats Score"] = moat_score({k: shared["moat"][k][1] for k in moats_keys}).reindex(base.index).to_numpy()
    frame["Vijay Malik Pro Score"] = moat_score(shared["vijay_malik_pro"]["per_check"]).reindex(base.index).to_numpy()
    for name, label in MAGIC_LISTS.items():
        ranked = shared["magic_formula"]["lists"][label]
        frame[f"Magic Rank – {name}"] = ranked["Magic Rank"].reindex(base.index)

    is_financial = shared["underestimated"]["is_financial"].reindex(base.index).fillna(False).astype(bool)
    frame["Underestimated Track"] = np.where(is_financial, "Financial", "Non-financial")
    nonfin_frame, fin_frame = underestimated_ranking(universe, shared["underestimated"]["thresholds"])
    ue_rank = pd.concat([nonfin_frame["Rank"], fin_frame["Rank"]])
    frame["Underestimated Rank"] = ue_rank[~ue_rank.index.duplicated()].reindex(base.index)

    frame = frame[SNAPSHOT_COLUMNS].reset_index(drop=True)
    meta = {
        "snapshot_date": snapshot_date.isoformat(),
        "saved_at": datetime.now().isoformat(timespec="seconds"),
        "raw_data_modified": raw_modified if raw_modified is not None else raw_file_modified(),
        "git_commit": git_commit if git_commit is not None else git_commit_hash(),
        "universe_size": int(len(frame)),
        "overrides": overrides,
        "magic_formula_version": MAGIC_FORMULA_VERSION,
    }
    return frame, meta


# The day each Magic Formula version took effect. Version 2 ("SPEC - Magic
# Formula inputs.md"): operating TTM EBIT and a debt-minus-cash EV. Version 3
# ("SPEC - Magic Formula ROC ranking.md"): ROC ranked uncapped, capital <= 0
# excluded. Snapshots saved before version 2 have no "magic_formula_version"
# key and count as version 1.
MAGIC_FORMULA_VERSION_DATES = {2: date(2026, 11, 23), 3: date(2026, 12, 3)}
MAGIC_FORMULA_V2_DATE = MAGIC_FORMULA_VERSION_DATES[2]


def magic_formula_version(meta: dict | None) -> int:
    """The Magic Formula definition a snapshot's ranks used. `None` stands for
    the live end point, which always uses the current definition."""
    if meta is None:
        return MAGIC_FORMULA_VERSION
    return int(meta.get("magic_formula_version", 1))


def magic_formula_version_note(start_meta: dict | None, end_meta: dict | None) -> str | None:
    """A one-line warning when a Magic Formula list's start snapshot used an
    older definition than its end point; None otherwise. Old snapshots are
    never rewritten, so their ranks stay as they were computed. The date is
    the latest change between the two versions."""
    start, end = magic_formula_version(start_meta), magic_formula_version(end_meta)
    if start < end:
        changes = [d for v, d in MAGIC_FORMULA_VERSION_DATES.items() if start < v <= end]
        changed_on = max(changes) if changes else MAGIC_FORMULA_V2_DATE
        return (
            f"Magic Formula definition changed on {changed_on:%d %b %Y}; "
            "earlier picks used the old definition."
        )
    return None


def snapshot_pass_counts(frame: pd.DataFrame) -> pd.DataFrame:
    """How many companies passed each screen in one snapshot frame."""
    return pd.DataFrame(
        {"Screen": SCREEN_COLUMNS, "Passing": [int((frame[c] == True).sum()) for c in SCREEN_COLUMNS]}  # noqa: E712
    )


def _paths(snapshot_date: date, folder: str) -> tuple[str, str]:
    stem = os.path.join(folder, f"snapshot_{snapshot_date.isoformat()}")
    return stem + ".csv", stem + ".json"


def _json_default(value):
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        return float(value)
    if isinstance(value, np.bool_):
        return bool(value)
    raise TypeError(f"Not JSON serializable: {type(value).__name__}")


def snapshot_exists(snapshot_date: date, folder: str = SNAPSHOT_FOLDER) -> bool:
    return os.path.exists(_paths(snapshot_date, folder)[0])


def save_screen_snapshot(frame: pd.DataFrame, meta: dict, folder: str = SNAPSHOT_FOLDER) -> tuple[str, str]:
    """Write snapshot_YYYY-MM-DD.csv/.json (overwriting any for that date).
    pd.NA verdicts are written as empty cells."""
    os.makedirs(folder, exist_ok=True)
    snapshot_date = date.fromisoformat(meta["snapshot_date"])
    csv_path, json_path = _paths(snapshot_date, folder)
    frame.to_csv(csv_path, index=False, na_rep="")
    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump(meta, fh, indent=2, default=_json_default)
    return csv_path, json_path


def list_snapshots(folder: str = SNAPSHOT_FOLDER) -> list[date]:
    if not os.path.isdir(folder):
        return []
    dates = []
    for name in os.listdir(folder):
        match = SNAPSHOT_RE.match(name)
        if match:
            dates.append(date.fromisoformat(match.group(1)))
    return sorted(dates)


def _tri_state(value):
    if value is True or value == "True":
        return True
    if value is False or value == "False":
        return False
    return pd.NA


def load_snapshot(snapshot_date: date, folder: str = SNAPSHOT_FOLDER) -> tuple[pd.DataFrame, dict]:
    """(frame, meta) for one saved snapshot. Empty verdict cells load back
    as pd.NA. `keep_default_na=False` so a symbol literally spelled "NA" or
    "NULL" isn't read as missing."""
    csv_path, json_path = _paths(snapshot_date, folder)
    frame = pd.read_csv(csv_path, keep_default_na=False, na_values=[""], dtype={"Symbol": str})
    for label in SCREEN_COLUMNS:
        if label in frame.columns:
            frame[label] = frame[label].map(_tri_state).astype(object)
        else:
            # A snapshot saved before this screen existed (e.g. the Nalanda
            # Funnel columns): no verdict, not a fail.
            frame[label] = pd.Series(pd.NA, index=frame.index, dtype=object)
    meta: dict = {}
    if os.path.exists(json_path):
        with open(json_path, encoding="utf-8") as fh:
            meta = json.load(fh)
    return frame, meta


def days_since_latest(folder: str = SNAPSHOT_FOLDER, today: date | None = None) -> int | None:
    dates = list_snapshots(folder)
    if not dates:
        return None
    return ((today or date.today()) - dates[-1]).days


SUMMARY_COLUMNS = [
    "List", "Snapshots", "Avg Picks", "Average Return (%)", "Median Return (%)", "Hit Rate (%)",
    "Benchmark Return (%)", "Excess Return (pp)", "Missing at End (%)",
]


# --------------------------------------------------------------------------
# Screens page overview
# --------------------------------------------------------------------------

# One verdict per screen, for the selective screens only: SSGR, Relative Valuation and Market Share pass hundreds of
# companies each, and the Moats and Vijay Malik Pro sub-checks aren't screens on their own.
OVERVIEW_SCREENS = {
    "Magic Formula": {"columns": ["Magic Formula – Plain WC", "Magic Formula – Ex Cash"]},
    "Vijay Malik": {"columns": ["Vijay Malik"]},
    "CCP": {"columns": ["CCP – Regular ROCE", "CCP – Nalanda's F"]},
    "Underestimated": {"columns": ["Underestimated"]},
    "Nalanda's F": {"columns": ["Nalanda Final"]},
    "Moats": {"score": "Moats Score", "at_least": 5},
    "Vijay Malik Pro": {"score": "Vijay Malik Pro Score", "at_least": 8},
    "Net-Net": {"columns": ["Net-Net – Full Current Assets", "Net-Net – Cash+Inv+Rec"]},
    "Vantage": {"columns": ["Vantage"]},
}
MAIN_SCREENS = ["Magic Formula", "Vijay Malik Pro", "CCP", "Underestimated"]
# How each main screen's best names are picked: (column, ascending) pairs, applied in order.
TOP_NAME_ORDER = {
    "Magic Formula": [("Magic Rank – Plain WC", True), ("Magic Rank – Ex Cash", True)],
    "Vijay Malik Pro": [("Vijay Malik Pro Score", False), ("Market Cap (Cr)", False)],
    "CCP": [("Market Cap (Cr)", False)],
    "Underestimated": [("Underestimated Rank", True), ("Market Cap (Cr)", False)],
}


def screen_verdicts(frame: pd.DataFrame) -> pd.DataFrame:
    """Which companies each OVERVIEW_SCREENS screen passes, from a snapshot frame (build_screen_snapshot or
    load_snapshot): one bool column per screen, indexed by Symbol. A column missing from an older snapshot counts
    as not passing."""
    out = {}
    for name, rule in OVERVIEW_SCREENS.items():
        if "score" in rule:
            score = pd.to_numeric(frame.get(rule["score"], pd.Series(np.nan, index=frame.index)), errors="coerce")
            out[name] = (score >= rule["at_least"]).fillna(False)
        else:
            passed = pd.Series(False, index=frame.index)
            for column in rule["columns"]:
                if column in frame:
                    passed |= (frame[column] == True).fillna(False)  # noqa: E712 (NA must not match)
            out[name] = passed
    return pd.DataFrame(out).astype(bool).set_axis(frame["Symbol"].astype(str), axis=0).groupby(level=0).any()


def verdict_changes(now: pd.DataFrame, before: pd.DataFrame | None) -> pd.DataFrame:
    """Per screen in `now` (screen_verdicts output): On list, New and Gone (sorted symbol lists) against `before`.
    With no `before`, New and Gone are None."""
    rows = []
    for screen in now.columns:
        current = set(now.index[now[screen]])
        if before is None or screen not in before:
            rows.append({"Screen": screen, "On list": len(current), "New": None, "Gone": None})
            continue
        earlier = set(before.index[before[screen]])
        rows.append({"Screen": screen, "On list": len(current), "New": sorted(current - earlier), "Gone": sorted(earlier - current)})
    return pd.DataFrame(rows).set_index("Screen")


def top_names(frame: pd.DataFrame, verdicts: pd.DataFrame, screen: str, count: int = 3) -> list[str]:
    """The best `count` companies on a main screen's list, by TOP_NAME_ORDER."""
    on_list = frame[frame["Symbol"].astype(str).isin(verdicts.index[verdicts[screen]])].drop_duplicates("Symbol").copy()
    keys = [(column, ascending) for column, ascending in TOP_NAME_ORDER.get(screen, [("Market Cap (Cr)", False)]) if column in on_list]
    for column, _ in keys:
        on_list[column] = pd.to_numeric(on_list[column], errors="coerce")
    if keys:
        on_list = on_list.sort_values([c for c, _ in keys], ascending=[a for _, a in keys], na_position="last")
    return on_list["Symbol"].astype(str).head(count).tolist()


def screen_agreement(verdicts: pd.DataFrame, frame: pd.DataFrame, at_least: int = 2) -> pd.DataFrame:
    """Companies on at least `at_least` screens: the screen_verdicts columns plus Screens (how many) and Market Cap
    (Cr), most screens first, then largest."""
    count = verdicts.sum(axis=1)
    caps = frame.drop_duplicates("Symbol").set_index(frame.drop_duplicates("Symbol")["Symbol"].astype(str))["Market Cap (Cr)"]
    out = verdicts[count >= at_least].assign(Screens=count[count >= at_least])
    out["Market Cap (Cr)"] = pd.to_numeric(caps.reindex(out.index), errors="coerce")
    return out.sort_values(["Screens", "Market Cap (Cr)"], ascending=[False, False])


def baseline_snapshot(today: date | None = None, folder: str = SNAPSHOT_FOLDER) -> date | None:
    """The snapshot to compare today's lists with: the latest one saved before today (one saved today would show
    no changes), else None."""
    today = today or date.today()
    earlier = [d for d in list_snapshots(folder) if d < today]
    return earlier[-1] if earlier else None


# --------------------------------------------------------------------------
# Track Record by monthly cohort, priced from the Market data store
# --------------------------------------------------------------------------

MARKET_FLOOR_CR = 500.0  # the market each screen is compared with: every company at or above this market cap
JUDGE_AFTER_MONTHS = 12  # months of cohorts before a screen's record means much
LEAD_MARGIN_PP = 1.0  # a lead or lag smaller than this, in points, counts as level with the market


def monthly_cohorts(dates: list[date]) -> list[date]:
    """The first snapshot of each calendar month: the ones Track Record measures, however often snapshots are saved."""
    firsts: dict[tuple[int, int], date] = {}
    for day in sorted(dates):
        firsts.setdefault((day.year, day.month), day)
    return list(firsts.values())


def screen_available(frame: pd.DataFrame) -> dict[str, bool]:
    """Whether a snapshot holds verdicts for each OVERVIEW_SCREENS screen. An early snapshot can predate a screen;
    load_snapshot then fills its column with blanks, so a column needs at least one value to count."""
    def present(column):
        return column in frame and frame[column].notna().any()

    return {
        name: present(rule["score"]) if "score" in rule else any(present(c) for c in rule["columns"])
        for name, rule in OVERVIEW_SCREENS.items()
    }


def price_returns(closes: pd.DataFrame, start, end=None) -> pd.Series:
    """Per symbol, % change from its close on `start` (or the last trading day before) to its close on `end` (the
    latest by default). NaN for a symbol with no price at either end. `closes`: date x symbol (prices.close_panel)."""
    if closes.empty:
        return pd.Series(dtype=float)
    upto = closes[closes.index <= pd.Timestamp(end)] if end is not None else closes
    before = closes[closes.index <= pd.Timestamp(start)]
    if before.empty or upto.empty:
        return pd.Series(np.nan, index=closes.columns)
    first, last = before.ffill().iloc[-1], upto.ffill().iloc[-1]
    return ((last / first - 1) * 100).where((first > 0) & (last > 0))


def cohort_record(frame: pd.DataFrame, closes: pd.DataFrame, start: date, end=None, floor: float = MARKET_FLOOR_CR) -> pd.DataFrame:
    """One cohort: per OVERVIEW_SCREENS screen, Picks, Priced, Average (%), Median (%), Ahead (%) (share of priced picks
    that beat the market's average), Market (%) (equal-weighted average of every priced company at or above `floor`
    in that snapshot) and Lead (pp). A screen the snapshot predates has Picks NaN."""
    returns = price_returns(closes, start, end)
    caps = pd.to_numeric(frame.drop_duplicates("Symbol").set_index("Symbol")["Market Cap (Cr)"], errors="coerce")
    market = returns.reindex(caps.index[caps >= floor]).dropna()
    market_avg = market.mean() if len(market) else np.nan
    verdicts, available = screen_verdicts(frame), screen_available(frame)
    rows = []
    for screen in OVERVIEW_SCREENS:
        if not available[screen]:
            rows.append({"Screen": screen, "Picks": np.nan, "Priced": np.nan, "Average (%)": np.nan, "Median (%)": np.nan,
                         "Ahead (%)": np.nan, "Market (%)": market_avg, "Lead (pp)": np.nan})
            continue
        picked = returns.reindex(verdicts.index[verdicts[screen]])
        priced = picked.dropna()
        avg = priced.mean() if len(priced) else np.nan
        rows.append({
            "Screen": screen, "Picks": len(picked), "Priced": len(priced), "Average (%)": avg,
            "Median (%)": priced.median() if len(priced) else np.nan,
            "Ahead (%)": (priced > market_avg).mean() * 100 if len(priced) else np.nan,
            "Market (%)": market_avg, "Lead (pp)": avg - market_avg if pd.notna(avg) else np.nan,
        })
    return pd.DataFrame(rows).assign(Cohort=start)


def screen_scoreboard(per_cohort: pd.DataFrame) -> pd.DataFrame:
    """Per screen, over every cohort it was measured in: Cohorts, Lead (pp) (average of the cohorts' leads, each
    cohort counting once), Ahead (%) (average share of picks ahead), Picks (average per cohort) and Verdict
    ("Ahead", "Behind" or "Level", by LEAD_MARGIN_PP). Largest lead first; unmeasured screens last."""
    measured = per_cohort.dropna(subset=["Lead (pp)"])
    board = measured.groupby("Screen").agg(
        Cohorts=("Cohort", "nunique"), **{"Lead (pp)": ("Lead (pp)", "mean"), "Ahead (%)": ("Ahead (%)", "mean"),
                                          "Picks": ("Priced", "mean")})
    board = board.reindex(list(OVERVIEW_SCREENS)).rename_axis("Screen").reset_index()
    board["Verdict"] = [
        "—" if pd.isna(v) else "Ahead" if v >= LEAD_MARGIN_PP else "Behind" if v <= -LEAD_MARGIN_PP else "Level"
        for v in board["Lead (pp)"]
    ]
    return board.sort_values("Lead (pp)", ascending=False, na_position="last").reset_index(drop=True)


def track_record_headline(board: pd.DataFrame, cohorts: int) -> str:
    """One sentence: which screens lead and lag, and how much evidence there is."""
    ahead = board.loc[board["Verdict"] == "Ahead", "Screen"].tolist()
    behind = board.loc[board["Verdict"] == "Behind", "Screen"].tolist()
    join = lambda names: names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]  # noqa: E731
    parts = []
    if ahead:
        parts.append(f"{join(ahead)} {'is' if len(ahead) == 1 else 'are'} ahead of the market")
    if behind:
        parts.append(f"{join(behind)} {'is' if len(behind) == 1 else 'are'} behind")
    said = "; ".join(parts) if parts else "Every screen is level with the market"
    said = said[0].upper() + said[1:]
    if cohorts < JUDGE_AFTER_MONTHS:
        said += f". Too early to judge: {cohorts} of {JUDGE_AFTER_MONTHS} months"
    return said


def cohort_picks(frame: pd.DataFrame, closes: pd.DataFrame, start: date, screen: str, end=None) -> pd.DataFrame:
    """One screen's picks in one cohort, best first: Symbol, Basic Industry, Price then, Price now, Return (%).
    Picks with no price have NaN prices and return."""
    verdicts = screen_verdicts(frame)
    symbols = list(verdicts.index[verdicts[screen]])
    info = frame.drop_duplicates("Symbol").set_index(frame.drop_duplicates("Symbol")["Symbol"].astype(str))
    known = [s for s in symbols if s in closes.columns]
    window = closes[known] if known else pd.DataFrame(index=pd.DatetimeIndex([]))
    before = window[window.index <= pd.Timestamp(start)].ffill()
    upto = window[window.index <= pd.Timestamp(end)].ffill() if end is not None else window.ffill()
    then = before.iloc[-1] if len(before) else pd.Series(dtype=float)
    now = upto.iloc[-1] if len(upto) else pd.Series(dtype=float)
    out = pd.DataFrame({
        "Symbol": symbols,
        "Basic Industry": info.reindex(symbols)["Basic Industry"].to_numpy() if "Basic Industry" in info else None,
        "Price then": then.reindex(symbols).to_numpy(dtype=float),
        "Price now": now.reindex(symbols).to_numpy(dtype=float),
    })
    out["Return (%)"] = (out["Price now"] / out["Price then"] - 1) * 100
    return out.sort_values("Return (%)", ascending=False, na_position="last").reset_index(drop=True)


HORIZON_MONTHS = (1, 3, 6, 12)


def fixed_horizons(snapshots: dict, closes: pd.DataFrame, last_price_day, floor: float = MARKET_FLOOR_CR) -> pd.DataFrame:
    """Each screen's average lead over the market after exactly 1, 3, 6 and 12 months, over the cohorts old enough
    for that horizon. `snapshots`: cohort date -> snapshot frame. Columns Screen, then "1 month" ... "12 months" (lead,
    pp) and the cohorts behind each ("1 month cohorts", ...); only horizons with at least one cohort are included."""
    out = pd.DataFrame({"Screen": list(OVERVIEW_SCREENS)})
    for months in HORIZON_MONTHS:
        label = f"{months} month" + ("s" if months > 1 else "")
        ready = [d for d in snapshots if pd.Timestamp(d) + pd.DateOffset(months=months) <= pd.Timestamp(last_price_day)]
        if not ready:
            continue
        per = pd.concat([cohort_record(snapshots[d], closes, d, pd.Timestamp(d) + pd.DateOffset(months=months), floor) for d in ready])
        lead = per.dropna(subset=["Lead (pp)"]).groupby("Screen")["Lead (pp)"].agg(["mean", "count"])
        out[label] = out["Screen"].map(lead["mean"])
        out[f"{label} cohorts"] = out["Screen"].map(lead["count"]).fillna(0).astype(int)
    return out
