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
    MAGIC_FORMULA_DEFAULT_MIN_MARKET_CAP,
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

HORIZONS = {"1 month": 1, "3 months": 3, "6 months": 6, "12 months": 12}
LIVE_HORIZON = "To today (live)"
HORIZON_TOLERANCE_DAYS = 10

# Benchmark universe for a list with no market-cap floor of its own.
DEFAULT_BENCHMARK_FLOOR = 500.0
# (overrides section, key, default used by compute_universe_screens) for every
# list that has its own market-cap floor.
FLOOR_SOURCES = {
    "vijay_malik": ("vijay_malik", "market_cap", 500.0),
    "net_net": ("net_net", "min_mcap", 0.0),
    "magic_formula": ("magic_formula", "min_market_cap", MAGIC_FORMULA_DEFAULT_MIN_MARKET_CAP),
    "relative_valuation": ("relative_valuation", "min_market_cap", 0.0),
    "underestimated": ("underestimated", "mcap_floor", 500.0),
}
_LABEL_FLOOR = {
    "Vijay Malik": "vijay_malik",
    "Net-Net – Full Current Assets": "net_net",
    "Net-Net – Cash+Inv+Rec": "net_net",
    "Magic Formula – Plain WC": "magic_formula",
    "Magic Formula – Ex Cash": "magic_formula",
    "Relative Valuation (P/E)": "relative_valuation",
    "Underestimated": "underestimated",
}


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


# --------------------------------------------------------------------------
# Lists to measure
# --------------------------------------------------------------------------

def build_list_definitions(moats_n: int = 6, vmp_n: int = 8, magic_n: int = 10, ue_n: int = 10) -> list[dict]:
    """Every list the Track Record page measures. Each is a dict with a
    display `name`, a `kind`, its parameters and `floor` (a FLOOR_SOURCES key
    or None)."""
    lists = [{"name": label, "kind": "screen", "column": label, "floor": _LABEL_FLOOR.get(label)} for label in SCREEN_COLUMNS]
    lists.append({"name": f"Moats Score ≥ {moats_n}", "kind": "score", "column": "Moats Score", "n": moats_n, "floor": None})
    lists.append({
        "name": f"Vijay Malik Pro Score ≥ {vmp_n}", "kind": "score", "column": "Vijay Malik Pro Score", "n": vmp_n,
        "floor": None,
    })
    for name in MAGIC_LISTS:
        lists.append({
            "name": f"Magic Formula {name} – top {magic_n}", "kind": "rank", "column": f"Magic Rank – {name}",
            "n": magic_n, "floor": "magic_formula",
        })
    for track in ["Non-financial", "Financial"]:
        lists.append({"name": f"Underestimated {track} – all survivors", "kind": "underestimated", "track": track,
                      "n": None, "floor": "underestimated"})
        lists.append({"name": f"Underestimated {track} – top {ue_n}", "kind": "underestimated", "track": track,
                      "n": ue_n, "floor": "underestimated"})
    return lists


def list_mask(frame: pd.DataFrame, list_def: dict) -> pd.Series:
    """Which rows of a snapshot frame are on this list (plain bool Series)."""
    kind = list_def["kind"]
    if kind == "screen":
        return (frame[list_def["column"]] == True).fillna(False).astype(bool)  # noqa: E712
    if kind == "score":
        return (pd.to_numeric(frame[list_def["column"]], errors="coerce") >= list_def["n"]).fillna(False)
    if kind == "rank":
        return (pd.to_numeric(frame[list_def["column"]], errors="coerce") <= list_def["n"]).fillna(False)
    if kind == "underestimated":
        rank = pd.to_numeric(frame["Underestimated Rank"], errors="coerce")
        on_track = frame["Underestimated Track"] == list_def["track"]
        mask = rank.notna() & on_track
        if list_def.get("n") is not None:
            mask &= rank <= list_def["n"]
        return mask.fillna(False)
    raise ValueError(f"Unknown list kind: {kind}")


