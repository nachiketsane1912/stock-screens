import pandas as pd
import streamlit as st

from charts import (
    render_bar_chart,
    render_comparison_trend,
    render_frontier_chart,
    render_gain_split_chart,
    render_roce_band_chart,
)
from layout import section
from overrides import resolve_overrides
from data_loader import (
    SIZE_BANDS,
    annual_period_labels,
    annualized_mean_covariance,
    efficient_frontier_from_returns,
    load_raw,
    load_universe_cache,
    mask_negative_net_worth,
    merge_market_data,
    merge_ownership_data,
    minimum_variance_weights,
    optimal_shrinkage_intensity,
    portfolio_earnings_pe,
    portfolio_gain_split,
    portfolio_current_weights,
    portfolio_frontier_point,
    portfolio_industry_exposure,
    portfolio_market_share,
    portfolio_price_returns,
    portfolio_quality_frame,
    portfolio_quality_table,
    portfolio_quality_trend,
    portfolio_roce_bands,
    portfolio_screen_overlay,
    portfolio_size_band,
    portfolio_size_summary,
    portfolio_view,
    risk_parity_weights,
    screen_family_scores,
)
from prices import holdings_price_history
from tables import inr, inr_short, style_diverging, style_tri_state, tri_state_column_config

HIGH_PE = 100  # PE above this is highlighted in the Holdings table


def percent(value):
    return "—" if pd.isna(value) else f"{value:+.1f}%".replace("-", "−")


def gain_headline(split):
    drivers = split[split["Kind"] == "driver"]
    gain_share, value_share = drivers["Gain share (%)"].sum(), drivers["Value share (%)"].sum()
    if drivers.empty or not split["Gain share (%)"].ge(0).all():
        return "Where the value sits"
    noun = "holding" if len(drivers) == 1 else "holdings"
    return f"{len(drivers)} {noun} made {gain_share:.0f}% of the gain on {value_share:.0f}% of the value"


BEHIND_COLOR = "color: #B23A0A; font-weight: 600"


def quality_headline(table):
    roce = table.set_index("Measure").loc["ROCE"]
    if pd.isna(roce["Yours"]) or pd.isna(roce["All listed"]):
        return "Return on capital"
    return (
        f"Your companies earn {roce['Yours']:.0f}% on capital; "
        f"the typical listed company earns {roce['All listed']:.0f}%"
    )


def show_quality_table(table):
    shown = pd.DataFrame({
        "Measure": table["Measure"],
        "Yours": [fmt.format(v) if pd.notna(v) else "—" for v, fmt in zip(table["Yours"], table["Format"])],
        "All listed": [fmt.format(v) if pd.notna(v) else "—" for v, fmt in zip(table["All listed"], table["Format"])],
        "Ahead (%)": table["Ahead (%)"],
        "Holdings": table["Coverage"],
    })
    behind = table["Ahead (%)"] < 50
    styler = shown.style.apply(lambda _: [BEHIND_COLOR if b else "" for b in behind], subset=["Yours"])
    st.dataframe(
        styler, width="stretch", height="content", hide_index=True,
        column_config={
            "Yours": st.column_config.TextColumn(alignment="right"),
            "All listed": st.column_config.TextColumn(alignment="right"),
            "Ahead (%)": st.column_config.ProgressColumn(
                "Your money ahead", format="%.0f%%", min_value=0, max_value=100, color="#1E3A5F"
            ),
            "Holdings": st.column_config.TextColumn("Holdings with data"),
        },
    )


st.title("Portfolio")


@st.cache_data(ttl=600, show_spinner="Reading prices…")
def load_price_history(sheet: pd.DataFrame | None, symbols: tuple[str, ...]):
    """Cached because the Optimization sliders rerun the page; ttl so a new price fetch shows up by itself."""
    return holdings_price_history(sheet, symbols)


try:
    sheets = load_raw()
except RuntimeError as exc:
    st.error(str(exc))
    st.stop()

holdings = portfolio_view(sheets)

if holdings.empty:
    st.info(
        "Add a `Portfolio` sheet to `Raw data.xlsx` (columns: `Symbol`, `Quantity`, `Invested`, `CMP`) "
        "to see your holdings here."
    )
    st.stop()

