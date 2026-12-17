import pandas as pd
import streamlit as st

from charts import render_trend_chart
from data_loader import (
    RETURN_RATIO_CAP,
    RETURN_RATIO_FLOOR,
    build_trend_frame,
    company_market_share_summary,
    company_market_share_trend,
    company_vantage_metrics,
    evaluate_screens_for_company,
    get_company_view,
    load_raw,
    load_universe_cache,
    merge_market_data,
    merge_ownership_data,
    nalanda_company_summary,
    return_ratio_display_table,
    return_ratio_notes,
)
from layout import section
from overrides import resolve_overrides
from prices import coverage
from reports import build_company_report_html
from tables import style_tri_state, tri_state_column_config

TREND_CHARTS = [
    ("Revenue & Operating Profit (₹ Cr)", ["Rev", "OP"]),
    ("Margins (%)", ["OPM", "NPM"]),
    ("Returns (%)", ["ROE", "ROCE", "ROCEExCash"]),
    ("EPS (₹)", ["EPS"]),
    ("Leverage (%)", ["LiabEquity", "DebtEquity"]),
]

st.title("Stock Fundamentals Explorer")


@st.cache_data(ttl=600, show_spinner=False)
def price_coverage(symbols: tuple[str, ...]):
    return coverage(symbols)


try:
    sheets = load_raw()
except RuntimeError as exc:
    st.error(str(exc))
    st.stop()

companies = sheets["Industry"]

st.header("Companies")
search = st.text_input("Search by symbol or industry")
if search:
    mask = companies["Symbol"].str.contains(search, case=False, na=False) | companies[
        "Industry"
    ].str.contains(search, case=False, na=False)
    filtered = companies[mask]
else:
    filtered = companies

st.caption(f"{len(filtered)} of {len(companies)} companies")
st.dataframe(filtered, use_container_width=True, height=300)

with st.expander("Data health: share prices"):
    health = price_coverage(tuple(companies["Symbol"].dropna().astype(str)))
    if health is None:
        st.caption("No share prices found. Run `fetch_india.bat` in the `Market data` folder to download them.")
    else:
        h1, h2, h3 = st.columns(3)
        h1.metric("Companies with prices", f"{health['with_prices']:,} of {health['companies']:,}")
        h2.metric("Without prices", f"{len(health['missing']):,}")
        h3.metric("Prices up to", f"{health['last_date']:%d %b %Y}")
        st.caption(
            f"Daily prices start on {health['first_date']:%d %b %Y}; {health['since_start']:,} companies go back that "
            "far, the rest start later (usually when they listed)."
        )
        st.caption(
            "Companies delisted or merged before December 2026 have no prices here, so backtests over past years look "
            "better than reality."
        )
        if not health["missing"].empty:
            st.dataframe(health["missing"], use_container_width=True, hide_index=True)

st.header("Company detail")

if "jump_to_symbol" in st.session_state:
    st.session_state["data_explorer_symbol"] = st.session_state.pop("jump_to_symbol")

symbol = st.selectbox(
    "Symbol",
    options=sorted(companies["Symbol"].dropna().unique()),
    key="data_explorer_symbol",
)

