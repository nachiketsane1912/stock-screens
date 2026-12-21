import os
from datetime import date, datetime

import pandas as pd
import streamlit as st

from charts import render_histogram_chart, render_scatter_chart, render_screen_agreement
from layout import section
from data_loader import (
    D1_MODES,
    MOAT_METRIC_CONFIG,
    NALANDA_FUNNEL_DEFAULTS,
    NALANDA_FUNNEL_ROCE_FILTERS,
    NALANDA_FUNNEL_SHOW_OPTIONS,
    NALANDA_RISK_GATES,
    QUALITY_METRIC_OPTIONS,
    UNIVERSE_CACHE_FILE,
    VIJAY_MALIK_CHECKS,
    VIJAY_MALIK_PRO_CHECKS,
    and_tri_state,
    build_universe_cache,
    company_market_share_summary,
    compute_universe_screens,
    industry_metric_thresholds,
    industry_scalar_thresholds,
    load_raw,
    load_universe_cache,
    MAGIC_FORMULA_BASES,
    MAGIC_FORMULA_DEFAULT_MIN_MARKET_CAP,
    MAGIC_FORMULA_EXCLUSION_REASONS,
    magic_formula_excluded,
    magic_formula_ranking,
    merge_market_data,
    merge_ownership_data,
    metric_moat_passes,
    nalanda_funnel,
    nalanda_funnel_counts,
    nalanda_funnel_roce_columns,
    nalanda_funnel_roce_label,
    nalanda_funnel_table,
    nalanda_funnel_view_mask,
    nalanda_gate_column,
    moat_score,
    net_net_passes,
    portfolio_view,
    relative_valuation_passes,
    relative_valuation_scatter_frame,
    save_universe_cache,
    scalar_metric_passes,
    underestimated_funnel,
    underestimated_passes,
    underestimated_ranking,
    UNDERESTIMATED_CHECKS,
    UNDERESTIMATED_FIN_CHECKS,
    vantage_metrics,
    vijay_malik_passes,
    vijay_malik_pro_passes,
)
from history import (
    MAIN_SCREENS,
    OVERVIEW_SCREENS,
    STALE_AFTER_DAYS,
    baseline_snapshot,
    build_screen_snapshot,
    list_snapshots,
    load_snapshot,
    screen_agreement,
    screen_verdicts,
    top_names,
    verdict_changes,
    save_screen_snapshot,
    snapshot_exists,
    snapshot_pass_counts,
    snapshot_problem,
)
from data_loader import RAW_FILE
from overrides import resolve_nalanda_funnel_settings, resolve_overrides
from tables import STATUS_GOOD, STATUS_MUTED, style_diverging, style_tri_state, tri_state_column_config

st.title("Screens")

try:
    sheets = load_raw()
except RuntimeError as exc:
    st.error(str(exc))
    st.stop()

refresh = st.button("Refresh")
universe = load_universe_cache()

if universe is None or refresh:
    progress = st.progress(0.0)

    def report(done: int, total: int) -> None:
        progress.progress(done / total, text=f"Computing screens data… {done}/{total}")

    with st.spinner("Computing screens data across ~2000 companies (about a minute)…"):
        universe = build_universe_cache(sheets, progress_callback=report)
        save_universe_cache(universe)
    progress.empty()

if os.path.exists(UNIVERSE_CACHE_FILE):
    last_refreshed = datetime.fromtimestamp(os.path.getmtime(UNIVERSE_CACHE_FILE))
    st.caption(f"Last refreshed: {last_refreshed:%Y-%m-%d %H:%M}")

# Price (and Market Cap/P·E derived from it) changes far more often than the
# fundamentals above, so this is a fresh, uncached merge on every run rather
# than part of the Refresh-button cache — see merge_market_data()'s docstring.
universe = merge_market_data(universe, sheets)
# Ownership columns (Nalanda Funnel) are edited often too — same treatment.
universe = merge_ownership_data(universe, sheets)


def save_snapshot(universe: pd.DataFrame) -> None:
    """Build and write today's screen snapshot, using the thresholds the tabs
    below are currently showing (their `_saved` shadow keys, set on the
    previous run — the button click is always a later run than the one that
    drew the tabs)."""
    problem = snapshot_problem(universe)
    if problem:
        st.error(f"Snapshot not saved. {problem}")
        return
    with st.spinner("Saving screen snapshot…"):
        frame, meta = build_screen_snapshot(universe, resolve_overrides(st.session_state, include_underestimated=True))
        csv_path, _ = save_screen_snapshot(frame, meta)
    st.success(f"Saved `{os.path.basename(csv_path)}` — {len(frame)} companies, every screen's verdict.")
    with st.expander("Companies passing each screen in this snapshot"):
        st.dataframe(snapshot_pass_counts(frame), use_container_width=True, hide_index=True)


def render_snapshot_controls(universe: pd.DataFrame) -> None:
    """Screen history (Track Record page): a manual, once-a-month save of
    every screen's verdicts. Never automatic."""
    today = date.today()
    clicked = st.button(
        "Save monthly snapshot",
        help="Saves every screen's verdict for every company, with today's Market Caps, to data/screen_history/. "
        "Best done once a month, right after re-pasting the Market sheet.",
    )
    if clicked:
        if snapshot_exists(today):
            st.session_state["snapshot_confirm_overwrite"] = True
        else:
            save_snapshot(universe)
    if st.session_state.get("snapshot_confirm_overwrite"):
        confirm = st.empty()
        with confirm.container():
            st.warning(f"A snapshot for today ({today:%d %b %Y}) already exists. Overwrite it?")
            yes_col, no_col, _ = st.columns([1, 1, 6])
            overwrite = yes_col.button("Overwrite", key="snapshot_overwrite_yes")
            cancel = no_col.button("Cancel", key="snapshot_overwrite_no")
        if overwrite:
            st.session_state.pop("snapshot_confirm_overwrite", None)
            confirm.empty()
            save_snapshot(universe)
        elif cancel:
            st.session_state.pop("snapshot_confirm_overwrite", None)
            st.rerun()

    snapshots = list_snapshots()
    if snapshots:
        latest = snapshots[-1]
        st.caption(
            f"Latest screen snapshot: {latest:%d %b %Y} ({(today - latest).days} days ago) · {len(snapshots)} saved"
        )
    if not snapshots or (today - snapshots[-1]).days > STALE_AFTER_DAYS:
        st.info("No screen snapshot this month. Save one so the Track Record page has data.")



def search_and_filter(df: pd.DataFrame, passes_col: str, key: str) -> pd.DataFrame:
    search = st.text_input("Search by symbol or industry", key=f"{key}_search")
    only_passing = st.checkbox("Show only passing companies", key=f"{key}_only_passing")

    filtered = df
    if search:
        mask = filtered["Symbol"].str.contains(search, case=False, na=False) | filtered[
            "Industry"
        ].str.contains(search, case=False, na=False)
        filtered = filtered[mask]
    if only_passing:
        filtered = filtered[filtered[passes_col] == True]  # noqa: E712 (NaN/False must not match)

    st.caption(f"{len(filtered)} of {len(df)} companies")
    return filtered


def drill_through(event, df: pd.DataFrame) -> None:
    if event.selection.rows:
        st.session_state["jump_to_symbol"] = df.iloc[event.selection.rows[0]]["Symbol"]
        st.switch_page("src/pages/data_explorer.py")


# ================================================================================ Overview
TOP_LABELS = {"Magic Formula": "Top ranked", "Vijay Malik": "Highest Pro score", "CCP": "Largest", "Underestimated": "Cheapest"}


@st.cache_data(show_spinner=False)
def cached_verdicts(_universe, _overrides, tokens):
    """Today's snapshot frame and its screen_verdicts, rebuilt only when the cache, the workbook or a threshold changes."""
    frame, _ = build_screen_snapshot(_universe, _overrides)
    return frame, screen_verdicts(frame)


@st.cache_data(show_spinner=False)
def cached_baseline(day):
    frame, _ = load_snapshot(day)
    return screen_verdicts(frame)


def _names(symbols, limit=4) -> str:
    shown = ", ".join(symbols[:limit])
    return shown + (f" and {len(symbols) - limit} more" if len(symbols) > limit else "")


