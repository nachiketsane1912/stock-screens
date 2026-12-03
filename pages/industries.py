import os

import pandas as pd
import streamlit as st

from charts import (
    LIFECYCLE_PHASE_COLORS,
    render_grouped_bar_chart,
    render_heatmap_chart,
    render_industry_map,
    render_phase_timeline,
    render_range_chart,
    render_trend_chart,
)
from data_loader import (
    LIFECYCLE_LEVELS,
    LIFECYCLE_PHASES,
    QUALITY_METRIC_OPTIONS,
    SPREAD_SORT_OPTIONS,
    UNIVERSE_CACHE_FILE,
    annual_period_labels,
    company_market_share_summary,
    company_market_share_trend,
    display_order_with_gap,
    edge_counts,
    group_parent_sector,
    heatmap_sort_order,
    industry_metric_heatmap_frame,
    industry_metric_median_trend,
    industry_metric_spread_frame,
    industry_metric_spread_summary,
    industry_overview,
    industry_revenue_concentration_trend,
    level_plural,
    load_raw,
    load_universe_cache,
    merge_market_data,
    metric_direction,
    spread_axis_domain,
    spread_sort_order,
)
from layout import section
from lifecycle import (
    DEFAULT_LIFECYCLE_SETTINGS,
    TIMELINE_SORT_OPTIONS,
    big_movers,
    evidence_summary,
    industry_lifecycle_points,
    industry_lifecycle_summary,
    industry_lifecycle_trend,
    industry_map_frame,
    lifecycle_evidence,
    lifecycle_group_facts,
    lifecycle_panel,
    map_axis_domain,
    map_corner_counts,
    map_movement,
    resolve_deep_dive_group,
    scorecard_with_lifecycle,
    timeline_sort_order,
)

VIEWS = ["Compare", "Life cycle", "Deep dive", "Companies"]
DEEP_DIVE_KEY = "industries_deep_dive_group"  # plain key: the one source of truth for the deep-dive group
MAP_LABEL_COUNT = 12
MAP_CROWDED = 60

st.title("Industries")

try:
    sheets = load_raw()
except RuntimeError as exc:
    st.error(str(exc))
    st.stop()

universe = load_universe_cache()
if universe is None:
    st.info("Open the Screens page once to build the fundamentals cache.")
    st.stop()
universe = merge_market_data(universe, sheets)
period_labels = annual_period_labels(sheets)
cache_token = os.path.getmtime(UNIVERSE_CACHE_FILE) if os.path.exists(UNIVERSE_CACHE_FILE) else 0.0


@st.cache_data(show_spinner=False)
def cached_lifecycle(_universe, token, level, settings_items, min_companies, labels):
    """lifecycle_panel + lifecycle_group_facts, computed once per (cache file,
    level, settings, minimum companies) and shared by every view."""
    settings = dict(settings_items)
    panel = lifecycle_panel(_universe, level, settings, min_companies, list(labels))
    facts = lifecycle_group_facts(_universe, level, settings, min_companies, list(labels), panel=panel)
    return panel, facts


st.caption(
    "This page treats each industry as the thing being measured: how industries compare on key measures, "
    "and where each one is in its life cycle. Pick a classification level; every view re-renders at it."
)

level = st.selectbox("Classification level", LIFECYCLE_LEVELS, index=1, key="industries_level")
level_name_plural = level_plural(level)

# --- Shared "Show" controls: apply to every view -------------------------------------------
show_sector, show_min, show_rows = st.columns(3)
if level in ("Basic Industry", "Industry"):
    parent_sector = group_parent_sector(universe, level)
    chosen_sectors = show_sector.multiselect(
        "Sector",
        sorted(parent_sector.dropna().unique()),
        default=[],
        placeholder="All sectors",
        key="industries_show_sectors",
    )
else:
    parent_sector = pd.Series(dtype="object")
    chosen_sectors = []
min_companies = int(
    show_min.number_input(
        "Minimum companies", min_value=3, max_value=20, value=5, step=1, key="industries_show_min_companies"
    )
)
ROW_OPTIONS = ["All", 10, 20, 30, 40, 50, 60, 80, 100]
rows_choice = show_rows.selectbox(
    "Rows",
    ROW_OPTIONS,
    index=ROW_OPTIONS.index(40) if level == "Basic Industry" else 0,
    key=f"industries_show_rows_{level}",
    help="When limited, the best half and the worst half of the sorted list are drawn.",
)
row_limit = None if rows_choice == "All" else int(rows_choice)

