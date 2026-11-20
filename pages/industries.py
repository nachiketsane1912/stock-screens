import pandas as pd
import streamlit as st

from charts import (
    render_bar_chart,
    render_boxplot_chart,
    render_grouped_bar_chart,
    render_heatmap_chart,
    render_scatter_chart,
    render_trend_chart,
)
from layout import section
from data_loader import (
    LIFECYCLE_LEVELS,
    LIFECYCLE_PHASES,
    QUALITY_METRIC_OPTIONS,
    company_market_share_summary,
    company_market_share_trend,
    industry_lifecycle_points,
    industry_lifecycle_summary,
    industry_lifecycle_trend,
    industry_metric_heatmap_frame,
    industry_metric_median_trend,
    industry_metric_spread_frame,
    industry_overview,
    industry_revenue_concentration_trend,
    load_raw,
    load_universe_cache,
    merge_market_data,
)

# Local to this page (not tables.py's shared status palette) -- a 4-category
# qualitative mapping specific to the Competitive Life Cycle phase timeline,
# unlike tables.py's binary pass/fail STATUS_GOOD/STATUS_CRITICAL.
LIFECYCLE_PHASE_COLORS = {
    "Emergent": "#f5a623",  # amber -- early, still uncertain
    "Growth": "#0ca30c",  # green -- healthy expansion (matches tables.py's STATUS_GOOD)
    "Mature": "#4c78a8",  # blue -- steady state (matches charts.py's BASE_COLOR)
    "Decline": "#d03b3b",  # red -- contracting (matches tables.py's STATUS_CRITICAL)
}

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

st.caption(
    "Every screen on the Screens page ranks companies. This page ranks the industries they belong to: how big "
    "each one is, whether its growth is speeding up or slowing down, how competitive it looks internally, and "
    "how its companies compare metric-by-metric. Pick a classification level below — every section on this "
    "page re-renders at that granularity."
)

level = st.selectbox(
    "Classification level",
    LIFECYCLE_LEVELS,
    index=1,
    key="industries_level",
)

overview = industry_overview(universe, group_col=level).sort_values("Market Cap (Cr)", ascending=False)

st.subheader("Industry scorecard")
st.caption(
    "One row per industry. Click a column header to sort. \"Growth Δ\" and \"HHI\" are explained in "
    "the sections below; industries with fewer than 5 companies in a given window show — for that cell."
)
st.dataframe(
    overview,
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
    },
)

section("Relative size")
st.caption("Share of total universe Market Cap held by each industry.")
render_bar_chart(overview.set_index("Industry")["Market Cap Share (%)"])

section("Growth trajectory")
st.caption(
    "Momentum, not level: the median YoY revenue growth across the industry's companies over the last "
    "3 years minus the same median from the 3 years before that. Positive means the industry is "
    "accelerating, negative means it's slowing down."
)
growth_delta = overview.set_index("Industry")["Growth Δ (pp)"].dropna().sort_values(ascending=False)
if growth_delta.empty:
    st.caption("Not enough year-over-year history yet to compute momentum for any industry.")
else:
    render_bar_chart(growth_delta)
    st.caption(
        f"Most accelerating: **{growth_delta.index[0]}** ({growth_delta.iloc[0]:+.2f}pp). "
        f"Most decelerating: **{growth_delta.index[-1]}** ({growth_delta.iloc[-1]:+.2f}pp)."
    )

section("Competitive intensity")
st.caption(
    "HHI (Herfindahl-Hirschman Index) measures how concentrated each industry's Market Cap is among its "
    "listed companies — near 0 means many similarly-sized competitors (fragmented, often price-"
    "competitive), near 10,000 means one company dominates. Plotted against median Operating Margin, with "
    "bubble size for total industry Market Cap: the bottom-left corner (low HHI, low margin) is where "
    "competition is most intense; the top-right (high HHI, high margin) is where it's most comfortable."
)
intensity_frame = overview.dropna(subset=["HHI", "Median OPM (%)"])
if intensity_frame.empty:
    st.caption("Not enough data")