def render_overview(universe: pd.DataFrame, sheets: dict) -> None:
    """The four main screens at a glance, what changed since the last snapshot, the companies several screens
    agree on, and one company checked against every screen."""
    overrides = resolve_overrides(st.session_state, include_underestimated=True)
    tokens = (
        os.path.getmtime(UNIVERSE_CACHE_FILE) if os.path.exists(UNIVERSE_CACHE_FILE) else 0.0,
        os.path.getmtime(RAW_FILE) if os.path.exists(RAW_FILE) else 0.0,
        repr(sorted(overrides.items(), key=lambda item: item[0])),
    )
    frame, verdicts = cached_verdicts(universe, overrides, tokens)
    base_day = baseline_snapshot()
    before = cached_baseline(base_day) if base_day else None
    changes = verdict_changes(verdicts, before)
    held = set(portfolio_view(sheets)["Symbol"].astype(str)) if "Portfolio" in sheets and not sheets["Portfolio"].empty else set()

    st.subheader("Your main screens")
    st.caption(
        f"Changes are against the snapshot of {base_day:%d %b %Y}, the latest saved before today." if base_day
        else "Save a snapshot (at the bottom of this tab) to see what changes on each list."
    )
    for column, screen in zip(st.columns(4, gap="medium"), MAIN_SCREENS):
        change = changes.loc[screen]
        with column, st.container(border=True):
            st.markdown(f"**{screen}**")
            st.markdown(f"<span style='font-size: 2rem; line-height: 1.1'>{change['On list']}</span> on the list", unsafe_allow_html=True)
            if change["New"] is None:
                st.caption("No earlier snapshot")
            elif not change["New"] and not change["Gone"]:
                st.caption(f"No change since {base_day:%d %b}")
            else:
                if change["New"]:
                    st.markdown(f":green[**+{len(change['New'])}**] {_names(change['New'])}")
                if change["Gone"]:
                    st.markdown(f":orange[**−{len(change['Gone'])}**] {_names(change['Gone'])}")
            best = top_names(frame, verdicts, screen)
            st.caption(f"{TOP_LABELS[screen]}: " + (", ".join(f"**{b}**" if b in held else b for b in best) or "none"))
    st.caption("Names in bold are ones you hold. Open a screen's tab for its full ranking.")

    others = [s for s in OVERVIEW_SCREENS if s not in MAIN_SCREENS]
    moved = changes.loc[others]
    if base_day is not None:
        moved = moved[[bool(n) or bool(g) for n, g in zip(moved["New"], moved["Gone"])]]
        if not moved.empty:
            st.markdown("**Other screens that changed**")
            st.dataframe(
                pd.DataFrame({
                    "Screen": moved.index, "On list": moved["On list"].to_numpy(),
                    "New": [_names(n, 6) for n in moved["New"]], "Gone": [_names(g, 6) for g in moved["Gone"]],
                }),
                width="stretch", hide_index=True, height="content",
                column_config={"Screen": st.column_config.TextColumn(width=140), "On list": st.column_config.NumberColumn(width=80)},
            )

    agreement = screen_agreement(verdicts, frame, at_least=2)
    strong = agreement[agreement["Screens"] >= 3]
    section(
        f"{len(strong)} {'company passes' if len(strong) == 1 else 'companies pass'} three or more screens" if len(strong)
        else "No company passes three or more screens"
    )
    st.caption(
        "One verdict per screen, for the nine selective ones: " + ", ".join(OVERVIEW_SCREENS)
        + ". Moats counts at a score of 5 of 7, Vijay Malik Pro at 8 of 9. SSGR, Relative Valuation and Market "
        "Share each pass hundreds of companies, so they're left out."
    )
    shown = strong if len(strong) >= 5 else agreement.head(max(len(strong), 12))
    if not shown.empty:
        render_screen_agreement(shown, list(OVERVIEW_SCREENS), held)
    pairs = agreement[agreement["Screens"] == 2]
    if len(pairs):
        with st.expander(f"{len(pairs)} more pass two screens"):
            st.dataframe(
                pd.DataFrame({
                    "Symbol": pairs.index,
                    "Screens": [" + ".join(c for c in OVERVIEW_SCREENS if row[c]) for _, row in pairs.iterrows()],
                    "You hold": [s in held for s in pairs.index],
                    "Market Cap (Cr)": pairs["Market Cap (Cr)"].to_numpy(),
                }),
                width="stretch", hide_index=True,
                column_config={"Market Cap (Cr)": st.column_config.NumberColumn(format="%,.0f")},
            )

    section("Check one company")
    symbol = st.selectbox("Company", sorted(verdicts.index), index=None, placeholder="Type a symbol", key="overview_company",
                          label_visibility="collapsed")
    if symbol:
        row = verdicts.loc[symbol]
        passed = [s for s in OVERVIEW_SCREENS if row[s]]
        st.markdown(
            "  ".join(f":blue-background[✓ {s}]" if row[s] else f":gray[✗ {s}]" for s in OVERVIEW_SCREENS)
        )
        st.caption(
            (f"Passes {len(passed)} of {len(OVERVIEW_SCREENS)}." if passed else "Passes none of these.")
            + (" You hold it." if symbol in held else "")
            + " The Data explorer shows every check, with the reason for each."
        )
        if st.button("Open in Data explorer", key="overview_open"):
            st.session_state["jump_to_symbol"] = symbol
            st.switch_page("src/pages/data_explorer.py")

    section("Screen history")
    render_snapshot_controls(universe)


def render_threshold_controls(
    universe: pd.DataFrame, config_key: str, config: dict, allow_industry: bool = True, key_prefix: str = ""
) -> tuple[pd.Series, pd.Series]:
    """One compact widget row for a screen's threshold, inside a "Configure
    thresholds" expander. Returns (thresholds, passes) for use by the ranking
    table and the metric-detail view. `allow_industry=False` drops the
    industry-percentile toggle entirely (Nalanda's F: a manual bar only).
    `key_prefix` namespaces every widget and `_saved` key, so the same config
    can have a second, independent control elsewhere (the Nalanda Funnel tab
    uses "nalanda_funnel_"); the default "" keeps the original keys.
    """
    row = config["row"]
    pctl = int(config["percentile"] * 100)
    if allow_industry:
        label_col, toggle_col, slider_col = st.columns([2, 2, 3])
        label_col.markdown(f"**{config['label']}**")
        use_industry = toggle_col.checkbox(
            f"Industry {pctl}th pctl.",
            value=True,
            key=f"{key_prefix}{config_key}_use_industry",
            help=(
                f"Each company is compared to its own Basic Industry's {pctl}th-percentile {config['label']}, "
                "falling back to the manual value for a Basic Industry with fewer than 5 companies."
            ),
        )
        manual_threshold = slider_col.slider(
            "Manual threshold (%)",
            min_value=0,
            max_value=100,
            value=int(config["default"]),
            key=f"{key_prefix}{config_key}_manual",
            label_visibility="collapsed",
        )
    else:
        label_col, slider_col = st.columns([2, 5])
        label_col.markdown(f"**{config['label']}**")
        use_industry = False
        manual_threshold = slider_col.slider(
            "Manual threshold (%)",
            min_value=0,
            max_value=100,
            value=int(config["default"]),
            key=f"{key_prefix}{config_key}_manual",
            label_visibility="collapsed",
        )

    # Widget-bound session_state (the keys above) isn't reliably preserved once
    # this widget stops being rendered — e.g. after navigating to another page —
    # Streamlit can reset it back to `value=` on next render. Shadow-copy into a
    # plain, non-widget-bound key (like `jump_to_symbol`) so the Data Explorer
    # page's Filters section can read the *current* setting reliably.
    st.session_state[f"{key_prefix}{config_key}_use_industry_saved"] = use_industry
    st.session_state[f"{key_prefix}{config_key}_manual_saved"] = manual_threshold

    if use_industry:
        thresholds = industry_metric_thresholds(
            universe,
            row,
            config["percentile"],
            fallback=manual_threshold,
            consistency=config["consistency"],
            group_col="Basic Industry",
        )
    else:
        thresholds = pd.Series(manual_threshold, index=universe.index)

    passes = metric_moat_passes(universe, row, thresholds, config["direction"], config["consistency"])
    return thresholds, passes


def render_metric_detail_table(
    universe: pd.DataFrame, config_key: str, config: dict, thresholds: pd.Series, passes: pd.Series
) -> None:
    """Symbol/Industry/Threshold/10-year-history/Passes table for one screen,
    shown inside a "Metric detail" expander.
    """
    row = config["row"]
    direction_word = "above" if config["direction"] == "higher" else "below"
    if config["consistency"] == "median":
        st.caption(
            f"Companies whose median annual {config['label']} over the last 10 fiscal years is {direction_word} a bar."
        )
    else:
        st.caption(
            f"Companies whose annual {config['label']} has stayed {direction_word} a bar "
            "for each of the last 10 fiscal years."
        )

    detail = universe.copy()
    detail["Threshold Used (%)"] = thresholds.round(2)
    detail["Passes"] = passes

    filtered = search_and_filter(detail, "Passes", key=f"{config_key}_detail")

    display_cols = ["Symbol", "Industry", "Threshold Used (%)"] + [
        f"{row} Y{y} (%)" for y in range(1, 11)
    ] + ["Passes"]
    percent_cols = ["Threshold Used (%)"] + [f"{row} Y{y} (%)" for y in range(1, 11)]
    event = st.dataframe(
        filtered[display_cols],
        use_container_width=True,
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        key=f"{config_key}_detail_table",
        column_config={c: st.column_config.NumberColumn(format="%.2f%%") for c in percent_cols},
    )
    drill_through(event, filtered)


def render_screen_group_tab(universe: pd.DataFrame, title: str, description: str, group_configs: dict) -> None:
    """A full tab: "Configure thresholds" expander (one row per screen in
    `group_configs`), a ranking table scored across just those screens, and a
    "Metric detail" expander. Used for both the Moats and Nalanda's F tabs.
    """
    st.subheader(title)
    st.caption(description)

    with st.expander("Configure thresholds"):
        all_thresholds: dict[str, pd.Series] = {}
        all_passes: dict[str, pd.Series] = {}
        for config_key, config in group_configs.items():
            all_thresholds[config_key], all_passes[config_key] = render_threshold_controls(universe, config_key, config)

    ranking = universe[["Symbol", "Industry"]].copy()
    ranking["Score"] = moat_score(all_passes)
    for config_key, passes in all_passes.items():
        ranking[group_configs[config_key]["label"]] = passes
    ranking = ranking.sort_values(["Score", "Symbol"], ascending=[False, True])

    key_prefix = title.lower().replace(" ", "_").replace("'", "")
    search_rank = st.text_input("Search by symbol or industry", key=f"{key_prefix}_search")
    min_score = st.slider(
        "Minimum score", min_value=0, max_value=len(group_configs), value=0, key=f"{key_prefix}_min_score"
    )

    filtered_rank = ranking[ranking["Score"] >= min_score]
    if search_rank:
        mask = filtered_rank["Symbol"].str.contains(search_rank, case=False, na=False) | filtered_rank[
            "Industry"
        ].str.contains(search_rank, case=False, na=False)
        filtered_rank = filtered_rank[mask]

    st.caption(f"{len(filtered_rank)} of {len(ranking)} companies")

    event_rank = st.dataframe(
        filtered_rank,
        use_container_width=True,
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        key=f"{key_prefix}_table",
        column_config={
            "Score": st.column_config.ProgressColumn(min_value=0, max_value=len(group_configs), format="%d")
        },
    )
    drill_through(event_rank, filtered_rank)

    with st.expander("Metric detail (10-year history)"):
        label_to_key = {cfg["label"]: key for key, cfg in group_configs.items()}
        chosen_label = st.selectbox("Metric", options=list(label_to_key.keys()), key=f"{key_prefix}_detail_metric")
        chosen = label_to_key[chosen_label]
        render_metric_detail_table(universe, chosen, group_configs[chosen], all_thresholds[chosen], all_passes[chosen])