group_sizes = universe.groupby(level)["Symbol"].nunique()
eligible_groups = list(group_sizes[group_sizes >= min_companies].index)
if chosen_sectors:
    visible_groups = set(parent_sector[parent_sector.isin(chosen_sectors)].index)
    eligible_groups = [g for g in eligible_groups if g in visible_groups]
else:
    visible_groups = None
eligible_count = len(eligible_groups)
shown_count = eligible_count if row_limit is None else min(row_limit, eligible_count)
sector_note = f" (sector filter: {', '.join(chosen_sectors)})" if chosen_sectors else ""
st.caption(
    f"Showing {shown_count} of {eligible_count} {level_name_plural} with at least {min_companies} companies"
    f"{sector_note}."
)


def _visible(order: list[str]) -> list[str]:
    """Apply the Sector filter to an already-sorted group list (sorting and
    ranking happen on every eligible group first)."""
    return order if visible_groups is None else [g for g in order if g in visible_groups]


# --- Life-cycle settings ---------------------------------------------------------------------
with st.expander("Life-cycle settings"):
    lc1, lc2, lc3, lc4 = st.columns(4)
    ref_growth = lc1.slider(
        "Reference growth (% a year)", 5.0, 15.0,
        value=float(st.session_state.get("industries_lc_ref_saved", DEFAULT_LIFECYCLE_SETTINGS["ref"])),
        step=0.5, key="industries_lc_ref",
    )
    window = lc2.radio(
        "Growth window (years)", [3, 5],
        index=[3, 5].index(int(st.session_state.get("industries_lc_window_saved", DEFAULT_LIFECYCLE_SETTINGS["window"]))),
        horizontal=True, key="industries_lc_window",
    )
    emergent_margin = lc3.slider(
        "Emergent margin (pp above reference)", 0.0, 20.0,
        value=float(st.session_state.get("industries_lc_emergent_saved", DEFAULT_LIFECYCLE_SETTINGS["emergent_margin"])),
        step=1.0, key="industries_lc_emergent",
    )
    qualifier_pp = lc4.slider(
        "Speeding up / slowing threshold (pp)", 1.0, 15.0,
        value=float(st.session_state.get("industries_lc_qualifier_saved", DEFAULT_LIFECYCLE_SETTINGS["qualifier_pp"])),
        step=0.5, key="industries_lc_qualifier",
    )
    st.caption(
        "India's nominal GDP has grown roughly 10–11% a year over the last decade. An industry growing slower "
        "than this is losing share of the economy. Cyclical industries (listed in industry_config.py) always "
        "use a 5-year window, to look through the commodity cycle."
    )
st.session_state["industries_lc_ref_saved"] = ref_growth
st.session_state["industries_lc_window_saved"] = window
st.session_state["industries_lc_emergent_saved"] = emergent_margin
st.session_state["industries_lc_qualifier_saved"] = qualifier_pp
lc_settings = {"ref": ref_growth, "window": int(window), "emergent_margin": emergent_margin, "qualifier_pp": qualifier_pp}
settings_items = tuple(sorted(lc_settings.items()))
labels_key = tuple(period_labels)

panel, facts = cached_lifecycle(universe, cache_token, level, settings_items, min_companies, labels_key)
latest_year = period_labels[0] if period_labels else "Y1"

overview = industry_overview(universe, min_companies=min_companies, group_col=level).sort_values(
    "Market Cap (Cr)", ascending=False
)
groups_by_mcap = overview["Industry"].tolist()

# --- Deep-dive selection: one plain session key, set by the selectbox, a map
# click or a timeline click; falls back to the largest group at a new level.
deep_dive_group = resolve_deep_dive_group(st.session_state.get(DEEP_DIVE_KEY), groups_by_mcap)
st.session_state[DEEP_DIVE_KEY] = deep_dive_group


def _apply_pick(event, last_key: str) -> None:
    """Point the deep dive at a group clicked on a chart. Only a new click
    counts: the chart keeps its selection across reruns, and re-applying it
    would undo a later change made in the Deep dive view."""
    picks = []
    if event is not None:
        try:
            picks = event["selection"]["pick"]
        except (KeyError, TypeError):
            picks = []
    picked = picks[0].get("Industry") if picks else None
    if picked and picked != st.session_state.get(last_key) and picked in groups_by_mcap:
        st.session_state[DEEP_DIVE_KEY] = picked
        st.session_state[last_key] = picked
        st.rerun()
    if not picked:
        st.session_state[last_key] = None