else:
    render_scatter_chart(
        intensity_frame,
        x_field="HHI",
        y_field="Median OPM (%)",
        size_field="Market Cap (Cr)",
        tooltip_fields=["Industry", "HHI", "Median OPM (%)", "Market Cap (Cr)"],
    )
    fragmented = intensity_frame.sort_values(["HHI", "Median OPM (%)"]).iloc[0]
    st.caption(
        f"Most fragmented and thinnest-margin: **{fragmented['Industry']}** "
        f"(HHI {fragmented['HHI']:.0f}, Median OPM {fragmented['Median OPM (%)']:.2f}%)."
    )

section("Industry heatmap")
st.caption(
    "Median of each metric by industry (industries with fewer than 5 companies are omitted), normalized "
    "within each column so one color scale works across differently-scaled metrics — darker is stronger, "
    "regardless of the metric's own units or direction."
)

heatmap_metrics = [
    ("OPM", "Operating Margin", "higher"),
    ("NPM", "Net Margin", "higher"),
    ("ROE", "ROE", "higher"),
    ("ROCEExCash", "Nalanda's F", "higher"),
    ("LiabEquity", "Liabilities / Equity", "lower"),
    ("LowDebt", "Interest / Op. Profit", "lower"),
    ("SSGR (%)", "SSGR", "higher"),
]
heatmap_frame = industry_metric_heatmap_frame(universe, heatmap_metrics, group_col=level)
if heatmap_frame.empty:
    st.caption("Not enough data")
else:
    industry_order = (
        heatmap_frame.groupby("Industry")["Normalized"].mean().sort_values(ascending=False).index.tolist()
    )
    render_heatmap_chart(
        heatmap_frame,
        x_field="Metric",
        y_field="Industry",
        color_field="Normalized",
        y_order=industry_order,
        tooltip_fields=["Industry", "Metric", "Value"],
    )

section("Industry spread")
st.caption(
    "How convergent or divergent a metric is within an industry — a median (shown in the heatmap above) "
    "can't tell a tightly-clustered industry apart from one where a few outliers drag the average around. "
    "Industries with fewer than 5 companies are omitted; sorted most-divergent-first."
)

spread_label = st.selectbox("Metric", list(QUALITY_METRIC_OPTIONS.keys()), key="industries_spread_metric")
spread_frame = industry_metric_spread_frame(universe, QUALITY_METRIC_OPTIONS[spread_label], group_col=level)

if spread_frame.empty:
    st.caption("Not enough data")
else:
    iqr = spread_frame.groupby("Industry")["Value"].quantile(0.75) - spread_frame.groupby("Industry")["Value"].quantile(
        0.25
    )
    iqr = iqr.sort_values(ascending=False)
    render_boxplot_chart(spread_frame, "Industry", "Value", category_order=iqr.index.tolist())
    st.caption(
        f"Most divergent: **{iqr.index[0]}** (IQR {iqr.iloc[0]:.1f}pp). "
        f"Most convergent: **{iqr.index[-1]}** (IQR {iqr.iloc[-1]:.1f}pp)."
    )

section("Deep dive")
st.caption(
    "Pick one industry (at the classification level chosen above) to see how it's changed over the last "
    "10 fiscal years, not just where it stands today."
)

drill_options = overview["Industry"].tolist()
selected = st.selectbox("Drill into", drill_options, index=0, key="industries_drill_into")
selected_row = overview.loc[overview["Industry"] == selected].iloc[0]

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
    "The classic industry life-cycle S-curve: total revenue across the industry's companies, by fiscal year. "
    "Phase is read off two signals: this year's revenue growth rate, and whether revenue-share concentration "
    "(HHI, below) is rising (still dominated by early movers) or falling (fragmenting as competitors pile in). "
    "Only 10 years of history exist, so an industry that's been in one phase the whole window won't show every "
    "transition inside it — those show as \"Not observed.\""
)
mature_growth_threshold = st.slider(
    "Mature growth threshold (%) — below this, growth counts as Mature/Decline rather than Growth/Emergent",
    min_value=0.0,
    max_value=30.0,
    value=8.0,
    step=0.5,
    key="lifecycle_mature_growth",
)
lifecycle = industry_lifecycle_trend(universe, level, selected, mature_growth_threshold=mature_growth_threshold)