def render_filter_tab(universe: pd.DataFrame, title: str, description: str, group_configs: dict) -> None:
    """A tab of independent filters, one section per screen in `group_configs`
    — threshold controls, a pass-count, and the table of companies that pass.
    No combined score: used when the screens in the group are variations on
    the same underlying idea (so summing them wouldn't add information), unlike
    the Moats tab's genuinely distinct traits.
    """
    st.subheader(title)
    st.caption(description)

    search = st.text_input("Search by symbol or industry", key=f"{title}_filter_search")

    for config_key, config in group_configs.items():
        thresholds, passes = render_threshold_controls(universe, config_key, config, allow_industry=False)

        passing = universe[passes == True].copy()  # noqa: E712 (NA/False must not match)
        passing["Threshold Used (%)"] = thresholds[passes == True].round(2)
        if search:
            mask = passing["Symbol"].str.contains(search, case=False, na=False) | passing[
                "Industry"
            ].str.contains(search, case=False, na=False)
            passing = passing[mask]

        st.caption(f"**{len(passing)}** of {len(universe)} companies pass")

        row = config["row"]
        display_cols = ["Symbol", "Industry", "Threshold Used (%)"] + [f"{row} Y{y} (%)" for y in range(1, 11)]
        percent_cols = ["Threshold Used (%)"] + [f"{row} Y{y} (%)" for y in range(1, 11)]
        event = st.dataframe(
            passing[display_cols],
            use_container_width=True,
            hide_index=True,
            on_select="rerun",
            selection_mode="single-row",
            key=f"{config_key}_filter_table",
            column_config={c: st.column_config.NumberColumn(format="%.2f%%") for c in percent_cols},
        )
        drill_through(event, passing)
        st.divider()


def render_ccp_tab(universe: pd.DataFrame) -> None:
    """CCP (Coffee Can Portfolio) tab: two lists, each requiring ROCE and
    revenue growth to both clear a bar every year for N years. Unlike the
    Moats/Nalanda's F tabs, thresholds here are fixed absolute benchmarks
    (15%/10% by default) rather than industry-relative — that's the point of
    this screen — so there's no industry-percentile toggle, just the two
    threshold sliders and a years slider the user asked for.
    """
    st.subheader("CCP")
    st.caption(
        "Coffee Can Portfolio filter: ROCE and revenue growth both above a bar, every year for N years. "
        "Two lists, sharing the same thresholds — one using regular ROCE, one using ROCE excluding "
        "excess cash (\"Nalanda's F\")."
    )

    col1, col2, col3 = st.columns(3)
    roce_threshold = col1.slider("Min ROCE (%), every year", min_value=0, max_value=100, value=15, key="ccp_roce_threshold")
    growth_threshold = col2.slider(
        "Min revenue growth (%), every year", min_value=0, max_value=100, value=10, key="ccp_growth_threshold"
    )
    years = col3.slider("Number of years", min_value=1, max_value=10, value=10, key="ccp_years")

    # See the comment in render_threshold_controls: shadow-copy into plain keys
    # so the Data Explorer page's Filters section reads the current setting
    # reliably, since widget-bound session_state can reset once these sliders
    # stop being rendered (e.g. after navigating away).
    st.session_state["ccp_roce_threshold_saved"] = roce_threshold
    st.session_state["ccp_growth_threshold_saved"] = growth_threshold
    st.session_state["ccp_years_saved"] = years

    roce_thresh = pd.Series(roce_threshold, index=universe.index)
    growth_thresh = pd.Series(growth_threshold, index=universe.index)

    growth_passes = metric_moat_passes(universe, "RevGrowth", growth_thresh, "higher", "all_years", years)
    roce_passes = metric_moat_passes(universe, "ROCE", roce_thresh, "higher", "all_years", years)
    ex_cash_passes = metric_moat_passes(universe, "ROCEExCash", roce_thresh, "higher", "all_years", years)

    search = st.text_input("Search by symbol or industry", key="ccp_search")

    lists = [
        ("Regular ROCE", and_tri_state(roce_passes, growth_passes), "ROCE"),
        ("Nalanda's F", and_tri_state(ex_cash_passes, growth_passes), "ROCEExCash"),
    ]
    for i, (label, passes, roce_row) in enumerate(lists):
        if i:
            section(label)
        else:
            st.subheader(label)
        passing = universe[passes == True].copy()  # noqa: E712 (NA/False must not match)
        if search:
            mask = passing["Symbol"].str.contains(search, case=False, na=False) | passing[
                "Industry"
            ].str.contains(search, case=False, na=False)
            passing = passing[mask]

        st.caption(f"**{len(passing)}** of {len(universe)} companies pass")

        percent_cols = [f"{roce_row} Y{y} (%)" for y in range(1, years + 1)] + [
            f"RevGrowth Y{y} (%)" for y in range(1, years + 1)
        ]
        display_cols = ["Symbol", "Industry"] + percent_cols
        event = st.dataframe(
            passing[display_cols],
            use_container_width=True,
            hide_index=True,
            on_select="rerun",
            selection_mode="single-row",
            key=f"ccp_{label}_table",
            column_config={c: st.column_config.NumberColumn(format="%.2f%%") for c in percent_cols},
        )
        drill_through(event, passing)


def render_vijay_malik_tab(universe: pd.DataFrame) -> None:
    """Vijay Malik checklist: 5 fixed-threshold checks (Sales CAGR, Net Profit
    CAGR, Debt/Equity, CFO, Market Cap) AND-ed into one pass/fail, shown as a
    single list. Like CCP, thresholds are fixed absolute benchmarks (that's
    the point of this checklist) rather than industry-relative, and each
    check reads one already-computed scalar column (VIJAY_MALIK_CHECKS),
    never a 10-year history.
    """
    st.subheader("Vijay Malik")
    st.caption(
        "Vijay Malik's 5-parameter checklist: Sales and Net Profit CAGR (10Y) above a bar, Debt/Equity below "
        "a bar and CFO positive in the latest fiscal year, and Market Cap above a bar. All 5 must pass."
    )

    slider_specs = {
        "sales_cagr": ("Min Sales CAGR (10Y, %)", 0, 200),
        "net_cagr": ("Min Net Profit CAGR (10Y, %)", 0, 200),
        "debt_equity": ("Max Debt/Equity (%, 100 = 1.0x)", 0, 300),
    }
    number_specs = {
        "cfo": ("Min CFO, latest year (₹ Cr)", 10.0, 10.0),
        "market_cap": ("Min Market Cap (₹ Cr)", 500.0, None),
    }

    thresholds = {}
    slider_cols = st.columns(3)
    for col, key in zip(slider_cols, slider_specs):
        label, min_value, max_value = slider_specs[key]
        default = next(c["default"] for c in VIJAY_MALIK_CHECKS if c["key"] == key)
        thresholds[key] = col.slider(label, min_value=min_value, max_value=max_value, value=int(default), key=f"vm_{key}")

    number_cols = st.columns(2)
    for col, key in zip(number_cols, number_specs):
        label, default, min_value = number_specs[key]
        thresholds[key] = col.number_input(label, value=default, min_value=min_value, step=10.0, key=f"vm_{key}")

    # Shadow-copy into plain keys, same fix as render_threshold_controls/render_ccp_tab,
    # so the Data Explorer Filters section reads the current setting reliably.
    for key, value in thresholds.items():
        st.session_state[f"vm_{key}_saved"] = value

    _per_check, combined = vijay_malik_passes(universe, thresholds)

    search = st.text_input("Search by symbol or industry", key="vijay_malik_search")
    passing = universe[combined == True].copy()  # noqa: E712 (NA/False must not match)
    if search:
        mask = passing["Symbol"].str.contains(search, case=False, na=False) | passing[
            "Industry"
        ].str.contains(search, case=False, na=False)
        passing = passing[mask]

    st.caption(f"**{len(passing)}** of {len(universe)} companies pass")

    display_cols = ["Symbol", "Industry"] + [c["column"] for c in VIJAY_MALIK_CHECKS]
    vm_column_config = {
        c["column"]: st.column_config.NumberColumn(format="%.2f%%" if c["unit"].strip() == "%" else "₹ %,.2f")
        for c in VIJAY_MALIK_CHECKS
    }
    event = st.dataframe(
        passing[display_cols],
        use_container_width=True,
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        key="vijay_malik_table",
        column_config=vm_column_config,
    )
    drill_through(event, passing)

    section("Industry-relative growth cutoffs")
    st.caption(
        "A separate calculation: Sales CAGR and Net Profit CAGR use each company's own industry's "
        "75th-percentile CAGR instead of the fixed sliders above, falling back to those same sliders' "
        "values for industries with fewer than 5 peers with usable data. Debt/Equity, CFO, and Market "
        "Cap are unchanged from above."
    )

    industry_thresholds = dict(thresholds)
    industry_thresholds["sales_cagr"] = industry_scalar_thresholds(
        universe, "Rev 10Y CAGR (%)", 0.75, fallback=thresholds["sales_cagr"]
    )
    industry_thresholds["net_cagr"] = industry_scalar_thresholds(
        universe, "Net 10Y CAGR (%)", 0.75, fallback=thresholds["net_cagr"]
    )
    _industry_per_check, industry_combined = vijay_malik_passes(universe, industry_thresholds)

    industry_search = st.text_input("Search by symbol or industry", key="vijay_malik_industry_search")
    industry_passing = universe[industry_combined == True].copy()  # noqa: E712 (NA/False must not match)
    if industry_search:
        mask = industry_passing["Symbol"].str.contains(industry_search, case=False, na=False) | industry_passing[
            "Industry"
        ].str.contains(industry_search, case=False, na=False)
        industry_passing = industry_passing[mask]

    st.caption(f"**{len(industry_passing)}** of {len(universe)} companies pass")

    industry_display = industry_passing[display_cols].copy()
    industry_display["Sales CAGR Threshold Used (%)"] = industry_thresholds["sales_cagr"].loc[industry_passing.index].round(2)
    industry_display["Net Profit CAGR Threshold Used (%)"] = industry_thresholds["net_cagr"].loc[industry_passing.index].round(2)

    event2 = st.dataframe(
        industry_display,
        use_container_width=True,
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        key="vijay_malik_industry_table",
        column_config={
            **vm_column_config,
            "Sales CAGR Threshold Used (%)": st.column_config.NumberColumn(format="%.2f%%"),
            "Net Profit CAGR Threshold Used (%)": st.column_config.NumberColumn(format="%.2f%%"),
        },
    )
    drill_through(event2, industry_passing)