def _deep_dive_note() -> None:
    st.caption(f"Deep dive: **{st.session_state[DEEP_DIVE_KEY]}** (open the Deep dive view to see it).")


view = st.segmented_control("View", VIEWS, default="Compare", key="industries_view") or "Compare"


# ================================================================================ Compare
def render_compare_view() -> None:
    _deep_dive_note()
    st.subheader("Industry map")

    c1, c2, c3, c4, c5 = st.columns([1.3, 1.3, 2, 0.8, 1])
    track_label = c1.radio(
        "Track", ["Non-financial (ROCE)", "Financial (ROE)"], key="industries_map_track"
    )
    track = "financial" if track_label.startswith("Financial") else "non_financial"
    return_label = "ROE" if track == "financial" else "ROCE"
    trails_mode = c2.radio("Trails", ["Big movers", "All", "Selected", "None"], key="industries_map_trails")

    map_frame, excluded = industry_map_frame(
        universe, level, lc_settings, min_companies, track, period_labels, facts=facts
    )
    selected = c3.multiselect(
        "Selected", sorted(map_frame["Industry"]), key="industries_map_selected",
        help="Selected groups always get a label, and a trail when Trails is set to Selected.",
    )
    show_labels = c4.checkbox("Labels", value=True, key="industries_map_labels")
    full_range = c5.checkbox("Show full range", value=False, key="industries_map_full_range")

    window_text = map_frame["Window Years"].mode().iloc[0] if not map_frame.empty else ""
    st.caption(
        f"Each bubble is {'an' if level.lower()[0] in 'aeiou' else 'a'} {level.lower()}. Across: like-for-like revenue growth per year over {window_text}. "
        f"Up: median {return_label}. Size: market cap. Colour: life-cycle phase; diamonds are cyclical industries. "
        "Lines show where each one was one window earlier (○—● : one window ago → now); hover a bubble to see "
        "its own line, and click one to set the deep-dive group."
    )
    if map_frame.empty:
        st.caption("Not enough data")
        return

    # The return line is computed over every group in the track, before the
    # Sector filter, so filtering never moves it.
    return_line = float(map_frame["Return Now (%)"].median())
    plotted = map_frame if visible_groups is None else map_frame[map_frame["Industry"].isin(visible_groups)]
    plotted = plotted.reset_index(drop=True)
    if plotted.empty:
        st.caption("No groups match the sector filter.")
        return
    x_values = pd.concat([plotted["Growth Now (%)"], plotted["Growth Then (%)"]])
    y_values = pd.concat([plotted["Return Now (%)"], plotted["Return Then (%)"]])
    x_domain = map_axis_domain(x_values, include=(0.0, ref_growth), full_range=full_range)
    y_domain = map_axis_domain(y_values, include=(0.0,), full_range=full_range)

    if trails_mode == "Big movers":
        trails = big_movers(plotted)
    elif trails_mode == "All":
        trails = pd.Series(True, index=plotted.index)
    elif trails_mode == "Selected":
        trails = plotted["Industry"].isin(selected)
    else:
        trails = pd.Series(False, index=plotted.index)
    if show_labels:
        largest = set(plotted.nlargest(MAP_LABEL_COUNT, "Market Cap (Cr)")["Industry"])
        labels = plotted["Industry"].isin(largest | set(selected))
    else:
        labels = pd.Series(False, index=plotted.index)

    event = render_industry_map(
        plotted, x_domain, y_domain, ref_growth, return_line, level_name_plural, return_label, trails, labels,
        key=f"industries_map_{level}_{track}",
    )
    _apply_pick(event, "industries_last_map_pick")

    notes = []
    moved = plotted.assign(Movement=map_movement(plotted)).dropna(subset=["Movement"])
    if not moved.empty:
        best, worst = moved.loc[moved["Movement"].idxmax()], moved.loc[moved["Movement"].idxmin()]
        notes.append(
            f"Moved furthest towards Compounders: **{best['Industry']}**. Furthest away: **{worst['Industry']}**."
        )
    counts = map_corner_counts(plotted, ref_growth, return_line)
    notes.append(" · ".join(f"{name}: {count}" for name, count in counts.items()) + ".")
    if excluded:
        notes.append(f"{excluded} {level_name_plural} left out: too few companies with data.")
    if plotted["COVID Window"].any():
        notes.append("The earlier window includes FY21 (COVID), so 'then' growth is distorted for some groups.")
    if len(plotted) > MAP_CROWDED:
        notes.append("Many bubbles: labels may overlap. Use the Sector filter to narrow the map.")
    st.caption(" ".join(notes))

    with st.expander("Map data"):
        st.dataframe(
            plotted.drop(columns=["Phase", "Qualifier"]),
            use_container_width=True,
            hide_index=True,
            column_config={
                "Market Cap (Cr)": st.column_config.NumberColumn(format="%,.0f"),
                "Growth Now (%)": st.column_config.NumberColumn(format="%.1f%%"),
                "Growth Then (%)": st.column_config.NumberColumn(format="%.1f%%"),
                "Return Now (%)": st.column_config.NumberColumn(format="%.1f%%"),
                "Return Then (%)": st.column_config.NumberColumn(format="%.1f%%"),
                "Top Company Share (%)": st.column_config.NumberColumn(format="%.0f%%"),
            },
        )

    section("Industry heatmap")
    st.caption(
        f"Median of each metric for every {level.lower()} with at least {min_companies} companies. Colour shows "
        f"how each {level.lower()} ranks against the others on that metric: green is better, red is worse, grey "
        "is middle. Ranks are flipped for metrics where lower is better (debt). Financial-sector groups show n/a "
        "for the two debt columns, which don't apply to lenders."
    )
    # Column order is grouped by meaning: margins | returns | debt | growth.
    heatmap_metrics = [
        {"row": "OPM", "label": "Operating Margin", "direction": "higher", "fmt": "pct"},
        {"row": "NPM", "label": "Net Margin", "direction": "higher", "fmt": "pct"},
        {"row": "ROE", "label": "ROE", "direction": "higher", "fmt": "pct"},
        {"row": "ROCEExCash", "label": "Nalanda's F", "direction": "higher", "fmt": "pct"},
        {"row": "LiabEquity", "label": "Liabilities / Equity", "direction": "lower", "fmt": "pct", "skip_financials": True},
        {"row": "LowDebt", "label": "Interest / Op. Profit", "direction": "lower", "fmt": "pct", "skip_financials": True},
        {"row": "SSGR (%)", "label": "SSGR", "direction": "higher", "fmt": "pct"},
    ]
    heatmap_labels = [m["label"] for m in heatmap_metrics]
    heatmap_frame = industry_metric_heatmap_frame(universe, heatmap_metrics, min_companies=min_companies, group_col=level)
    heatmap_sort = st.selectbox("Sort by", ["Overall (average rank)"] + heatmap_labels, key="industries_heatmap_sort")
    if heatmap_frame.empty:
        st.caption("Not enough data")
    else:
        heatmap_order = _visible(heatmap_sort_order(heatmap_frame, heatmap_sort))
        heatmap_draw, _ = display_order_with_gap(heatmap_order, row_limit)
        render_heatmap_chart(heatmap_frame, heatmap_draw, heatmap_labels, level)

    section("All figures")
    with st.expander("Scorecard: every figure for every group"):
        st.caption(
            "Click a column header to sort. Growth Δ is the median company growth over the last 3 years minus the "
            "3 before; HHI is market-cap concentration (0 = fragmented, 10,000 = one company). Phase and Window "
            "Growth come from the life-cycle method."
        )
        scorecard = scorecard_with_lifecycle(overview, facts)
        if visible_groups is not None:
            scorecard = scorecard[scorecard["Industry"].isin(visible_groups)]
        st.dataframe(
            scorecard,
            use_container_width=True,
            hide_index=True,
            column_config={
                "Market Cap (Cr)": st.column_config.NumberColumn(format="%,.0f"),
                "Market Cap Share (%)": st.column_config.NumberColumn(format="%.2f%%"),
                "HHI": st.column_config.NumberColumn(format="%.0f"),
                "Median OPM (%)": st.column_config.NumberColumn(format="%.2f%%"),
                "Median Rev Growth (%)": st.column_config.NumberColumn(format="%.2f%%"),
                "Growth Δ (pp)": st.column_config.NumberColumn(format="%.2f"),
                "Median PE": st.column_config.NumberColumn(format="%.2f"),
                "Window Growth (%)": st.column_config.NumberColumn(format="%.1f%%"),
            },
        )