def list_market_cap_floor(list_def: dict, meta: dict) -> float:
    """The market-cap floor this list's benchmark must respect, read from the
    snapshot's own saved overrides. A list without a floor (or with the floor
    switched off, i.e. 0) is benchmarked against companies >= 500 Cr."""
    source = list_def.get("floor")
    if source is None:
        return DEFAULT_BENCHMARK_FLOOR
    section, key, default = FLOOR_SOURCES[source]
    value = (meta.get("overrides") or {}).get(section, {}).get(key, default)
    try:
        value = float(value)
    except (TypeError, ValueError):
        return DEFAULT_BENCHMARK_FLOOR
    return value if value > 0 else DEFAULT_BENCHMARK_FLOOR


# --------------------------------------------------------------------------
# Returns
# --------------------------------------------------------------------------

def find_horizon_snapshot(
    start: date, available: list[date], months: int, tolerance_days: int = HORIZON_TOLERANCE_DAYS
) -> date | None:
    """First snapshot after `start` within ±tolerance_days of start + months,
    or None (the cell is then blank, never estimated)."""
    target = (pd.Timestamp(start) + pd.DateOffset(months=months)).date()
    for candidate in sorted(available):
        if candidate > start and abs((candidate - target).days) <= tolerance_days:
            return candidate
    return None


def pick_returns(start_frame: pd.DataFrame, end_frame: pd.DataFrame, mask: pd.Series) -> pd.DataFrame:
    """Per-pick market-cap return from start to end. A pick needs a positive
    market cap at the start to be measured at all; a pick with no market cap
    at the end (delisted, merged, renamed, dropped) is flagged `Missing at
    end` with a NaN return — never treated as -100% or 0%."""
    picks = start_frame.loc[mask, ["Symbol", "Basic Industry", "Market Cap (Cr)"]].copy()
    picks = picks.rename(columns={"Market Cap (Cr)": "Market Cap at A (Cr)"})
    picks["Market Cap at A (Cr)"] = pd.to_numeric(picks["Market Cap at A (Cr)"], errors="coerce")
    picks = picks[picks["Market Cap at A (Cr)"] > 0]

    end_mcap = (
        end_frame.drop_duplicates(subset="Symbol", keep="first")
        .set_index("Symbol")["Market Cap (Cr)"]
        .pipe(pd.to_numeric, errors="coerce")
    )
    picks["Market Cap at B (Cr)"] = picks["Symbol"].map(end_mcap)
    picks.loc[~(picks["Market Cap at B (Cr)"] > 0), "Market Cap at B (Cr)"] = np.nan
    picks["Missing at end"] = picks["Market Cap at B (Cr)"].isna()
    picks["Return (%)"] = (picks["Market Cap at B (Cr)"] / picks["Market Cap at A (Cr)"] - 1) * 100
    return picks.reset_index(drop=True)


def measure_list(
    start_frame: pd.DataFrame, end_frame: pd.DataFrame, list_def: dict, meta: dict
) -> tuple[dict, pd.DataFrame]:
    """One list, one start snapshot, one end point -> (stats, picks)."""
    picks = pick_returns(start_frame, end_frame, list_mask(start_frame, list_def))
    floor = list_market_cap_floor(list_def, meta)
    start_mcap = pd.to_numeric(start_frame["Market Cap (Cr)"], errors="coerce")
    bench = pick_returns(start_frame, end_frame, (start_mcap >= floor).fillna(False))

    measured = picks["Return (%)"].dropna()
    bench_measured = bench["Return (%)"].dropna()
    avg = measured.mean() if len(measured) else np.nan
    bench_avg = bench_measured.mean() if len(bench_measured) else np.nan
    stats = {
        "Picks": int(len(picks)),
        "Measured": int(len(measured)),
        "Missing at end": int(picks["Missing at end"].sum()),
        "Average Return (%)": avg,
        "Median Return (%)": measured.median() if len(measured) else np.nan,
        "Hits": int((measured > 0).sum()),
        "Benchmark Return (%)": bench_avg,
        "Benchmark Companies": int(len(bench_measured)),
        "Benchmark Floor (Cr)": floor,
        "Excess Return (pp)": avg - bench_avg if pd.notna(avg) and pd.notna(bench_avg) else np.nan,
    }
    return stats, picks


def resolve_end_point(
    start: date, available: list[date], horizon: str
) -> date | str | None:
    """The end point for one start snapshot: a later snapshot date, the
    string "live", or None if no snapshot matches the horizon."""
    if horizon == LIVE_HORIZON:
        return "live"
    return find_horizon_snapshot(start, available, HORIZONS[horizon])