total_invested = holdings["Invested"].sum()
total_value = holdings["Current Value"].sum()
total_gain = total_value - total_invested
total_gain_pct = (total_gain / total_invested * 100) if total_invested else float("nan")

portfolio_pe, pe_count, pe_coverage = portfolio_earnings_pe(holdings)

col1, col2, col3, col4 = st.columns([2, 1, 1, 1])
col1.metric("Current value", inr_short(total_value))
col2.metric("Invested", inr_short(total_invested))
col3.metric("Gain", inr_short(total_gain, signed=True), percent(total_gain_pct) if pd.notna(total_gain_pct) else None,
            delta_arrow="off", delta_color="normal" if total_gain >= 0 else "inverse")
col4.metric(
    "Portfolio PE", f"{portfolio_pe:.1f}" if pd.notna(portfolio_pe) else "—",
    help=f"Total value ÷ total earnings. Covers {pe_count} of {len(holdings)} holdings ({pe_coverage:.0f}% of value); "
         "loss-makers and holdings without a PE are left out.",
)

# Computed once, before the tabs below, since Quality and Diversification both read it.
universe = load_universe_cache()
if universe is not None:
    universe = merge_ownership_data(merge_market_data(universe, sheets), sheets)

holdings_tab, quality_tab, diversification_tab, optimization_tab = st.tabs(
    ["Holdings", "Quality", "Diversification", "Optimization"]
)

with holdings_tab:
    split = portfolio_gain_split(holdings)
    st.subheader(gain_headline(split))
    render_gain_split_chart(split)

    section("Holdings")
    size_col, search_col = st.columns([3, 1.2], vertical_alignment="bottom")
    search = search_col.text_input(
        "Search by symbol or industry", placeholder="Search symbol or industry", label_visibility="collapsed"
    ).strip()
    size = size_col.segmented_control(
        "Holding size", [*SIZE_BANDS, "All"], default=SIZE_BANDS[0], required=True, disabled=bool(search),
        label_visibility="collapsed", key="portfolio_size",
    )
    filtered = holdings.assign(Size=portfolio_size_band(holdings)).sort_values("Current Value", ascending=False)
    if search:  # a search always covers every holding, whatever size is picked
        filtered = filtered[
            filtered["Symbol"].str.contains(search, case=False, na=False, regex=False)
            | filtered["Industry"].str.contains(search, case=False, na=False, regex=False)
        ]
    elif size != "All":
        filtered = filtered[filtered["Size"] == size]
    st.caption(f"{len(filtered)} of {len(holdings)} holdings")

    if filtered.empty:
        st.info("No holdings match. Try a symbol such as ITC, or an industry such as Banks.")
    else:
        table = filtered[[
            "Symbol", "Industry", "Current Value", "Weight (%)", "Invested", "Gain/Loss", "Gain (%)", "PE",
            "Quantity", "CMP",
        ]].reset_index(drop=True)
        styler = style_diverging(
            table.style.format({
                "Current Value": inr, "Invested": inr, "Gain/Loss": lambda v: inr(v, signed=True),
                "Gain (%)": percent, "PE": lambda v: f"{v:.1f}" if v > 0 else "—",
                "Quantity": "{:,.0f}", "CMP": "₹{:,.2f}",
            }, na_rep="—"),
            ["Gain/Loss", "Gain (%)"],
        ).map(lambda v: "color: #B23A0A; font-weight: 600" if v > HIGH_PE else "", subset=["PE"])
        event = st.dataframe(
            styler, width="stretch", height="content" if len(table) <= 25 else 700, row_height=40, hide_index=True,
            on_select="rerun", selection_mode="single-row", key=f"portfolio_table_{size}_{search}",
            placeholder="—",
            column_config={
                "Current Value": st.column_config.NumberColumn("Value"),
                "Weight (%)": st.column_config.ProgressColumn(
                    "Weight", format="%.1f%%", min_value=0, max_value=float(holdings["Weight (%)"].max()), color="#9DB4C8"
                ),
            },
        )
        if event.selection.rows:
            st.session_state["jump_to_symbol"] = table.iloc[event.selection.rows[0]]["Symbol"]
            st.switch_page("src/pages/data_explorer.py")

    summary = portfolio_size_summary(holdings)
    small = summary[summary["Size"] == SIZE_BANDS[2]]
    if small.empty:
        section("Holdings by size")
    else:
        small = small.iloc[0]
        title = f"{small['Holdings']} holdings sit below 1% each: {small['Value share (%)']:.0f}% of the value"
        if pd.notna(small["Gain share (%)"]):
            title += f", {small['Gain share (%)']:.0f}% of the gain".replace("-", "−")
        section(title)
    summary = summary[[
        "Size", "Holdings", "Current Value", "Value share (%)", "Invested", "Gain/Loss", "Gain (%)", "Gain share (%)",
    ]]
    st.dataframe(
        style_diverging(
            summary.style.format({
                "Current Value": inr, "Invested": inr, "Gain/Loss": lambda v: inr(v, signed=True),
                "Gain (%)": percent, "Gain share (%)": "{:.1f}%",
            }, na_rep="—"),
            ["Gain/Loss", "Gain (%)"],
        ),
        width="stretch", hide_index=True, row_height=40,
        column_config={
            "Current Value": st.column_config.NumberColumn("Value"),
            "Value share (%)": st.column_config.ProgressColumn(
                "Share of value", format="%.1f%%", min_value=0, max_value=100, color="#9DB4C8"
            ),
            "Gain share (%)": st.column_config.NumberColumn("Share of gain"),
        },
    )

