import pandas as pd
import streamlit as st

from charts import (
    render_category_changes,
    render_profit_breadth,
    render_rate_history,
    render_sparkline,
    render_year_line,
)
from data_loader import (
    PRICE_LIMIT,
    add_store_macro,
    annual_period_labels,
    cpi_category_changes,
    listed_ten_years,
    load_raw,
    load_universe_cache,
    macro_exposures,
    macro_headline,
    macro_readings,
    macro_signals,
    macro_table,
    portfolio_view,
    profit_breadth,
    profit_fell,
    quarter_growth,
    quarter_label,
    quarter_months,
    sector_growth,
)
from industry_config import CYCLICAL_INDUSTRIES
from layout import section
from prices import macro_daily, macro_monthly

PRESSURES = [  # key in macro_signals() and macro_exposures(), what happens, who is most open to it
    ("prices", "Costs keep rising", "Operating margin under 10%"),
    ("rates", "Borrowing gets dearer", "Interest cover under 3 times"),
    ("rupee", "The rupee weakens", "Fuel refiners, who import crude"),
    ("activity", "Activity slows down", "Cyclical industries"),
]
SPANS = {"1 year": 1, "5 years": 5, "10 years": 10, "All": None}
ORANGE = "color: #B23A0A; font-weight: 600"


def crore(value):
    sign = "−" if value < 0 else ""
    return "—" if pd.isna(value) else f"{sign}₹{abs(value):,.0f} Cr"


def day(when):
    return f"{when.day} {when:%b %Y}"


def weight_bar(label, top):
    return st.column_config.ProgressColumn(label, format="%.1f%%", min_value=0, max_value=top, color="#1E3A5F")


st.title("Macro")

try:
    sheets = load_raw()
except RuntimeError as exc:
    st.error(str(exc))
    st.stop()

if "Macro" not in sheets:
    st.info("Add a `Macro` sheet to `Raw data.xlsx` (a `Parameter` column plus one column per date) to see this page.")
    st.stop()

daily = macro_daily()
table = add_store_macro(macro_table(sheets), macro_monthly())
tiles = macro_readings(table)
if not tiles:
    st.info("The `Macro` sheet has no data yet.")
    st.stop()

signals = macro_signals(table)
st.subheader(macro_headline(signals, table))
for start in range(0, len(tiles), 4):
    for column, tile in zip(st.columns(4, gap="large"), tiles[start:start + 4]):
        with column:
            st.markdown(f"{tile['name']} :gray[· {tile['month']:%b}]")
            reading = f" :orange[**{tile['reading']}**]" if tile["alert"] else f" **{tile['reading']}**" if tile["reading"] else ""
            st.markdown(f"<span style='font-size: 1.9rem; line-height: 1.2'>{tile['value']}</span>", unsafe_allow_html=True)
            st.markdown(reading or "&nbsp;")
            render_sparkline(tile["series"], tile["alert"], tile["mark"])
            st.caption(tile["note"])
if not daily:
    st.caption("Rupee and interest rates: run `fetch_macro.bat` in the `Market data` folder to add them.")

holdings = portfolio_view(sheets) if "Portfolio" in sheets else pd.DataFrame()
universe = load_universe_cache()

section("What this could mean for your holdings")
if holdings.empty:
    st.info("Your `Portfolio` sheet is empty.")
elif universe is None:
    st.info("Open the Screens page once to build the fundamentals cache.")
else:
    exposed = macro_exposures(holdings, universe, sheets["Industry"], CYCLICAL_INDUSTRIES)
    rows = []
    for key, event, who in PRESSURES:
        signal, mine = signals[key], exposed[key]
        rows.append({
            "If": event, "Signal now": {True: "Watch", False: "Calm", None: "—"}[signal["on"]], "Why": signal["why"],
            "Most open to it": who, "Holdings": len(mine), "Share of your money": mine["Weight (%)"].sum(),
            "Largest": ", ".join(f"{s} {w:.1f}%" for s, w in mine.head(3).itertuples(index=False)) or "None",
        })
    pressures = pd.DataFrame(rows)
    st.caption("Four ways the economy could hurt you, and how much of your money is in the companies most open to each.")
    st.dataframe(
        pressures.style.map(lambda v: ORANGE if v == "Watch" else "", subset=["Signal now"]),
        width="stretch", height="content", hide_index=True,
        column_config={
            "If": st.column_config.TextColumn(width=145),
            "Signal now": st.column_config.TextColumn(width=85),
            "Why": st.column_config.TextColumn(width=315),
            "Most open to it": st.column_config.TextColumn(width=195),
            "Holdings": st.column_config.NumberColumn(width=70),
            "Share of your money": weight_bar("Share of your money", max(20.0, pressures["Share of your money"].max())),
            "Largest": st.column_config.TextColumn(width=345),
        },
    )
    exporters = exposed["exporters"]["Weight (%)"].sum()
    st.caption(
        "A holding can be in more than one row, so the shares don't add up. The links are rules of thumb, not predictions."
        + (f" A weaker rupee can also help exporters: your IT and pharma holdings are {exporters:.1f}% of your money." if exporters else "")
    )