def render_vijay_malik_pro_tab(universe: pd.DataFrame) -> None:
    """Vijay Malik Pro: a more detailed, 9-check version of the checklist,
    scored 0-9 (moat_score, one point per check cleared) and ranked — same
    shape as the Moats tab's 7 distinct traits — rather than AND-ed into one
    pass/fail like the original Vijay Malik tab. Bespoke rather than reusing
    render_screen_group_tab, since that helper assumes every check is an
    industry-relative Y1..Y10 (%) row; these checks mix latest-year scalars,
    a 10-year consistency bar, and one two-sided range, with non-% units.
    """
    st.subheader("Vijay Malik Pro")
    st.caption(
        "A more detailed, 9-parameter version of the Vijay Malik checklist: each company is scored 0-9 "
        "(one point per check cleared) and ranked, instead of requiring every check to pass."
    )

    thresholds: dict = {}
    with st.expander("Configure thresholds"):
        for check in VIJAY_MALIK_PRO_CHECKS:
            key = check["key"]
            label_col, control_col = st.columns([2, 5])
            label_col.markdown(f"**{check['label']}**")
            if check["type"] == "range":
                low, high = control_col.slider(
                    "Range (%)",
                    min_value=0,
                    max_value=100,
                    value=(int(check["default_min"]), int(check["default_max"])),
                    key=f"vmpro_{key}",
                    label_visibility="collapsed",
                )
                thresholds[f"{key}_min"], thresholds[f"{key}_max"] = float(low), float(high)
                st.session_state[f"vmpro_{key}_min_saved"] = thresholds[f"{key}_min"]
                st.session_state[f"vmpro_{key}_max_saved"] = thresholds[f"{key}_max"]
            elif check["unit"] == "%":
                value = control_col.slider(
                    "Threshold (%)",
                    min_value=0,
                    max_value=200,
                    value=int(check["default"]),
                    key=f"vmpro_{key}",
                    label_visibility="collapsed",
                )
                thresholds[key] = float(value)
                st.session_state[f"vmpro_{key}_saved"] = thresholds[key]
            else:
                unit = check["unit"].strip()
                step = 10.0 if unit == "Cr" else 0.25
                min_value = 10.0 if key == "cfo" else None
                value = control_col.number_input(
                    f"Threshold ({unit})",
                    value=float(check["default"]),
                    min_value=min_value,
                    step=step,
                    key=f"vmpro_{key}",
                    label_visibility="collapsed",
                )
                thresholds[key] = float(value)
                st.session_state[f"vmpro_{key}_saved"] = thresholds[key]

    per_check = vijay_malik_pro_passes(universe, thresholds)

    ranking = universe[["Symbol", "Industry"]].copy()
    ranking["Score"] = moat_score(per_check)
    for check in VIJAY_MALIK_PRO_CHECKS:
        ranking[check["label"]] = per_check[check["key"]]
    ranking = ranking.sort_values(["Score", "Symbol"], ascending=[False, True])

    search = st.text_input("Search by symbol or industry", key="vmpro_search")
    min_score = st.slider(
        "Minimum score", min_value=0, max_value=len(VIJAY_MALIK_PRO_CHECKS), value=8, key="vmpro_min_score"
    )

    filtered = ranking[ranking["Score"] >= min_score]
    if search:
        mask = filtered["Symbol"].str.contains(search, case=False, na=False) | filtered["Industry"].str.contains(
            search, case=False, na=False
        )
        filtered = filtered[mask]

    st.caption(f"{len(filtered)} of {len(ranking)} companies")

    check_labels = [check["label"] for check in VIJAY_MALIK_PRO_CHECKS]
    event = st.dataframe(
        style_tri_state(filtered, check_labels),
        use_container_width=True,
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        key="vmpro_table",
        column_config={
            "Score": st.column_config.ProgressColumn(min_value=0, max_value=len(VIJAY_MALIK_PRO_CHECKS), format="%d"),
            **tri_state_column_config(check_labels),
        },
    )
    drill_through(event, filtered)

    section("Industry-relative growth cutoffs")
    st.caption(
        "A separate calculation: Sales CAGR and Net Profit CAGR use each company's own industry's "
        "75th-percentile CAGR instead of the fixed thresholds above, falling back to those same values "
        "for industries with fewer than 5 peers with usable data. The other 7 checks are unchanged."
    )

    industry_thresholds = dict(thresholds)
    industry_thresholds["sales_cagr"] = industry_scalar_thresholds(
        universe, "Rev 10Y CAGR (%)", 0.75, fallback=thresholds["sales_cagr"]
    )
    industry_thresholds["net_cagr"] = industry_scalar_thresholds(
        universe, "Net 10Y CAGR (%)", 0.75, fallback=thresholds["net_cagr"]
    )
    industry_per_check = vijay_malik_pro_passes(universe, industry_thresholds)

    industry_ranking = universe[["Symbol", "Industry"]].copy()
    industry_ranking["Score"] = moat_score(industry_per_check)
    for check in VIJAY_MALIK_PRO_CHECKS:
        industry_ranking[check["label"]] = industry_per_check[check["key"]]
    industry_ranking = industry_ranking.sort_values(["Score", "Symbol"], ascending=[False, True])

    industry_search = st.text_input("Search by symbol or industry", key="vmpro_industry_search")
    industry_min_score = st.slider(
        "Minimum score", min_value=0, max_value=len(VIJAY_MALIK_PRO_CHECKS), value=8, key="vmpro_industry_min_score"
    )

    industry_filtered = industry_ranking[industry_ranking["Score"] >= industry_min_score]
    if industry_search:
        mask = industry_filtered["Symbol"].str.contains(industry_search, case=False, na=False) | industry_filtered[
            "Industry"
        ].str.contains(industry_search, case=False, na=False)
        industry_filtered = industry_filtered[mask]

    st.caption(f"{len(industry_filtered)} of {len(industry_ranking)} companies")

    event2 = st.dataframe(
        style_tri_state(industry_filtered, check_labels),
        use_container_width=True,
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        key="vmpro_industry_table",
        column_config={
            "Score": st.column_config.ProgressColumn(min_value=0, max_value=len(VIJAY_MALIK_PRO_CHECKS), format="%d"),
            **tri_state_column_config(check_labels),
        },
    )
    drill_through(event2, industry_filtered)


def render_net_net_tab(universe: pd.DataFrame) -> None:
    """Net-Net (Benjamin Graham NCAV) tab: two lists, each Market Cap below a
    Net Current Asset Value basis, sharing one Market Cap floor — same "two
    lists, one shared secondary filter" shape as render_ccp_tab, just with a
    floor instead of a bar-every-year check.
    """
    st.subheader("Net-Net")
    st.caption(
        "Benjamin Graham's Net-Net screen: Market Cap below Net Current Asset Value "
        "(current assets minus Total Liabilities excluding equity). Two lists, sharing the same "
        "Market Cap floor — one using all of OA as current assets, one using only Cash + Inventory + "
        "Receivables (a more conservative basis)."
    )

    mcap_cols = st.columns(2)
    min_mcap = mcap_cols[0].number_input("Min Market Cap (₹ Cr)", value=0.0, step=10.0, key="net_net_min_mcap")
    max_mcap = mcap_cols[1].number_input(
        "Max Market Cap (₹ Cr, 0 = no max)", value=0.0, step=10.0, key="net_net_max_mcap"
    )

    # Shadow-copy into a plain key, same fix as render_threshold_controls/render_ccp_tab,
    # so the Data Explorer page's Filters section reads the current setting reliably.
    # Max Market Cap has no such copy — it's a page-display filter only, not part of
    # the actual screen, so nothing else needs to read it.
    st.session_state["net_net_min_mcap_saved"] = min_mcap

    mcap_series = pd.to_numeric(universe["Market Cap (Cr)"], errors="coerce")
    mcap_floor_passes = scalar_metric_passes(mcap_series, min_mcap, "higher")

    search = st.text_input("Search by symbol or industry", key="net_net_search")

    lists = [
        ("Full Current Assets", "NCAV Latest (Cr)"),
        ("Cash + Inventory + Receivables", "NCAVCashInvRec Latest (Cr)"),
    ]
    for i, (label, ncav_col) in enumerate(lists):
        if i:
            section(label)
        else:
            st.subheader(label)
        combined = and_tri_state(net_net_passes(universe, ncav_col), mcap_floor_passes)
        passing = universe[combined == True].copy()  # noqa: E712 (NA/False must not match)
        passing["Discount to NCAV (%)"] = (
            (passing[ncav_col] - passing["Market Cap (Cr)"]) / passing[ncav_col] * 100
        ).round(2)
        passing = passing.sort_values("Discount to NCAV (%)", ascending=False)

        if max_mcap > 0:
            passing = passing[pd.to_numeric(passing["Market Cap (Cr)"], errors="coerce") <= max_mcap]

        if search:
            mask = passing["Symbol"].str.contains(search, case=False, na=False) | passing[
                "Industry"
            ].str.contains(search, case=False, na=False)
            passing = passing[mask]

        st.caption(f"**{len(passing)}** of {len(universe)} companies pass")

        display_cols = ["Symbol", "Industry", ncav_col, "Market Cap (Cr)", "Discount to NCAV (%)"]
        net_net_table = passing[display_cols]
        event = st.dataframe(
            style_diverging(net_net_table.style, ["Discount to NCAV (%)"]),
            use_container_width=True,
            hide_index=True,
            on_select="rerun",
            selection_mode="single-row",
            key=f"net_net_{label}_table",
            column_config={
                ncav_col: st.column_config.NumberColumn(format="₹ %,.2f"),
                "Market Cap (Cr)": st.column_config.NumberColumn(format="₹ %,.2f"),
                "Discount to NCAV (%)": st.column_config.NumberColumn(format="%.2f%%"),
            },
        )
        drill_through(event, passing)