def track_record(
    snapshots: dict[date, tuple[pd.DataFrame, dict]],
    list_defs: list[dict],
    horizon: str,
    live_frame: pd.DataFrame | None = None,
    start_dates: list[date] | None = None,
) -> tuple[pd.DataFrame, dict[str, pd.Series]]:
    """One row per (list, start snapshot) that has an end point, plus every
    measured pick's return pooled per list (for the summary's median).
    `snapshots` holds every saved snapshot (horizon matching may look past
    the chosen start range); `start_dates` limits which are start points."""
    available = sorted(snapshots)
    starts = sorted(start_dates) if start_dates is not None else available
    rows = []
    pooled: dict[str, list[pd.Series]] = {}
    for start in starts:
        start_frame, meta = snapshots[start]
        end = resolve_end_point(start, available, horizon)
        if end is None:
            continue
        if end == "live":
            if live_frame is None:
                continue
            end_frame, end_label = live_frame, "today (live)"
        else:
            end_frame, end_label = snapshots[end][0], end.isoformat()
        for list_def in list_defs:
            stats, picks = measure_list(start_frame, end_frame, list_def, meta)
            rows.append({"List": list_def["name"], "Snapshot": start.isoformat(), "End": end_label, **stats})
            pooled.setdefault(list_def["name"], []).append(picks["Return (%)"])
    pooled_returns = {name: pd.concat(parts, ignore_index=True) for name, parts in pooled.items()}
    return pd.DataFrame(rows), pooled_returns


SUMMARY_COLUMNS = [
    "List", "Snapshots", "Avg Picks", "Average Return (%)", "Median Return (%)", "Hit Rate (%)",
    "Benchmark Return (%)", "Excess Return (pp)", "Missing at End (%)",
]


def summarize_track_record(per_snapshot: pd.DataFrame, pick_returns_by_list: dict[str, pd.Series] | None = None) -> pd.DataFrame:
    """One row per list. Average / benchmark / excess are the mean of each
    snapshot's equal-weighted figure (as if the list were bought fresh at
    every snapshot); median and hit rate pool every measured pick across
    snapshots (pass `pick_returns_by_list`, else they're computed from the
    per-snapshot medians/hits). Sorted by excess return, best first."""
    if per_snapshot.empty:
        return pd.DataFrame(columns=SUMMARY_COLUMNS)
    rows = []
    for name, group in per_snapshot.groupby("List", sort=False):
        with_picks = group[group["Measured"] > 0]
        measured_total = int(group["Measured"].sum())
        picks_total = int(group["Picks"].sum())
        if pick_returns_by_list is not None and name in pick_returns_by_list:
            pooled = pick_returns_by_list[name].dropna()
            median = pooled.median() if len(pooled) else np.nan
        else:
            median = with_picks["Median Return (%)"].median() if len(with_picks) else np.nan
        rows.append({
            "List": name,
            "Snapshots": int(len(with_picks)),
            "Avg Picks": group["Picks"].mean(),
            "Average Return (%)": with_picks["Average Return (%)"].mean() if len(with_picks) else np.nan,
            "Median Return (%)": median,
            "Hit Rate (%)": group["Hits"].sum() / measured_total * 100 if measured_total else np.nan,
            "Benchmark Return (%)": with_picks["Benchmark Return (%)"].mean() if len(with_picks) else np.nan,
            "Excess Return (pp)": with_picks["Excess Return (pp)"].mean() if len(with_picks) else np.nan,
            "Missing at End (%)": group["Missing at end"].sum() / picks_total * 100 if picks_total else np.nan,
        })
    summary = pd.DataFrame(rows, columns=SUMMARY_COLUMNS)
    return summary.sort_values("Excess Return (pp)", ascending=False, na_position="last").reset_index(drop=True)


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
MAIN_SCREENS = ["Magic Formula", "Vijay Malik", "CCP", "Underestimated"]
# How each main screen's best names are picked: (column, ascending) pairs, applied in order.
TOP_NAME_ORDER = {
    "Magic Formula": [("Magic Rank – Plain WC", True), ("Magic Rank – Ex Cash", True)],
    "Vijay Malik": [("Vijay Malik Pro Score", False), ("Market Cap (Cr)", False)],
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