breadth = pd.DataFrame() if holdings.empty or "Quarter" not in sheets else profit_breadth(sheets["Quarter"], holdings)
if not breadth.empty and pd.notna(breadth["Yours (%)"].iloc[-1]):
    latest = breadth.iloc[-1]
    growth = quarter_growth(sheets["Quarter"], latest["Code"])
    section(f"{latest['Yours (%)']:.0f}% of your money is in companies whose profit grew last quarter")
    st.caption(f"{quarter_months(latest['Code'])} ({quarter_label(latest['Code'])}) against a year earlier. "
               f"Across all listed companies, {latest['All listed (%)']:.0f}% grew.")
    chart_col, table_col = st.columns([1.25, 1], gap="large")
    with chart_col:
        render_profit_breadth(breadth)
        st.caption("Yours is by value, at today's holdings and weights, so earlier quarters aren't your track record.")
    with table_col:
        fell = profit_fell(growth, holdings)
        if fell.empty:
            st.markdown("None of your holdings with figures had a fall in profit.")
        else:
            st.markdown("**Your largest holdings whose profit fell**")
            st.dataframe(
                fell.head(6).style.format({"Weight (%)": "{:.1f}%", "Before": crore, "Now": crore}),
                width="stretch", height="content", hide_index=True,
                column_config={"Before": "A year ago", "Now": "Last quarter", "Weight (%)": "Weight"},
            )
            missing = holdings.loc[~holdings["Symbol"].isin(growth.index), "Symbol"].nunique()
            st.caption(f"{len(fell)} holdings in all, {fell['Weight (%)'].sum():.1f}% of your money."
                       + (f" {missing} more have no usable figures for the quarter." if missing else ""))
    sectors = sector_growth(growth, holdings, sheets["Industry"])
    st.dataframe(
        sectors.style.format({"Weight (%)": "{:.1f}%", "Sales growth (%)": "{:.0f}%"}, na_rep="—"),
        width="stretch", height="content", hide_index=True,
        column_config={
            "Weight (%)": "Your weight",
            "Sales growth (%)": st.column_config.NumberColumn("Typical sales growth", help="The middle company of all listed ones in the sector."),
            "Listed grew (%)": st.column_config.ProgressColumn("Listed companies with growing profit", format="%.0f%%", min_value=0, max_value=100, color="#9DB4C8"),
            "Yours grew (%)": st.column_config.ProgressColumn("Your money with growing profit", format="%.0f%%", min_value=0, max_value=100, color="#1E3A5F"),
        },
    )

if daily:
    st.divider()
    heading = st.empty()
    span = st.segmented_control("Period", list(SPANS), default="5 years", required=True, key="macro_span", label_visibility="collapsed")
    end = max(s.index[-1] for s in daily.values())
    since = end - pd.DateOffset(years=SPANS[span]) if SPANS[span] else None
    shown = {name: s if since is None else s[s.index >= since] for name, s in daily.items()}
    shown = {name: s for name, s in shown.items() if len(s)}
    rupee = shown.get("USDINR")
    if rupee is not None and len(rupee) > 1:
        move = (rupee.iloc[-1] / rupee.iloc[0] - 1) * 100
        heading.subheader(f"A dollar costs ₹{rupee.iloc[-1]:.2f}, {'up' if move >= 0 else 'down'} {abs(move):.0f}% since {rupee.index[0]:%B %Y}")
    else:
        heading.subheader("Interest rates")
    rupee_col, rate_col = st.columns(2, gap="large")
    with rupee_col:
        st.markdown("**Rupees per dollar**")
        if rupee is None:
            st.info("No rupee data yet. Run `fetch_macro.bat` in the `Market data` folder.")
        else:
            weekly = rupee.resample("W-FRI").last().dropna() if len(rupee) > 400 else rupee
            weekly.index = weekly.index.where(weekly.index <= rupee.index[-1], rupee.index[-1])
            render_rate_history({"Rupee": weekly}, unit="₹")
            st.caption(f"A rising line is a weaker rupee. To {day(rupee.index[-1])}.")
    with rate_col:
        st.markdown("**Interest rates**")
        rates = {label: shown[name] for name, label in (("REPO", "RBI repo"), ("GSEC10Y", "10-year bond")) if name in shown}
        if not rates:
            st.info("No interest rates yet. Run `fetch_macro.bat` in the `Market data` folder.")
        else:
            render_rate_history(rates, steps=("RBI repo",))
            st.caption("The RBI sets the repo rate; the 10-year government bond shows what the market expects. "
                       + "; ".join(f"{label} to {day(s.index[-1])}" if label == "RBI repo" else f"{label} average for {s.index[-1]:%B %Y}" for label, s in rates.items()) + ".")

st.divider()
prices_col, years_col = st.columns(2, gap="large")
with prices_col:
    changes, base, yearly = cpi_category_changes(table)
    if changes.empty:
        st.subheader("Where prices are rising")
        st.info("Needs at least two months of the CPI categories in the `Macro` sheet.")
    else:
        top = changes.iloc[0]
        st.subheader(f"{top['Category']}: prices {'up' if top['Change (%)'] >= 0 else 'down'} {abs(top['Change (%)']):.0f}% "
                     + ("in a year" if yearly else f"since {base:%B}"))
        st.caption("Consumer prices against a year earlier, by category" if yearly else f"Consumer prices since {base:%B %Y}, by category")
        render_category_changes(changes, PRICE_LIMIT)
        st.caption("Orange marks more than 6%, the top of the RBI's target range for yearly inflation.")
with years_col:
    if universe is None:
        st.subheader("Ten years of listed companies")
        st.info("Open the Screens page once to build the fundamentals cache.")
    else:
        history = listed_ten_years(universe, annual_period_labels(sheets, years=10))
        st.subheader("Ten years of listed companies")
        st.caption("All companies added together, financials left out")
        measure = st.segmented_control("Measure", list(history.columns), default=history.columns[0], required=True, key="macro_measure", label_visibility="collapsed")
        values = history[measure].dropna()
        render_year_line(values, measure)
        if len(values):
            st.caption(f"{values.iloc[-1]:.1f}% in {values.index[-1]}, from {values.iloc[0]:.1f}% in {values.index[0]}. "
                       f"Highest {values.max():.1f}% ({values.idxmax()}), lowest {values.min():.1f}% ({values.idxmin()}).")
