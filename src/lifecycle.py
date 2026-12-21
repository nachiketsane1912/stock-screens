"""Industry life-cycle method v2 (Spec 5), the industry map (Spec 6) and the
life-cycle timeline helpers (Spec 7). No Streamlit calls: the Industries page
caches `lifecycle_panel` itself.

Everything reads the once-a-year universe cache (`Rev/ROCE/ROE/OPM Y1..Y10 (%)`,
`Capex/Dep Y1..Y10 (Cr)`). Y1 is the latest completed fiscal year; real
fiscal-year labels come from data_loader.annual_period_labels(sheets) and are
passed in as `period_labels` (most recent first), so FY21 is found by label,
never by position.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from data_loader import (
    LIFECYCLE_LEVELS,
    LIFECYCLE_PHASES,
    group_parent_sector,
    industry_revenue_concentration_trend,
    is_financial_group,
    spread_axis_domain,
)
from industry_config import CYCLICAL_BASIC_INDUSTRY_OVERRIDES, CYCLICAL_INDUSTRIES

YEARS = 10
COVID_YEAR = "FY21"
CYCLICAL_WINDOW = 5
DEFAULT_LIFECYCLE_SETTINGS = {
    "ref": 10.0,             # reference growth, % a year (India's long-run nominal GDP)
    "window": 3,             # growth window in years (3 or 5)
    "emergent_margin": 10.0,  # pp above ref needed for Emergent
    "qualifier_pp": 5.0,     # change in window growth that counts as speeding up / slowing
}
EMERGENT_MAX_REVENUE_SHARE = 1.0  # % of universe revenue
DOMINANCE_SHARE = 50.0  # % of group revenue held by one company
FLAT_PP = 1.0  # a change smaller than this counts as "flat" in the evidence signals
BIG_MOVER_GROWTH_PP = 8.0
BIG_MOVER_RETURN_PP = 4.0
PHASE_SORT = {phase: i for i, phase in enumerate(LIFECYCLE_PHASES)}


def lifecycle_settings(settings: dict | None = None) -> dict:
    return {**DEFAULT_LIFECYCLE_SETTINGS, **(settings or {})}


# --- building blocks --------------------------------------------------------------

def year_labels(period_labels: list[str] | None = None, years: int = YEARS) -> list[str]:
    """Labels for Y1..Y{years} (index 0 = Y1), padded with "Y{i}" if missing."""
    labels = list(period_labels or [])[:years]
    return labels + [f"Y{i}" for i in range(len(labels) + 1, years + 1)]


def _column(universe: pd.DataFrame, name: str) -> pd.Series:
    if name not in universe.columns:
        return pd.Series(np.nan, index=universe.index, dtype="float64")
    return pd.to_numeric(universe[name], errors="coerce")


def _year_frame(universe: pd.DataFrame, row: str, unit: str) -> pd.DataFrame:
    """Columns 1..YEARS = `"{row} Y{y} ({unit})"`."""
    return pd.DataFrame({y: _column(universe, f"{row} Y{y} ({unit})") for y in range(1, YEARS + 1)})


def lfl_growth(rev: pd.DataFrame, groups: pd.Series, end: int, length: int, min_companies: int) -> pd.Series:
    """Like-for-like revenue growth per group, % a year, from Y{end+length}
    (earlier) to Y{end}: summed over only the companies with revenue > 0 in
    both years, then annualised. NaN for a group with fewer than
    `min_companies` such companies, or when the start year is beyond the data."""
    if length <= 0 or end + length > YEARS:
        return pd.Series(np.nan, index=pd.Index(sorted(groups.dropna().unique())), dtype="float64")
    later, earlier = rev[end], rev[end + length]
    both = (later > 0) & (earlier > 0)
    sum_later = later.where(both).groupby(groups).sum()
    sum_earlier = earlier.where(both).groupby(groups).sum()
    count = both.groupby(groups).sum()
    growth = ((sum_later / sum_earlier) ** (1.0 / length) - 1) * 100
    return growth.where(count >= min_companies).astype("float64")


def then_window(window: int) -> tuple[int, int]:
    """(end, length) of the comparison window "one window earlier": it ends at
    Y{1+window}; it has the same length when the data reaches back far enough,
    otherwise the longest length that fits (a 5-year window ending at Y6 would
    need Y11, so it shortens to 4 years with 10 years of data)."""
    end = 1 + window
    return end, max(0, min(window, YEARS - end))


def window_text(labels: list[str], end: int, length: int) -> str:
    if length <= 0 or end + length > YEARS:
        return ""
    return f"{labels[end + length - 1]}–{labels[end - 1]}"


def window_has_covid(labels: list[str], end: int, length: int) -> bool:
    """A window "includes FY21" when FY21 is either of its end points."""
    if length <= 0 or end + length > YEARS:
        return False
    return COVID_YEAR in (labels[end - 1], labels[end + length - 1])


# --- cyclical industries --------------------------------------------------------------

def _basic_industry_cyclical(universe, cyclical_industries, overrides) -> pd.Series:
    pairs = universe[["Basic Industry", "Industry"]].dropna()
    counts = pairs.groupby(["Basic Industry", "Industry"]).size().reset_index(name="n")
    counts = counts.sort_values(["Basic Industry", "n", "Industry"], ascending=[True, False, True])
    parent = counts.drop_duplicates("Basic Industry").set_index("Basic Industry")["Industry"]
    flags = parent.isin(cyclical_industries)
    for name, forced in overrides.items():
        flags[name] = bool(forced)
    flags.index.name = None
    return flags.astype(bool)


def cyclical_groups(
    universe: pd.DataFrame,
    group_col: str,
    cyclical_industries: set | None = None,
    overrides: dict | None = None,
) -> pd.Series:
    """group -> True if it's treated as cyclical (a curated list, not a rule).
    Industry: on CYCLICAL_INDUSTRIES. Basic Industry: its most common Industry
    is on the list, unless CYCLICAL_BASIC_INDUSTRY_OVERRIDES forces it.
    Sector / Macro-economic Sector: more than half of the group's latest
    revenue comes from companies in cyclical Basic Industries."""
    cyclical_industries = CYCLICAL_INDUSTRIES if cyclical_industries is None else cyclical_industries
    overrides = CYCLICAL_BASIC_INDUSTRY_OVERRIDES if overrides is None else overrides
    groups = pd.Index(sorted(universe[group_col].dropna().unique()))
    if group_col == "Industry":
        return pd.Series(groups.isin(cyclical_industries), index=groups, dtype=bool)
    basic = _basic_industry_cyclical(universe, cyclical_industries, overrides)
    if group_col == "Basic Industry":
        return basic.reindex(groups).fillna(False).astype(bool)
    company_cyclical = universe["Basic Industry"].map(basic)
    company_cyclical = company_cyclical.fillna(universe["Industry"].isin(cyclical_industries)).astype(bool)
    rev = _column(universe, "Rev Y1 (Cr)")
    rev = rev.where(rev > 0)
    share = rev.where(company_cyclical).groupby(universe[group_col]).sum() / rev.groupby(universe[group_col]).sum()
    return (share > 0.5).reindex(groups).fillna(False).astype(bool)


# --- the panel ------------------------------------------------------------------------

PANEL_COLUMNS = [
    "Industry", "Year", "Year Index", "Window Growth (%)", "Window (y)", "Window Years", "Phase",
    "Qualifier", "Cyclical", "Financial", "COVID Window", "Median Return (%)", "Revenue Share (%)",
]


def classify_phase(growth, median_return, universe_return, revenue_share, ref, emergent_margin):
    """Spec 5 phase rule for one group-year. NaN comparisons count as False,
    so a missing return or revenue share can never make a group Emergent."""
    if growth is None or pd.isna(growth):
        return None
    if growth < 0:
        return "Decline"
    if growth < ref:
        return "Mature"
    if (
        growth >= ref + emergent_margin
        and pd.notna(median_return) and pd.notna(universe_return) and median_return < universe_return
        and pd.notna(revenue_share) and revenue_share < EMERGENT_MAX_REVENUE_SHARE
    ):
        return "Emergent"
    return "Growth"


def qualifier(now, earlier, threshold) -> str | None:
    if now is None or earlier is None or pd.isna(now) or pd.isna(earlier):
        return None
    if now - earlier >= threshold:
        return "speeding up"
    if earlier - now >= threshold:
        return "slowing"
    return None


def phase_label(phase, qualifier_text=None, cyclical=False) -> str:
    """e.g. "Cyclical · Mature, slowing"."""
    if phase is None or (not isinstance(phase, str) and pd.isna(phase)):
        return "Not enough data"
    text = phase + (f", {qualifier_text}" if isinstance(qualifier_text, str) and qualifier_text else "")
    return f"Cyclical · {text}" if cyclical else text


def lifecycle_panel(
    universe: pd.DataFrame,
    group_col: str,
    settings: dict | None = None,
    min_companies: int = 5,
    period_labels: list[str] | None = None,
    cyclical: pd.Series | None = None,
) -> pd.DataFrame:
    """One row per group x fiscal year (Y1..Y10), all groups in one pass.

    Window Growth (%) = like-for-like growth over the group's window ending
    that year (Spec 5: the `window` setting, or 5 years for cyclical groups);
    Phase from classify_phase; Qualifier compares that growth with the window
    growth three years earlier; Median Return is median ROCE (ROE for a
    financial group); Revenue Share is the group's share of that year's
    universe revenue. Years whose window starts before the data have no
    growth and no phase."""
    s = lifecycle_settings(settings)
    labels = year_labels(period_labels)
    groups = universe[group_col]
    all_groups = sorted(groups.dropna().unique())
    if not all_groups:
        return pd.DataFrame(columns=PANEL_COLUMNS)
    financial = is_financial_group(universe, group_col).reindex(all_groups).fillna(False).astype(bool)
    if cyclical is None:
        cyclical = cyclical_groups(universe, group_col)
    cyclical = cyclical.reindex(all_groups).fillna(False).astype(bool)
    windows = pd.Series(
        [CYCLICAL_WINDOW if cyclical[g] else int(s["window"]) for g in all_groups], index=all_groups
    )

    rev = _year_frame(universe, "Rev", "Cr")
    roce = _year_frame(universe, "ROCE", "%")
    roe = _year_frame(universe, "ROE", "%")
    positive_rev = rev.where(rev > 0)

    growth = {}  # (window, y) -> Series by group
    for w in sorted(set(windows)):
        for y in range(1, YEARS + 1):
            growth[(w, y)] = lfl_growth(rev, groups, y, w, min_companies).reindex(all_groups)

    rows = []
    for y in range(1, YEARS + 1):
        med_roce = roce[y].groupby(groups).median().reindex(all_groups)
        med_roe = roe[y].groupby(groups).median().reindex(all_groups)
        uni_roce, uni_roe = roce[y].median(), roe[y].median()
        group_rev = positive_rev[y].groupby(groups).sum().reindex(all_groups)
        total_rev = positive_rev[y].sum()
        share = group_rev / total_rev * 100 if total_rev else pd.Series(np.nan, index=all_groups)
        for g in all_groups:
            w = int(windows[g])
            g_now = growth[(w, y)][g]
            g_earlier = growth[(w, y + 3)][g] if y + 3 <= YEARS else np.nan
            ret = med_roe[g] if financial[g] else med_roce[g]
            uni_ret = uni_roe if financial[g] else uni_roce
            phase = classify_phase(g_now, ret, uni_ret, share[g], s["ref"], s["emergent_margin"])
            rows.append({
                "Industry": g,
                "Year": labels[y - 1],
                "Year Index": y,
                "Window Growth (%)": g_now,
                "Window (y)": w,
                "Window Years": window_text(labels, y, w),
                "Phase": phase,
                "Qualifier": qualifier(g_now, g_earlier, s["qualifier_pp"]) if phase else None,
                "Cyclical": bool(cyclical[g]),
                "Financial": bool(financial[g]),
                "COVID Window": window_has_covid(labels, y, w),
                "Median Return (%)": ret,
                "Revenue Share (%)": share[g],
            })
    return pd.DataFrame(rows, columns=PANEL_COLUMNS)


# --- group facts -----------------------------------------------------------------------

def growth_volatility(
    universe: pd.DataFrame, group_col: str, min_companies: int = 5, period_labels: list[str] | None = None
) -> pd.Series:
    """Standard deviation (pp) of each group's 1-year like-for-like growth over
    the last 9 year-pairs, leaving out the FY20->FY21 pair (COVID). Evidence
    only: it never changes a phase."""
    labels = year_labels(period_labels)
    groups = universe[group_col]
    rev = _year_frame(universe, "Rev", "Cr")
    pairs = {}
    for y in range(1, YEARS):
        if labels[y - 1] == COVID_YEAR:
            continue
        pairs[y] = lfl_growth(rev, groups, y, 1, min_companies)
    if not pairs:
        return pd.Series(dtype="float64")
    return pd.DataFrame(pairs).std(axis=1)


def top_company_share(universe: pd.DataFrame, group_col: str) -> pd.DataFrame:
    """Largest single company's share of each group's latest revenue."""
    rev = _column(universe, "Rev Y1 (Cr)")
    frame = pd.DataFrame({"Group": universe[group_col], "Symbol": universe["Symbol"], "Rev": rev.where(rev > 0)})
    frame = frame.dropna(subset=["Group", "Rev"])
    if frame.empty:
        return pd.DataFrame(columns=["Top Company", "Top Company Share (%)"])
    totals = frame.groupby("Group")["Rev"].sum()
    top = frame.loc[frame.groupby("Group")["Rev"].idxmax()].set_index("Group")
    result = pd.DataFrame({
        "Top Company": top["Symbol"],
        "Top Company Share (%)": top["Rev"] / totals.reindex(top.index) * 100,
    })
    result.index.name = None
    return result


def dominance_text(share, symbol) -> str:
    if share is None or pd.isna(share) or share <= DOMINANCE_SHARE:
        return ""
    return f"One company makes {share:.0f}% of revenue, so this mostly reflects {symbol}"


def run_years(phases_newest_first: list) -> int:
    """Consecutive years (newest backwards) in the current phase. A blank year
    ends the run; a blank current year gives 0."""
    if not phases_newest_first:
        return 0
    current = phases_newest_first[0]
    if current is None or (not isinstance(current, str) and pd.isna(current)):
        return 0
    count = 0
    for phase in phases_newest_first:
        if phase != current:
            break
        count += 1
    return count


FACTS_COLUMNS = [
    "Industry", "Phase", "Qualifier", "Phase Label", "Cyclical", "Financial", "Window (y)",
    "Window Growth (%)", "Window Years", "COVID Window", "Run Years", "Growth Volatility (pp)",
    "Top Company", "Top Company Share (%)", "Dominance",
]


def lifecycle_group_facts(
    universe: pd.DataFrame,
    group_col: str,
    settings: dict | None = None,
    min_companies: int = 5,
    period_labels: list[str] | None = None,
    panel: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """One row per group: current (latest-year) phase and qualifier, cyclical
    flag, window growth, how long it has been in that phase, growth
    volatility and the dominance flag. Pass `panel` to reuse a computed one."""
    if panel is None:
        panel = lifecycle_panel(universe, group_col, settings, min_companies, period_labels)
    if panel.empty:
        return pd.DataFrame(columns=FACTS_COLUMNS)
    latest = panel[panel["Year Index"] == 1].set_index("Industry")
    ordered = panel.sort_values(["Industry", "Year Index"])
    runs = ordered.groupby("Industry")["Phase"].apply(lambda s: run_years(list(s)))
    volatility = growth_volatility(universe, group_col, min_companies, period_labels)
    top = top_company_share(universe, group_col)

    facts = pd.DataFrame(index=latest.index)
    facts["Phase"] = latest["Phase"]
    facts["Qualifier"] = latest["Qualifier"]
    facts["Cyclical"] = latest["Cyclical"]
    facts["Financial"] = latest["Financial"]
    facts["Phase Label"] = [
        phase_label(p, q, c) for p, q, c in zip(latest["Phase"], latest["Qualifier"], latest["Cyclical"])
    ]
    facts["Window (y)"] = latest["Window (y)"]
    facts["Window Growth (%)"] = latest["Window Growth (%)"]
    facts["Window Years"] = latest["Window Years"]
    facts["COVID Window"] = latest["COVID Window"]
    facts["Run Years"] = runs.reindex(facts.index).fillna(0).astype(int)
    facts["Growth Volatility (pp)"] = volatility.reindex(facts.index)
    facts["Top Company"] = top["Top Company"].reindex(facts.index)
    facts["Top Company Share (%)"] = top["Top Company Share (%)"].reindex(facts.index)
    facts["Dominance"] = [
        dominance_text(share, sym) for share, sym in zip(facts["Top Company Share (%)"], facts["Top Company"])
    ]
    facts.index.name = "Industry"
    return facts.reset_index()[FACTS_COLUMNS]


# --- deep dive ---------------------------------------------------------------------------

def lfl_revenue_index(
    universe: pd.DataFrame,
    group_col: str,
    group_value: str,
    period_labels: list[str] | None = None,
    min_companies: int = 1,
) -> pd.Series:
    """Chained like-for-like revenue index for one group, oldest year first:
    100 at the first year with a measurable following year, then multiplied
    each year by that year's 1-year like-for-like growth, so companies joining
    or leaving the data never show up as growth. A year whose growth can't be
    measured is left blank and the chain carries on from the last value."""
    labels = year_labels(period_labels)
    subset = universe[universe[group_col] == group_value]
    groups = subset[group_col]
    rev = _year_frame(subset, "Rev", "Cr")
    values = {}
    value = None
    for y in range(YEARS - 1, 0, -1):  # pairs (Y{y+1} -> Y{y}), oldest first
        g = lfl_growth(rev, groups, y, 1, min_companies).get(group_value, np.nan)
        if value is None:
            if pd.isna(g):
                values[labels[y]] = np.nan
                continue
            value = 100.0
            values[labels[y]] = value
        if pd.isna(g):
            values[labels[y - 1]] = np.nan
            continue
        value = value * (1 + g / 100)
        values[labels[y - 1]] = value
    if labels[YEARS - 1] not in values:
        values[labels[YEARS - 1]] = np.nan
    ordered = [labels[i] for i in range(YEARS - 1, -1, -1)]
    return pd.Series(values).reindex(ordered).round(1)


def industry_lifecycle_trend(
    universe: pd.DataFrame,
    group_col: str,
    group_value: str,
    settings: dict | None = None,
    min_companies: int = 5,
    period_labels: list[str] | None = None,
    panel: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """One group's life cycle, oldest year first: the chained LFL revenue
    index, window growth, phase, qualifier and COVID flag. Reads the group's
    rows from `panel` (computed if not given)."""
    if panel is None:
        panel = lifecycle_panel(universe, group_col, settings, min_companies, period_labels)
    rows = panel[panel["Industry"] == group_value].sort_values("Year Index", ascending=False).set_index("Year")
    frame = pd.DataFrame({
        "LFL Revenue Index": lfl_revenue_index(universe, group_col, group_value, period_labels),
    })
    for col in ["Window Growth (%)", "Phase", "Qualifier", "COVID Window"]:
        frame[col] = rows[col].reindex(frame.index) if not rows.empty else None
    frame["Window Growth (%)"] = pd.to_numeric(frame["Window Growth (%)"], errors="coerce").round(2)
    frame["Phase"] = frame["Phase"].astype(object).where(frame["Phase"].notna(), None)
    return frame


def industry_lifecycle_points(lifecycle_frame: pd.DataFrame) -> dict[str, str | None]:
    """First chronological year of each named transition in
    `lifecycle_frame["Phase"]`: Emergent->Growth "Annealing", Growth->Mature
    "Shakeout", Mature->Decline "Disruption". None if not seen in the window."""
    transition_names = {
        ("Emergent", "Growth"): "Annealing",
        ("Growth", "Mature"): "Shakeout",
        ("Mature", "Decline"): "Disruption",
    }
    points: dict[str, str | None] = {"Annealing": None, "Shakeout": None, "Disruption": None}
    prev_phase = None
    for year, phase in lifecycle_frame["Phase"].items():
        if phase is None or (not isinstance(phase, str) and pd.isna(phase)):
            continue
        if prev_phase is not None:
            name = transition_names.get((prev_phase, phase))
            if name is not None and points[name] is None:
                points[name] = year
        prev_phase = phase
    return points


EVIDENCE_COLUMNS = ["Signal", "Then", "Now", "Direction", "Reading", "Maturing"]


def _arrow(then, now) -> str:
    if pd.isna(then) or pd.isna(now):
        return "—"
    if abs(now - then) < FLAT_PP * 0.5:
        return "→"
    return "↗" if now > then else "↘"


def lifecycle_evidence(
    universe: pd.DataFrame,
    group_col: str,
    group_value: str,
    settings: dict | None = None,
    min_companies: int = 5,
    period_labels: list[str] | None = None,
    cyclical: bool = False,
    financial: bool = False,
) -> pd.DataFrame:
    """Five maturity signals for the deep dive, latest year vs one window
    earlier (Spec 5 section 7). Evidence only: never folded into the phase.
    `Maturing` is True/False, or None when a side is missing."""
    s = lifecycle_settings(settings)
    w = CYCLICAL_WINDOW if cyclical else int(s["window"])
    then_end, then_len = then_window(w)
    subset = universe[universe[group_col] == group_value]
    groups = subset[group_col]
    rev = _year_frame(subset, "Rev", "Cr")

    def one(series: pd.Series):
        return series.get(group_value, np.nan) if len(series) else np.nan

    g_now = one(lfl_growth(rev, groups, 1, w, min_companies))
    g_then = one(lfl_growth(rev, groups, then_end, then_len, min_companies))
    rows = []

    gap_now, gap_then = g_now - s["ref"], g_then - s["ref"]
    falling = None if pd.isna(gap_now) or pd.isna(gap_then) else gap_now < gap_then - FLAT_PP * 0.5
    rows.append({
        "Signal": "Growth vs economy",
        "Then": gap_then, "Now": gap_now, "Unit": "pp",
        "Reading": {True: "growing less ahead of the economy than before", False: "keeping pace or pulling ahead",
                    None: "not enough data"}[falling],
        "Maturing": falling,
    })

    opm = _year_frame(subset, "OPM", "%")
    opm_now, opm_then = opm[1].median(), opm[then_end].median() if then_end <= YEARS else np.nan
    earlier_end = 1 + 2 * w
    opm_earlier = opm[earlier_end].median() if earlier_end <= YEARS else np.nan
    if pd.isna(opm_now) or pd.isna(opm_then):
        margins = None
    else:
        flat_or_falling = opm_now - opm_then <= FLAT_PP
        rose_before = True if pd.isna(opm_earlier) else opm_then - opm_earlier > 0
        margins = bool(flat_or_falling and rose_before)
    rows.append({
        "Signal": "Margins (median OPM)", "Then": opm_then, "Now": opm_now, "Unit": "%",
        "Reading": {True: "margins have stopped rising", False: "margins still rising (or recovering)",
                    None: "not enough data"}[margins],
        "Maturing": margins,
    })

    capex, dep = _year_frame(subset, "Capex", "Cr"), _year_frame(subset, "Dep", "Cr")

    def reinvestment(y):
        if y > YEARS:
            return np.nan
        both = capex[y].notna() & dep[y].notna()
        dep_sum = dep[y].where(both).sum()
        return capex[y].where(both).sum() / dep_sum if dep_sum > 0 else np.nan

    re_now, re_then = reinvestment(1), reinvestment(then_end)
    re_falling = None if pd.isna(re_now) or pd.isna(re_then) else bool(re_now < re_then)
    rows.append({
        "Signal": "Reinvestment (Capex / Dep)", "Then": re_then, "Now": re_now, "Unit": "x",
        "Reading": {True: "spending less above maintenance than before", False: "still expanding capacity",
                    None: "not enough data"}[re_falling],
        "Maturing": re_falling,
    })

    measure = "ROE" if financial else "ROCE"
    ret = _year_frame(subset, measure, "%")
    ret_now, ret_then = ret[1].median(), ret[then_end].median() if then_end <= YEARS else np.nan
    ret_flat = None if pd.isna(ret_now) or pd.isna(ret_then) else bool(ret_now - ret_then <= FLAT_PP)
    rows.append({
        "Signal": f"Returns (median {measure})", "Then": ret_then, "Now": ret_now, "Unit": "%",
        "Reading": {True: "returns flat or falling", False: "returns rising", None: "not enough data"}[ret_flat],
        "Maturing": ret_flat,
    })

    hhi = industry_revenue_concentration_trend(universe, group_col, group_value)
    hhi_now = hhi.get("Y1", np.nan)
    hhi_then = hhi.get(f"Y{then_end}", np.nan)
    hhi_rising = None if pd.isna(hhi_now) or pd.isna(hhi_then) else bool(hhi_now > hhi_then)
    rows.append({
        "Signal": "Concentration (revenue HHI)", "Then": hhi_then, "Now": hhi_now, "Unit": "",
        "Reading": {True: "consolidating", False: "fragmenting or steady", None: "not enough data"}[hhi_rising],
        "Maturing": hhi_rising,
    })

    frame = pd.DataFrame(rows)
    frame["Direction"] = [_arrow(t, n) for t, n in zip(frame["Then"], frame["Now"])]
    return frame


def evidence_summary(evidence: pd.DataFrame) -> str:
    known = evidence["Maturing"].dropna()
    maturing = int((known == True).sum())  # noqa: E712
    return f"{maturing} of {len(evidence)} signals point to maturing."


def industry_lifecycle_summary(
    universe: pd.DataFrame,
    settings: dict | None = None,
    min_companies: int = 5,
    period_labels: list[str] | None = None,
    levels: list[str] = LIFECYCLE_LEVELS,
    panels: dict | None = None,
) -> pd.DataFrame:
    """One row per level: how many groups are currently (latest year) in each
    phase, plus "Not Classified" (fewer than `min_companies` companies, or no
    latest-year phase) and a "Cyclical" count among the classified groups.
    `panels` can carry already-computed lifecycle_panel results by level."""
    rows = []
    for level in levels:
        panel = (panels or {}).get(level)
        if panel is None:
            panel = lifecycle_panel(universe, level, settings, min_companies, period_labels)
        sizes = universe.groupby(level)["Symbol"].nunique()
        latest = panel[panel["Year Index"] == 1].set_index("Industry")
        counts = {phase: 0 for phase in LIFECYCLE_PHASES}
        counts["Not Classified"] = 0
        cyclical_count = 0
        for group, size in sizes.items():
            phase = latest["Phase"].get(group) if group in latest.index else None
            if size < min_companies or phase is None or (not isinstance(phase, str) and pd.isna(phase)):
                counts["Not Classified"] += 1
                continue
            counts[phase] += 1
            cyclical_count += int(bool(latest.loc[group, "Cyclical"]))
        rows.append({"Level": level, **counts, "Cyclical": cyclical_count})
    return pd.DataFrame(rows).set_index("Level")


# --- Spec 6: industry map ----------------------------------------------------------------

MAP_COLUMNS = [
    "Industry", "Parent Sector", "Companies", "Market Cap (Cr)", "Growth Now (%)", "Growth Then (%)",
    "Return Now (%)", "Return Then (%)", "Phase", "Qualifier", "Phase Label", "Cyclical",
    "Top Company Share (%)", "Dominance", "Window Years", "Window Years Then", "COVID Window",
]


def industry_map_frame(
    universe: pd.DataFrame,
    group_col: str,
    settings: dict | None = None,
    min_companies: int = 5,
    track: str = "non_financial",
    period_labels: list[str] | None = None,
    facts: pd.DataFrame | None = None,
) -> tuple[pd.DataFrame, int]:
    """One row per group for the industry map, and how many groups were left
    out for having fewer than `min_companies` companies with both a growth
    and a return now. `track="non_financial"` (median ROCE, financial groups
    excluded) or `"financial"` (median ROE, financial groups only): the two
    are never mixed on one chart.

    Growth Now = LFL growth over the group's window ending at the latest year
    (5 years for cyclical groups); Growth Then = the window ending one window
    earlier (see then_window: shortened when the data doesn't reach back far
    enough). Return Now/Then = median return in Y1 and in Y{1+window}."""
    s = lifecycle_settings(settings)
    labels = year_labels(period_labels)
    if facts is None:
        facts = lifecycle_group_facts(universe, group_col, s, min_companies, period_labels)
    facts = facts.set_index("Industry")
    want_financial = track == "financial"
    chosen = [g for g in facts.index if bool(facts.loc[g, "Financial"]) == want_financial]
    if not chosen:
        return pd.DataFrame(columns=MAP_COLUMNS), 0

    groups = universe[group_col]
    rev = _year_frame(universe, "Rev", "Cr")
    measure = "ROE" if want_financial else "ROCE"
    ret = _year_frame(universe, measure, "%")
    parent = group_parent_sector(universe, group_col)
    mcap = _column(universe, "Market Cap (Cr)")

    rows, excluded = [], 0
    for w in sorted(set(int(facts.loc[g, "Window (y)"]) for g in chosen)):
        members = [g for g in chosen if int(facts.loc[g, "Window (y)"]) == w]
        then_end, then_len = then_window(w)
        g_now = lfl_growth(rev, groups, 1, w, min_companies)
        g_then = lfl_growth(rev, groups, then_end, then_len, min_companies)
        r_now = ret[1].groupby(groups).median()
        r_then = ret[then_end].groupby(groups).median() if then_end <= YEARS else pd.Series(dtype=float)
        usable = (rev[1] > 0) & (rev[1 + w] > 0) & ret[1].notna() if 1 + w <= YEARS else ret[1].notna() & False
        usable_count = usable.groupby(groups).sum()
        companies = groups.value_counts()
        mcap_sum = mcap.groupby(groups).sum(min_count=1)
        covid = window_has_covid(labels, 1, w) or window_has_covid(labels, then_end, then_len)
        for g in members:
            if usable_count.get(g, 0) < min_companies or pd.isna(g_now.get(g)) or pd.isna(r_now.get(g)):
                excluded += 1
                continue
            rows.append({
                "Industry": g,
                "Parent Sector": parent.get(g, ""),
                "Companies": int(companies.get(g, 0)),
                "Market Cap (Cr)": mcap_sum.get(g, np.nan),
                "Growth Now (%)": g_now.get(g),
                "Growth Then (%)": g_then.get(g, np.nan),
                "Return Now (%)": r_now.get(g),
                "Return Then (%)": r_then.get(g, np.nan),
                "Phase": facts.loc[g, "Phase"],
                "Qualifier": facts.loc[g, "Qualifier"],
                "Phase Label": facts.loc[g, "Phase Label"],
                "Cyclical": bool(facts.loc[g, "Cyclical"]),
                "Top Company Share (%)": facts.loc[g, "Top Company Share (%)"],
                "Dominance": facts.loc[g, "Dominance"],
                "Window Years": window_text(labels, 1, w),
                "Window Years Then": window_text(labels, then_end, then_len),
                "COVID Window": covid,
            })
    frame = pd.DataFrame(rows, columns=MAP_COLUMNS).sort_values("Market Cap (Cr)", ascending=False)
    return frame.reset_index(drop=True), excluded


def big_movers(frame: pd.DataFrame) -> pd.Series:
    """Groups whose growth moved by at least BIG_MOVER_GROWTH_PP or whose
    return moved by at least BIG_MOVER_RETURN_PP between then and now."""
    d_growth = (frame["Growth Now (%)"] - frame["Growth Then (%)"]).abs()
    d_return = (frame["Return Now (%)"] - frame["Return Then (%)"]).abs()
    return ((d_growth >= BIG_MOVER_GROWTH_PP) | (d_return >= BIG_MOVER_RETURN_PP)).fillna(False)


CORNERS = ["Compounders", "Capital-hungry growth", "Cash cows", "Struggling"]


def map_corners(frame: pd.DataFrame, ref: float, return_line: float) -> pd.Series:
    high_growth = frame["Growth Now (%)"] >= ref
    high_return = frame["Return Now (%)"] >= return_line
    corner = np.where(
        high_growth,
        np.where(high_return, "Compounders", "Capital-hungry growth"),
        np.where(high_return, "Cash cows", "Struggling"),
    )
    return pd.Series(corner, index=frame.index)


def map_corner_counts(frame: pd.DataFrame, ref: float, return_line: float) -> dict[str, int]:
    corners = map_corners(frame, ref, return_line)
    return {c: int((corners == c).sum()) for c in CORNERS}


def map_axis_domain(
    values: pd.Series, include: tuple = (0.0,), full_range: bool = False
) -> tuple[float, float]:
    """Axis range for the map: the 2nd-98th percentile of `values` (now and
    then together), rounded outward, always including every value in
    `include` (0 and, on the x-axis, the reference growth). `full_range`
    uses the true min/max instead."""
    values = pd.to_numeric(pd.Series(values), errors="coerce").dropna()
    if full_range and not values.empty:
        lo, hi = float(values.min()), float(values.max())
        return spread_axis_domain(pd.Series([lo, hi] + list(include)), lo_pct=0.0, hi_pct=1.0)
    lo, hi = spread_axis_domain(values)
    extra = pd.Series([lo, hi] + list(include))
    return spread_axis_domain(extra, lo_pct=0.0, hi_pct=1.0)


def map_movement(frame: pd.DataFrame) -> pd.Series:
    """How far each group moved towards Compounders (up and right), in pp."""
    return (frame["Growth Now (%)"] - frame["Growth Then (%)"]) + (frame["Return Now (%)"] - frame["Return Then (%)"])


# --- Spec 7: timeline ----------------------------------------------------------------------

TIMELINE_SORT_OPTIONS = ["Life-cycle phase", "Name", "Market cap"]


def timeline_sort_order(facts: pd.DataFrame, sort_by: str = "Life-cycle phase", market_cap: pd.Series | None = None) -> list[str]:
    """Group order for the life-cycle timeline. Default: current phase in the
    order Emergent, Growth, Mature, Decline (groups with no current phase
    last), then the longest run in that phase first, then name."""
    frame = facts[["Industry", "Phase", "Run Years"]].copy()
    if sort_by == "Name":
        return sorted(frame["Industry"])
    if sort_by == "Market cap":
        caps = (market_cap if market_cap is not None else pd.Series(dtype=float)).reindex(frame["Industry"]).to_numpy()
        frame["Cap"] = caps
        return frame.sort_values(["Cap", "Industry"], ascending=[False, True], na_position="last")["Industry"].tolist()
    frame["Order"] = frame["Phase"].map(PHASE_SORT).fillna(len(PHASE_SORT))
    return frame.sort_values(["Order", "Run Years", "Industry"], ascending=[True, False, True])["Industry"].tolist()


SCORECARD_LIFECYCLE_COLUMNS = ["Phase", "Qualifier", "Cyclical", "Window Growth (%)"]


def scorecard_with_lifecycle(overview: pd.DataFrame, facts: pd.DataFrame) -> pd.DataFrame:
    """industry_overview's scorecard plus the Spec 5 columns (Phase, Qualifier,
    Cyclical, Window Growth) for each group, straight from lifecycle_group_facts."""
    extra = facts.set_index("Industry")[SCORECARD_LIFECYCLE_COLUMNS]
    return overview.join(extra, on="Industry")


def resolve_deep_dive_group(current: str | None, groups_by_market_cap: list[str]) -> str | None:
    """The deep-dive group to show: `current` if it exists at this level,
    otherwise the largest group by market cap (the list's first entry)."""
    if current in groups_by_market_cap:
        return current
    return groups_by_market_cap[0] if groups_by_market_cap else None


# --- Focus: which groups the Industries page draws -------------------------------------------

FOCUS_OPTIONS = ["Worth a look", "Changing", "Your industries", "All"]
# Stricter at Basic Industry: its groups are narrow and often small, so more of them clear an above-median bar by
# chance, and a median of five to nine companies is easily carried by one or two of them.
WORTH_A_LOOK_RULES = {"Basic Industry": {"return_quantile": 0.75, "min_companies": 10}}
CLEAR_CHANGE_PP = 2.0  # a phase change counts as clear when the new growth is at least this far past the line it crossed


def worth_a_look(map_frames: list[pd.DataFrame], ref: float, return_quantile: float = 0.5, min_companies: int = 0) -> list[str]:
    """Groups growing at least `ref` a year, with a median return at or above the `return_quantile` of their own map's
    groups (0.5 = the median, the Compounders corner), at least `min_companies` companies, and not slowing. One frame
    per track (industry_map_frame), since ROCE and ROE are each compared with their own track. Largest market cap
    first. WORTH_A_LOOK_RULES holds the stricter settings for Basic Industry."""
    picked = []
    for frame in map_frames:
        if frame.empty:
            continue
        line = float(frame["Return Now (%)"].quantile(return_quantile))
        keep = (frame["Growth Now (%)"] >= ref) & (frame["Return Now (%)"] >= line) & (frame["Companies"] >= min_companies)
        picked.append(frame[keep & (frame["Qualifier"] != "slowing")])
    if not picked:
        return []
    return pd.concat(picked).sort_values("Market Cap (Cr)", ascending=False)["Industry"].tolist()


def phase_changes(panel: pd.DataFrame, settings: dict, margin: float = CLEAR_CHANGE_PP) -> pd.DataFrame:
    """Groups whose phase in the latest year differs from the year before: Industry, From, To, Growth Before (%),
    Growth Now (%), Clear. Clear means the latest growth is at least `margin` points from every phase line (0, the
    reference growth and the Emergent line); a change that crosses a line by less is as likely to flip back.
    Clear changes first, then by name."""
    columns = ["Industry", "From", "To", "Growth Before (%)", "Growth Now (%)", "Clear"]
    years = panel.dropna(subset=["Phase"]).sort_values("Year Index")["Year"].unique()
    if len(years) < 2:
        return pd.DataFrame(columns=columns)
    now, before = (panel[panel["Year"] == y].set_index("Industry") for y in years[:2])
    both = now.index.intersection(before.index)
    now, before = now.loc[both], before.loc[both]
    moved = now["Phase"].notna() & before["Phase"].notna() & (now["Phase"] != before["Phase"])
    lines = [0.0, settings["ref"], settings["ref"] + settings["emergent_margin"]]
    growth = now["Window Growth (%)"]
    clear = growth.apply(lambda g: pd.notna(g) and min(abs(g - line) for line in lines) >= margin)
    out = pd.DataFrame({
        "From": before["Phase"], "To": now["Phase"], "Growth Before (%)": before["Window Growth (%)"],
        "Growth Now (%)": growth, "Clear": clear,
    })[moved].rename_axis("Industry").reset_index()
    return out.sort_values(["Clear", "Industry"], ascending=[False, True]).reset_index(drop=True)[columns]
