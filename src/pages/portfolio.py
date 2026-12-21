import pandas as pd
import streamlit as st

from charts import (
    MARKET_SHARE_COLORS,
    ROCE_BAND_COLORS,
    render_backtest_swings,
    render_band_chart,
    render_calmer_curve,
    render_comparison_trend,
    render_frontier_chart,
    render_gain_split_chart,
    render_promised_delivered,
    render_sector_comparison,
    render_swing_curve,
)
from layout import section
from overrides import resolve_overrides
from data_loader import (
    MARKET_SHARE_BANDS,
    SIZE_BANDS,
    add_macro_sector,
    annual_period_labels,
    annualized_mean_covariance,
    calmer_backtest,
    calmer_portfolio,
    efficient_frontier_from_returns,
    equal_holdings,
    load_raw,
    load_universe_cache,
    market_share_band,
    mask_negative_net_worth,
    merge_market_data,
    merge_ownership_data,
    minimum_variance_weights,
    optimal_shrinkage_intensity,
    portfolio_band_summary,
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
    portfolio_sector_exposure,
    portfolio_screen_overlay,
    portfolio_size_band,
    portfolio_size_summary,
    portfolio_swings,
    portfolio_view,
    risk_parity_weights,
    screen_family_scores,
)
from prices import holdings_price_history, market_weekly
from tables import inr, inr_short, style_diverging, style_tri_state, tri_state_column_config

HIGH_PE = 100  # PE above this is highlighted in the Holdings table
SWING_YEARS = 3  # price window behind the Diversification tab's swing figures
SWING_MARK = 20  # "your 20 largest holdings"
SHARE_BAND_STYLE = {"Gaining": "color: #0ca30c; font-weight: 600", "Losing": "color: #d03b3b; font-weight: 600"}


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


@st.cache_data(ttl=600, show_spinner=False)
def load_market_weekly(sheet: pd.DataFrame | None):
    return market_weekly(sheet)


CALMER_MOVES = [2, 5, 10, 15, 20, 30]  # % of the portfolio
CALMER_TEST_MOVE = 10  # the amount the track record tests


@st.cache_data(show_spinner="Working out the changes…")
def calmer_plans(returns: pd.DataFrame, holdings: pd.DataFrame) -> dict:
    """calmer_portfolio() for every amount, swapping and adding: {(selling, move %): plan or None}."""
    return {
        (selling, move): calmer_portfolio(returns, holdings, move / 100, selling)
        for selling in (True, False) for move in CALMER_MOVES
    }