def render_vantage_tab(universe: pd.DataFrame) -> None:
    """Vantage (Sanjay Bakshi's banker's-valuation) tab: value a company the
    way a banker sizing up collateral would (decay-weighted 10Y CFO/Interest
    -> a loan capacity + cash -> a Total Value), then flag it when Market Cap
    sits inside a configurable multiple-of-that-value range. No industry
    percentile — fixed, user-adjustable thresholds, same as CCP/Vijay Malik.
    """
    st.subheader("Vantage")
    st.caption(
        "Sanjay Bakshi's Vantage analysis: decay-weighted 10-year CFO and Interest give a Cashflow, "
        "1/3 of which is Interest Serviceable; dividing by the lending rate gives the Loan a banker would be "
        "happy to extend; adding Cash gives Total Value. Passes when Market Cap / Total Value (the \"Multiple\") "
        "falls strictly between the two bounds below — the lower bound rules out a negative Total Value "
        "(Loan swamps Cash) ever masquerading as \"cheap\"."
    )

    col1, col2 = st.columns(2)
    decay = col1.slider("Recency decay (per year back)", min_value=0.0, max_value=1.0, value=0.85, step=0.05, key="vantage_decay")
    rate_pct = col2.number_input("Corporate lending rate (%)", value=10.0, step=0.5, key="vantage_rate")

    col3, col4 = st.columns(2)
    min_threshold = col3.number_input("Min Price Multiple", value=0.0, step=0.1, key="vantage_min_threshold")
    max_threshold = col4.number_input("Max Price Multiple", value=1.0, step=0.1, key="vantage_max_threshold")

    # Shadow-copy into plain keys, same fix as every other screen's controls,
    # so the Data Explorer page's Filters section and Vantage block read the
    # current setting reliably.
    st.session_state["vantage_decay_saved"] = decay
    st.session_state["vantage_rate_saved"] = rate_pct / 100
    st.session_state["vantage_min_threshold_saved"] = min_threshold
    st.session_state["vantage_max_threshold_saved"] = max_threshold

    vm = vantage_metrics(universe, decay, rate_pct / 100)
    above_min = scalar_metric_passes(vm["Multiple"], min_threshold, "higher")
    below_max = scalar_metric_passes(vm["Multiple"], max_threshold, "lower")
    passes = and_tri_state(above_min, below_max)

    combined = universe[["Symbol", "Industry", "Market Cap (Cr)"]].join(vm)
    passing = combined[passes == True].copy()  # noqa: E712 (NA/False must not match)
    passing = passing.sort_values("Multiple", ascending=True)

    search = st.text_input("Search by symbol or industry", key="vantage_search")
    if search:
        mask = passing["Symbol"].str.contains(search, case=False, na=False) | passing[
            "Industry"
        ].str.contains(search, case=False, na=False)
        passing = passing[mask]

    st.caption(f"**{len(passing)}** of {len(universe)} companies pass")

    display_cols = ["Symbol", "Industry", "WA CFO (Cr)", "WA Interest (Cr)", "Total Value (Cr)", "Market Cap (Cr)", "Multiple"]
    event = st.dataframe(
        passing[display_cols],
        use_container_width=True,
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        key="vantage_table",
        column_config={
            "WA CFO (Cr)": st.column_config.NumberColumn(format="₹ %,.2f"),
            "WA Interest (Cr)": st.column_config.NumberColumn(format="₹ %,.2f"),
            "Total Value (Cr)": st.column_config.NumberColumn(format="₹ %,.2f"),
            "Market Cap (Cr)": st.column_config.NumberColumn(format="₹ %,.2f"),
            "Multiple": st.column_config.NumberColumn(format="%.2f"),
        },
    )
    drill_through(event, passing)


def render_magic_formula_tab(universe: pd.DataFrame) -> None:
    """Magic Formula (Joel Greenblatt) tab: rank companies by Earnings Yield
    and by Return on Capital, sum the ranks, rank that sum, show the top 10.
    Two rankings sharing one Market Cap floor — "plain WC" ROC vs. "ex cash"
    ROC — same "two lists, one shared pre-filter" shape as Net-Net.
    """
    st.subheader("Magic Formula")
    st.caption(
        "Joel Greenblatt's Magic Formula: rank companies by Earnings Yield and by Return on Capital, add the two "
        "ranks into a Total Rank, then rank that sum (lower is better). Earnings Yield = operating EBIT (TTM) ÷ "
        "(Market Cap + Debt − Cash). Return on Capital = operating EBIT ÷ (Net Block + Working Capital), with or "
        "without cash; companies whose capital is zero or negative aren't ranked. Other income is excluded; "
        "financial, power and utility companies are excluded."
    )

    mcap_cols = st.columns(2)
    min_market_cap = mcap_cols[0].number_input(
        "Min Market Cap (₹ Cr)", value=MAGIC_FORMULA_DEFAULT_MIN_MARKET_CAP, step=10.0, key="magic_formula_min_market_cap"
    )
    max_market_cap = mcap_cols[1].number_input(
        "Max Market Cap (₹ Cr, 0 = no max)", value=0.0, step=10.0, key="magic_formula_max_market_cap"
    )

    # Shadow-copy into a plain key, same fix as every other screen's controls,
    # so the Data Explorer page's Filters section reads the current setting reliably.
    # Max Market Cap has no such copy — it's a page-display filter only, not part of
    # the actual screen (every company's Magic Rank is computed from Min alone).
    st.session_state["magic_formula_min_market_cap_saved"] = min_market_cap

    for i, (basis, label) in enumerate(MAGIC_FORMULA_BASES.items()):
        if i:
            section(label)
        else:
            st.subheader(label)
        ranked = magic_formula_ranking(universe, basis, min_market_cap)
        st.caption(f"Top 10 of **{len(ranked)}** eligible companies")

        display_ranked = ranked
        if max_market_cap > 0:
            display_ranked = display_ranked[
                pd.to_numeric(display_ranked["Market Cap (Cr)"], errors="coerce") <= max_market_cap
            ]
            st.caption(f"Showing top {min(10, len(display_ranked))} of {len(display_ranked)} after the Max Market Cap display filter")
        top10 = display_ranked.head(10)

        display_cols = [
            "Symbol", "Industry", "Earnings Yield (%)", "ROC (%)", "EY Rank", "ROC Rank", "Magic Rank",
            "EBIT Basis", "OI share (%)", "Flag",
        ]
        event = st.dataframe(
            top10[display_cols],
            use_container_width=True,
            hide_index=True,
            on_select="rerun",
            selection_mode="single-row",
            key=f"magic_formula_{label}_table",
            column_config={
                "Earnings Yield (%)": st.column_config.NumberColumn(format="%.2f%%"),
                "ROC (%)": st.column_config.NumberColumn(format="%,.2f%%"),
                "OI share (%)": st.column_config.NumberColumn(
                    format="%.0f%%", help="Latest annual other income as a share of PBIT. Not used in the ranking."
                ),
            },
        )
        drill_through(event, top10)

        excluded = magic_formula_excluded(universe, basis, min_market_cap)
        with st.expander(f"Excluded ({len(excluded)} above the Market Cap floor)"):
            counts = excluded["Exclusion"].value_counts().reindex(MAGIC_FORMULA_EXCLUSION_REASONS).fillna(0).astype(int)
            st.caption(" · ".join(f"{reason}: {count}" for reason, count in counts.items()))
            st.dataframe(
                excluded[["Symbol", "Industry", "Sector", "Market Cap (Cr)", "Exclusion", "EBIT Used (Cr)", "EV (Cr)", "Capital (Cr)"]]
                .sort_values(["Exclusion", "Market Cap (Cr)"], ascending=[True, False]),
                use_container_width=True,
                hide_index=True,
                column_config={
                    "Market Cap (Cr)": st.column_config.NumberColumn(format="%,.0f"),
                    "EBIT Used (Cr)": st.column_config.NumberColumn(format="%,.0f"),
                    "EV (Cr)": st.column_config.NumberColumn(format="%,.0f"),
                    "Capital (Cr)": st.column_config.NumberColumn(format="%,.0f"),
                },
            )