# ============================================================================= Life cycle
def render_life_cycle_view() -> None:
    _deep_dive_note()
    st.subheader("Life-cycle timeline")
    years = [y for y in reversed(period_labels) if panel.loc[panel["Year"] == y, "Phase"].notna().any()]
    w = int(window)
    st.caption(
        f"Each row is a {level.lower()}; each column is a fiscal year, classified from like-for-like revenue growth "
        f"over the {w}-year window ending that year (5 years for cyclical industries). Amber = Emergent, green = "
        "Growth, blue = Mature, red = Decline, grey = not enough data. A small \"c\" marks a cyclical industry and "
        "a dot means the window includes FY21 (COVID). The latest column shows ↗ speeding up / ↘ slowing. Click a "
        "cell to set the deep-dive group."
    )
    sort_by = st.selectbox("Sort by", TIMELINE_SORT_OPTIONS, key="industries_timeline_sort")
    timeline_facts = facts[facts["Industry"].isin(eligible_groups)]
    market_caps = overview.set_index("Industry")["Market Cap (Cr)"]
    order = timeline_sort_order(timeline_facts, sort_by, market_caps)
    draw, gap = display_order_with_gap(order, row_limit)
    cyclical = facts.set_index("Industry")["Cyclical"]
    row_labels = {g: f"{g} · cyclical" if cyclical.get(g, False) else g for g in order}
    if gap:
        row_labels[gap] = gap
    timeline_panel = panel.merge(facts[["Industry", "Dominance"]], on="Industry", how="left")
    event = render_phase_timeline(
        timeline_panel, draw, row_labels, years, level, latest_year, key=f"industries_timeline_{level}"
    )
    _apply_pick(event, "industries_last_timeline_pick")

    section("Life-cycle summary")
    st.caption(
        "How many groups at each classification level are currently in each phase, all 4 levels at once. A group "
        f"with fewer than {min_companies} companies, or with no phase in the latest year, is counted under \"Not "
        "Classified\". \"Cyclical\" counts the classified groups that are cyclical."
    )
    panels = {
        lvl: cached_lifecycle(universe, cache_token, lvl, settings_items, min_companies, labels_key)[0]
        for lvl in LIFECYCLE_LEVELS
    }
    summary = industry_lifecycle_summary(universe, lc_settings, min_companies, period_labels, panels=panels)
    st.dataframe(summary, use_container_width=True)
    render_grouped_bar_chart(
        summary[LIFECYCLE_PHASES],
        color_domain=list(LIFECYCLE_PHASE_COLORS.keys()),
        color_range=list(LIFECYCLE_PHASE_COLORS.values()),
    )