@st.cache_data(show_spinner="Testing it on past years…")
def calmer_tests(price_history: pd.DataFrame, holdings: pd.DataFrame) -> pd.DataFrame:
    return calmer_backtest(price_history, holdings, CALMER_TEST_MOVE / 100)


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
        render_band_chart(bands, ROCE_BAND_COLORS)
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
    sector_holdings = add_macro_sector(holdings, sheets["Industry"])
    price_history, _ = load_price_history(sheets.get("Portfolio price history"), tuple(holdings["Symbol"].astype(str)))
    swing_returns, swing_excluded = portfolio_price_returns(
        {"Portfolio price history": price_history}, holdings["Symbol"].tolist(), SWING_YEARS
    )
    swings = None if swing_returns.empty else portfolio_swings(
        swing_returns, holdings, load_market_weekly(sheets.get("Portfolio price history"))
    )

    if swings is None:
        st.subheader("How spread you are")
        st.info("No prices for your holdings. Run `fetch_india.bat` in the `Market data` folder.")
        st.metric("Equal-sized holdings", f"{equal_holdings(holdings['Current Value']):.0f}",
                  help=f"Your {len(holdings)} holdings are as spread out as this many equal ones.")
    else:
        curve, count = swings["curve"], len(swings["curve"])
        if count > SWING_MARK:
            st.subheader(
                f"Your {SWING_MARK} largest holdings would have swung {curve['Swing (%)'].iloc[SWING_MARK - 1]:.1f}% a year; "
                f"all {count} together, {swings['swing']:.1f}%"
            )
        else:
            st.subheader(f"Your holdings would have swung {swings['swing']:.1f}% a year")
        chart_col, fact_col = st.columns([2.6, 1], gap="large")
        with chart_col:
            render_swing_curve(curve, swings["market_swing"], SWING_MARK)
            caption = (
                f"Yearly swing: how far the value typically moves in a year. Weekly prices over the last {SWING_YEARS} years, at "
                f"today's weights. Covers {count} holdings, {swings['covered']:.0f}% of value. The past, not a forecast."
            )
            left_out = holdings[holdings["Symbol"].isin(swing_excluded)].nlargest(3, "Current Value")["Symbol"].tolist()
            if left_out:
                caption += f" Largest left out for missing or short price history: {', '.join(left_out)}."
            st.caption(caption)
        with fact_col:
            source = swings["sources"].iloc[0]
            st.metric("Equal-sized holdings", f"{equal_holdings(holdings['Current Value']):.0f}",
                      help=f"Your {len(holdings)} holdings are as spread out as this many equal ones.")
            st.metric("Swings shared with the Nifty 50",
                      "—" if pd.isna(swings["market_share"]) else f"{swings['market_share']:.0f}%",
                      help="The part that comes from the market as a whole. Owning more stocks can't remove it.")
            st.metric("Largest source of swings", f"{source['Symbol']}, {source['Share of swings (%)']:.0f}%",
                      help=f"It is {source['Weight (%)']:.0f}% of the value measured here.")

    if universe is None:
        section("You against the market")
        st.info("Open the Screens page once to build the fundamentals cache.")
    else:
        sectors = portfolio_sector_exposure(sector_holdings, universe)
        widest = sectors.loc[sectors["Difference (pp)"].idxmax()]
        lowest = sectors.loc[sectors["Difference (pp)"].idxmin()]
        section(f"{widest['Sector']}: {widest['You (%)']:.0f}% of your value, {widest['Market (%)']:.0f}% of the market")
        st.caption(
            f"Bars are your share of value; the orange tick is all listed companies by market value. Your largest gap the other "
            f"way is {lowest['Sector']}: {lowest['You (%)']:.0f}% against {lowest['Market (%)']:.0f}%. Orange text marks a gap of "
            "5 points or more."
        )
        render_sector_comparison(sectors)

    industries = portfolio_industry_exposure(sector_holdings)
    small = industries[industries["Weight (%)"] < 1]
    if small.empty:
        section("Industries")
    else:
        section(f"{len(small)} of your {len(industries)} industries are under 1% each, {small['Weight (%)'].sum():.0f}% in all")
    sector_pick = st.selectbox(
        "Sector", ["All sectors", *dict.fromkeys(industries["Sector"])], key="portfolio_industry_sector", width=320
    )
    if sector_pick != "All sectors":
        industries = industries[industries["Sector"] == sector_pick]
    largest_industry = float(portfolio_industry_exposure(sector_holdings)["Weight (%)"].max())
    st.dataframe(
        style_diverging(
            industries.style.format({
                "Current Value": inr, "Gain/Loss": lambda v: inr(v, signed=True), "Gain (%)": percent,
            }, na_rep="—"),
            ["Gain/Loss", "Gain (%)"],
        ),
        width="stretch", height="content" if len(industries) <= 12 else 520, row_height=40, hide_index=True, placeholder="—",
        column_config={
            "Current Value": st.column_config.NumberColumn("Value"),
            "Weight (%)": st.column_config.ProgressColumn(
                "Weight", format="%.1f%%", min_value=0, max_value=largest_industry, color="#9DB4C8"
            ),
        },
    )

    if universe is None:
        section("Market share")
        st.info("Open the Screens page once to build the fundamentals cache.")
    else:
        # Reads the same "_saved" shadow keys the Market Share tab's own widgets copy themselves into, so the
        # cut-offs always match whatever the Screens page currently has configured.
        ms_gaining = st.session_state.get("market_share_growing_threshold_saved", 1.0)
        ms_losing = st.session_state.get("market_share_declining_threshold_saved", -1.0)
        shares = portfolio_market_share(holdings, universe).merge(
            holdings[["Symbol", "Current Value", "Weight (%)"]], on="Symbol"
        )
        shares["Band"] = market_share_band(shares["Share Δ (pp)"], ms_gaining, ms_losing)
        share_bands = portfolio_band_summary(shares, MARKET_SHARE_BANDS)
        by_band = share_bands.set_index("Band")["Value share (%)"]
        section(
            f"{by_band.get('Gaining', 0):.0f}% of your money is in companies gaining market share, "
            f"{by_band.get('Losing', 0):.0f}% in companies losing it"
        )
        st.caption(
            "Share of sales within each company's own Basic Industry: the last 3 years against the 3 before. Gaining means a "
            f"change above {ms_gaining:+.1f} points, losing below {ms_losing:+.1f} (the Market Share tab's settings). "
            "A merger can look like a gain, and a demerger like a loss.".replace("-", "−", 1)
        )
        render_band_chart(share_bands, MARKET_SHARE_COLORS)
        share_pick = st.segmented_control(
            "Market share", ["All", *share_bands["Band"]], default="All", required=True, label_visibility="collapsed",
            key="portfolio_market_share_band",
        )
        if share_pick != "All":
            shares = shares[shares["Band"] == share_pick]
        shares = shares.sort_values("Current Value", ascending=False).reset_index(drop=True)
        st.caption(f"{len(shares)} of {len(holdings)} holdings")
        share_table = shares[["Symbol", "Basic Industry", "Weight (%)", "Current Share (%)", "Share Δ (pp)"]]
        share_event = st.dataframe(
            share_table.style.format({
                "Current Share (%)": "{:.1f}%", "Share Δ (pp)": lambda v: f"{v:+.1f}".replace("-", "−"),
            }, na_rep="—").apply(
                lambda _: [SHARE_BAND_STYLE.get(band, "") for band in shares["Band"]], subset=["Share Δ (pp)"]
            ),
            width="stretch", height="content" if len(shares) <= 12 else 520, row_height=40, hide_index=True, placeholder="—",
            on_select="rerun", selection_mode="single-row", key=f"portfolio_market_share_table_{share_pick}",
            column_config={
                "Basic Industry": st.column_config.TextColumn("Compared with"),
                "Weight (%)": st.column_config.ProgressColumn(
                    "Weight", format="%.1f%%", min_value=0, max_value=float(holdings["Weight (%)"].max()), color="#9DB4C8"
                ),
                "Current Share (%)": st.column_config.NumberColumn("Market share"),
                "Share Δ (pp)": st.column_config.NumberColumn("Change, points"),
            },
        )
        if share_event.selection.rows:
            st.session_state["jump_to_symbol"] = share_table.iloc[share_event.selection.rows[0]]["Symbol"]
            st.switch_page("src/pages/data_explorer.py")
        st.caption('"No figure" means too few listed companies in that industry, or too little sales history, to compare.')