with quality_tab:
    if universe is None:
        st.info("Open the Screens page once to build the fundamentals cache.")
    else:
        clean_universe = mask_negative_net_worth(universe)
        quality = portfolio_quality_frame(holdings, clean_universe)
        companies = portfolio_quality_table(quality, clean_universe, financial=False)

        st.subheader(quality_headline(companies))
        st.caption("ROCE in the latest year, leaving out financials. Half of the remaining money is in companies above your figure.")
        bands = portfolio_roce_bands(quality)
        render_roce_band_chart(bands)
        weak = bands[bands["Band"] == "Below 10%"]
        if not weak.empty:
            weak = weak.iloc[0]
            st.caption(
                f"Largest holding earning below 10%: {weak['Largest']}, {weak['Largest share (%)']:.1f}% of your portfolio."
            )

        st.divider()
        value = quality["Current Value"].sum()
        financial_share = quality.loc[quality["Financial"], "Current Value"].sum() / value * 100 if value else 0.0
        table_col, trend_col = st.columns([1.15, 1], gap="large")
        with table_col:
            st.subheader("Against all listed companies")
            st.markdown(f"**Everything except financials, {100 - financial_share:.0f}% of value**")
            show_quality_table(companies)
            st.caption(
                "Yours is the middle of your money: half sits in companies above it, half below. Your money ahead is the "
                "share in companies that beat the typical listed one; orange means under half. For debt to equity, "
                "ahead means lower. Latest completed year. "
                "ROE and debt to equity leave out companies with negative net worth."
            )
        with trend_col:
            st.subheader("Ten years of your companies")
            trend_options = {
                "ROCE": "ROCE", "Nalanda's F": "ROCEExCash", "ROE": "ROE", "Operating margin": "OPM", "Net margin": "NPM",
            }
            trend_label = st.segmented_control(
                "Measure", list(trend_options), default="ROCE", required=True, label_visibility="collapsed",
                key="portfolio_quality_trend",
            )
            render_comparison_trend(portfolio_quality_trend(
                quality, clean_universe, trend_options[trend_label], annual_period_labels(sheets)
            ))
            st.caption(
                "Financials left out. This is how the companies you hold today did in past years, at today's weights. "
                "It isn't your own track record."
            )
            if quality["Financial"].any():
                st.markdown(f"**Financials, {financial_share:.0f}% of value**")
                show_quality_table(portfolio_quality_table(quality, clean_universe, financial=True))

        section("Quality by holding")
        band = st.segmented_control(
            "ROCE band", ["All", *bands["Band"]], default="All", required=True, label_visibility="collapsed",
            key="portfolio_quality_band",
        )
        # Reads the same plain "_saved" shadow keys pages/screens.py's widgets copy
        # themselves into on every run — see overrides.resolve_overrides.
        overlay = portfolio_screen_overlay(universe, holdings, resolve_overrides(st.session_state))
        listing = quality.merge(screen_family_scores(overlay), on="Symbol", how="left")
        listing[["ROCE Y1 (%)", "DebtEquity Latest (%)"]] = listing[["ROCE Y1 (%)", "DebtEquity Latest (%)"]].mask(
            listing["Financial"]
        )
        if band != "All":
            listing = listing[listing["Band"] == band]
        listing = listing.sort_values("Current Value", ascending=False).reset_index(drop=True)
        st.caption(f"{len(listing)} of {len(holdings)} holdings, {listing['Current Value'].sum() / value * 100:.1f}% of value"
                   if value else f"{len(listing)} of {len(holdings)} holdings")

        shown = listing[[
            "Symbol", "Industry", "Weight (%)", "ROCE Y1 (%)", "ROE Y1 (%)", "Net 10Y CAGR (%)", "DebtEquity Latest (%)",
            "Moats", "Nalanda's F", "Vijay Malik Pro",
        ]].rename(columns={
            "ROCE Y1 (%)": "ROCE", "ROE Y1 (%)": "ROE", "Net 10Y CAGR (%)": "Profit growth, 10Y",
            "DebtEquity Latest (%)": "Debt to equity",
        })
        weak_roce = listing["ROCE Y1 (%)"] < 10
        weak_roe = listing["Financial"] & (listing["ROE Y1 (%)"] < 10)
        plain = lambda v: f"{v:.1f}%".replace("-", "−")
        styler = (
            shown.style.format(
                {"ROCE": plain, "ROE": plain, "Profit growth, 10Y": plain, "Debt to equity": plain}, na_rep="—"
            )
            .apply(lambda _: [BEHIND_COLOR if w else "" for w in weak_roce], subset=["ROCE"])
            .apply(lambda _: [BEHIND_COLOR if w else "" for w in weak_roe], subset=["ROE"])
        )
        event = st.dataframe(
            styler, width="stretch", height="content" if len(shown) <= 12 else 520, row_height=40, hide_index=True,
            on_select="rerun", selection_mode="single-row", key=f"portfolio_quality_table_{band}",
            placeholder="—",
            column_config={
                "Weight (%)": st.column_config.ProgressColumn(
                    "Weight", format="%.1f%%", min_value=0, max_value=float(holdings["Weight (%)"].max()), color="#9DB4C8"
                ),
                "Moats": st.column_config.NumberColumn("Moats (of 7)"),
                "Nalanda's F": st.column_config.NumberColumn("Nalanda's F (of 4)"),
                "Vijay Malik Pro": st.column_config.NumberColumn("Vijay Malik Pro (of 9)"),
            },
        )
        if event.selection.rows:
            st.session_state["jump_to_symbol"] = shown.iloc[event.selection.rows[0]]["Symbol"]
            st.switch_page("src/pages/data_explorer.py")
        st.caption(
            "Orange marks ROCE below 10%, or ROE below 10% for financials. A dash means no figure, or one that doesn't suit "
            "the company: ROCE and debt for financials, ROE and debt where net worth is negative. The last three columns "
            "count checks passed, using the Screens page's current settings."
        )

        with st.expander("Screen pass/fail by holding"):
            screen_columns = [c for c in overlay.columns if c not in ("Symbol", "Screens Passed")]
            st.dataframe(
                style_tri_state(overlay[["Symbol", *screen_columns]], screen_columns),
                width="stretch", hide_index=True, column_config=tri_state_column_config(screen_columns),
            )