# ============================================================================== Deep dive
def _phase_cell_style(value: str) -> str:
    color = LIFECYCLE_PHASE_COLORS.get(value)
    return f"background-color: {color}; color: white;" if color else ""


def _evidence_value(value, unit: str) -> str:
    if pd.isna(value):
        return "—"
    if unit == "x":
        return f"{value:.2f}x"
    if unit == "pp":
        return f"{value:+.1f}pp"
    if unit == "%":
        return f"{value:.1f}%"
    return f"{value:,.0f}"


def render_deep_dive_view() -> None:
    st.subheader("Deep dive")
    st.caption(
        f"Pick one {level.lower()} to see how it has changed over the last 10 fiscal years, not just where it "
        "stands today. A click on the map or the timeline also sets it."
    )
    # Push the shared group into the selectbox only when it changed somewhere
    # else (a map/timeline click, a level change) or the widget has no valid
    # value; otherwise the user's own pick in the selectbox wins.
    widget_value = st.session_state.get("industries_drill_into")
    if (
        st.session_state.get("industries_drill_synced") != st.session_state[DEEP_DIVE_KEY]
        or widget_value not in groups_by_mcap
    ):
        st.session_state["industries_drill_into"] = st.session_state[DEEP_DIVE_KEY]
    selected = st.selectbox("Drill into", groups_by_mcap, key="industries_drill_into")
    st.session_state[DEEP_DIVE_KEY] = selected
    st.session_state["industries_drill_synced"] = selected
    selected_row = overview.loc[overview["Industry"] == selected].iloc[0]
    fact = facts.set_index("Industry").loc[selected] if selected in set(facts["Industry"]) else None

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Companies", f"{selected_row['Companies']:.0f}")
    m2.metric(
        "Market Cap",
        f"₹{selected_row['Market Cap (Cr)']:,.0f} Cr" if pd.notna(selected_row["Market Cap (Cr)"]) else "—",
    )
    m3.metric(
        "Market Cap Share",
        f"{selected_row['Market Cap Share (%)']:.2f}%" if pd.notna(selected_row["Market Cap Share (%)"]) else "—",
    )
    m4.metric("HHI (today, Market Cap)", f"{selected_row['HHI']:.0f}" if pd.notna(selected_row["HHI"]) else "—")

    st.markdown("**Competitive Life Cycle**")
    st.caption(
        "Phase comes from like-for-like revenue growth over the growth window (only companies with revenue in both "
        "end years count, so listings and data gaps aren't mistaken for growth), compared with the reference growth "
        "in Life-cycle settings. The curve is a chained like-for-like revenue index (first year = 100)."
    )
    lifecycle = industry_lifecycle_trend(
        universe, level, selected, lc_settings, min_companies, period_labels, panel=panel
    )
    st.markdown(f"#### Currently in: {fact['Phase Label'] if fact is not None else 'Not enough data'}")
    f2, f3 = st.columns(2)
    f2.metric(
        f"Window growth ({fact['Window Years']})" if fact is not None and fact["Window Years"] else "Window growth",
        f"{fact['Window Growth (%)']:.1f}% a year" if fact is not None and pd.notna(fact["Window Growth (%)"]) else "—",
    )
    f3.metric(
        "Growth volatility",
        f"{fact['Growth Volatility (pp)']:.1f}pp" if fact is not None and pd.notna(fact["Growth Volatility (pp)"]) else "—",
        help="Standard deviation of yearly like-for-like growth, leaving out FY20→FY21. Evidence for whether the "
        "group belongs on the cyclical list (industry_config.py); it doesn't change the phase.",
    )
    if fact is not None and fact["Dominance"]:
        st.warning(fact["Dominance"])
    if fact is not None and fact["COVID Window"]:
        st.caption("The latest window includes FY21 (COVID), so growth may be distorted.")

    render_trend_chart(lifecycle[["LFL Revenue Index"]], x_field="Year", x_type="N")
    timeline = lifecycle[["Phase"]].T.fillna("—")
    st.dataframe(timeline.style.map(_phase_cell_style), use_container_width=True)

    points = industry_lifecycle_points(lifecycle)
    p1, p2, p3 = st.columns(3)
    p1.metric("Annealing point (Emergent→Growth)", points["Annealing"] or "Not observed")
    p2.metric("Shakeout point (Growth→Mature)", points["Shakeout"] or "Not observed")
    p3.metric("Disruption point (Mature→Decline)", points["Disruption"] or "Not observed")

    st.markdown("**Signs of maturing**")
    evidence = lifecycle_evidence(
        universe, level, selected, lc_settings, min_companies, period_labels,
        cyclical=bool(fact["Cyclical"]) if fact is not None else False,
        financial=bool(fact["Financial"]) if fact is not None else False,
    )
    evidence_display = pd.DataFrame({
        "Signal": evidence["Signal"],
        "Then → now": [
            f"{_evidence_value(t, u)} → {_evidence_value(n, u)}"
            for t, n, u in zip(evidence["Then"], evidence["Now"], evidence["Unit"])
        ],
        "": evidence["Direction"],
        "Reading": evidence["Reading"],
    })
    st.dataframe(evidence_display, use_container_width=True, hide_index=True)
    st.caption(
        f"{evidence_summary(evidence)} \"Then\" is one growth window before the latest year. These signals are "
        "shown as evidence only; the phase is decided by growth alone. (Dividend payout would be a useful sixth "
        "signal, but it isn't in the universe cache yet.)"
    )

    st.markdown("**Competitive intensity over time**")
    st.caption(
        "Revenue-share HHI, not the Market-Cap HHI above: we only have today's Market Cap, not 10 years of it, so "
        "each company's share of the group's revenue each year is the closest available proxy for concentration. "
        "Rising means the industry is consolidating; falling means it's fragmenting."
    )
    concentration_trend = industry_revenue_concentration_trend(universe, level, selected).iloc[::-1]
    render_trend_chart(pd.DataFrame({"Revenue-share HHI": concentration_trend}), x_field="Year", x_type="N")

    st.markdown("**Margin trend**")
    st.caption("Median Operating Margin and Net Margin across the group's companies, by fiscal year.")
    margin_frame = pd.DataFrame({
        "Operating Margin (%)": industry_metric_median_trend(universe, level, selected, "OPM").iloc[::-1],
        "Net Margin (%)": industry_metric_median_trend(universe, level, selected, "NPM").iloc[::-1],
    })
    render_trend_chart(margin_frame, x_field="Year", x_type="N")

    st.markdown("**Revenue growth trajectory**")
    st.caption("Median YoY revenue growth across the group's companies, by fiscal year.")
    growth_trend = industry_metric_median_trend(universe, level, selected, "RevGrowth").iloc[::-1]
    render_trend_chart(pd.DataFrame({"Revenue Growth (%)": growth_trend}), x_field="Year", x_type="N")

    st.markdown("**Company roster**")
    roster = universe.loc[
        universe[level] == selected, ["Symbol", "ROCE Y1 (%)", "OPM Y1 (%)", "Rev Y1 (Cr)", "Market Cap (Cr)", "PE"]
    ].sort_values("Market Cap (Cr)", ascending=False)
    st.dataframe(
        roster,
        use_container_width=True,
        hide_index=True,
        column_config={
            "ROCE Y1 (%)": st.column_config.NumberColumn(format="%.2f%%"),
            "OPM Y1 (%)": st.column_config.NumberColumn(format="%.2f%%"),
            "Rev Y1 (Cr)": st.column_config.NumberColumn(format="₹ %,.2f"),
            "Market Cap (Cr)": st.column_config.NumberColumn(format="₹ %,.2f"),
            "PE": st.column_config.NumberColumn(format="%.2f"),
        },
    )