if symbol:
    view = get_company_view(symbol, sheets)
    st.subheader(f"{symbol} — {view['industry']}")

    vantage_decay = st.session_state.get("vantage_decay_saved", 0.85)
    vantage_rate = st.session_state.get("vantage_rate_saved", 0.10)
    vantage_min_threshold = st.session_state.get("vantage_min_threshold_saved", 0.0)
    vantage_max_threshold = st.session_state.get("vantage_max_threshold_saved", 1.0)

    # --- Compute everything the Overview tab and the Download report button
    # need, before either exists, so the button (a page-level action, not
    # tied to one tab) stays visible above the tabs regardless of which is
    # selected. No logic here differs from before — only its position moved.
    filters_table = pd.DataFrame(columns=["Filter", "Group", "Passes", "Detail"])
    universe = load_universe_cache()
    basic_industry = view["basic_industry"]
    own_share = pd.DataFrame()
    industry_share = pd.DataFrame()
    share_trend = pd.DataFrame()
    ownership = None
    if universe is not None:
        universe = merge_ownership_data(merge_market_data(universe, sheets), sheets)
        # Reads the plain "_saved" shadow keys pages/screens.py's widgets copy
        # themselves into on every run — see overrides.resolve_overrides.
        overrides = resolve_overrides(st.session_state)
        filters_table = evaluate_screens_for_company(universe, symbol, overrides)
        ownership = nalanda_company_summary(universe, symbol, overrides["nalanda_funnel"])

        share_summary = company_market_share_summary(universe)
        own_share = share_summary.loc[share_summary["Symbol"] == symbol]
        if not own_share.empty:
            industry_share = (
                share_summary.loc[share_summary["Basic Industry"] == basic_industry]
                .sort_values("Current Share (%)", ascending=False)
                .reset_index(drop=True)
            )
            share_trend = company_market_share_trend(universe, "Basic Industry", basic_industry)

    market = view["market"]
    vantage = company_vantage_metrics(
        view["income_statement"], view["balance_sheet"], market["price"], vantage_decay, vantage_rate
    )

    report_html = build_company_report_html(
        symbol, view["industry"], filters_table, market, vantage, view["cagr"], view["quarterly_cagr"]
    )
    st.download_button(
        "Download report",
        data=report_html,
        file_name=f"{symbol}_report.html",
        mime="text/html",
    )

    overview_tab, trends_tab, financials_tab, cagr_tab = st.tabs(["Overview", "Trends", "Financials", "CAGR"])

    with overview_tab:
        st.subheader("Filters")
        if universe is None:
            st.info("Run the Screens page (click Refresh if it's never been run) to see filter results here.")
        else:
            st.dataframe(
                style_tri_state(filters_table, ["Passes"]),
                use_container_width=True,
                hide_index=True,
                column_config=tri_state_column_config(["Passes"]),
            )

        section("Ownership and accounts")
        if universe is None:
            st.info("Run the Screens page (click Refresh if it's never been run) to see ownership data here.")
        elif ownership is None:
            st.caption("Not in the Screens cache — click Refresh on the Screens page.")
        else:
            def show(value, fmt="{}"):
                return "—" if pd.isna(value) else fmt.format(value)

            ocol1, ocol2, ocol3, ocol4, ocol5, ocol6 = st.columns(6)
            ocol1.metric("Owner type", show(ownership["Owner type"]))
            ocol2.metric("Group", show(ownership["Group"]))
            ocol3.metric("Diversified / holdco", show(ownership["Diversified / holdco"]))
            ocol4.metric("Promoter holding", show(ownership["Promoter holding"], "{:.2f}%"))
            ocol5.metric("Pledged", show(ownership["Pledged percentage"], "{:.2f}%"))
            ocol6.metric("Change in holding", show(ownership["Change in promoter holding"], "{:+.2f} pp"))
            ccol1, ccol2, ccol3, ccol4 = st.columns(4)
            for col, year in zip([ccol1, ccol2, ccol3], [1, 2, 3]):
                col.metric(f"C-score Y{year}", show(ownership[f"C-score Y{year}"], "{:.0f}"))
            risk = ownership["risk"]
            ccol4.metric("Nalanda risk gates", "✓ Pass" if risk is True else ("✗ Fail" if risk is False else "—"))
            if ownership["failed_because"]:
                st.caption(f"Failed because: {ownership['failed_because']}")
            st.caption(
                "Nalanda Funnel tab settings (Screens page). The C-score counts red flags out of 5 "
                "(6 with asset growth switched on); the Final verdict is in the Filters table above."
            )

        section("Market share")
        if universe is None:
            st.info("Run the Screens page (click Refresh if it's never been run) to see market share here.")
        elif own_share.empty:
            st.caption(
                f"Not enough peer data in {basic_industry} (fewer than 5 companies with usable revenue "
                "history) to compute market share."
            )
        else:
            rank = industry_share.index[industry_share["Symbol"] == symbol][0] + 1
            row = own_share.iloc[0]
            scol1, scol2, scol3 = st.columns(3)
            scol1.metric("Current Share (%)", f"{row['Current Share (%)']:.2f}")
            scol2.metric("Share Δ (pp)", f"{row['Share Δ (pp)']:+.2f}")
            scol3.metric("Rank in Basic Industry", f"{rank} of {len(industry_share)}")
            st.caption(f"Within {basic_industry} — share of the industry's total revenue, latest fiscal year.")

            if not share_trend.empty:
                top_symbols = industry_share.head(7)["Symbol"].tolist()
                if symbol not in top_symbols:
                    top_symbols = top_symbols[:7] + [symbol]
                wide_trend = share_trend[share_trend["Symbol"].isin(top_symbols)].pivot(
                    index="Year", columns="Symbol", values="Share (%)"
                )
                wide_trend = wide_trend.reindex([f"Y{y}" for y in range(10, 0, -1)]).dropna(how="all")
                st.caption(f"{symbol} plus its top peers by current share, for readability.")
                render_trend_chart(wide_trend, x_field="Year", x_type="N")

        section("Market")
        mcol1, mcol2, mcol3 = st.columns(3)
        mcol1.metric("Price (₹)", f"{market['price']:.2f}" if pd.notna(market["price"]) else "—")
        mcol2.metric("Market Cap (₹ Cr)", f"{market['market_cap_cr']:.2f}" if pd.notna(market["market_cap_cr"]) else "—")
        mcol3.metric("P/E", f"{market['pe']:.2f}" if pd.notna(market["pe"]) else "—")
        if pd.isna(market["price"]):
            st.caption("Add a `Market` sheet (Symbol, CMP, PE, Market cap (INR Cr)) to Raw data.xlsx to see this.")

        section("Vantage")
        vcol1, vcol2, vcol3, vcol4 = st.columns(4)
        vcol1.metric("WA CFO (₹ Cr)", f"{vantage['wa_cfo']:.2f}" if pd.notna(vantage["wa_cfo"]) else "—")
        vcol2.metric("WA Interest (₹ Cr)", f"{vantage['wa_interest']:.2f}" if pd.notna(vantage["wa_interest"]) else "—")
        vcol3.metric("Loan (₹ Cr)", f"{vantage['loan']:.2f}" if pd.notna(vantage["loan"]) else "—")
        vcol4.metric("Total Value (₹ Cr)", f"{vantage['total_value']:.2f}" if pd.notna(vantage["total_value"]) else "—")
        vcol5, vcol6, vcol7, vcol8 = st.columns(4)
        vcol5.metric("Cashflow (₹ Cr)", f"{vantage['cashflow']:.2f}" if pd.notna(vantage["cashflow"]) else "—")
        vcol6.metric("Interest Serviceable (₹ Cr)", f"{vantage['interest_serviceable']:.2f}" if pd.notna(vantage["interest_serviceable"]) else "—")
        vcol7.metric("Value/Share (₹)", f"{vantage['value_per_share']:.2f}" if pd.notna(vantage["value_per_share"]) else "—")
        vcol8.metric("Multiple", f"{vantage['multiple']:.2f}" if pd.notna(vantage["multiple"]) else "—")

    with trends_tab:
        st.subheader("Trends")
        trend_cols = st.columns(2)
        for i, (title, rows) in enumerate(TREND_CHARTS):
            with trend_cols[i % 2]:
                st.caption(title)
                frame = build_trend_frame(view["income_statement"], rows)
                render_trend_chart(frame, x_field="FY", x_type="N")

        section("Returns (%)")
        st.dataframe(return_ratio_display_table(view["income_statement"]), use_container_width=True)
        return_notes = return_ratio_notes(view["income_statement"])
        st.caption(
            f"Return ratios are bounded to {RETURN_RATIO_FLOOR:.0f}%…{RETURN_RATIO_CAP:.0f}%. "
            "▲ = shown at the cap, ▼ = shown at the floor."
        )
        if return_notes:
            st.caption("  \n".join(return_notes))

    with financials_tab:
        st.subheader("Quarterly financials")
        st.dataframe(view["quarterly"], use_container_width=True)

        section("Annual income statement")
        st.dataframe(view["income_statement"], use_container_width=True)

        section("Annual balance sheet")
        st.dataframe(view["balance_sheet"], use_container_width=True)

    with cagr_tab:
        st.subheader("CAGR (annual metrics)")
        st.dataframe(
            view["cagr"],
            use_container_width=True,
            column_config={col: st.column_config.NumberColumn(format="%.2f%%") for col in view["cagr"].columns},
        )

        section("Quarterly Revenue CAGR")
        st.dataframe(
            view["quarterly_cagr"],
            use_container_width=True,
            column_config={
                col: st.column_config.NumberColumn(format="%.2f%%") for col in view["quarterly_cagr"].columns
            },
        )