with diversification_tab:
    st.subheader("Industry exposure")
    exposure = portfolio_industry_exposure(holdings)
    top = exposure.iloc[0]
    e1, e2 = st.columns(2)
    e1.metric("Industries", f"{len(exposure)}")
    e2.metric("Largest industry", f"{top['Industry']} ({top['Weight (%)']:.1f}%)" if pd.notna(top["Weight (%)"]) else "—")
    render_bar_chart(exposure.set_index("Industry")["Weight (%)"])
    exposure_styler = exposure.style.format(
        {"Current Value": "{:,.2f}", "Weight (%)": "{:.2f}", "Gain (%)": "{:.2f}"}, na_rep="—"
    )
    st.dataframe(
        style_diverging(exposure_styler, ["Gain (%)"]),
        use_container_width=True,
        hide_index=True,
    )

    section("Market share")
    if universe is None:
        st.info("Open the Screens page once to build the fundamentals cache.")
    else:
        # Reads the same "_saved" shadow keys the Market Share tab's own widgets
        # copy themselves into — same cross-page-sync pattern as the Screens
        # section above, so these counts always match whatever the Screens page
        # currently has configured.
        ms_growing_threshold = st.session_state.get("market_share_growing_threshold_saved", 1.0)
        ms_declining_threshold = st.session_state.get("market_share_declining_threshold_saved", -1.0)

        holding_share = portfolio_market_share(holdings, universe)
        growing_count = (holding_share["Share Δ (pp)"] > ms_growing_threshold).sum()
        declining_count = (holding_share["Share Δ (pp)"] < ms_declining_threshold).sum()

        s1, s2 = st.columns(2)
        s1.metric("Holdings gaining share", f"{growing_count}")
        s2.metric("Holdings losing share", f"{declining_count}")
        st.caption(
            f"Gaining = Share Δ above {ms_growing_threshold:+.2f}pp, losing = below {ms_declining_threshold:+.2f}pp "
            "(the Market Share tab's current thresholds), within each holding's own Basic Industry."
        )

        chart_series = holding_share.dropna(subset=["Share Δ (pp)"]).set_index("Symbol")["Share Δ (pp)"]
        render_bar_chart(chart_series, diverging=True)

        share_styler = holding_share.style.format(
            {"Current Share (%)": "{:.2f}", "Share Δ (pp)": "{:.2f}"}, na_rep="—"
        )
        st.dataframe(
            style_diverging(share_styler, ["Share Δ (pp)"]),
            use_container_width=True,
            hide_index=True,
        )