current_phase_series = lifecycle["Phase"].dropna()
current_phase = current_phase_series.iloc[-1] if not current_phase_series.empty else None
st.metric("Currently in", current_phase or "Not enough data")

render_trend_chart(lifecycle[["Revenue (Cr)"]], x_field="Year", x_type="N")

timeline = lifecycle[["Phase"]].T.fillna("—")


def _phase_color(value: str) -> str:
    color = LIFECYCLE_PHASE_COLORS.get(value)
    return f"background-color: {color}; color: white;" if color else ""


st.dataframe(timeline.style.map(_phase_color), use_container_width=True)

points = industry_lifecycle_points(lifecycle)
p1, p2, p3 = st.columns(3)
p1.metric("Annealing point (Emergent→Growth)", points["Annealing"] or "Not observed")
p2.metric("Shakeout point (Growth→Mature)", points["Shakeout"] or "Not observed")
p3.metric("Disruption point (Mature→Decline)", points["Disruption"] or "Not observed")

st.markdown("**Competitive intensity over time**")
st.caption(
    "Revenue-share HHI, not the Market-Cap HHI above — we only have today's Market Cap, not 10 years of "
    "it, so each company's share of the industry's own revenue each year is the closest available proxy for "
    "concentration. Rising means the industry is consolidating; falling means it's fragmenting."
)
concentration_trend = industry_revenue_concentration_trend(universe, level, selected).iloc[::-1]
render_trend_chart(pd.DataFrame({"Revenue-share HHI": concentration_trend}), x_field="Year", x_type="N")

st.markdown("**Margin trend**")
st.caption("Median Operating Margin and Net Margin across the industry's companies, by fiscal year.")
margin_frame = pd.DataFrame(
    {
        "Operating Margin (%)": industry_metric_median_trend(universe, level, selected, "OPM").iloc[::-1],
        "Net Margin (%)": industry_metric_median_trend(universe, level, selected, "NPM").iloc[::-1],
    }
)
render_trend_chart(margin_frame, x_field="Year", x_type="N")

st.markdown("**Revenue growth trajectory**")
st.caption("Median YoY revenue growth across the industry's companies, by fiscal year.")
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

section("Market share movements")
st.caption(
    "Within one Basic Industry — the tightest of the 4 classification levels, so the only one where "
    "\"market share\" means true head-to-head peers — which companies are gaining or losing share of the "
    "industry's total revenue. Always Basic Industry, independent of the \"Classification level\" picked above."
)
share_basic_industry = st.selectbox(
    "Basic Industry",
    sorted(universe["Basic Industry"].dropna().unique()),
    key="share_movements_basic_industry",
)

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

section("Life cycle summary")
st.caption(
    "How many groups at each classification level are currently in each phase — all 4 levels at once, "
    "independent of the \"Classification level\" picked above. A group with fewer than 5 companies, or without "
    "enough year-over-year history to classify even one year, is counted under \"Not Classified\" rather than "
    "dropped, so each row still sums to that level's real group count."
)
summary_threshold = st.slider(
    "Mature growth threshold (%) — summary",
    min_value=0.0,
    max_value=30.0,
    value=8.0,
    step=0.5,
    key="lifecycle_summary_mature_growth",
)
summary = industry_lifecycle_summary(universe, mature_growth_threshold=summary_threshold)

st.dataframe(summary, use_container_width=True)
render_grouped_bar_chart(
    summary[LIFECYCLE_PHASES],
    color_domain=list(LIFECYCLE_PHASE_COLORS.keys()),
    color_range=list(LIFECYCLE_PHASE_COLORS.values()),
)

section("Market share leaderboard")
st.caption(
    "Every company's current Basic Industry revenue share and how much it's moved (median of the last 3 "
    "years vs. the 3 years before that) — sorted gainers-first by default; click a column header to re-sort. "
    "Basic Industries with fewer than 5 companies are omitted entirely."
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