def render_relative_valuation_tab(universe: pd.DataFrame) -> None:
    """Relative Valuation tab: flag companies whose P/E sits below a chosen
    percentile of their own Basic Industry peers (default: bottom quartile) —
    the first screen to read the Market sheet's PE at all. A thin Basic
    Industry (too few peers with a usable P/E) falls back to a flat default
    bar, same as every MOAT_METRIC_CONFIG screen's own fallback — see
    relative_valuation_passes(). A Market Cap floor filters out illiquid
    micro-caps, same rationale Net-Net already established.
    """
    st.subheader("Relative Valuation")
    st.caption(
        "Flags companies whose P/E is cheaper than a chosen percentile of their own Basic Industry peers "
        "(default: bottom quartile). Loss-making companies (negative/zero P/E) are excluded — a P/E "
        "isn't meaningful there. A Market Cap floor filters out illiquid micro-caps, same as Net-Net."
    )

    col1, col2 = st.columns(2)
    percentile_pct = col1.slider(
        "Basic Industry percentile (cheaper than)", min_value=5, max_value=50, value=25, step=5, key="relval_percentile"
    )
    min_market_cap = col2.number_input(
        "Min Market Cap (₹ Cr)", value=0.0, step=10.0, key="relval_min_market_cap"
    )
    percentile = percentile_pct / 100

    # Shadow-copy into plain keys, same fix as every other screen's controls,
    # so the Data Explorer page's Filters section reads the current setting reliably.
    st.session_state["relval_percentile_saved"] = percentile
    st.session_state["relval_min_market_cap_saved"] = min_market_cap

    core_passes, thresholds = relative_valuation_passes(universe, percentile)
    mcap_series = pd.to_numeric(universe["Market Cap (Cr)"], errors="coerce")
    mcap_floor_passes = scalar_metric_passes(mcap_series, min_market_cap, "higher")
    combined = and_tri_state(core_passes, mcap_floor_passes)

    passing_mask = combined == True  # noqa: E712 (NA/False must not match)
    passing = universe[passing_mask].copy()
    passing["Basic Industry PE Threshold"] = thresholds[passing_mask].round(2)
    passing["Discount (%)"] = (
        (passing["Basic Industry PE Threshold"] - passing["PE"]) / passing["Basic Industry PE Threshold"] * 100
    ).round(2)
    passing = passing.sort_values("Discount (%)", ascending=False)

    search = st.text_input("Search by symbol or industry", key="relval_search")
    if search:
        mask = passing["Symbol"].str.contains(search, case=False, na=False) | passing[
            "Industry"
        ].str.contains(search, case=False, na=False)
        passing = passing[mask]

    st.caption(f"**{len(passing)}** of {len(universe)} companies pass")

    display_cols = ["Symbol", "Industry", "PE", "Basic Industry PE Threshold", "Market Cap (Cr)", "Discount (%)"]
    event = st.dataframe(
        style_diverging(passing[display_cols].style, ["Discount (%)"]),
        use_container_width=True,
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        key="relative_valuation_table",
        column_config={
            "PE": st.column_config.NumberColumn(format="%.2f"),
            "Basic Industry PE Threshold": st.column_config.NumberColumn(format="%.2f"),
            "Market Cap (Cr)": st.column_config.NumberColumn(format="₹ %,.2f"),
            "Discount (%)": st.column_config.NumberColumn(format="%.2f%%"),
        },
    )
    drill_through(event, passing)


def render_market_share_tab(universe: pd.DataFrame) -> None:
    """Market Share tab: two lists — Growing and Declining — flagging
    companies whose revenue share of their own Basic Industry has moved by
    more than a fixed pp bar over the last 3-years-vs-prior-3-years window
    (same window as the Industries page's market share movements). Unlike
    Moats/Relative Valuation, the threshold here is a flat pp number, not an
    industry percentile — Share Δ is already industry-relative by
    construction (a share of that company's own group's revenue), so a flat
    bar is the right lens, same reasoning CCP/Vijay Malik/Net-Net use for
    their own fixed thresholds.
    """
    st.subheader("Market Share")
    st.caption(
        "Within each company's own Basic Industry — the tightest, truest peer group of the 4 classification "
        "levels — Share Δ (pp) is the median of its own revenue share across the last 3 fiscal years minus "
        "the median across the 3 years before that. Two independent lists, each with its own threshold."
    )

    col1, col2 = st.columns(2)
    growing_threshold = col1.number_input(
        "Growing: Share Δ above (pp)", value=1.0, step=0.5, key="market_share_growing_threshold"
    )
    declining_threshold = col2.number_input(
        "Declining: Share Δ below (pp)", value=-1.0, step=0.5, key="market_share_declining_threshold"
    )

    # Shadow-copy into plain keys, same fix as every other screen's controls,
    # so Data Explorer's Filters section and Portfolio's screen overlay/Market
    # share section read the current setting reliably.
    st.session_state["market_share_growing_threshold_saved"] = growing_threshold
    st.session_state["market_share_declining_threshold_saved"] = declining_threshold

    summary = company_market_share_summary(universe)
    search = st.text_input("Search by symbol or Basic Industry", key="market_share_search")

    lists = [
        ("Growing", scalar_metric_passes(summary["Share Δ (pp)"], growing_threshold, "higher"), False),
        ("Declining", scalar_metric_passes(summary["Share Δ (pp)"], declining_threshold, "lower"), True),
    ]
    for i, (label, passes, ascending) in enumerate(lists):
        if i:
            section(label)
        else:
            st.subheader(label)
        subset = summary[passes == True].sort_values("Share Δ (pp)", ascending=ascending)  # noqa: E712
        if search:
            mask = subset["Symbol"].str.contains(search, case=False, na=False) | subset[
                "Basic Industry"
            ].str.contains(search, case=False, na=False)
            subset = subset[mask]

        st.caption(f"**{len(subset)}** of {len(summary)} companies with reliable peer data")

        event = st.dataframe(
            subset,
            use_container_width=True,
            hide_index=True,
            on_select="rerun",
            selection_mode="single-row",
            key=f"market_share_{label}_table",
            column_config={
                "Current Share (%)": st.column_config.NumberColumn(format="%.2f%%"),
                "Share Δ (pp)": st.column_config.NumberColumn(format="%.2f"),
            },
        )
        drill_through(event, subset)


def render_underestimated_tab(universe: pd.DataFrame) -> None:
    """Underestimated tab (SPEC - Underestimated screen.md): gated, then
    ranked — every one of 14 (non-financial) or 7-shared+3 (financial) gates
    must pass before a company is ranked by cheapness. There's no 0-N score
    here, unlike every other multi-check tab, so this follows render_ccp_tab's
    shape (plain sliders/number_inputs, no industry-percentile toggle —
    every threshold is a fixed, manual bar by design), not
    render_vijay_malik_pro_tab's (which has a score to rank by).
    """
    st.subheader("Underestimated")
    st.caption(
        "Finds companies growing consistently, with real (cash-backed) growth, that the market hasn't "
        "re-rated yet. Every gate below must pass — low P/E alone isn't the goal — then survivors are "
        "ranked by cheapness (PEG and P/E or P/B relative to industry peers). Strict 7-year window: a "
        "company without the full history fails outright, with no shorter fallback. Separate, weaker "
        "rules for Financial Services (banks, NBFCs, capital markets, insurers, fintech)."
    )

    thresholds: dict = {}
    with st.expander("Configure thresholds"):
        st.markdown("**Non-financials** (gates 1–7 below are shared with the financial track)")
        for check in UNDERESTIMATED_CHECKS:
            key = check["key"]
            label_col, control_col = st.columns([2, 5])
            label_col.markdown(f"**{check['label']}**")
            if check["unit"] == "%":
                value = control_col.slider(
                    "Threshold (%)", min_value=0, max_value=100, value=int(check["default"]),
                    key=f"underestimated_{key}", label_visibility="collapsed",
                )
            elif key in ("rev_consistency", "profit_consistency"):
                value = control_col.slider(
                    "Years up (of 7)", min_value=0, max_value=7, value=int(check["default"]),
                    key=f"underestimated_{key}", label_visibility="collapsed",
                )
            elif check["unit"] == "Cr":
                value = control_col.number_input(
                    "Threshold (₹ Cr)", value=float(check["default"]), step=10.0,
                    key=f"underestimated_{key}", label_visibility="collapsed",
                )
            else:  # "x" multiples: cash_backing, low_debt, cyclical_multiple
                value = control_col.number_input(
                    "Threshold (x)", value=float(check["default"]), step=0.05,
                    key=f"underestimated_{key}", label_visibility="collapsed",
                )
            thresholds[key] = float(value)
            st.session_state[f"underestimated_{key}_saved"] = thresholds[key]

        st.markdown("**Financials only**")
        for check in UNDERESTIMATED_FIN_CHECKS:
            key = check["key"]
            label_col, control_col = st.columns([2, 5])
            label_col.markdown(f"**{check['label']}**")
            value = control_col.slider(
                "Threshold (%)", min_value=0, max_value=100, value=int(check["default"]),
                key=f"underestimated_{key}", label_visibility="collapsed",
            )
            thresholds[key] = float(value)
            st.session_state[f"underestimated_{key}_saved"] = thresholds[key]

    section("Funnel")
    st.caption("Companies remaining after each gate, per track — shows which rule is doing the cutting.")
    funnel = underestimated_funnel(universe, thresholds)
    st.dataframe(funnel, use_container_width=True, hide_index=True)

    nonfin_frame, fin_frame = underestimated_ranking(universe, thresholds)
    search = st.text_input("Search by symbol or Basic Industry", key="underestimated_search")

    def _filtered(frame: pd.DataFrame) -> pd.DataFrame:
        if not search:
            return frame
        mask = frame["Symbol"].str.contains(search, case=False, na=False) | frame[
            "Basic Industry"
        ].str.contains(search, case=False, na=False)
        return frame[mask]

    flag_cols = ["Below peer median", "PEG ≤ 1"]

    section("Non-financials")
    filtered_nonfin = _filtered(nonfin_frame)
    st.caption(f"**{len(filtered_nonfin)}** of {len(nonfin_frame)} gate survivors shown (of {len(universe)} companies)")
    event = st.dataframe(
        style_tri_state(filtered_nonfin, flag_cols),
        use_container_width=True,
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        key="underestimated_nonfin_table",
        column_config={
            "Market Cap (Cr)": st.column_config.NumberColumn(format="₹ %,.2f"),
            "Rev 7Y CAGR (%)": st.column_config.NumberColumn(format="%.2f%%"),
            "Net 7Y CAGR (%)": st.column_config.NumberColumn(format="%.2f%%"),
            "ROCE ex-cash 7Y median (%)": st.column_config.NumberColumn(format="%.2f%%"),
            "CFO/Net (%)": st.column_config.NumberColumn(format="%.2f%%"),
            "Own P/E": st.column_config.NumberColumn(format="%.2f"),
            "Relative P/E": st.column_config.NumberColumn(format="%.2f"),
            "PEG": st.column_config.NumberColumn(format="%.2f"),
            **tri_state_column_config(flag_cols),
        },
    )
    drill_through(event, filtered_nonfin)

    section("Financials")
    st.caption(
        "Weaker than the non-financial track: the workbook has no bad-loan, margin or capital-adequacy "
        "data. Insurers are not well served by these rules."
    )
    filtered_fin = _filtered(fin_frame)
    st.caption(f"**{len(filtered_fin)}** of {len(fin_frame)} gate survivors shown")
    event2 = st.dataframe(
        style_tri_state(filtered_fin, flag_cols),
        use_container_width=True,
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        key="underestimated_fin_table",
        column_config={
            "Market Cap (Cr)": st.column_config.NumberColumn(format="₹ %,.2f"),
            "Rev 7Y CAGR (%)": st.column_config.NumberColumn(format="%.2f%%"),
            "Net 7Y CAGR (%)": st.column_config.NumberColumn(format="%.2f%%"),
            "ROE 7Y median (%)": st.column_config.NumberColumn(format="%.2f%%"),
            "CFO/Net (%)": st.column_config.NumberColumn(format="%.2f%%"),
            "Own P/B": st.column_config.NumberColumn(format="%.2f"),
            "Relative P/B": st.column_config.NumberColumn(format="%.2f"),
            "PEG": st.column_config.NumberColumn(format="%.2f"),
            **tri_state_column_config(flag_cols),
        },
    )
    drill_through(event2, filtered_fin)