# ============================================================================== Companies
def _default_share_basic_industry() -> str | None:
    """The deep-dive group itself at Basic Industry level; otherwise the
    largest Basic Industry (by market cap) inside the deep-dive group."""
    group = st.session_state[DEEP_DIVE_KEY]
    if level == "Basic Industry":
        return group
    members = universe[universe[level] == group]
    caps = members.groupby("Basic Industry")["Market Cap (Cr)"].sum(min_count=1).dropna()
    return caps.idxmax() if not caps.empty else None


def render_companies_view() -> None:
    _deep_dive_note()
    st.subheader("Industry spread")
    st.caption(
        f"How spread out each {level.lower()}'s companies are on one metric. A narrow bar means its companies look "
        "alike; a wide one means the median hides very different businesses. The axis covers 96% of all "
        "companies; the rest are counted at the edges."
    )
    spread_c1, spread_c2 = st.columns(2)
    spread_label = spread_c1.selectbox("Metric", list(QUALITY_METRIC_OPTIONS.keys()), key="industries_spread_metric")
    spread_sort = spread_c2.selectbox("Sort by", SPREAD_SORT_OPTIONS, key="industries_spread_sort")
    spread_t1, spread_t2 = st.columns(2)
    show_full_range = spread_t1.checkbox("Show full range", value=False, key="industries_spread_full_range")
    show_companies = spread_t2.checkbox("Show individual companies", value=False, key="industries_spread_dots")

    spread_row = QUALITY_METRIC_OPTIONS[spread_label]
    spread_direction = metric_direction(spread_row)
    spread_frame = industry_metric_spread_frame(universe, spread_row, min_companies=min_companies, group_col=level)
    spread_summary = industry_metric_spread_summary(universe, spread_row, min_companies=min_companies, group_col=level)
    if spread_summary.empty:
        st.caption("Not enough data")
    else:
        all_values = pd.to_numeric(universe[f"{spread_row} Y1 (%)"], errors="coerce").dropna()
        if show_full_range:
            spread_domain = (float(min(all_values.min(), 0.0)), float(max(all_values.max(), 0.0)))
        else:
            spread_domain = spread_axis_domain(all_values)
        spread_edges = edge_counts(spread_frame, spread_domain)
        spread_order = _visible(spread_sort_order(spread_summary, spread_sort, spread_direction))
        spread_draw, _ = display_order_with_gap(spread_order, row_limit)
        st.caption("dot = median · thick bar = middle 50% of companies · thin line = middle 80%")
        render_range_chart(
            spread_summary, spread_edges, spread_domain, float(all_values.median()), spread_draw,
            show_dots=spread_frame if show_companies else None, level_name=level,
        )
        # Computed over every eligible group, before the Sector filter / Rows limit.
        by_iqr = spread_summary.sort_values(["IQR", "Industry"], ascending=[False, True])
        by_median = spread_summary.sort_values(["Median", "Industry"], ascending=[False, True])
        st.caption(
            f"Most divergent: **{by_iqr.iloc[0]['Industry']}** (IQR {by_iqr.iloc[0]['IQR']:.1f}pp). "
            f"Most convergent: **{by_iqr.iloc[-1]['Industry']}** (IQR {by_iqr.iloc[-1]['IQR']:.1f}pp). "
            f"Highest median: **{by_median.iloc[0]['Industry']}** ({by_median.iloc[0]['Median']:.0f}%). "
            f"Lowest: **{by_median.iloc[-1]['Industry']}** ({by_median.iloc[-1]['Median']:.0f}%)."
        )

    section("Market share movements")
    st.caption(
        "Within one Basic Industry (the tightest of the 4 classification levels, so the only one where \"market "
        "share\" means true head-to-head peers), which companies are gaining or losing share of the industry's "
        "total revenue. Defaults to the deep-dive group (or its largest Basic Industry)."
    )
    basic_options = sorted(universe["Basic Industry"].dropna().unique())
    default_basic = _default_share_basic_industry()
    default_for = (level, st.session_state[DEEP_DIVE_KEY])
    if st.session_state.get("industries_share_default_for") != default_for and default_basic in basic_options:
        st.session_state["share_movements_basic_industry"] = default_basic
        st.session_state["industries_share_default_for"] = default_for
    share_basic_industry = st.selectbox("Basic Industry", basic_options, key="share_movements_basic_industry")

    share_summary = company_market_share_summary(universe)
    industry_share_summary = share_summary.loc[
        share_summary["Basic Industry"] == share_basic_industry
    ].sort_values("Current Share (%)", ascending=False)
    if industry_share_summary.empty:
        st.caption("Not enough data (fewer than 5 companies in this Basic Industry).")
    else:
        st.dataframe(
            industry_share_summary,
            use_container_width=True,
            hide_index=True,
            column_config={
                "Current Share (%)": st.column_config.NumberColumn(format="%.2f%%"),
                "Share Δ (pp)": st.column_config.NumberColumn(format="%.2f"),
            },
        )
        deltas = industry_share_summary.dropna(subset=["Share Δ (pp)"]).sort_values("Share Δ (pp)", ascending=False)
        if not deltas.empty:
            gainer, loser = deltas.iloc[0], deltas.iloc[-1]
            st.caption(
                f"Biggest gainer: **{gainer['Symbol']}** ({gainer['Share Δ (pp)']:+.2f}pp). "
                f"Biggest loser: **{loser['Symbol']}** ({loser['Share Δ (pp)']:+.2f}pp)."
            )
        share_trend = company_market_share_trend(universe, "Basic Industry", share_basic_industry)
        if not share_trend.empty:
            top_symbols = industry_share_summary.head(8)["Symbol"].tolist()
            wide_trend = share_trend[share_trend["Symbol"].isin(top_symbols)].pivot(
                index="Year", columns="Symbol", values="Share (%)"
            )
            wide_trend = wide_trend.reindex([f"Y{y}" for y in range(10, 0, -1)]).dropna(how="all")
            st.caption("Capped to the top 8 companies by current share, for readability.")
            render_trend_chart(wide_trend, x_field="Year", x_type="N")

    section("Market share leaderboard")
    st.caption(
        "Every company's current Basic Industry revenue share and how much it's moved (median of the last 3 years "
        "vs. the 3 years before that), gainers first; click a column header to re-sort. Basic Industries with "
        "fewer than 5 companies are omitted."
    )
    leaderboard_search = st.text_input("Search by symbol or Basic Industry", key="share_leaderboard_search")
    leaderboard = share_summary.sort_values("Share Δ (pp)", ascending=False)
    if leaderboard_search:
        mask = leaderboard["Symbol"].str.contains(leaderboard_search, case=False, na=False) | leaderboard[
            "Basic Industry"
        ].str.contains(leaderboard_search, case=False, na=False)
        leaderboard = leaderboard[mask]
    st.caption(f"{len(leaderboard)} of {len(share_summary)} companies")
    st.dataframe(
        leaderboard,
        use_container_width=True,
        hide_index=True,
        column_config={
            "Current Share (%)": st.column_config.NumberColumn(format="%.2f%%"),
            "Share Δ (pp)": st.column_config.NumberColumn(format="%.2f"),
        },
    )


if view == "Life cycle":
    render_life_cycle_view()
elif view == "Deep dive":
    render_deep_dive_view()
elif view == "Companies":
    render_companies_view()
else:
    render_compare_view()