with optimization_tab:
    price_history, sheet_symbols = load_price_history(
        sheets.get("Portfolio price history"), tuple(holdings["Symbol"].astype(str))
    )
    if price_history is None or price_history.empty:
        st.subheader("Calmer portfolio")
        st.info(
            "No prices for your holdings. Run `fetch_india.bat` in the `Market data` folder, or add a "
            "`Portfolio price history` sheet to `Raw data.xlsx` (Date + one column of weekly closing prices per symbol)."
        )
    else:
        headline = st.container()
        how_col, amount_col, span_col = st.columns([1.2, 1.6, 0.8])
        how = how_col.segmented_control(
            "How", ["Swap between holdings", "Add new money"], default="Swap between holdings", required=True, key="calmer_how"
        )
        move = amount_col.segmented_control(
            "How much, as a share of your portfolio", CALMER_MOVES, default=10, required=True,
            format_func=lambda v: f"{v}%", key="calmer_move",
        )
        span = span_col.segmented_control(
            "Price history", [3, 5], default=SWING_YEARS, required=True, format_func=lambda v: f"{v} years", key="calmer_span"
        )
        selling = how == "Swap between holdings"
        calmer_returns, calmer_excluded = portfolio_price_returns(
            {"Portfolio price history": price_history}, holdings["Symbol"].tolist(), span
        )
        plans = {} if calmer_returns.empty else calmer_plans(calmer_returns, holdings)
        plan = plans.get((selling, move))
        if plan is None:
            headline.subheader("Calmer portfolio")
            st.info("This amount can't be placed within the limits (5% a holding, 25% an industry). Try a smaller one.")
        else:
            action = f"Moving {move}% of your portfolio" if selling else f"Adding {move}% in new money"
            verb = "cut" if plan["after"] <= plan["now"] else "raised"
            headline.subheader(f"{action} would have {verb} your swings from {plan['now']:.1f}% to {plan['after']:.1f}%")
            headline.caption(
                "The changes that would have calmed the portfolio most for the amount you choose, using only how prices "
                "moved. No return forecasts."
            )
            # Compared as shown, so the sentence never says "lower" between two equal figures.
            past_now, past_after = round(plan["past_now"], 1), round(plan["past_after"], 1)
            direction = "lower" if past_after < past_now else "higher" if past_after > past_now else "the same"
            headline.markdown(
                f"**Past return: {direction}.** Over the same {span} years, your holdings at today's weights returned "
                f"{past_now:.1f}% a year; after these changes, {past_after:.1f}%. This is history, not a forecast, and plays no "
                "part in choosing the trades.".replace("-", "−")
            )
            names = {True: "Swap", False: "New money"}
            curve = pd.DataFrame(
                [{"How": names[s], "Move (%)": 0, "Swing (%)": plan["now"]} for s in names]
                + [{"How": names[s], "Move (%)": m, "Swing (%)": p["after"]} for (s, m), p in plans.items() if p is not None]
            )
            trades = plan["trades"]
            sales = trades[trades["Change"] != "Buy"]
            chart_col, fact_col = st.columns([2.6, 1], gap="large")
            with chart_col:
                render_calmer_curve(curve, names[selling], move)
            with fact_col:
                st.metric("Sold and bought again" if selling else "New money", inr_short(plan["value"] * move / 100))
                st.metric("Trades", f"{len(trades)}", help=f"{len(sales)} sales and {len(trades) - len(sales)} purchases.")
                st.metric("Gain booked by selling", inr(sales["Gain booked"].sum()),
                          help="Taxable or not depending on how long you held them. Tax isn't worked out here.")
            st.dataframe(
                trades.style.format({
                    "Amount": inr, "Shares": "{:,.0f}", "Weight now (%)": "{:.1f}%", "Weight after (%)": "{:.1f}%",
                    "Gain booked": inr,
                }, na_rep="—").map(
                    lambda v: "font-weight: 600; color: " + ("#1E3A5F" if v == "Buy" else "#B23A0A"), subset=["Change"]
                ),
                width="stretch", height="content", row_height=40, hide_index=True, placeholder="—",
                column_config={
                    "Shares": st.column_config.NumberColumn("Shares, about"),
                    "Weight now (%)": st.column_config.NumberColumn("Weight now"),
                    "Weight after (%)": st.column_config.NumberColumn("Weight after"),
                },
            )
            left_out = holdings[holdings["Symbol"].isin(calmer_excluded)].nlargest(3, "Current Value")["Symbol"].tolist()
            st.caption(
                "A calculation from past prices, not a recommendation. It ignores your view of each company, taxes and "
                "charges. No holding is bought above 5%, or industry above 25%. Trades under 0.25% of the portfolio are left "
                f"out. Amounts and weights are of the {calmer_returns.shape[1]} holdings with enough price history, "
                f"{plan['value'] / total_value * 100:.0f}% of your value"
                + (f"; the largest left out: {', '.join(left_out)}." if left_out else ".")
            )

        section("Would this have worked before?")
        # Behind a button: the test takes several seconds, and the page runs every tab on each load. A plain key (not the
        # button's) remembers the click for the rest of the session.
        if not st.session_state.get("calmer_tests_shown"):
            st.caption(
                f"Tests a {CALMER_TEST_MOVE}% swap once a year over up to 8 past years, choosing from earlier prices only."
            )
            if st.button("Run the test", key="calmer_tests_run"):
                st.session_state["calmer_tests_shown"] = True
                st.rerun()
            tests = None
        else:
            tests = calmer_tests(price_history, holdings)
        if tests is None:
            pass
        elif tests.empty:
            st.caption("Not enough price history to test.")
        else:
            st.caption(
                f"Each test uses only the {SWING_YEARS} years of prices before that date, then checks the year that followed. All "
                "of them use the stocks you hold today, which flatters every return."
            )
            calmer = int((tests["Swing after moving (%)"] < tests["Swing left alone (%)"]).sum())
            swing_col, return_col = st.columns([1.2, 1], gap="large")
            with swing_col:
                st.markdown(f"**Swings fell in {calmer} of {len(tests)} years after moving {CALMER_TEST_MOVE}%**")
                render_backtest_swings(tests)
                mean = tests.mean(numeric_only=True)
                st.caption(
                    f"Year beginning {tests['Start'].iloc[-1]:%B}. On average, swings went from {mean['Swing left alone (%)']:.1f}% "
                    f"to {mean['Swing after moving (%)']:.1f}%, and yearly returns from {mean['Return left alone (%)']:.0f}% to "
                    f"{mean['Return after moving (%)']:.0f}%."
                )
            with return_col:
                st.markdown("**Why return forecasts aren't used**")
                render_promised_delivered(pd.DataFrame([
                    {"Approach": label, "Measure": measure, "Return (%)": mean[f"{measure}, {key} (%)"]}
                    for label, key in (("Aiming for high returns", "high returns"), ("Equal amounts", "equal amounts"))
                    for measure in ("Promised", "Delivered")
                ]).dropna())
                st.caption(
                    "Average yearly return. Promised is what the past prices pointed to; delivered is what followed. Aiming for "
                    "high returns means the middle of the efficient frontier."
                )

        st.divider()
        if st.toggle("Show the full optimizer (efficient frontier, minimum variance, risk parity)", key="show_full_optimizer"):
            st.subheader("Efficient Frontier")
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