with optimization_tab:
    st.subheader("Efficient Frontier")
    price_history, sheet_symbols = load_price_history(
        sheets.get("Portfolio price history"), tuple(holdings["Symbol"].astype(str))
    )
    if price_history is None or price_history.empty:
        st.info(
            "No prices for your holdings. Run `fetch_india.bat` in the `Market data` folder, or add a "
            "`Portfolio price history` sheet to `Raw data.xlsx` (Date + one column of weekly closing prices per symbol)."
        )
    else:
        lookback_years = st.slider("Lookback (years)", 1, 10, 5, key="frontier_lookback_years")
        returns, excluded = portfolio_price_returns(
            {"Portfolio price history": price_history}, holdings["Symbol"].tolist(), lookback_years
        )

        st.caption(
            f"{len(returns.columns)} of {len(holdings)} holdings have enough weekly price history over the last "
            f"{lookback_years} year(s) to be included below."
        )
        if sheet_symbols:
            st.caption(
                "Prices from the `Portfolio price history` sheet, because the Market data store has none: "
                f"{', '.join(sheet_symbols)}."
            )
        if excluded:
            st.caption(f"Excluded for missing/insufficient price history: {', '.join(excluded)}.")

        if returns.shape[1] < 2:
            st.caption("Not enough holdings with usable price history to plot a frontier.")
        else:
            # Constraints shared by the frontier curve and every Suggested-weights method below —
            # prevents the concentrated single-name bets plain long-only mean-variance optimization
            # otherwise produces (confirmed live: 17%+ in one holding at the unconstrained default).
            c1, c2, c3 = st.columns(3)
            max_weight_pct = c1.slider("Max weight per holding (%)", 1, 100, 5, key="frontier_max_weight")
            max_sector_weight_pct = c2.slider("Max weight per Industry (%)", 5, 100, 25, key="frontier_max_sector_weight")
            recommended_shrinkage = optimal_shrinkage_intensity(returns) * 100
            shrinkage_pct = c3.slider(
                "Covariance shrinkage (%)", 0, 100, round(recommended_shrinkage), key="frontier_shrinkage"
            )
            st.caption(
                f"Recommended shrinkage (auto, Ledoit-Wolf-style): {recommended_shrinkage:.0f}%. Shrinkage stabilizes "
                "the covariance estimate — important at shorter lookbacks, where there are fewer weekly observations "
                "than holdings."
            )
            max_weight, max_sector_weight, shrinkage = max_weight_pct / 100, max_sector_weight_pct / 100, shrinkage_pct / 100

            sector_by_symbol = (
                holdings.drop_duplicates(subset="Symbol", keep="first")
                .set_index("Symbol")["Industry"]
                .reindex(returns.columns)
            )

            frontier = efficient_frontier_from_returns(
                returns, max_weight=max_weight, sector_by_symbol=sector_by_symbol, max_sector_weight=max_sector_weight,
                shrinkage=shrinkage,
            )
            point = portfolio_frontier_point(returns, holdings, shrinkage=shrinkage)

            st.caption(
                f"{point['weight_covered_pct']:.0f}% of portfolio value is covered by the included holdings above."
            )

            if frontier.empty:
                st.caption(
                    "Could not build a frontier under these constraints — try loosening the weight/Industry caps."
                )
            else:
                holdings_points = pd.DataFrame({
                    "Symbol": returns.columns,
                    "Return (%)": returns.mean().to_numpy() * 52 * 100,
                    "Volatility (%)": returns.std().to_numpy() * (52 ** 0.5) * 100,
                })
                render_frontier_chart(frontier, holdings_points, point)
                st.caption(
                    "Built from weekly price history, annualized assuming 52 periods/year. A historical estimate of "
                    "past return/risk, not a forecast — long-only weights (no short-selling)."
                )

                st.markdown("**Suggested weights**")
                asset_columns = list(returns.columns)
                method = st.radio(
                    "Optimization method",
                    ["Mean-Variance Frontier", "Minimum Variance", "Risk Parity"],
                    horizontal=True,
                    key="frontier_method",
                )

                chosen_weights = None
                if method == "Mean-Variance Frontier":
                    min_return, max_return = float(frontier["Return (%)"].min()), float(frontier["Return (%)"].max())
                    if min_return >= max_return:
                        nearest = frontier.iloc[0]
                        st.caption("Only one return level is achievable at this lookback — showing its weights below.")
                    else:
                        default_target = (
                            point["return_pct"] if pd.notna(point["return_pct"]) else (min_return + max_return) / 2
                        )
                        default_target = min(max(default_target, min_return), max_return)
                        target_return = st.slider(
                            "Target annual return (%) — pick a point on the frontier to see its weights",
                            min_return, max_return, default_target, key="frontier_target_return",
                        )
                        nearest = frontier.iloc[(frontier["Return (%)"] - target_return).abs().to_numpy().argmin()]
                    chosen_weights = nearest
                    achieved_return, achieved_vol = nearest["Return (%)"], nearest["Volatility (%)"]
                else:
                    preset_fn = minimum_variance_weights if method == "Minimum Variance" else risk_parity_weights
                    chosen_weights = preset_fn(
                        returns, max_weight=max_weight, sector_by_symbol=sector_by_symbol,
                        max_sector_weight=max_sector_weight, shrinkage=shrinkage,
                    )
                    if chosen_weights.isna().any():
                        st.caption(
                            "Could not find a feasible portfolio under these constraints — try loosening the "
                            "weight/Industry caps."
                        )
                        chosen_weights = None
                    else:
                        mu, sigma = annualized_mean_covariance(returns, shrinkage=shrinkage)
                        w = chosen_weights.to_numpy()
                        achieved_return, achieved_vol = float(w @ mu) * 100, float((w @ sigma @ w) ** 0.5) * 100

                if chosen_weights is not None:
                    current_weights = portfolio_current_weights(returns, holdings)
                    weights_table = pd.DataFrame({
                        "Symbol": asset_columns,
                        "Suggested Weight (%)": [chosen_weights[s] * 100 for s in asset_columns],
                        "Current Weight (%)": [current_weights[s] * 100 for s in asset_columns],
                    })
                    weights_table["Difference (pp)"] = (
                        weights_table["Suggested Weight (%)"] - weights_table["Current Weight (%)"]
                    )
                    weights_table = weights_table.sort_values("Suggested Weight (%)", ascending=False)

                    st.caption(
                        f"At {achieved_return:.2f}% return / {achieved_vol:.2f}% volatility — the {method} mix "
                        "under the caps above, next to what you actually hold."
                    )
                    weights_styler = weights_table.style.format(
                        {"Suggested Weight (%)": "{:.2f}", "Current Weight (%)": "{:.2f}", "Difference (pp)": "{:+.2f}"}
                    )
                    st.dataframe(
                        style_diverging(weights_styler, ["Difference (pp)"]),
                        use_container_width=True,
                        hide_index=True,
                    )
                    st.caption(
                        "Positive Difference = the chosen method suggests holding more of this than you currently "
                        "do, negative = less — based on the same historical price window as the chart above, not a "
                        "recommendation to trade."
                    )