def render_insights_tab(universe: pd.DataFrame, sheets: dict) -> None:
    """Insights tab: two visualizations answering questions no single
    pass/fail screen can — where a company sits relative to peers on two
    continuous axes at once (quality vs valuation), and how selective the
    current thresholds are / where your own holdings sit in that spread.
    Industry-level comparisons (heatmap, spread) live on the standalone
    Industries page instead — this tab is company-level only.
    """
    st.subheader("Insights")
    st.caption("Chart-first views across the whole universe, built on top of the screens above and your current threshold settings.")

    # Reads the same plain "_saved" shadow keys every other screen's widgets
    # copy themselves into on every run — see overrides.resolve_overrides.
    # Read here from within screens.py itself since this tab's body still
    # executes after every other tab's widgets have already run this pass.
    overrides = resolve_overrides(st.session_state)

    st.subheader("Quality vs Valuation")
    st.caption(
        "Every company's P/E against a quality metric of your choice, colored by whether it currently clears "
        "the Relative Valuation screen. Scoped to one industry at a time — coloring by Industry instead would "
        "need far more hues than a legend can hold."
    )

    qcol1, qcol2, qcol3 = st.columns(3)
    quality_label = qcol1.selectbox(
        "Quality metric", list(QUALITY_METRIC_OPTIONS.keys()), key="insights_quality_metric"
    )
    industry_options = ["All industries"] + sorted(universe["Industry"].dropna().unique())
    industry_choice = qcol2.selectbox("Industry", industry_options, key="insights_scatter_industry")
    max_pe = qcol3.number_input("Max P/E to show (0 = no max)", value=0.0, step=5.0, key="insights_scatter_max_pe")

    quality_row = QUALITY_METRIC_OPTIONS[quality_label]
    scoped_universe = universe if industry_choice == "All industries" else universe[universe["Industry"] == industry_choice]
    scatter_frame = relative_valuation_scatter_frame(scoped_universe, quality_row, max_pe or None)

    if scatter_frame.empty:
        st.caption("Not enough data")
    else:
        relval_passes, _ = relative_valuation_passes(universe, overrides["relative_valuation"]["percentile"])
        scatter_frame = scatter_frame.join(relval_passes.rename("_relval_passes"))
        scatter_frame["Cheap vs Industry"] = scatter_frame["_relval_passes"].apply(
            lambda v: "Below industry percentile" if v is True else "Not below"
        )
        quality_col = f"{quality_row} Y1 (%)"
        render_scatter_chart(
            scatter_frame,
            x_field="PE",
            y_field=quality_col,
            size_field="Market Cap (Cr)",
            color_field="Cheap vs Industry",
            color_domain=["Below industry percentile", "Not below"],
            color_range=[STATUS_GOOD, STATUS_MUTED],
            tooltip_fields=["Symbol", "Industry", "PE", quality_col, "Market Cap (Cr)"],
        )

    section("Score distribution")
    st.caption(
        "How selective the current thresholds are, and — if you have a Portfolio sheet — where your own "
        "holdings sit in that spread."
    )

    score_choice = st.selectbox(
        "Score", ["Moats Score (0-7)", "Vijay Malik Pro Score (0-9)"], key="insights_score_choice"
    )
    shared = compute_universe_screens(universe, overrides)

    if score_choice.startswith("Moats"):
        insights_moats_configs = {k: v for k, v in MOAT_METRIC_CONFIG.items() if v["group"] == "moats"}
        score_series = moat_score({key: shared["moat"][key][1] for key in insights_moats_configs})
    else:
        score_series = moat_score(shared["vijay_malik_pro"]["per_check"])

    score_by_symbol = score_series.copy()
    score_by_symbol.index = universe.loc[score_by_symbol.index, "Symbol"]

    holdings = portfolio_view(sheets)
    markers = None
    if not holdings.empty:
        markers = {
            symbol: score_by_symbol[symbol] for symbol in holdings["Symbol"] if symbol in score_by_symbol.index
        }

    render_histogram_chart(score_series, markers=markers)


def _funnel_setting(key: str):
    """The Nalanda Funnel's current value for one NALANDA_FUNNEL_DEFAULTS key
    (its `_saved` shadow copy, else the default) — used as each widget's
    starting value, so a setting survives a trip to another page."""
    return st.session_state.get(f"nalanda_funnel_{key}_saved", NALANDA_FUNNEL_DEFAULTS[key])


def _save_funnel_setting(key: str, value) -> None:
    st.session_state[f"nalanda_funnel_{key}_saved"] = value


def _funnel_controls_o1(col) -> None:
    c1, c2, c3 = col.columns(3)
    for widget_col, key, label in [
        (c1, "o1_government", "Government-owned"),
        (c2, "o1_mnc", "MNC subsidiary"),
        (c3, "o1_diversified", "Diversified / holdco"),
    ]:
        _save_funnel_setting(
            key, widget_col.checkbox(label, value=bool(_funnel_setting(key)), key=f"nalanda_funnel_{key}")
        )


def _funnel_controls_o2(col) -> None:
    _save_funnel_setting("o2_min_holding", col.number_input(
        "Min promoter holding (%)", min_value=0.0, max_value=100.0, step=1.0,
        value=float(_funnel_setting("o2_min_holding")), key="nalanda_funnel_o2_min_holding",
        help="Proxy, not from the book. Applies to Indian promoters and non-MNC foreign promoters only; "
        "every other owner type passes (n/a).",
    ))


def _funnel_controls_o3(col) -> None:
    _save_funnel_setting("o3_max_pledge", col.number_input(
        "Max pledged (% of promoter holding)", min_value=0.0, max_value=100.0, step=1.0,
        value=float(_funnel_setting("o3_max_pledge")), key="nalanda_funnel_o3_max_pledge",
        help="Proxy, not from the book. Companies with no promoter holding pass (n/a).",
    ))


def _funnel_controls_o4(col) -> None:
    _save_funnel_setting("o4_max_selling", col.number_input(
        "Max promoter selling (pp, about a year)", min_value=0.0, max_value=100.0, step=0.5,
        value=float(_funnel_setting("o4_max_selling")), key="nalanda_funnel_o4_max_selling",
        help="Proxy, not from the book. Fails if the change in promoter holding is below minus this. "
        "Companies with no promoter holding pass (n/a).",
    ))


def _funnel_controls_o5(col) -> None:
    c1, c2, c3, c4 = col.columns(4)
    use_c6 = c1.checkbox(
        "Include C6 (asset growth)", value=bool(_funnel_setting("o5_use_c6")), key="nalanda_funnel_o5_use_c6",
        help="Off by default: rapid asset growth penalises exactly the compounders this screen looks for.",
    )
    n_components = 6 if use_c6 else 5
    # Keyed by the component count, so toggling C6 resets the cut-off to its
    # own default (4 of 5, or 5 of 6) instead of carrying the old value over.
    cutoff = c2.slider(
        "Flag a year at score ≥", min_value=1, max_value=n_components, value=n_components - 1,
        key=f"nalanda_funnel_o5_cutoff_{n_components}",
    )
    years = c3.slider("Years checked (N)", min_value=1, max_value=3, value=int(_funnel_setting("o5_years")),
                      key="nalanda_funnel_o5_years")
    if years > 1:
        min_flagged = c4.slider(
            "Fail if flagged years ≥ (M)", min_value=1, max_value=years,
            value=min(int(_funnel_setting("o5_min_flagged")), years), key="nalanda_funnel_o5_min_flagged",
        )
    else:
        min_flagged = 1
        c4.caption("Fails if that one year is flagged (M = 1).")
    _save_funnel_setting("o5_use_c6", use_c6)
    _save_funnel_setting("o5_cutoff", cutoff)
    _save_funnel_setting("o5_years", years)
    _save_funnel_setting("o5_min_flagged", min_flagged)


def _funnel_controls_d1(col) -> None:
    c1, c2, c3, c4 = col.columns(4)
    mode = c1.radio(
        "Test", D1_MODES, index=D1_MODES.index(_funnel_setting("d1_mode")), horizontal=True,
        key="nalanda_funnel_d1_mode",
        help="D/E: borrowings / net worth at or below the cap. Net cash: borrowings at or below cash. "
        "Borrowings are whatever the data vendor reports, so lease liabilities may be included. "
        "Financials pass (n/a); a negative net worth always fails.",
    )
    max_de = c2.number_input(
        "Max D/E (%)", min_value=0.0, max_value=500.0, step=5.0, value=float(_funnel_setting("d1_max_de")),
        key="nalanda_funnel_d1_max_de", help="30% = 0.3x, the highest debt/equity among Nalanda's holdings.",
        disabled=mode != "D/E",
    )
    every_year = c3.checkbox(
        "Every year", value=bool(_funnel_setting("d1_every_year")), key="nalanda_funnel_d1_every_year",
        disabled=mode != "D/E", help="D/E mode only: the cap (and a positive net worth) must hold in each of the last N years.",
    )
    every_year_n = c4.slider(
        "Last N years", min_value=2, max_value=10, value=int(_funnel_setting("d1_every_year_n")),
        key="nalanda_funnel_d1_every_year_n", disabled=mode != "D/E" or not every_year,
    )
    _save_funnel_setting("d1_mode", mode)
    _save_funnel_setting("d1_max_de", max_de)
    _save_funnel_setting("d1_every_year", every_year)
    _save_funnel_setting("d1_every_year_n", every_year_n)


# One control row per NALANDA_RISK_GATES entry; a new gate adds one here.
FUNNEL_GATE_CONTROLS = {
    "O1": _funnel_controls_o1,
    "O2": _funnel_controls_o2,
    "O3": _funnel_controls_o3,
    "O4": _funnel_controls_o4,
    "O5": _funnel_controls_o5,
    "D1": _funnel_controls_d1,
}


def render_nalanda_funnel_tab(universe: pd.DataFrame) -> None:
    """Nalanda Funnel tab (SPEC - Nalanda's F risk gates (owners and
    accounts).md): Pulak Prasad's "avoid big risks" gates first, then a ROCE
    quality filter, as one funnel and one result table. Every verdict comes
    from data_loader.nalanda_funnel(), fed by the same `_saved` settings
    resolve_overrides() hands Data Explorer, Portfolio and the snapshot — so
    this tab and those pages can never disagree. Its ROCE slider has its own
    keys (prefix "nalanda_funnel_"), independent of the Nalanda's F tab.
    """
    st.subheader("Nalanda Funnel")
    st.caption(
        "Pulak Prasad (Nalanda Capital), *What I Learned About Investing from Darwin*: avoid big risks first, "
        "then require quality. Every enabled gate must pass, then the ROCE filter. Both stages are plain AND "
        "filters, so the order only changes how the counts read, not who survives."
    )

    st.markdown("**Stage 1: Avoid big risks**")
    st.caption(
        "Chapter 1, \"Don't align with unaligned owners\", names three: government-owned businesses, listed "
        "subsidiaries of global giants (MNCs) and conglomerates (O1). The debt rule (D1) is also the book's. "
        "O2–O4 (promoter holding, pledging, selling) and O5 (Montier's C-score) are proxies for \"crooks\", "
        "not from the book. Ownership data comes from the Industry sheet's ownership columns."
    )
    with st.expander("Configure risk gates"):
        for gate in NALANDA_RISK_GATES:
            label_col, controls_col = st.columns([2, 5])
            enabled_key = gate["enabled_key"]
            enabled = label_col.checkbox(
                f"**{gate['key']}** {gate['label']}", value=bool(_funnel_setting(enabled_key)),
                key=f"nalanda_funnel_{enabled_key}",
            )
            _save_funnel_setting(enabled_key, enabled)
            FUNNEL_GATE_CONTROLS[gate["key"]](controls_col)
            if not enabled:
                controls_col.caption("Gate off: every company passes it.")

    st.markdown("**Stage 2: Quality (ROCE)**")
    current_filter = _funnel_setting("roce_filter")
    # Options are positions, not the filter keys themselves: the last choice
    # is None ("risk gates only"), which a selectbox would read as "nothing
    # selected".
    filter_position = st.selectbox(
        "ROCE filter",
        range(len(NALANDA_FUNNEL_ROCE_FILTERS)),
        index=NALANDA_FUNNEL_ROCE_FILTERS.index(current_filter) if current_filter in NALANDA_FUNNEL_ROCE_FILTERS else 0,
        format_func=lambda i: nalanda_funnel_roce_label(NALANDA_FUNNEL_ROCE_FILTERS[i]),
        key="nalanda_funnel_roce_filter",
        help="The same four filters as the Nalanda's F tab, with their own threshold here.",
    )
    roce_filter = NALANDA_FUNNEL_ROCE_FILTERS[filter_position]
    _save_funnel_setting("roce_filter", roce_filter)
    if roce_filter:
        render_threshold_controls(
            universe, roce_filter, MOAT_METRIC_CONFIG[roce_filter], allow_industry=False, key_prefix="nalanda_funnel_"
        )

    funnel = nalanda_funnel(universe, resolve_nalanda_funnel_settings(st.session_state))
    counts = nalanda_funnel_counts(funnel)

    line = f"**{counts['total']:,}** companies → **{counts['risk_pass']:,}** pass risk gates"
    if funnel["roce_config"] is not None:
        line += (
            f" → **{counts['final_pass']:,}** also pass {funnel['roce_config']['label']} "
            f"> {funnel['roce_threshold']:g}%"
        )
    st.markdown(line)
    gate_counts = " · ".join(f"{key} {n:,}" for key, n in counts["gate_fails"].items())
    st.caption(
        f"Failing each gate: {gate_counts} · not enough data {counts['risk_unknown']:,}. "
        "A company failing several gates counts under each."
    )

    show_col, search_col = st.columns([3, 2])
    saved_show = st.session_state.get("nalanda_funnel_show_saved", NALANDA_FUNNEL_SHOW_OPTIONS[0])
    show = show_col.radio(
        "Show", NALANDA_FUNNEL_SHOW_OPTIONS, index=NALANDA_FUNNEL_SHOW_OPTIONS.index(saved_show), horizontal=True,
        key="nalanda_funnel_show",
    )
    st.session_state["nalanda_funnel_show_saved"] = show
    search = search_col.text_input("Search by symbol or industry", key="nalanda_funnel_search")

    table = nalanda_funnel_table(universe, funnel)
    table = table[nalanda_funnel_view_mask(funnel, show)]
    if search:
        mask = table["Symbol"].str.contains(search, case=False, na=False) | table["Industry"].str.contains(
            search, case=False, na=False
        )
        table = table[mask]
    verdict_col, value_col, year_cols = nalanda_funnel_roce_columns(funnel)
    if show == "Final list" and value_col is not None:
        table = table.sort_values(value_col, ascending=False, na_position="last")
    else:
        table = table.sort_values("Symbol")
    table = table.reset_index(drop=True)
    st.caption(f"{len(table):,} companies shown. Click a row to open it in the Data Explorer.")

    tri_state_cols = [nalanda_gate_column(g) for g in NALANDA_RISK_GATES] + ["Risk gates passed", "Final"]
    if verdict_col is not None:
        tri_state_cols.insert(-1, verdict_col)
    percent_cols = ["Promoter holding", "Pledged percentage"] + ([value_col] if value_col else []) + year_cols
    column_config = {c: st.column_config.NumberColumn(format="%.2f%%") for c in percent_cols}
    column_config["Change in promoter holding"] = st.column_config.NumberColumn(format="%+.2f pp")
    column_config.update(tri_state_column_config(tri_state_cols))
    # Styler's per-cell callbacks are fine for a few hundred rows; for the
    # full universe ("All") show the same labels without the colors.
    if len(table) <= 1000:
        shown = style_tri_state(table, tri_state_cols)
    else:
        shown = table.copy()
        for c in tri_state_cols:
            shown[c] = shown[c].map(lambda v: "✓ Pass" if v is True else ("✗ Fail" if v is False else "—"))
    event = st.dataframe(
        shown,
        use_container_width=True,
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        key="nalanda_funnel_table",
        column_config=column_config,
    )
    drill_through(event, table)


moats_configs = {k: v for k, v in MOAT_METRIC_CONFIG.items() if v["group"] == "moats"}
nalanda_configs = {k: v for k, v in MOAT_METRIC_CONFIG.items() if v["group"] == "nalanda"}

(
    tab_overview, tab_magic_formula, tab_vijay_malik, tab_ccp, tab_underestimated, tab_more,
) = st.tabs(["Overview", "Magic Formula", "Vijay Malik", "CCP", "Underestimated", "More screens"])
with tab_more:
    (
        tab_ssgr, tab_moats, tab_nalanda, tab_nalanda_funnel, tab_vijay_malik_pro, tab_net_net, tab_vantage,
        tab_relative_valuation, tab_market_share, tab_insights,
    ) = st.tabs([
        "SSGR", "Moats", "Nalanda's F", "Nalanda Funnel", "Vijay Malik Pro", "Net-Net", "Vantage", "Relative Valuation",
        "Market Share", "Insights",
    ])

with tab_ssgr:
    st.subheader("SSGR Screen")
    st.caption("Self-Sustainable Growth Rate vs. 10-year revenue CAGR, across all companies.")

    filtered = search_and_filter(universe, "SSGR Passes", key="ssgr")

    ssgr_cols = ["Symbol", "Industry", "SSGR (%)", "Rev 10Y CAGR (%)", "SSGR Passes"]
    event = st.dataframe(
        filtered[ssgr_cols],
        use_container_width=True,
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        key="ssgr_table",
        column_config={
            "SSGR (%)": st.column_config.NumberColumn(format="%.2f%%"),
            "Rev 10Y CAGR (%)": st.column_config.NumberColumn(format="%.2f%%"),
        },
    )
    drill_through(event, filtered)

with tab_moats:
    render_screen_group_tab(
        universe, "Moats", f"Companies ranked by how many of the {len(moats_configs)} moat screens they clear.", moats_configs
    )

with tab_nalanda:
    render_filter_tab(
        universe,
        "Nalanda's F",
        "ROCE and ROCE excluding excess cash (\"Nalanda's F\"), each checked both as a median-of-10-years "
        "and an every-year-of-10 bar, against a manual threshold (no industry-relative percentile here). "
        "Four independent filters, not a combined score — all four measure the same underlying idea.",
        nalanda_configs,
    )

with tab_nalanda_funnel:
    render_nalanda_funnel_tab(universe)

with tab_ccp:
    render_ccp_tab(universe)

with tab_vijay_malik:
    render_vijay_malik_tab(universe)

with tab_vijay_malik_pro:
    render_vijay_malik_pro_tab(universe)

with tab_net_net:
    render_net_net_tab(universe)

with tab_vantage:
    render_vantage_tab(universe)

with tab_magic_formula:
    render_magic_formula_tab(universe)

with tab_relative_valuation:
    render_relative_valuation_tab(universe)

with tab_market_share:
    render_market_share_tab(universe)

with tab_underestimated:
    render_underestimated_tab(universe)

with tab_insights:
    render_insights_tab(universe, sheets)

# Filled last, though it's the first tab: the other tabs save their thresholds as they draw, so the Overview then
# reflects a change made in this same run.
with tab_overview:
    render_overview(universe, sheets)
