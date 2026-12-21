import numpy as np
import pandas as pd
import pytest

from data_loader import (
    calmer_backtest,
    calmer_portfolio,
    past_yearly_return,
    BOTTOM_UP_BS_ROWS,
    BOTTOM_UP_IS_ROWS,
    CCP_EXTRA_CACHE_ROWS,
    NALANDA_FUNNEL_EXTRA_CACHE_ROWS,
    cscore_cache_columns,
    CPI_BASKET_CATEGORIES,
    MOAT_METRIC_CONFIG,
    _cagr_pct,
    _safe_divide,
    add_bs_totals,
    add_capex_and_ratios,
    add_derived_metrics,
    add_rev_growth,
    add_roce,
    add_ssgr,
    add_ttm_column,
    aggregate_universe_by_year,
    and_tri_state,
    annual_period_labels,
    bottom_up_aggregate_table,
    bottom_up_borr_vs_nb,
    build_cagr_table,
    build_trend_frame,
    build_universe_cache,
    cagr_series,
    company_metric_table,
    company_vantage_metrics,
    annualized_mean_covariance,
    cpi_basket_ranking,
    efficient_frontier_from_returns,
    evaluate_screens_for_company,
    failure_detail,
    get_company_view,
    company_market_share_summary,
    company_market_share_trend,
    industry_metric_heatmap_frame,
    industry_metric_median_trend,
    industry_metric_spread_frame,
    industry_metric_thresholds,
    industry_overview,
    industry_revenue_concentration_trend,
    industry_scalar_thresholds,
    load_universe_cache,
    macro_latest_snapshot,
    macro_trend_frame,
    macro_yoy_frame,
    magic_formula_excluded,
    magic_formula_exclusion_detail,
    magic_formula_inputs,
    magic_formula_ranking,
    op_ebit_ttm,
    market_share_movement_passes,
    merge_market_data,
    metric_moat_passes,
    moat_score,
    net_net_passes,
    peer_median_with_fallback,
    pmi_status,
    portfolio_market_share,
    portfolio_current_weights,
    portfolio_frontier_point,
    portfolio_price_returns,
    portfolio_screen_overlay,
    portfolio_view,
    PORTFOLIO_VIEW_COLUMNS,
    portfolio_industry_exposure,
    portfolio_earnings_pe,
    portfolio_gain_split,
    portfolio_size_band,
    portfolio_size_summary,
    minimum_variance_weights,
    optimal_shrinkage_intensity,
    relative_valuation_passes,
    relative_valuation_scatter_frame,
    risk_parity_weights,
    save_universe_cache,
    scalar_metric_passes,
    shrink_covariance_to_diagonal,
    underestimated_funnel,
    underestimated_passes,
    underestimated_ranking,
    UNDERESTIMATED_CHECKS,
    UNDERESTIMATED_FIN_CHECKS,
    NONFIN_GATE_ORDER,
    FIN_GATE_ORDER,
    vantage_metrics,
    vijay_malik_passes,
    vijay_malik_pro_passes,
    weighted_average_by_year,
    SCREEN_LABELS,
    mask_negative_net_worth,
    portfolio_quality_frame,
    portfolio_quality_table,
    portfolio_quality_trend,
    portfolio_roce_bands,
    screen_family_scores,
    value_weighted_median,
    MARKET_SHARE_BANDS,
    PORTFOLIO_INDUSTRY_COLUMNS,
    add_macro_sector,
    equal_holdings,
    market_share_band,
    portfolio_band_summary,
    portfolio_sector_exposure,
    portfolio_swings,
)


def make_table(rows: dict[str, list], columns: list[str]) -> pd.DataFrame:
    """Build a metric-by-period table directly (index=metric, columns=period)."""
    return pd.DataFrame(rows, index=columns).T


def make_wide_sheet(symbol: str, metrics: dict[str, list[float]], periods: list[str]) -> pd.DataFrame:
    """Build a raw wide sheet row (Symbol + Metric-Period columns), like a row of IS/Quarter/BS."""
    data = {"Symbol": [symbol]}
    for metric, values in metrics.items():
        for period, value in zip(periods, values):
            data[f"{metric}-{period}"] = [value]
    return pd.DataFrame(data)


# --- company_metric_table -----------------------------------------------------

def test_company_metric_table_pivots_by_metric_and_period():
    df = pd.DataFrame({
        "Symbol": ["AAA", "BBB"],
        "Rev-26": [100, 200],
        "Rev-25": [90, 180],
        "Exp-26": [60, 120],
    })
    table = company_metric_table(df, "AAA")
    assert list(table.columns) == ["26", "25"]
    assert table.loc["Rev", "26"] == 100
    assert table.loc["Rev", "25"] == 90
    assert table.loc["Exp", "26"] == 60
    assert pd.isna(table.loc["Exp", "25"])


def test_company_metric_table_missing_symbol_returns_empty():
    df = pd.DataFrame({"Symbol": ["AAA"], "Rev-26": [100]})
    assert company_metric_table(df, "ZZZ").empty


# --- add_derived_metrics --------------------------------------------------------

def test_add_derived_metrics_computes_op_pbit_pbt_margins_and_eps():
    table = make_table(
        {"Rev": [1000.0], "Exp": [700.0], "OI": [20.0], "Int": [30.0], "Dep": [50.0], "Net": [150.0]},
        columns=["26"],
    )
    shares_by_year = {"26": 10_000_000.0}  # 1 crore shares

    result = add_derived_metrics(table, shares_by_year)

    assert result.loc["OP", "26"] == 300.0
    assert result.loc["OPM", "26"] == 30.0
    assert result.loc["PBIT", "26"] == 270.0
    assert result.loc["PBT", "26"] == 240.0
    assert result.loc["NPM", "26"] == 15.0
    assert result.loc["EPS", "26"] == 150.0  # 150 crore -> 1.5e9 rupees / 1e7 shares


def test_add_derived_metrics_zero_revenue_gives_nan_margins_not_inf():
    table = make_table({"Rev": [0.0], "Exp": [10.0], "Net": [-10.0]}, columns=["26"])
    result = add_derived_metrics(table, {})
    assert pd.isna(result.loc["OPM", "26"])
    assert pd.isna(result.loc["NPM", "26"])


# --- add_ttm_column --------------------------------------------------------------

def test_add_ttm_column_sums_last_four_quarters():
    quarterly = make_table(
        {
            "Rev": [100, 90, 80, 70, 60],
            "OP": [40, 35, 30, 25, 20],
            "Net": [20, 18, 16, 14, 12],
            "EPS": [2.0, 1.8, 1.6, 1.4, 1.2],
        },
        columns=["Q127", "Q426", "Q326", "Q226", "Q126"],
    )
    # In production, add_derived_metrics always populates OP/OPM/EPS on is_table
    # before add_ttm_column runs, so those rows must pre-exist here too — TTM
    # values are only written for rows already present in is_table.
    is_table = make_table(
        {"Rev": [300.0], "OP": [250.0], "OPM": [83.33], "EPS": [5.0], "Div": [10.0]},
        columns=["26"],
    )

    result = add_ttm_column(is_table, quarterly)

    assert list(result.columns)[0] == "TTM"
    assert result.loc["Rev", "TTM"] == 340.0  # 100+90+80+70
    assert result.loc["OP", "TTM"] == 130.0  # 40+35+30+25
    assert result.loc["EPS", "TTM"] == 6.8  # 2.0+1.8+1.6+1.4
    assert result.loc["OPM", "TTM"] == round(130 / 340 * 100, 2)
    assert pd.isna(result.loc["Div", "TTM"])  # no quarterly Div source


def test_add_ttm_column_skips_when_fewer_than_four_quarters():
    quarterly = make_table({"Rev": [100, 90, 80]}, columns=["Q127", "Q426", "Q326"])
    is_table = make_table({"Rev": [300.0]}, columns=["26"])
    result = add_ttm_column(is_table, quarterly)
    assert "TTM" not in result.columns


# --- add_bs_totals -----------------------------------------------------------------

def test_add_bs_totals_computes_tl_ta_ncf():
    table = make_table(
        {
            "Eq": [10.0], "Res": [40.0], "Borr": [20.0], "OL": [5.0],
            "NB": [30.0], "WIP": [5.0], "Invest": [10.0], "OA": [30.0],
            "CFO": [15.0], "CFI": [-5.0], "CFF": [-2.0],
        },
        columns=["26"],
    )
    result = add_bs_totals(table)
    assert result.loc["TL", "26"] == 75.0
    assert result.loc["TA", "26"] == 75.0
    assert result.loc["NCF", "26"] == 8.0


def test_add_bs_totals_missing_metric_gives_nan():
    table = make_table({"Eq": [10.0], "Res": [40.0], "Borr": [20.0]}, columns=["26"])  # no OL at all
    result = add_bs_totals(table)
    assert pd.isna(result.loc["TL", "26"])


# --- add_ssgr ----------------------------------------------------------------------

def test_add_ssgr_matches_hand_computed_value():
    is_table = make_table({"Rev": [1000.0], "Net": [150.0], "Div": [30.0], "Dep": [40.0]}, columns=["26"])
    bs_table = make_table({"NB": [500.0]}, columns=["26"])

    result = add_ssgr(is_table, bs_table)

    nfat, npm, dpr, dep_nfa = 1000 / 500, 150 / 1000, 30 / 150, 40 / 500
    expected_ssgr = round((nfat * npm * (1 - dpr) - dep_nfa) * 100, 2)

    assert result.loc["NFAT", "26"] == 2.0
    assert result.loc["DPR", "26"] == 20.0
    assert result.loc["DepNFA", "26"] == 8.0
    assert result.loc["SSGR", "26"] == expected_ssgr


def test_add_ssgr_nan_when_net_or_nfa_non_positive():
    is_table = make_table({"Rev": [1000.0], "Net": [0.0], "Div": [0.0], "Dep": [40.0]}, columns=["26"])
    bs_table = make_table({"NB": [0.0]}, columns=["26"])
    result = add_ssgr(is_table, bs_table)
    assert pd.isna(result.loc["DPR", "26"])  # Div/Net, Net==0
    assert pd.isna(result.loc["NFAT", "26"])  # Rev/NFA, NFA==0
    assert pd.isna(result.loc["SSGR", "26"])


# --- add_capex_and_ratios -----------------------------------------------------------

def test_add_capex_and_ratios_matches_hand_computed_values():
    # Columns most-recent-first: "26" then "25". Capex needs an earlier year to
    # diff against, so it (and anything derived from it) is NaN for the oldest "25".
    is_table = make_table(
        {"Rev": [1000.0, 900.0], "Net": [150.0, 120.0], "Dep": [30.0, 25.0],
         "OP": [300.0, 270.0], "Int": [45.0, 40.0], "PBIT": [280.0, 200.0], "PBT": [235.0, 160.0]},
        columns=["26", "25"],
    )
    bs_table = make_table(
        {"NB": [200.0, 150.0], "WIP": [50.0, 40.0], "Eq": [100.0, 100.0],
         "Res": [400.0, 350.0], "Borr": [150.0, 140.0], "OL": [50.0, 45.0]},
        columns=["26", "25"],
    )

    result = add_capex_and_ratios(is_table, bs_table)

    assert result.loc["NetWorth", "26"] == 500.0
    assert result.loc["Capex", "26"] == 90.0  # (250-190) + 30
    assert result.loc["LowCapex", "26"] == 9.0  # 90/1000*100
    assert result.loc["LowDebt", "26"] == 15.0  # 45/300*100
    assert result.loc["CapexNI", "26"] == 60.0  # 90/150*100
    assert result.loc["LiabEquity", "26"] == 40.0  # (150+50)/500*100
    assert result.loc["ROE", "26"] == 30.0  # 150/500*100
    assert result.loc["DebtEquity", "26"] == 30.0  # 150/500*100 (Borr alone, no OL)
    assert result.loc["TotalLiabExEquity", "26"] == 200.0  # 150+50
    assert result.loc["TaxPayoutRatio", "26"] == pytest.approx(round(85 / 235 * 100, 2))  # (235-150)/235*100
    assert result.loc["InterestCoverage", "26"] == pytest.approx(round(280 / 45, 2))  # PBIT/Int

    # Oldest year: Capex undefined (no earlier year), but LowDebt/LiabEquity/ROE
    # don't depend on Capex, so they're still computed.
    assert pd.isna(result.loc["Capex", "25"])
    assert pd.isna(result.loc["LowCapex", "25"])
    assert pd.isna(result.loc["CapexNI", "25"])
    assert result.loc["LowDebt", "25"] == pytest.approx(round(40 / 270 * 100, 2))
    assert result.loc["LiabEquity", "25"] == pytest.approx(round(185 / 450 * 100, 2))
    assert result.loc["ROE", "25"] == pytest.approx(round(120 / 450 * 100, 2))
    assert result.loc["DebtEquity", "25"] == pytest.approx(round(140 / 450 * 100, 2))
    assert result.loc["TotalLiabExEquity", "25"] == 185.0  # 140+45
    assert result.loc["TaxPayoutRatio", "25"] == 25.0  # (160-120)/160*100
    assert result.loc["InterestCoverage", "25"] == 5.0  # 200/40


# --- add_roce ------------------------------------------------------------------------

def test_add_roce_matches_hand_computed_values():
    is_table = make_table({"PBIT": [200.0, 150.0]}, columns=["26", "25"])
    bs_table = make_table(
        {"NB": [100.0, 90.0], "WIP": [20.0, 15.0], "Invest": [30.0, 25.0],
         "OA": [150.0, 120.0], "OL": [50.0, 40.0], "Cash": [40.0, 30.0], "Borr": [60.0, 55.0],
         "Inv": [80.0, 70.0], "Rec": [90.0, 80.0]},
        columns=["26", "25"],
    )

    result = add_roce(is_table, bs_table)

    assert result.loc["WC", "26"] == 100.0  # 150-50
    assert result.loc["CapitalEmployed", "26"] == 250.0  # 100+20+30+100
    assert result.loc["ROCE", "26"] == 80.0  # 200/250*100
    assert result.loc["CapitalEmployedExCash", "26"] == 180.0  # 250-40-30
    assert result.loc["ROCEExCash", "26"] == pytest.approx(round(200 / 180 * 100, 2))
    assert result.loc["NCAV", "26"] == 40.0  # 100-60
    assert result.loc["NCAVCashInvRec", "26"] == 100.0  # (40+80+90)-(60+50)
    assert result.loc["MagicROC", "26"] == 100.0  # 200/(100+100)*100
    assert result.loc["MagicROCExCash", "26"] == 125.0  # 200/(100+100-40)*100
    assert result.loc["CurrentRatio", "26"] == 3.0  # 150/50

    assert result.loc["WC", "25"] == 80.0  # 120-40
    assert result.loc["CapitalEmployed", "25"] == 210.0  # 90+15+25+80
    assert result.loc["ROCE", "25"] == pytest.approx(round(150 / 210 * 100, 2))
    assert result.loc["CapitalEmployedExCash", "25"] == 155.0  # 210-30-25
    assert result.loc["ROCEExCash", "25"] == pytest.approx(round(150 / 155 * 100, 2))
    assert result.loc["NCAV", "25"] == 25.0  # 80-55
    assert result.loc["NCAVCashInvRec", "25"] == 85.0  # (30+70+80)-(55+40)
    assert result.loc["MagicROC", "25"] == pytest.approx(round(150 / (90 + 80) * 100, 2))
    assert result.loc["MagicROCExCash", "25"] == pytest.approx(round(150 / (90 + 80 - 30) * 100, 2))
    assert result.loc["CurrentRatio", "25"] == 3.0  # 120/40

    # Excluding cash can only raise (or leave unchanged) ROCE.
    assert result.loc["ROCEExCash", "26"] >= result.loc["ROCE", "26"]
    assert result.loc["ROCEExCash", "25"] >= result.loc["ROCE", "25"]


# --- add_rev_growth -------------------------------------------------------------------

def test_add_rev_growth_matches_hand_computed_values():
    is_table = make_table({"Rev": [120.0, 100.0, 80.0]}, columns=["26", "25", "24"])

    result = add_rev_growth(is_table)

    assert result.loc["RevGrowth", "26"] == 20.0  # (120-100)/100*100
    assert result.loc["RevGrowth", "25"] == 25.0  # (100-80)/80*100
    assert pd.isna(result.loc["RevGrowth", "24"])  # oldest year, no earlier year to diff against


# --- _safe_divide --------------------------------------------------------------------

def test_safe_divide_zero_and_nan_denominator_is_nan_but_negative_passes_through():
    num = pd.Series([10.0, 10.0, 10.0])
    denom = pd.Series([0.0, float("nan"), -5.0])
    result = _safe_divide(num, denom)
    assert pd.isna(result.iloc[0])
    assert pd.isna(result.iloc[1])
    assert result.iloc[2] == -2.0


# --- _cagr_pct / build_cagr_table ------------------------------------------------------

@pytest.mark.parametrize(
    "latest, base, years, expected",
    [
        (200.0, 100.0, 1, 100.0),
        (800.0, 100.0, 3, 100.0),  # doubles every year for 3 years -> 100% CAGR
        (100.0, -50.0, 1, None),  # negative base -> NaN
        (float("nan"), 100.0, 1, None),
        (100.0, 0.0, 1, None),
    ],
)
def test_cagr_pct(latest, base, years, expected):
    result = _cagr_pct(latest, base, years)
    if expected is None:
        assert pd.isna(result)
    else:
        assert result == pytest.approx(expected)


def test_build_cagr_table_uses_column_position_as_window():
    table = make_table({"Rev": [800.0, 400.0, 200.0, 100.0]}, columns=["26", "25", "24", "23"])
    result = build_cagr_table(table, ["Rev"], (1, 3), periods_per_year=1, unit_suffix="Y")
    assert result.loc["Rev", "1Y"] == 100.0  # 800 vs 400, 1 year
    assert result.loc["Rev", "3Y"] == 100.0  # 800 vs 100, 3 years, doubles/yr


def test_build_cagr_table_insufficient_history_is_nan():
    table = make_table({"Rev": [800.0, 400.0]}, columns=["26", "25"])
    result = build_cagr_table(table, ["Rev"], (1, 5), periods_per_year=1, unit_suffix="Y")
    assert result.loc["Rev", "1Y"] == 100.0
    assert pd.isna(result.loc["Rev", "5Y"])


# --- build_trend_frame ---------------------------------------------------------

def test_build_trend_frame_orders_chronologically_and_drops_ttm():
    table = make_table({"Rev": [999.0, 800.0, 400.0, 200.0]}, columns=["TTM", "26", "25", "24"])
    result = build_trend_frame(table, ["Rev"])
    assert list(result.index) == ["24", "25", "26"]
    assert "TTM" not in result.index
    assert result.loc["24", "Rev"] == 200.0
    assert result.loc["25", "Rev"] == 400.0
    assert result.loc["26", "Rev"] == 800.0


def test_build_trend_frame_missing_row_is_all_nan():
    table = make_table({"Rev": [800.0, 400.0]}, columns=["26", "25"])
    result = build_trend_frame(table, ["Rev", "ROE"])
    assert list(result.columns) == ["Rev", "ROE"]
    assert result["ROE"].isna().all()


# --- get_company_view (integration) ---------------------------------------------------

def test_get_company_view_end_to_end():
    # 11 fiscal years, most-recent-first: '26'..'16'. Rev doubles each year going
    # forward (halves going back), Exp/Dep/Net are constant fractions of Rev, so
    # Exp/OP/PBIT/PBT end up proportional to Rev too (OI=Int=0) -> same CAGR as Rev.
    years = [str(y) for y in range(26, 15, -1)]
    rev_annual = [1024 / 2**k for k in range(11)]
    exp_annual = [0.6 * r for r in rev_annual]
    dep_annual = [0.05 * r for r in rev_annual]
    net_annual = [0.1 * r for r in rev_annual]
    zeros = [0.0] * 11

    is_sheet = make_wide_sheet("AAA", {
        "Rev": rev_annual, "Exp": exp_annual, "OI": zeros, "Int": zeros,
        "Dep": dep_annual, "Net": net_annual, "Div": zeros,
    }, years)
    bs_sheet = make_wide_sheet("AAA", {"NB": [500.0] * 11, "Borr": [100.0] * 11}, years)

    # 11 quarters, most-recent-first, revenue doubling every quarter.
    quarters = ["Q127", "Q426", "Q326", "Q226", "Q126", "Q425", "Q325", "Q225", "Q125", "Q424", "Q324"]
    rev_q = [1024 / 2**k for k in range(11)]
    quarter_sheet = make_wide_sheet("AAA", {
        "Rev": rev_q, "Exp": [0.6 * r for r in rev_q], "OI": [0.0] * 11, "Int": [0.0] * 11,
        "Dep": [0.05 * r for r in rev_q], "Net": [0.1 * r for r in rev_q],
    }, quarters)

    industry_sheet = pd.DataFrame({
        "Symbol": ["AAA"],
        "Basic Industry": ["Test Basic Industry"],
        "Industry": ["Test Industry"],
        "Sector": ["Test Sector"],
        "Macro-economic Sector": ["Test Macro Sector"],
    })
    sheets = {"Industry": industry_sheet, "Quarter": quarter_sheet, "IS": is_sheet, "BS": bs_sheet}

    view = get_company_view("AAA", sheets)

    assert view["income_statement"].loc["Rev", "TTM"] == 1920.0  # 1024+512+256+128

    cagr = view["cagr"]
    for metric in ["Exp", "OP", "PBIT", "PBT", "Net"]:
        for col in cagr.columns:
            assert cagr.loc[metric, col] == pytest.approx(cagr.loc["Rev", col])

    for metric in ["NB", "Borr"]:  # flat every year -> 0% at every window, incl. 10Y
        assert (cagr.loc[metric] == 0.0).all()

    # Quarterly Rev doubles every quarter -> the same ~1500% annualized CAGR at
    # every window, since (2**w)**(4/w) == 16 for any w.
    for col in view["quarterly_cagr"].columns:
        assert view["quarterly_cagr"].loc["Rev", col] == pytest.approx(1500.0, abs=0.01)

    expected_ssgr = round((1024 / 500 * 0.1 * 1 - (0.05 * 1024) / 500) * 100, 2)
    assert view["income_statement"].loc["SSGR", "26"] == pytest.approx(expected_ssgr)

    expected_10y_cagr = round(((1920 / 2) ** (1 / 10) - 1) * 100, 2)
    screen = view["ssgr_screen"]
    assert screen["latest_year"] == "26"
    assert screen["ssgr_pct"] == pytest.approx(expected_ssgr)
    assert screen["rev_cagr_10y_pct"] == pytest.approx(expected_10y_cagr)
    assert screen["passes"] is False  # SSGR (~10%) well below Rev 10Y CAGR (~99%)


# --- get_company_view market data (Price/Market Cap/P·E) -------------------------------

def _market_fixture_sheets(market_row: dict | None) -> dict[str, pd.DataFrame]:
    """Minimal Industry/Quarter/IS/BS sheets for symbol "AAA" (get_company_view
    needs all four to run, but market data itself doesn't depend on their
    content), plus an optional Market sheet row.
    """
    years = ["26"]
    is_sheet = make_wide_sheet("AAA", {
        "Rev": [100.0], "Exp": [60.0], "OI": [0.0], "Int": [0.0], "Dep": [5.0], "Net": [10.0], "Div": [0.0],
    }, years)
    bs_sheet = make_wide_sheet("AAA", {"NB": [50.0], "Borr": [10.0]}, years)
    quarter_sheet = make_wide_sheet("AAA", {
        "Rev": [25.0] * 4, "Exp": [15.0] * 4, "OI": [0.0] * 4, "Int": [0.0] * 4, "Dep": [1.0] * 4, "Net": [2.5] * 4,
    }, ["Q127", "Q426", "Q326", "Q226"])

    industry_sheet = pd.DataFrame({
        "Symbol": ["AAA"],
        "Basic Industry": ["Test Basic Industry"],
        "Industry": ["Test Industry"],
        "Sector": ["Test Sector"],
        "Macro-economic Sector": ["Test Macro Sector"],
    })
    sheets = {"Industry": industry_sheet, "Quarter": quarter_sheet, "IS": is_sheet, "BS": bs_sheet}
    if market_row is not None:
        sheets["Market"] = pd.DataFrame([market_row])
    return sheets


def test_get_company_view_reads_market_data_directly_from_sheet():
    sheets = _market_fixture_sheets({"Symbol": "AAA", "CMP": 960.0, "PE": 5.0, "Market cap (INR Cr)": 1200.0})

    market = get_company_view("AAA", sheets)["market"]

    assert market["price"] == 960.0
    assert market["pe"] == 5.0
    assert market["market_cap_cr"] == 1200.0


def test_get_company_view_market_data_missing_sheet_is_nan_not_error():
    sheets = _market_fixture_sheets(market_row=None)
    assert "Market" not in sheets

    market = get_company_view("AAA", sheets)["market"]

    assert pd.isna(market["price"])
    assert pd.isna(market["pe"])
    assert pd.isna(market["market_cap_cr"])


def test_get_company_view_market_data_symbol_not_in_market_sheet():
    sheets = _market_fixture_sheets({"Symbol": "ZZZ", "CMP": 100.0, "PE": 10.0, "Market cap (INR Cr)": 500.0})

    market = get_company_view("AAA", sheets)["market"]
    assert pd.isna(market["price"])


# --- merge_market_data -----------------------------------------------------------------

def test_merge_market_data_reads_price_pe_and_market_cap():
    universe = pd.DataFrame({"Symbol": ["AAA", "BBB"]})
    sheets = {"Market": pd.DataFrame({
        "Symbol": ["AAA", "BBB"], "CMP": [200.0, 50.0], "PE": [10.0, 5.0],
        "Market cap (INR Cr)": [1500.0, 250.0], "Beta": [1.1, 0.9],
    })}

    result = merge_market_data(universe, sheets)

    aaa = result.loc[result["Symbol"] == "AAA"].iloc[0]
    assert aaa["Price"] == 200.0
    assert aaa["PE"] == 10.0
    assert aaa["Market Cap (Cr)"] == 1500.0
    bbb = result.loc[result["Symbol"] == "BBB"].iloc[0]
    assert bbb["Price"] == 50.0
    assert bbb["PE"] == 5.0
    assert bbb["Market Cap (Cr)"] == 250.0


def test_merge_market_data_symbol_missing_from_market_sheet_is_nan():
    universe = pd.DataFrame({"Symbol": ["AAA"]})
    sheets = {"Market": pd.DataFrame({
        "Symbol": ["ZZZ"], "CMP": [100.0], "PE": [10.0], "Market cap (INR Cr)": [500.0],
    })}

    result = merge_market_data(universe, sheets)

    assert pd.isna(result["Price"].iloc[0])
    assert pd.isna(result["PE"].iloc[0])
    assert pd.isna(result["Market Cap (Cr)"].iloc[0])


def test_merge_market_data_no_market_sheet_gives_nan_columns_no_crash():
    universe = pd.DataFrame({"Symbol": ["AAA"]})

    result = merge_market_data(universe, {})

    assert pd.isna(result["Price"].iloc[0])
    assert pd.isna(result["Market Cap (Cr)"].iloc[0])
    assert pd.isna(result["PE"].iloc[0])


def test_merge_market_data_zero_market_cap_is_treated_as_missing():
    # A listed company can never have zero market cap -- this is a vendor
    # data-export artifact, not a real value (observed in practice).
    universe = pd.DataFrame({"Symbol": ["AAA"]})
    sheets = {"Market": pd.DataFrame({
        "Symbol": ["AAA"], "CMP": [641.05], "PE": [26.99], "Market cap (INR Cr)": [0.0],
    })}

    result = merge_market_data(universe, sheets)

    assert pd.isna(result["Market Cap (Cr)"].iloc[0])
    assert result["Price"].iloc[0] == 641.05  # Price/PE are untouched by this guard


# --- portfolio_view ---------------------------------------------------------------

def _portfolio_sheets(portfolio_rows: list[dict], industry_rows: list[dict] | None = None) -> dict:
    industry_rows = industry_rows if industry_rows is not None else [
        {"Symbol": "AAA", "Industry": "Chemicals"}, {"Symbol": "BBB", "Industry": "Pharmaceuticals"},
    ]
    return {
        "Portfolio": pd.DataFrame(portfolio_rows),
        "Industry": pd.DataFrame(industry_rows),
    }


def test_portfolio_view_matches_hand_computed_values():
    sheets = _portfolio_sheets([
        {"Symbol": "AAA", "Quantity": 10, "Invested": 1000.0, "CMP": 120.0},  # Value 1200, Gain 200 (20%)
        {"Symbol": "BBB", "Quantity": 5, "Invested": 1000.0, "CMP": 160.0},  # Value 800, Gain -200 (-20%)
    ])

    result = portfolio_view(sheets)

    aaa = result.loc[result["Symbol"] == "AAA"].iloc[0]
    assert aaa["Current Value"] == 1200.0
    assert aaa["Gain/Loss"] == 200.0
    assert aaa["Gain (%)"] == 20.0
    assert aaa["Industry"] == "Chemicals"
    assert aaa["Weight (%)"] == 60.0  # 1200 / (1200+800) * 100

    bbb = result.loc[result["Symbol"] == "BBB"].iloc[0]
    assert bbb["Current Value"] == 800.0
    assert bbb["Gain/Loss"] == -200.0
    assert bbb["Gain (%)"] == -20.0
    assert bbb["Industry"] == "Pharmaceuticals"
    assert bbb["Weight (%)"] == 40.0

    assert result["Weight (%)"].sum() == pytest.approx(100.0)


def test_portfolio_view_no_portfolio_sheet_is_empty_with_expected_columns():
    result = portfolio_view({"Industry": pd.DataFrame({"Symbol": ["AAA"], "Industry": ["Chemicals"]})})

    assert result.empty
    assert list(result.columns) == [
        "Symbol", "Industry", "Quantity", "Invested", "CMP", "PE", "Current Value",
        "Gain/Loss", "Gain (%)", "Weight (%)",
    ]


def test_portfolio_view_unknown_symbol_gets_unknown_industry():
    sheets = _portfolio_sheets(
        [{"Symbol": "ZZZ", "Quantity": 10, "Invested": 1000.0, "CMP": 120.0}],
        industry_rows=[{"Symbol": "AAA", "Industry": "Chemicals"}],
    )

    result = portfolio_view(sheets)

    assert result.iloc[0]["Industry"] == "Unknown"


def test_portfolio_view_zero_invested_gain_pct_is_nan():
    sheets = _portfolio_sheets([{"Symbol": "AAA", "Quantity": 10, "Invested": 0.0, "CMP": 120.0}])

    result = portfolio_view(sheets)

    assert result.iloc[0]["Current Value"] == 1200.0
    assert result.iloc[0]["Gain/Loss"] == 1200.0
    assert pd.isna(result.iloc[0]["Gain (%)"])


def test_portfolio_view_all_zero_current_value_weight_is_nan_not_crash():
    sheets = _portfolio_sheets([
        {"Symbol": "AAA", "Quantity": 0, "Invested": 1000.0, "CMP": 120.0},
        {"Symbol": "BBB", "Quantity": 0, "Invested": 500.0, "CMP": 160.0},
    ])

    result = portfolio_view(sheets)

    assert result["Weight (%)"].isna().all()


def test_portfolio_view_merges_pe_from_market_sheet():
    sheets = _portfolio_sheets([
        {"Symbol": "AAA", "Quantity": 10, "Invested": 1000.0, "CMP": 120.0},
        {"Symbol": "BBB", "Quantity": 5, "Invested": 1000.0, "CMP": 160.0},
    ])
    sheets["Market"] = pd.DataFrame({"Symbol": ["AAA", "BBB"], "PE": [20.0, 35.5]})

    result = portfolio_view(sheets)

    assert result.loc[result["Symbol"] == "AAA"].iloc[0]["PE"] == 20.0
    assert result.loc[result["Symbol"] == "BBB"].iloc[0]["PE"] == 35.5


def test_portfolio_view_pe_nan_when_symbol_missing_from_market_sheet():
    sheets = _portfolio_sheets([{"Symbol": "AAA", "Quantity": 10, "Invested": 1000.0, "CMP": 120.0}])
    sheets["Market"] = pd.DataFrame({"Symbol": ["ZZZ"], "PE": [20.0]})

    result = portfolio_view(sheets)

    assert pd.isna(result.iloc[0]["PE"])


def test_portfolio_view_pe_nan_when_no_market_sheet():
    sheets = _portfolio_sheets([{"Symbol": "AAA", "Quantity": 10, "Invested": 1000.0, "CMP": 120.0}])

    result = portfolio_view(sheets)

    assert pd.isna(result.iloc[0]["PE"])


# --- build_universe_cache / cache ------------------------------------------------

def test_build_universe_cache_returns_one_row_per_symbol_and_reports_progress():
    # AAA: same 11-year/11-quarter fixture as the get_company_view test -> Passes=False.
    years_full = [str(y) for y in range(26, 15, -1)]
    rev_full = [1024 / 2**k for k in range(11)]
    # Int = 0.1*Rev (nonzero, so LowDebt = Int/OP is meaningful: 0.1/0.4*100 = 25%).
    is_aaa = make_wide_sheet("AAA", {
        "Rev": rev_full, "Exp": [0.6 * r for r in rev_full], "OI": [0.0] * 11, "Int": [0.1 * r for r in rev_full],
        "Dep": [0.05 * r for r in rev_full], "Net": [0.1 * r for r in rev_full], "Div": [0.0] * 11,
    }, years_full)
    bs_aaa = make_wide_sheet("AAA", {"NB": [500.0] * 11, "WIP": [50.0] * 11, "Borr": [100.0] * 11}, years_full)
    quarters = ["Q127", "Q426", "Q326", "Q226", "Q126", "Q425", "Q325", "Q225", "Q125", "Q424", "Q324"]
    rev_q = [1024 / 2**k for k in range(11)]
    quarter_aaa = make_wide_sheet("AAA", {
        "Rev": rev_q, "Exp": [0.6 * r for r in rev_q], "OI": [0.0] * 11, "Int": [0.0] * 11,
        "Dep": [0.05 * r for r in rev_q], "Net": [0.1 * r for r in rev_q],
    }, quarters)

    # BBB: only 2 years / 4 quarters of history -> not enough for a 10Y CAGR -> Passes=None.
    years_short = ["26", "25"]
    is_bbb = make_wide_sheet("BBB", {
        "Rev": [200.0, 180.0], "Exp": [120.0, 108.0], "OI": [0.0, 0.0], "Int": [0.1 * 200, 0.1 * 180],
        "Dep": [10.0, 9.0], "Net": [20.0, 18.0], "Div": [0.0, 0.0],
    }, years_short)
    bs_bbb = make_wide_sheet("BBB", {"NB": [100.0, 100.0], "WIP": [20.0, 20.0], "Borr": [50.0, 50.0]}, years_short)
    quarter_bbb = make_wide_sheet("BBB", {
        "Rev": [50.0, 48.0, 46.0, 44.0], "Exp": [30.0, 29.0, 28.0, 27.0],
        "OI": [0.0] * 4, "Int": [0.0] * 4, "Dep": [2.0] * 4, "Net": [5.0, 4.8, 4.6, 4.4],
    }, ["Q127", "Q426", "Q326", "Q226"])

    sheets = {
        "Industry": pd.DataFrame({
            "Symbol": ["AAA", "BBB"],
            "Basic Industry": ["Basic A", "Basic B"],
            "Industry": ["Ind A", "Ind B"],
            "Sector": ["Sector A", "Sector B"],
            "Macro-economic Sector": ["Macro A", "Macro B"],
        }),
        "Quarter": pd.concat([quarter_aaa, quarter_bbb], ignore_index=True),
        "IS": pd.concat([is_aaa, is_bbb], ignore_index=True),
        "BS": pd.concat([bs_aaa, bs_bbb], ignore_index=True),
    }

    progress_calls = []
    result = build_universe_cache(
        sheets, progress_callback=lambda done, total: progress_calls.append((done, total))
    )

    expected_cols = {
        "Symbol", "Industry", "Basic Industry", "Sector", "Macro-economic Sector",
        "SSGR (%)", "Rev 10Y CAGR (%)", "SSGR Passes",
        "Net 10Y CAGR (%)", "DebtEquity Latest (%)", "CFO Latest (Cr)", "NCAV Latest (Cr)",
        "NCAVCashInvRec Latest (Cr)", "Cash Latest (Cr)",
        "PBIT Latest (Cr)", "TotalLiabExEquity Latest (Cr)", "MagicROC Latest (%)", "MagicROCExCash Latest (%)",
        "TaxPayoutRatio Latest (%)", "InterestCoverage Latest (x)", "CurrentRatio Latest (x)",
        # Underestimated screen (SPEC - Underestimated screen.md): 8 new scalars.
        "Rev TTM (Cr)", "Net TTM (Cr)", "Exp TTM (Cr)",
        "NetWorth Y1 (Cr)", "NetWorth Y8 (Cr)", "OI Y1 (Cr)",
        "Rev Prior TTM (Cr)", "Net Prior TTM (Cr)",
        # Magic Formula inputs (SPEC - Magic Formula inputs.md).
        "OpEBIT TTM (Cr)", "OpEBIT Latest (Cr)", "OpEBIT Basis",
        "Borr Latest (Cr)", "NB Latest (Cr)", "WC Latest (Cr)", "Invest Latest (Cr)",
    }
    expected_cols |= {f"Int Y{y} (Cr)" for y in range(1, 11)} | {f"CFO Y{y} (Cr)" for y in range(1, 11)}
    rows_needed = (
        {config["row"] for config in MOAT_METRIC_CONFIG.values()} | CCP_EXTRA_CACHE_ROWS
        | NALANDA_FUNNEL_EXTRA_CACHE_ROWS
    )
    expected_cols |= {f"{row} Y{y} (%)" for row in rows_needed for y in range(1, 11)}
    # Nalanda Funnel: NetWorth for every year (D1 every-year) + C-score flags (O5).
    expected_cols |= {f"NetWorth Y{y} (Cr)" for y in range(1, 11)}
    expected_cols |= set(cscore_cache_columns())
    expected_cols |= {
        f"{row} Y{y} (Cr)" for row in [*BOTTOM_UP_IS_ROWS, *BOTTOM_UP_BS_ROWS] for y in range(1, 11)
    }
    assert list(result["Symbol"]) == ["AAA", "BBB"]
    assert set(result.columns) == expected_cols

    aaa_row = result[result["Symbol"] == "AAA"].iloc[0]
    assert aaa_row["SSGR Passes"] is False
    # AAA: Exp = 0.6 * Rev every year -> OPM = 40% for all 11 available years.
    for y in range(1, 11):
        assert aaa_row[f"OPM Y{y} (%)"] == pytest.approx(40.0)
    # Int = 0.1*Rev, OP = 0.4*Rev -> LowDebt = 0.1/0.4*100 = 25% every year.
    for y in range(1, 11):
        assert aaa_row[f"LowDebt Y{y} (%)"] == pytest.approx(25.0)
    # Rev doubles every year (backward) -> RevGrowth = 100% every year.
    for y in range(1, 11):
        assert aaa_row[f"RevGrowth Y{y} (%)"] == pytest.approx(100.0)
    # Bottom-up raw series: Y1 = latest FY (rev_full[0] = 1024).
    assert aaa_row["Rev Y1 (Cr)"] == pytest.approx(1024.0)
    assert aaa_row["Exp Y1 (Cr)"] == pytest.approx(0.6 * 1024.0)
    assert aaa_row["OP Y1 (Cr)"] == pytest.approx(0.4 * 1024.0)
    assert aaa_row["Net Y1 (Cr)"] == pytest.approx(0.1 * 1024.0)
    # Borr is a flat 100, NB a flat 500 every year in the AAA fixture -> all
    # 10 cached years equal.
    for y in range(1, 11):
        assert aaa_row[f"Borr Y{y} (Cr)"] == pytest.approx(100.0)
        assert aaa_row[f"NB Y{y} (Cr)"] == pytest.approx(500.0)
    # NB+WIP is flat (500+50) every year -> year-over-year delta is 0, so
    # Capex = Dep = 0.05*Rev for every one of the 10 cached years.
    assert aaa_row["Capex Y1 (Cr)"] == pytest.approx(0.05 * 1024.0)
    assert aaa_row["Capex Y2 (Cr)"] == pytest.approx(0.05 * 512.0)
    # Underestimated cache fields: AAA has 11 quarters (>=8), so both TTM
    # (quarters 1-4) and Prior TTM (quarters 5-8) are computable from rev_q
    # (identical to rev_full) above.
    assert aaa_row["Rev TTM (Cr)"] == pytest.approx(1024.0 + 512.0 + 256.0 + 128.0)
    assert aaa_row["Rev Prior TTM (Cr)"] == pytest.approx(64.0 + 32.0 + 16.0 + 8.0)
    assert aaa_row["Net TTM (Cr)"] == pytest.approx(0.1 * (1024.0 + 512.0 + 256.0 + 128.0))
    assert aaa_row["Net Prior TTM (Cr)"] == pytest.approx(0.1 * (64.0 + 32.0 + 16.0 + 8.0))
    assert aaa_row["Exp TTM (Cr)"] == pytest.approx(0.6 * (1024.0 + 512.0 + 256.0 + 128.0))
    assert aaa_row["OI Y1 (Cr)"] == pytest.approx(0.0)
    # AAA's BS fixture has no Eq/Res columns at all -> NetWorth is an all-NaN
    # row on income_statement (add_capex_and_ratios still adds the row), so
    # both NetWorth cache columns are NaN, not merely absent.
    assert pd.isna(aaa_row["NetWorth Y1 (Cr)"])
    assert pd.isna(aaa_row["NetWorth Y8 (Cr)"])

    bbb_row = result[result["Symbol"] == "BBB"].iloc[0]
    assert pd.isna(bbb_row["Rev 10Y CAGR (%)"])
    assert bbb_row["SSGR Passes"] is None
    # BBB only has 2 years of IS history -> OPM/LowDebt Y1/Y2 present, Y3-10 NaN.
    assert bbb_row["OPM Y1 (%)"] == pytest.approx(40.0)
    assert bbb_row["OPM Y2 (%)"] == pytest.approx(40.0)
    assert bbb_row["LowDebt Y1 (%)"] == pytest.approx(25.0)
    assert bbb_row["LowDebt Y2 (%)"] == pytest.approx(25.0)
    for y in range(3, 11):
        assert pd.isna(bbb_row[f"OPM Y{y} (%)"])
        assert pd.isna(bbb_row[f"LowDebt Y{y} (%)"])
    # BBB only has 2 years of IS/BS history -> Y1/Y2 present, Y3-10 NaN, same
    # pattern as OPM/LowDebt above.
    assert bbb_row["Rev Y1 (Cr)"] == pytest.approx(200.0)
    assert bbb_row["Borr Y1 (Cr)"] == pytest.approx(50.0)
    assert bbb_row["Borr Y2 (Cr)"] == pytest.approx(50.0)
    assert bbb_row["NB Y1 (Cr)"] == pytest.approx(100.0)
    assert bbb_row["NB Y2 (Cr)"] == pytest.approx(100.0)
    for y in range(3, 11):
        assert pd.isna(bbb_row[f"Rev Y{y} (Cr)"])
        assert pd.isna(bbb_row[f"Borr Y{y} (Cr)"])
        assert pd.isna(bbb_row[f"NB Y{y} (Cr)"])
    # NB+WIP is flat (100+20) for both of BBB's 2 years -> Capex Y1 = Dep Y1
    # (10.0), but Capex Y2 is NaN not from insufficient history (BBB has
    # exactly 2 years, same as OPM/LowDebt above) but because Y2 *is* the
    # oldest year in the fixture and Capex always needs an earlier year to
    # diff against.
    assert bbb_row["Capex Y1 (Cr)"] == pytest.approx(10.0)
    assert pd.isna(bbb_row["Capex Y2 (Cr)"])
    # BBB only has 4 quarters -> the TTM itself (quarters 1-4) is computable,
    # but Prior TTM (needs quarters 5-8, which don't exist) is NaN.
    assert bbb_row["Rev TTM (Cr)"] == pytest.approx(50.0 + 48.0 + 46.0 + 44.0)
    assert pd.isna(bbb_row["Rev Prior TTM (Cr)"])
    assert pd.isna(bbb_row["Net Prior TTM (Cr)"])

    assert progress_calls[-1] == (2, 2)


def test_build_universe_cache_net_worth_y1_y8_from_eq_plus_res():
    # 8 annual years (so Y1 and Y8 both exist), with Eq/Res present this time
    # (unlike the AAA/BBB fixture above, which has neither) -> NetWorth Y1/Y8
    # should be Eq+Res for the newest and oldest of the 8 cached years.
    years = [str(y) for y in range(26, 18, -1)]  # 26..19, most-recent-first
    is_ddd = make_wide_sheet("DDD", {
        "Rev": [1000.0] * 8, "Exp": [600.0] * 8, "OI": [0.0] * 8, "Int": [50.0] * 8,
        "Dep": [30.0] * 8, "Net": [100.0] * 8, "Div": [0.0] * 8,
    }, years)
    bs_ddd = make_wide_sheet("DDD", {
        "NB": [300.0] * 8, "WIP": [50.0] * 8, "Borr": [100.0] * 8,
        "Eq": [100.0] * 8, "Res": [400.0, 350.0, 300.0, 250.0, 200.0, 150.0, 100.0, 50.0],
    }, years)
    quarter_ddd = make_wide_sheet("DDD", {
        "Rev": [100.0] * 4, "Exp": [60.0] * 4, "OI": [0.0] * 4, "Int": [0.0] * 4,
        "Dep": [5.0] * 4, "Net": [10.0] * 4,
    }, ["Q127", "Q426", "Q326", "Q226"])

    sheets = {
        "Industry": pd.DataFrame({
            "Symbol": ["DDD"], "Basic Industry": ["Basic D"], "Industry": ["Ind D"],
            "Sector": ["Sector D"], "Macro-economic Sector": ["Macro D"],
        }),
        "Quarter": quarter_ddd, "IS": is_ddd, "BS": bs_ddd,
    }

    result = build_universe_cache(sheets)
    ddd_row = result[result["Symbol"] == "DDD"].iloc[0]

    assert ddd_row["NetWorth Y1 (Cr)"] == pytest.approx(100.0 + 400.0)
    assert ddd_row["NetWorth Y8 (Cr)"] == pytest.approx(100.0 + 50.0)


def test_build_universe_cache_interim_bs_column_used_for_balances_not_flows():
    # A half-year BS column ("27H1") pasted in ahead of two complete fiscal
    # years. Cash (point-in-time) should be read from it immediately; CFO (a
    # flow) must skip it and fall back to the latest complete year instead —
    # same convention company_vantage_metrics follows.
    years = ["26", "25"]
    is_ccc = make_wide_sheet("CCC", {
        "Rev": [200.0, 180.0], "Exp": [120.0, 108.0], "OI": [0.0, 0.0], "Int": [20.0, 18.0],
        "Dep": [10.0, 9.0], "Net": [20.0, 18.0], "Div": [0.0, 0.0],
    }, years)
    bs_ccc = make_wide_sheet("CCC", {
        "NB": [100.0, 100.0, 100.0], "WIP": [20.0, 20.0, 20.0], "Borr": [50.0, 50.0, 50.0],
        "CFO": [999.0, 30.0, 28.0], "Cash": [777.0, 40.0, 38.0], "NOS": [10.0, 10.0, 10.0],
    }, ["27H1", "26", "25"])

    sheets = {
        "Industry": pd.DataFrame({
            "Symbol": ["CCC"], "Basic Industry": ["Basic C"], "Industry": ["Ind C"],
            "Sector": ["Sector C"], "Macro-economic Sector": ["Macro C"],
        }),
        "Quarter": make_wide_sheet("CCC", {
            "Rev": [50.0, 48.0, 46.0, 44.0], "Exp": [30.0, 29.0, 28.0, 27.0],
            "OI": [0.0] * 4, "Int": [0.0] * 4, "Dep": [2.0] * 4, "Net": [5.0, 4.8, 4.6, 4.4],
        }, ["Q127", "Q426", "Q326", "Q226"]),
        "IS": is_ccc,
        "BS": bs_ccc,
    }

    result = build_universe_cache(sheets)
    row = result[result["Symbol"] == "CCC"].iloc[0]

    assert row["Cash Latest (Cr)"] == pytest.approx(777.0)  # point-in-time: picked up immediately
    assert row["CFO Latest (Cr)"] == pytest.approx(30.0)  # flow: interim column skipped
    assert row["CFO Y1 (Cr)"] == pytest.approx(30.0)
    assert row["CFO Y2 (Cr)"] == pytest.approx(28.0)
    assert row["Int Y1 (Cr)"] == pytest.approx(20.0)  # IS untouched -> Int/CFO stay paired by fiscal year


def test_save_and_load_universe_cache_roundtrip(tmp_path):
    path = str(tmp_path / "cache.csv")
    df = pd.DataFrame({
        "Symbol": ["AAA", "BBB", "CCC"],
        "Industry": ["Ind A", "Ind B", "Ind C"],
        "SSGR (%)": [10.24, -32.96, float("nan")],
        "Rev 10Y CAGR (%)": [9.41, 8.45, float("nan")],
        "SSGR Passes": [True, False, None],
    })

    save_universe_cache(df, path=path)
    loaded = load_universe_cache(path=path)

    assert list(loaded["Symbol"]) == ["AAA", "BBB", "CCC"]
    assert (loaded["SSGR Passes"] == True).tolist() == [True, False, False]  # noqa: E712


def test_load_universe_cache_missing_file_returns_none(tmp_path):
    assert load_universe_cache(path=str(tmp_path / "missing.csv")) is None


# --- industry_metric_thresholds / metric_moat_passes -----------------------------------

def test_industry_metric_thresholds_percentile_and_small_industry_fallback():
    universe = pd.DataFrame({
        "Symbol": ["A1", "A2", "A3", "A4", "A5", "B1", "B2"],
        "Industry": ["Big"] * 5 + ["Small"] * 2,
        "OPM Y1 (%)": [10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0],
    })

    result = industry_metric_thresholds(universe, "OPM", percentile=0.75, min_companies=5, fallback=40.0)

    big_threshold = result[universe["Industry"] == "Big"]
    expected_big = universe[universe["Industry"] == "Big"]["OPM Y1 (%)"].quantile(0.75)
    assert big_threshold.nunique() == 1  # same threshold applied to every company in the industry
    assert big_threshold.iloc[0] == pytest.approx(expected_big)

    small_threshold = result[universe["Industry"] == "Small"]
    assert (small_threshold == 40.0).all()  # only 2 companies -> falls back


def test_industry_metric_thresholds_respects_group_col():
    # All 7 companies share one "Industry" (would be a single, large group),
    # but split into two 5/2 "Basic Industry" groups — grouping by
    # "Basic Industry" should reproduce the Big/Small split from the test
    # above, not the "Industry" column's single group.
    universe = pd.DataFrame({
        "Symbol": ["A1", "A2", "A3", "A4", "A5", "B1", "B2"],
        "Industry": ["Everything"] * 7,
        "Basic Industry": ["Big"] * 5 + ["Small"] * 2,
        "OPM Y1 (%)": [10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0],
    })

    result = industry_metric_thresholds(
        universe, "OPM", percentile=0.75, min_companies=5, fallback=40.0, group_col="Basic Industry"
    )

    big_threshold = result[universe["Basic Industry"] == "Big"]
    expected_big = universe[universe["Basic Industry"] == "Big"]["OPM Y1 (%)"].quantile(0.75)
    assert big_threshold.nunique() == 1
    assert big_threshold.iloc[0] == pytest.approx(expected_big)

    small_threshold = result[universe["Basic Industry"] == "Small"]
    assert (small_threshold == 40.0).all()  # only 2 companies -> falls back


def test_metric_moat_passes_higher_direction_full_history_below_and_missing_year():
    universe = pd.DataFrame({
        "Symbol": ["ALL_ABOVE", "ONE_BELOW", "MISSING_YEAR"],
        **{f"OPM Y{y} (%)": [50.0, 50.0, 50.0] for y in range(1, 11)},
    })
    # ONE_BELOW: year 5 dips under the bar.
    universe.loc[universe["Symbol"] == "ONE_BELOW", "OPM Y5 (%)"] = 10.0
    # MISSING_YEAR: year 10 is missing entirely.
    universe.loc[universe["Symbol"] == "MISSING_YEAR", "OPM Y10 (%)"] = float("nan")

    thresholds = pd.Series(40.0, index=universe.index)
    result = metric_moat_passes(universe, "OPM", thresholds, direction="higher")

    assert result[universe["Symbol"] == "ALL_ABOVE"].iloc[0] is True
    assert result[universe["Symbol"] == "ONE_BELOW"].iloc[0] is False
    assert pd.isna(result[universe["Symbol"] == "MISSING_YEAR"].iloc[0])


def test_metric_moat_passes_lower_direction():
    universe = pd.DataFrame({
        "Symbol": ["ALL_BELOW", "ONE_ABOVE"],
        **{f"LowDebt Y{y} (%)": [10.0, 10.0] for y in range(1, 11)},
    })
    universe.loc[universe["Symbol"] == "ONE_ABOVE", "LowDebt Y3 (%)"] = 25.0

    thresholds = pd.Series(15.0, index=universe.index)
    result = metric_moat_passes(universe, "LowDebt", thresholds, direction="lower")

    assert result[universe["Symbol"] == "ALL_BELOW"].iloc[0] is True
    assert result[universe["Symbol"] == "ONE_ABOVE"].iloc[0] is False


def test_metric_moat_passes_median_consistency():
    universe = pd.DataFrame({
        "Symbol": ["GOOD_MEDIAN", "BAD_MEDIAN", "MISSING_YEAR"],
        **{f"ROCE Y{y} (%)": [25.0, 15.0, 25.0] for y in range(1, 11)},
    })
    universe.loc[universe["Symbol"] == "GOOD_MEDIAN", "ROCE Y5 (%)"] = 5.0  # one bad year, median still 25
    universe.loc[universe["Symbol"] == "MISSING_YEAR", "ROCE Y10 (%)"] = float("nan")

    thresholds = pd.Series(20.0, index=universe.index)
    result = metric_moat_passes(universe, "ROCE", thresholds, direction="higher", consistency="median")

    assert result[universe["Symbol"] == "GOOD_MEDIAN"].iloc[0] is True
    assert result[universe["Symbol"] == "BAD_MEDIAN"].iloc[0] is False
    assert pd.isna(result[universe["Symbol"] == "MISSING_YEAR"].iloc[0])


def test_metric_moat_passes_custom_years_window():
    # Fails only in Y7-Y10 -> should still pass when only the first 5 years are checked.
    universe = pd.DataFrame({
        "Symbol": ["LATE_DIP"],
        **{f"ROCE Y{y} (%)": [25.0] for y in range(1, 7)},
        **{f"ROCE Y{y} (%)": [5.0] for y in range(7, 11)},
    })
    thresholds = pd.Series(20.0, index=universe.index)

    result_5y = metric_moat_passes(universe, "ROCE", thresholds, direction="higher", years=5)
    result_10y = metric_moat_passes(universe, "ROCE", thresholds, direction="higher", years=10)

    assert result_5y.iloc[0] is True
    assert result_10y.iloc[0] is False


def test_metric_moat_passes_custom_unit_reads_non_percent_columns():
    # CFO is cached as "CFO Y1 (Cr)".."CFO Y10 (Cr)", not "(%)" — unit="Cr" must
    # read those columns, and the default unit="%" must be unaffected.
    universe = pd.DataFrame({
        "Symbol": ["ALWAYS_POSITIVE", "ONE_NEGATIVE"],
        **{f"CFO Y{y} (Cr)": [100.0, 100.0] for y in range(1, 11)},
    })
    universe.loc[universe["Symbol"] == "ONE_NEGATIVE", "CFO Y4 (Cr)"] = -5.0

    thresholds = pd.Series(0.0, index=universe.index)
    result = metric_moat_passes(universe, "CFO", thresholds, direction="higher", unit="Cr")

    assert result[universe["Symbol"] == "ALWAYS_POSITIVE"].iloc[0] is True
    assert result[universe["Symbol"] == "ONE_NEGATIVE"].iloc[0] is False


def test_industry_metric_thresholds_median_consistency_uses_10_year_median_not_y1():
    # Each company's Y1 is a wild outlier (999); Y2-Y10 all equal that company's
    # "true" target value, so the 10-year median is the target, not Y1.
    targets = [10.0, 20.0, 30.0, 40.0, 50.0]
    data = {"Symbol": [f"A{i}" for i in range(5)], "Industry": ["Big"] * 5}
    for y in range(1, 11):
        data[f"ROCE Y{y} (%)"] = [999.0 if y == 1 else t for t in targets]
    universe = pd.DataFrame(data)

    result = industry_metric_thresholds(
        universe, "ROCE", percentile=0.75, min_companies=5, fallback=20.0, consistency="median"
    )

    expected = pd.Series(targets).quantile(0.75)
    assert result.nunique() == 1
    assert result.iloc[0] == pytest.approx(expected)


# --- industry_scalar_thresholds ---------------------------------------------------

def test_industry_scalar_thresholds_percentile_and_small_industry_fallback():
    universe = pd.DataFrame({
        "Symbol": ["A1", "A2", "A3", "A4", "A5", "B1", "B2"],
        "Industry": ["Big"] * 5 + ["Small"] * 2,
        "Rev 10Y CAGR (%)": [10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0],
    })

    result = industry_scalar_thresholds(universe, "Rev 10Y CAGR (%)", percentile=0.75, min_companies=5, fallback=15.0)

    big_threshold = result[universe["Industry"] == "Big"]
    expected_big = universe[universe["Industry"] == "Big"]["Rev 10Y CAGR (%)"].quantile(0.75)
    assert big_threshold.nunique() == 1
    assert big_threshold.iloc[0] == pytest.approx(expected_big)

    small_threshold = result[universe["Industry"] == "Small"]
    assert (small_threshold == 15.0).all()  # only 2 companies -> falls back


def test_industry_scalar_thresholds_respects_group_col():
    universe = pd.DataFrame({
        "Symbol": ["A1", "A2", "A3", "A4", "A5", "B1", "B2"],
        "Industry": ["Everything"] * 7,
        "Basic Industry": ["Big"] * 5 + ["Small"] * 2,
        "Rev 10Y CAGR (%)": [10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0],
    })

    result = industry_scalar_thresholds(
        universe, "Rev 10Y CAGR (%)", percentile=0.75, min_companies=5, fallback=15.0, group_col="Basic Industry"
    )

    big_threshold = result[universe["Basic Industry"] == "Big"]
    expected_big = universe[universe["Basic Industry"] == "Big"]["Rev 10Y CAGR (%)"].quantile(0.75)
    assert big_threshold.nunique() == 1
    assert big_threshold.iloc[0] == pytest.approx(expected_big)

    small_threshold = result[universe["Basic Industry"] == "Small"]
    assert (small_threshold == 15.0).all()  # only 2 companies -> falls back


def test_industry_scalar_thresholds_nan_value_does_not_count_toward_min_companies():
    universe = pd.DataFrame({
        "Symbol": ["A1", "A2", "A3", "A4", "A5"],
        "Industry": ["Big"] * 5,
        "Rev 10Y CAGR (%)": [10.0, 20.0, 30.0, 40.0, float("nan")],
    })

    result = industry_scalar_thresholds(universe, "Rev 10Y CAGR (%)", percentile=0.75, min_companies=5, fallback=15.0)

    # Only 4 non-NaN values -> below min_companies=5 -> falls back, even though 5 rows exist.
    assert (result == 15.0).all()


# --- relative_valuation_passes -----------------------------------------------------

def test_relative_valuation_passes_below_industry_percentile():
    universe = pd.DataFrame({
        "Symbol": ["A1", "A2", "A3", "A4", "A5"],
        "Industry": ["Big"] * 5,
        "Basic Industry": ["Big"] * 5,
        "PE": [10.0, 20.0, 30.0, 40.0, 50.0],
    })

    passes, thresholds = relative_valuation_passes(universe, percentile=0.25)

    expected_threshold = universe["PE"].quantile(0.25)
    assert thresholds.nunique() == 1
    assert thresholds.iloc[0] == pytest.approx(expected_threshold)
    # Only A1 (PE 10.0) is strictly below the 25th percentile (20.0).
    assert passes.iloc[0] is True
    assert (passes.iloc[1:] == False).all()  # noqa: E712


def test_relative_valuation_passes_masks_non_positive_pe():
    universe = pd.DataFrame({
        "Symbol": ["LOSS", "ZERO", "CHEAP"],
        "Industry": ["Ind X"] * 3,
        "Basic Industry": ["Ind X"] * 3,
        "PE": [-5.0, 0.0, 10.0],
    })

    passes, _ = relative_valuation_passes(universe)

    assert pd.isna(passes.iloc[0])
    assert pd.isna(passes.iloc[1])
    # Alone (effectively) among usable peers -> falls back to the flat default (20.0).
    assert passes.iloc[2] is True


def test_relative_valuation_passes_thin_industry_falls_back_to_flat_default():
    # Only 2 companies with usable PE, well below min_companies=5.
    universe = pd.DataFrame({
        "Symbol": ["CHEAP", "PRICEY"],
        "Industry": ["Ind X"] * 2,
        "Basic Industry": ["Ind X"] * 2,
        "PE": [15.0, 25.0],
    })

    passes, thresholds = relative_valuation_passes(universe, fallback=20.0)

    assert (thresholds == 20.0).all()
    assert passes.iloc[0] is True  # 15 < 20
    assert passes.iloc[1] is False  # 25 is not < 20


def test_relative_valuation_passes_groups_by_basic_industry():
    # All 5 companies share one "Industry" (would give a single 5-company
    # group with a real percentile), but split 2/3 by "Basic Industry" — if
    # the screen is actually grouping by Basic Industry rather than Industry,
    # both groups are too thin (< min_companies=5) and must fall back to the
    # flat default for everyone, not compute a real 5-company percentile.
    universe = pd.DataFrame({
        "Symbol": ["A1", "A2", "B1", "B2", "B3"],
        "Industry": ["Everything"] * 5,
        "Basic Industry": ["X"] * 2 + ["Y"] * 3,
        "PE": [10.0, 20.0, 30.0, 40.0, 50.0],
    })

    passes, thresholds = relative_valuation_passes(universe, percentile=0.25, fallback=20.0)

    assert (thresholds == 20.0).all()


# --- relative_valuation_scatter_frame ----------------------------------------------

def test_relative_valuation_scatter_frame_basic_shape():
    universe = pd.DataFrame({
        "Symbol": ["AAA", "BBB"],
        "Industry": ["Ind X", "Ind X"],
        "ROCE Y1 (%)": [18.0, 22.0],
        "PE": [12.0, 30.0],
        "Market Cap (Cr)": [500.0, 1500.0],
    })

    result = relative_valuation_scatter_frame(universe, "ROCE")

    assert list(result["Symbol"]) == ["AAA", "BBB"]
    assert list(result["ROCE Y1 (%)"]) == [18.0, 22.0]
    assert list(result["PE"]) == [12.0, 30.0]


def test_relative_valuation_scatter_frame_masks_non_positive_pe():
    universe = pd.DataFrame({
        "Symbol": ["LOSS", "OK"],
        "Industry": ["Ind X", "Ind X"],
        "ROCE Y1 (%)": [18.0, 22.0],
        "PE": [-5.0, 12.0],
        "Market Cap (Cr)": [500.0, 500.0],
    })

    result = relative_valuation_scatter_frame(universe, "ROCE")

    # LOSS's PE is masked to NaN, so it's dropped entirely (dropna on PE).
    assert list(result["Symbol"]) == ["OK"]


def test_relative_valuation_scatter_frame_max_pe_filters_display_only():
    universe = pd.DataFrame({
        "Symbol": ["CHEAP", "PRICEY"],
        "Industry": ["Ind X", "Ind X"],
        "ROCE Y1 (%)": [18.0, 22.0],
        "PE": [12.0, 80.0],
        "Market Cap (Cr)": [500.0, 500.0],
    })

    result = relative_valuation_scatter_frame(universe, "ROCE", max_pe=50.0)

    assert list(result["Symbol"]) == ["CHEAP"]

    unfiltered = relative_valuation_scatter_frame(universe, "ROCE", max_pe=None)
    assert list(unfiltered["Symbol"]) == ["CHEAP", "PRICEY"]


# --- industry_metric_heatmap_frame --------------------------------------------------

def test_industry_metric_heatmap_frame_normalizes_and_flips_direction():
    universe = pd.DataFrame({
        "Symbol": [f"A{i}" for i in range(5)] + [f"B{i}" for i in range(5)],
        "Industry": ["Big"] * 5 + ["Small"] * 5,
        "OPM Y1 (%)": [10.0, 20.0, 30.0, 40.0, 50.0] + [15.0] * 5,
        "LowDebt Y1 (%)": [10.0, 20.0, 30.0, 40.0, 50.0] + [15.0] * 5,
    })

    result = industry_metric_heatmap_frame(
        universe, [("OPM", "Operating Margin", "higher"), ("LowDebt", "Interest / OP", "lower")], min_companies=5
    )

    opm_big = result[(result["Industry"] == "Big") & (result["Metric"] == "Operating Margin")].iloc[0]
    opm_small = result[(result["Industry"] == "Small") & (result["Metric"] == "Operating Margin")].iloc[0]
    assert opm_big["Value"] == pytest.approx(30.0)  # median of 10..50
    # Big's median (30) sits between Small's flat 15 and itself -> normalized
    # against the {15, 30} range: higher-is-better keeps direction as-is.
    assert opm_small["Normalized"] < opm_big["Normalized"]

    debt_big = result[(result["Industry"] == "Big") & (result["Metric"] == "Interest / OP")].iloc[0]
    debt_small = result[(result["Industry"] == "Small") & (result["Metric"] == "Interest / OP")].iloc[0]
    # Same raw medians as OPM, but lower-is-better flips the normalization:
    # Small (15, the lower/better value) should now normalize higher than Big (30).
    assert debt_small["Normalized"] > debt_big["Normalized"]


def test_industry_metric_heatmap_frame_drops_thin_industries():
    universe = pd.DataFrame({
        "Symbol": [f"A{i}" for i in range(5)] + ["B1", "B2"],
        "Industry": ["Big"] * 5 + ["Small"] * 2,
        "OPM Y1 (%)": [10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0],
    })

    result = industry_metric_heatmap_frame(universe, [("OPM", "Operating Margin", "higher")], min_companies=5)

    assert list(result["Industry"]) == ["Big"]


def test_industry_metric_heatmap_frame_reads_scalar_column_directly():
    universe = pd.DataFrame({
        "Symbol": [f"A{i}" for i in range(5)],
        "Industry": ["Big"] * 5,
        "SSGR (%)": [10.0, 20.0, 30.0, 40.0, 50.0],
    })

    result = industry_metric_heatmap_frame(universe, [("SSGR (%)", "SSGR", "higher")], min_companies=5)

    assert result.iloc[0]["Value"] == pytest.approx(30.0)


def test_industry_metric_heatmap_frame_respects_group_col():
    # One company has a much higher SSGR; grouped by "Industry" it's pooled
    # in with the rest (median unaffected by the lone outlier group split),
    # but grouped by "Basic Industry" it forms its own one-company group,
    # which is below min_companies and should be dropped from the output.
    universe = pd.DataFrame({
        "Symbol": [f"A{i}" for i in range(5)],
        "Industry": ["Big"] * 5,
        "Basic Industry": ["Big"] * 4 + ["Niche"] * 1,
        "SSGR (%)": [10.0, 20.0, 30.0, 40.0, 999.0],
    })

    result = industry_metric_heatmap_frame(
        universe, [("SSGR (%)", "SSGR", "higher")], min_companies=5, group_col="Basic Industry"
    )

    # Neither "Big" (4 companies) nor "Niche" (1 company) clears min_companies=5.
    assert result.empty


# --- industry_metric_spread_frame ---------------------------------------------------

def test_industry_metric_spread_frame_returns_raw_rows_per_company():
    universe = pd.DataFrame({
        "Symbol": [f"A{i}" for i in range(5)],
        "Industry": ["Big"] * 5,
        "ROCE Y1 (%)": [10.0, 20.0, 30.0, 40.0, 50.0],
    })

    result = industry_metric_spread_frame(universe, "ROCE", min_companies=5)

    assert len(result) == 5
    assert set(result.columns) == {"Symbol", "Industry", "Value"}


def test_industry_metric_spread_frame_respects_group_col():
    universe = pd.DataFrame({
        "Symbol": [f"A{i}" for i in range(5)],
        "Industry": ["Big"] * 5,
        "Basic Industry": ["X"] * 2 + ["Y"] * 3,
        "ROCE Y1 (%)": [10.0, 20.0, 30.0, 40.0, 50.0],
    })

    result = industry_metric_spread_frame(universe, "ROCE", min_companies=3, group_col="Basic Industry")

    # Only "Y" (3 companies) clears min_companies=3; "X" (2 companies) is dropped.
    assert len(result) == 3
    assert set(result["Industry"]) == {"Y"}
    assert sorted(result["Value"]) == [30.0, 40.0, 50.0]


def test_industry_metric_spread_frame_drops_thin_industries():
    universe = pd.DataFrame({
        "Symbol": [f"A{i}" for i in range(5)] + ["B1", "B2"],
        "Industry": ["Big"] * 5 + ["Small"] * 2,
        "ROCE Y1 (%)": [10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0],
    })

    result = industry_metric_spread_frame(universe, "ROCE", min_companies=5)

    assert set(result["Industry"]) == {"Big"}
    assert len(result) == 5


def test_industry_metric_spread_frame_drops_missing_values():
    universe = pd.DataFrame({
        "Symbol": [f"A{i}" for i in range(5)],
        "Industry": ["Big"] * 5,
        "ROCE Y1 (%)": [10.0, 20.0, float("nan"), 40.0, 50.0],
    })

    result = industry_metric_spread_frame(universe, "ROCE", min_companies=4)

    assert len(result) == 4
    assert not result["Value"].isna().any()


# --- industry_overview --------------------------------------------------------------

def _industry_overview_fixture(rows: dict) -> pd.DataFrame:
    """Minimal industry_overview input: every column the function reads,
    defaulted to comfortable flat values, overridable via `rows`.
    """
    n = len(rows["Symbol"])
    base = {
        "Market Cap (Cr)": [100.0] * n,
        "OPM Y1 (%)": [20.0] * n,
        **{f"RevGrowth Y{y} (%)": [10.0] * n for y in range(1, 7)},
        "PE": [10.0] * n,
    }
    base.update(rows)
    return pd.DataFrame(base)


def test_industry_overview_market_cap_share_sums_to_100_and_splits_correctly():
    universe = _industry_overview_fixture({
        "Symbol": ["A1", "A2", "B1"],
        "Industry": ["Alpha", "Alpha", "Beta"],
        "Market Cap (Cr)": [700.0, 300.0, 1000.0],
    })

    result = industry_overview(universe, min_companies=1)

    assert result["Market Cap Share (%)"].sum() == pytest.approx(100.0)
    alpha_share = result.loc[result["Industry"] == "Alpha", "Market Cap Share (%)"].iloc[0]
    assert alpha_share == pytest.approx(50.0)  # (700+300) / (700+300+1000) * 100


def test_industry_overview_respects_group_col():
    # Same 3 companies as the test above, but "Industry" now lumps everyone
    # into one group while "Basic Industry" preserves the Alpha/Beta split —
    # grouping by "Basic Industry" should reproduce that same 50/50 split,
    # and the output's grouping column should still be labeled "Industry".
    universe = _industry_overview_fixture({
        "Symbol": ["A1", "A2", "B1"],
        "Industry": ["Everything"] * 3,
        "Basic Industry": ["Alpha", "Alpha", "Beta"],
        "Market Cap (Cr)": [700.0, 300.0, 1000.0],
    })

    result = industry_overview(universe, min_companies=1, group_col="Basic Industry")

    assert list(result.columns)[0] == "Industry"
    assert set(result["Industry"]) == {"Alpha", "Beta"}
    alpha_share = result.loc[result["Industry"] == "Alpha", "Market Cap Share (%)"].iloc[0]
    assert alpha_share == pytest.approx(50.0)


def test_industry_overview_hhi_known_split():
    universe = _industry_overview_fixture({
        "Symbol": ["A1", "A2"],
        "Industry": ["Solo", "Solo"],
        "Market Cap (Cr)": [700.0, 300.0],
    })

    result = industry_overview(universe, min_companies=1)

    hhi = result.loc[result["Industry"] == "Solo", "HHI"].iloc[0]
    assert hhi == pytest.approx(5800.0)  # 70^2 + 30^2


def test_industry_overview_growth_delta_detects_acceleration():
    universe = _industry_overview_fixture({
        "Symbol": [f"G{i}" for i in range(5)],
        "Industry": ["Growing"] * 5,
        "RevGrowth Y1 (%)": [30.0] * 5,
        "RevGrowth Y2 (%)": [30.0] * 5,
        "RevGrowth Y3 (%)": [30.0] * 5,
        "RevGrowth Y4 (%)": [10.0] * 5,
        "RevGrowth Y5 (%)": [10.0] * 5,
        "RevGrowth Y6 (%)": [10.0] * 5,
    })

    result = industry_overview(universe)  # default min_companies=5

    delta = result.loc[result["Industry"] == "Growing", "Growth Δ (pp)"].iloc[0]
    assert delta == pytest.approx(20.0)  # 30 (recent) - 10 (prior)


def test_industry_overview_growth_delta_nan_when_window_underpopulated():
    prior_values = [10.0] + [float("nan")] * 4  # only 1 of 5 companies has prior-window data
    universe = _industry_overview_fixture({
        "Symbol": [f"N{i}" for i in range(5)],
        "Industry": ["New"] * 5,
        "RevGrowth Y4 (%)": prior_values,
        "RevGrowth Y5 (%)": prior_values,
        "RevGrowth Y6 (%)": prior_values,
    })

    result = industry_overview(universe)  # default min_companies=5; pooled prior sample is only 3

    delta = result.loc[result["Industry"] == "New", "Growth Δ (pp)"].iloc[0]
    assert pd.isna(delta)


def test_industry_overview_growth_delta_nan_when_too_few_distinct_companies():
    # Only 2 companies, but each has all 3 prior-window years populated — 6
    # pooled values, which would clear a *value*-count bar of 5 even though
    # there are only 2 real companies behind them (the bug this test guards
    # against: an outlier-prone thin industry shouldn't look "reliable" just
    # because years got pooled).
    universe = _industry_overview_fixture({
        "Symbol": ["T1", "T2"],
        "Industry": ["Thin"] * 2,
    })

    result = industry_overview(universe)  # default min_companies=5

    delta = result.loc[result["Industry"] == "Thin", "Growth Δ (pp)"].iloc[0]
    assert pd.isna(delta)


def test_industry_overview_median_pe_masks_non_positive():
    universe = _industry_overview_fixture({
        "Symbol": ["V1", "V2", "V3"],
        "Industry": ["ValueTrap"] * 3,
        "PE": [-5.0, 0.0, 15.0],
    })

    result = industry_overview(universe, min_companies=1)

    median_pe = result.loc[result["Industry"] == "ValueTrap", "Median PE"].iloc[0]
    assert median_pe == pytest.approx(15.0)


def test_industry_overview_missing_market_cap_is_nan_not_zero():
    universe = _industry_overview_fixture({
        "Symbol": ["X1", "X2"],
        "Industry": ["Ghost"] * 2,
        "Market Cap (Cr)": [float("nan"), float("nan")],
    })

    result = industry_overview(universe, min_companies=1)

    ghost = result.loc[result["Industry"] == "Ghost"].iloc[0]
    assert pd.isna(ghost["Market Cap (Cr)"])
    assert pd.isna(ghost["Market Cap Share (%)"])
    assert pd.isna(ghost["HHI"])


def test_industry_overview_companies_count_includes_all_regardless_of_data():
    universe = _industry_overview_fixture({
        "Symbol": ["M1", "M2", "M3"],
        "Industry": ["Mixed"] * 3,
        "Market Cap (Cr)": [100.0, 200.0, float("nan")],
    })

    result = industry_overview(universe, min_companies=1)

    assert result.loc[result["Industry"] == "Mixed", "Companies"].iloc[0] == 3


# --- industry_revenue_concentration_trend --------------------------------------------

def test_industry_revenue_concentration_trend_known_split():
    universe = pd.DataFrame({
        "Symbol": ["A1", "A2"],
        "Industry": ["Big", "Big"],
        "Rev Y1 (Cr)": [70.0, 30.0],
        "Rev Y2 (Cr)": [50.0, 50.0],
    })

    result = industry_revenue_concentration_trend(universe, "Industry", "Big", years=2)

    assert result["Y1"] == pytest.approx(5800.0)  # 70^2 + 30^2
    assert result["Y2"] == pytest.approx(5000.0)  # 50^2 + 50^2


def test_industry_revenue_concentration_trend_all_missing_year_is_nan():
    universe = pd.DataFrame({
        "Symbol": ["A1", "A2"],
        "Industry": ["Big", "Big"],
        "Rev Y1 (Cr)": [70.0, 30.0],
        "Rev Y2 (Cr)": [float("nan"), float("nan")],
    })

    result = industry_revenue_concentration_trend(universe, "Industry", "Big", years=2)

    assert result["Y1"] == pytest.approx(5800.0)
    assert pd.isna(result["Y2"])


def test_industry_revenue_concentration_trend_filters_to_group_value():
    universe = pd.DataFrame({
        "Symbol": ["A1", "A2", "B1"],
        "Industry": ["Big", "Big", "Other"],
        # B1's huge revenue must not leak into "Big"'s HHI.
        "Rev Y1 (Cr)": [70.0, 30.0, 1000.0],
    })

    result = industry_revenue_concentration_trend(universe, "Industry", "Big", years=1)

    assert result["Y1"] == pytest.approx(5800.0)


# --- industry_metric_median_trend -----------------------------------------------------

def test_industry_metric_median_trend_basic():
    universe = pd.DataFrame({
        "Symbol": ["A1", "A2", "A3"],
        "Industry": ["Big"] * 3,
        "OPM Y1 (%)": [10.0, 20.0, 30.0],
        "OPM Y2 (%)": [5.0, 15.0, 25.0],
    })

    result = industry_metric_median_trend(universe, "Industry", "Big", "OPM", years=2)

    assert result["Y1"] == pytest.approx(20.0)
    assert result["Y2"] == pytest.approx(15.0)


def test_industry_metric_median_trend_filters_to_group_value():
    universe = pd.DataFrame({
        "Symbol": ["A1", "A2", "B1"],
        "Industry": ["Big", "Big", "Other"],
        # "Other"'s extreme value must not leak into "Big"'s median.
        "OPM Y1 (%)": [10.0, 20.0, 999.0],
    })

    result = industry_metric_median_trend(universe, "Industry", "Big", "OPM", years=1)

    assert result["Y1"] == pytest.approx(15.0)


# --- industry_lifecycle_points ------------------------------------------------------
# industry_lifecycle_trend/_summary were replaced by Spec 5's method; their tests are
# in tests/test_lifecycle.py.

from lifecycle import industry_lifecycle_points  # noqa: E402


def test_industry_lifecycle_points_finds_first_transition_of_each_kind():
    # Phase flips back and forth (Emergent -> Growth -> Emergent -> Growth -> Mature);
    # only the *first* Emergent->Growth and Growth->Mature crossing should be kept.
    lifecycle = pd.DataFrame(
        {"Phase": [pd.NA, "Emergent", "Growth", "Emergent", "Growth", "Mature"]},
        index=["Y6", "Y5", "Y4", "Y3", "Y2", "Y1"],
    )

    points = industry_lifecycle_points(lifecycle)

    assert points == {"Annealing": "Y4", "Shakeout": "Y1", "Disruption": None}


def test_industry_lifecycle_points_not_observed_when_transition_absent():
    lifecycle = pd.DataFrame(
        {"Phase": [pd.NA, "Mature", "Mature", "Mature"]},
        index=["Y4", "Y3", "Y2", "Y1"],
    )

    points = industry_lifecycle_points(lifecycle)

    assert points == {"Annealing": None, "Shakeout": None, "Disruption": None}


# --- company_market_share_summary / company_market_share_trend ------------------------

def test_company_market_share_summary_current_share_known_split():
    universe = pd.DataFrame({
        "Symbol": ["A", "B"],
        "Basic Industry": ["BI", "BI"],
        **{f"Rev Y{y} (Cr)": [70.0, 30.0] for y in range(1, 7)},
    })

    result = company_market_share_summary(universe, min_companies=2)

    a = result[result["Symbol"] == "A"].iloc[0]
    b = result[result["Symbol"] == "B"].iloc[0]
    assert a["Current Share (%)"] == pytest.approx(70.0)
    assert b["Current Share (%)"] == pytest.approx(30.0)


def test_company_market_share_summary_share_delta_known_windows():
    universe = pd.DataFrame({
        "Symbol": ["A", "B"],
        "Basic Industry": ["BI", "BI"],
        # Recent (Y1-Y3): A=80%, B=20%. Prior (Y4-Y6): A=60%, B=40%.
        "Rev Y1 (Cr)": [80.0, 20.0],
        "Rev Y2 (Cr)": [80.0, 20.0],
        "Rev Y3 (Cr)": [80.0, 20.0],
        "Rev Y4 (Cr)": [60.0, 40.0],
        "Rev Y5 (Cr)": [60.0, 40.0],
        "Rev Y6 (Cr)": [60.0, 40.0],
    })

    result = company_market_share_summary(universe, min_companies=2)

    a = result[result["Symbol"] == "A"].iloc[0]
    b = result[result["Symbol"] == "B"].iloc[0]
    assert a["Share Δ (pp)"] == pytest.approx(20.0)  # 80 - 60
    assert b["Share Δ (pp)"] == pytest.approx(-20.0)  # 20 - 40


def test_company_market_share_summary_excludes_thin_groups():
    universe = pd.DataFrame({
        "Symbol": ["A", "B"],
        "Basic Industry": ["Thin", "Thin"],
        **{f"Rev Y{y} (Cr)": [50.0, 50.0] for y in range(1, 7)},
    })

    result = company_market_share_summary(universe)  # default min_companies=5

    assert result.empty


def test_company_market_share_summary_defaults_to_basic_industry():
    universe = pd.DataFrame({
        "Symbol": ["A1", "A2", "B1", "B2"],
        "Industry": ["Same"] * 4,
        "Basic Industry": ["X", "X", "Y", "Y"],
        **{f"Rev Y{y} (Cr)": [90.0, 10.0, 50.0, 50.0] for y in range(1, 7)},
    })

    result = company_market_share_summary(universe, min_companies=2)

    a1 = result[result["Symbol"] == "A1"].iloc[0]
    # Would be 45.0 (90 / (90+10+50+50)) if this grouped by "Industry" instead.
    assert a1["Current Share (%)"] == pytest.approx(90.0)


def test_company_market_share_trend_known_split_and_group_isolation():
    universe = pd.DataFrame({
        "Symbol": ["A", "B", "C"],
        "Basic Industry": ["X", "X", "Other"],
        "Rev Y1 (Cr)": [70.0, 30.0, 9999.0],
        "Rev Y2 (Cr)": [50.0, 50.0, 9999.0],
    })

    result = company_market_share_trend(universe, "Basic Industry", "X", years=2)

    assert set(result.columns) == {"Symbol", "Year", "Share (%)"}
    a_y1 = result[(result["Symbol"] == "A") & (result["Year"] == "Y1")]["Share (%)"].iloc[0]
    assert a_y1 == pytest.approx(70.0)
    b_y2 = result[(result["Symbol"] == "B") & (result["Year"] == "Y2")]["Share (%)"].iloc[0]
    assert b_y2 == pytest.approx(50.0)
    assert "C" not in result["Symbol"].values


# --- market_share_movement_passes / portfolio_market_share ------------------------

def _market_share_fixture() -> pd.DataFrame:
    """5 companies in one Basic Industry (clears the default min_companies=5):
    A grows share by +46.15pp, B declines by -46.15pp, C/D/E hold flat (0pp) —
    padding companies so the group itself clears the reliability bar.
    """
    return pd.DataFrame({
        "Symbol": ["A", "B", "C", "D", "E"],
        "Basic Industry": ["BI"] * 5,
        # Recent (Y1-Y3): A=80, B=20, C=D=E=10 each -> total 130.
        "Rev Y1 (Cr)": [80.0, 20.0, 10.0, 10.0, 10.0],
        "Rev Y2 (Cr)": [80.0, 20.0, 10.0, 10.0, 10.0],
        "Rev Y3 (Cr)": [80.0, 20.0, 10.0, 10.0, 10.0],
        # Prior (Y4-Y6): A=20, B=80, C=D=E=10 each -> total 130.
        "Rev Y4 (Cr)": [20.0, 80.0, 10.0, 10.0, 10.0],
        "Rev Y5 (Cr)": [20.0, 80.0, 10.0, 10.0, 10.0],
        "Rev Y6 (Cr)": [20.0, 80.0, 10.0, 10.0, 10.0],
    })


def test_market_share_movement_passes_growing_and_declining_known_values():
    universe = _market_share_fixture()

    growing, declining, delta = market_share_movement_passes(
        universe, growing_threshold=1.0, declining_threshold=-1.0
    )

    a_idx = universe.index[universe["Symbol"] == "A"][0]
    b_idx = universe.index[universe["Symbol"] == "B"][0]
    c_idx = universe.index[universe["Symbol"] == "C"][0]

    assert delta.loc[a_idx] == pytest.approx(46.15, abs=0.01)
    assert delta.loc[b_idx] == pytest.approx(-46.15, abs=0.01)
    assert growing.loc[a_idx] is True
    assert declining.loc[a_idx] is False
    assert growing.loc[b_idx] is False
    assert declining.loc[b_idx] is True
    # A flat, unmoved company fails both thresholds (0pp clears neither bar).
    assert growing.loc[c_idx] is False
    assert declining.loc[c_idx] is False


def test_market_share_movement_passes_duplicate_symbol_does_not_raise():
    # Mirrors a real Market sheet pasted with the same Symbol twice: merge_market_data's
    # left join then duplicates that company's row in-memory. Both duplicate rows carry
    # the same Rev history, so both should map to the same (non-crashing) Share Delta.
    universe = pd.concat([_market_share_fixture(), _market_share_fixture().iloc[[0]]], ignore_index=True)
    assert (universe["Symbol"] == "A").sum() == 2  # the duplicate itself

    growing, declining, delta = market_share_movement_passes(universe)  # must not raise

    a_values = delta[universe["Symbol"] == "A"]
    assert a_values.nunique() == 1  # both duplicate rows get the same (consistent) value
    assert pd.notna(a_values.iloc[0])


def test_market_share_movement_passes_thin_group_is_na():
    universe = pd.DataFrame({
        "Symbol": ["A", "B"],
        "Basic Industry": ["Thin", "Thin"],
        **{f"Rev Y{y} (Cr)": [70.0, 30.0] for y in range(1, 7)},
    })

    growing, declining, delta = market_share_movement_passes(universe)  # default min_companies=5

    assert delta.isna().all()
    assert growing.isna().all()
    assert declining.isna().all()


def test_market_share_movement_passes_aligns_to_universe_index():
    universe = _market_share_fixture()
    universe.index = [100, 101, 102, 103, 104]

    growing, declining, delta = market_share_movement_passes(universe)

    assert list(growing.index) == list(universe.index)
    assert list(declining.index) == list(universe.index)
    assert list(delta.index) == list(universe.index)
    assert len(growing) == len(universe)


def test_portfolio_market_share_merges_known_values():
    universe = pd.concat([_market_share_fixture(), pd.DataFrame({
        "Symbol": ["LONELY"],
        "Basic Industry": ["Thin"],
        **{f"Rev Y{y} (Cr)": [100.0] for y in range(1, 7)},
    })], ignore_index=True)
    holdings = pd.DataFrame({"Symbol": ["A", "LONELY"]})

    result = portfolio_market_share(holdings, universe)

    a_row = result[result["Symbol"] == "A"].iloc[0]
    assert a_row["Basic Industry"] == "BI"
    assert a_row["Current Share (%)"] == pytest.approx(80 / 130 * 100, abs=0.01)
    assert a_row["Share Δ (pp)"] == pytest.approx(46.15, abs=0.01)

    lonely_row = result[result["Symbol"] == "LONELY"].iloc[0]
    assert lonely_row["Basic Industry"] == "Thin"  # still populated, even though it's a thin group
    assert pd.isna(lonely_row["Current Share (%)"])
    assert pd.isna(lonely_row["Share Δ (pp)"])


# --- portfolio_price_returns / efficient_frontier_from_returns / portfolio_frontier_point ------


def test_portfolio_price_returns_excludes_missing_and_thin_coverage_symbols():
    dates = pd.date_range("2024-01-07", periods=10, freq="7D")
    price_history = pd.DataFrame({
        "Date": dates,
        "A": [100.0, 101, 102, 103, 104, 105, 106, 107, 108, 109],
        "B": [50.0, 51, 52, 53, 54, 55, 56, 57, 58, 59],
        # 5 of 10 weeks are 0 (not-yet-listed placeholder) -> 50% coverage, below the 80% bar.
        "C": [100.0, 0, 100, 0, 100, 0, 100, 0, 100, 0],
    })
    sheets = {"Portfolio price history": price_history}

    returns, excluded = portfolio_price_returns(sheets, ["A", "B", "C", "D"], lookback_years=5)

    assert sorted(returns.columns) == ["A", "B"]
    assert excluded == ["C", "D"]  # C: thin coverage; D: never a column at all


def test_portfolio_price_returns_masks_zero_prices_as_missing():
    dates = pd.date_range("2024-01-07", periods=10, freq="7D")
    price_history = pd.DataFrame({
        "Date": dates,
        # A single 0.0 at index 2 (one week before the stock was "listed") -> 90% coverage, kept.
        "A": [100.0, 100, 0, 105, 110, 112, 114, 116, 118, 120],
        "B": [50.0, 51, 52, 53, 54, 55, 56, 57, 58, 59],  # always present, keeps rows from being dropped
    })
    sheets = {"Portfolio price history": price_history}

    returns, excluded = portfolio_price_returns(sheets, ["A", "B"], lookback_years=5)

    assert excluded == []
    assert "A" in returns.columns
    # The week of the 0.0 itself, and the transition back out of it, can't produce a return.
    assert pd.isna(returns.loc[dates[2], "A"])
    assert pd.isna(returns.loc[dates[3], "A"])
    assert returns.loc[dates[1], "A"] == pytest.approx(0.0)
    assert returns.loc[dates[4], "A"] == pytest.approx(110 / 105 - 1)


def _two_asset_returns_fixture() -> pd.DataFrame:
    """Orthogonal (correlation == 0 exactly) deviation patterns for A and B,
    so the textbook two-asset global-minimum-variance weight collapses to
    the simple `w_A = varB / (varA + varB)` case — independently computable
    in a test without reimplementing the optimizer.
    """
    return pd.DataFrame({
        "A": [0.07, 0.03, 0.07, 0.03],  # mean 0.05, deviations [0.02, -0.02, 0.02, -0.02]
        "B": [0.05, 0.05, -0.01, -0.01],  # mean 0.02, deviations [0.03, 0.03, -0.03, -0.03]
    })


def test_efficient_frontier_from_returns_two_asset_matches_closed_form_min_variance():
    returns = _two_asset_returns_fixture()
    var_a, var_b = returns["A"].var(), returns["B"].var()
    cov_ab = returns["A"].cov(returns["B"])
    assert cov_ab == pytest.approx(0.0, abs=1e-9)  # confirms the orthogonal construction

    w_a = var_b / (var_a + var_b)
    w_b = 1 - w_a
    mean_a, mean_b = returns["A"].mean(), returns["B"].mean()
    expected_return_pct = (w_a * mean_a + w_b * mean_b) * 52 * 100
    expected_var = w_a**2 * var_a + w_b**2 * var_b + 2 * w_a * w_b * cov_ab
    expected_vol_pct = (expected_var * 52) ** 0.5 * 100

    frontier = efficient_frontier_from_returns(returns, num_points=10)
    min_var_row = frontier.sort_values("Volatility (%)").iloc[0]

    assert min_var_row["Return (%)"] == pytest.approx(expected_return_pct, abs=0.5)
    assert min_var_row["Volatility (%)"] == pytest.approx(expected_vol_pct, abs=0.5)


def test_efficient_frontier_from_returns_weights_are_long_only_and_sum_to_one():
    # A and B are perfectly correlated (B's deviations are exactly 2x A's) but with very
    # different variances and means. The *unconstrained* min-variance weight here is a known
    # short (w_A=2, w_B=-1, worked out by hand from the classic 2-asset formula) — a long-only
    # solver must instead clamp to the boundary (w_A=1, w_B=0, i.e. hold only the lower-variance
    # asset), so every achieved frontier point must stay within [mean_A, mean_B] annualized.
    returns = pd.DataFrame({
        "A": [0.04, -0.02, 0.04, -0.02],  # mean 0.01
        "B": [0.14, 0.02, 0.14, 0.02],  # mean 0.08, deviations exactly 2x A's
    })
    mean_a, mean_b = returns["A"].mean() * 52 * 100, returns["B"].mean() * 52 * 100

    frontier = efficient_frontier_from_returns(returns, num_points=10)

    assert not frontier.empty
    assert (frontier["Return (%)"] >= mean_a - 0.5).all()
    assert (frontier["Return (%)"] <= mean_b + 0.5).all()
    # The global min-variance point should land at the long-only boundary (100% A) — the
    # unconstrained/shorting solution would instead land far outside [mean_a, mean_b].
    min_var_row = frontier.sort_values("Volatility (%)").iloc[0]
    assert min_var_row["Return (%)"] == pytest.approx(mean_a, abs=0.5)


def test_efficient_frontier_from_returns_includes_per_asset_weight_columns():
    returns = _two_asset_returns_fixture()

    frontier = efficient_frontier_from_returns(returns, num_points=10)

    assert "A" in frontier.columns and "B" in frontier.columns
    # Every point's own A/B weights are long-only and sum to 1 (budget constraint holds exactly).
    assert (frontier["A"] >= -1e-6).all() and (frontier["A"] <= 1 + 1e-6).all()
    assert (frontier["B"] >= -1e-6).all() and (frontier["B"] <= 1 + 1e-6).all()
    assert (frontier["A"] + frontier["B"]).apply(lambda s: s == pytest.approx(1.0, abs=1e-4)).all()
    # And each row's own Return (%) must match what that row's own weights imply.
    mu = returns.mean() * 52 * 100
    for _, row in frontier.iterrows():
        implied_return = row["A"] * mu["A"] + row["B"] * mu["B"]
        assert row["Return (%)"] == pytest.approx(implied_return, abs=0.5)


def test_efficient_frontier_from_returns_too_few_assets_is_empty():
    returns = pd.DataFrame({"A": [0.01, 0.02, -0.01, 0.03]})
    assert efficient_frontier_from_returns(returns).empty


def test_portfolio_frontier_point_renormalizes_over_included_symbols_only():
    returns = _two_asset_returns_fixture()
    holdings = pd.DataFrame({"Symbol": ["A", "B", "C"], "Current Value": [100.0, 300.0, 50.0]})

    point = portfolio_frontier_point(returns, holdings)

    w = pd.Series([0.25, 0.75], index=["A", "B"])  # C excluded, 100/400 & 300/400 of the rest
    mu = returns.mean() * 52
    sigma = returns.cov() * 52
    expected_return_pct = float(w @ mu) * 100
    expected_vol_pct = float((w @ sigma @ w) ** 0.5) * 100

    assert point["return_pct"] == pytest.approx(expected_return_pct, abs=1e-6)
    assert point["volatility_pct"] == pytest.approx(expected_vol_pct, abs=1e-6)
    assert point["weight_covered_pct"] == pytest.approx(400 / 450 * 100, abs=1e-6)


def test_portfolio_current_weights_renormalizes_and_excludes_missing():
    returns = _two_asset_returns_fixture()
    holdings = pd.DataFrame({"Symbol": ["A", "B", "C"], "Current Value": [100.0, 300.0, 50.0]})

    weights = portfolio_current_weights(returns, holdings)

    assert list(weights.index) == ["A", "B"]
    assert weights["A"] == pytest.approx(0.25)
    assert weights["B"] == pytest.approx(0.75)


def test_portfolio_current_weights_all_zero_when_nothing_matches():
    returns = _two_asset_returns_fixture()
    holdings = pd.DataFrame({"Symbol": ["C", "D"], "Current Value": [100.0, 200.0]})

    weights = portfolio_current_weights(returns, holdings)

    assert (weights == 0.0).all()


# --- shrink_covariance_to_diagonal / optimal_shrinkage_intensity / annualized_mean_covariance ----


def test_shrink_covariance_to_diagonal_boundaries_and_scaling():
    sigma = np.array([[4.0, 2.0, 1.0], [2.0, 9.0, 3.0], [1.0, 3.0, 1.0]])

    unchanged = shrink_covariance_to_diagonal(sigma, 0.0)
    assert np.allclose(unchanged, sigma)

    fully_diagonal = shrink_covariance_to_diagonal(sigma, 1.0)
    assert np.allclose(fully_diagonal, np.diag(np.diag(sigma)))

    half = shrink_covariance_to_diagonal(sigma, 0.5)
    assert half[0, 1] == pytest.approx(1.0)  # 2.0 * (1 - 0.5)
    assert half[0, 0] == pytest.approx(4.0)  # diagonal always untouched
    assert half[1, 1] == pytest.approx(9.0)

    # clamped outside [0, 1]
    assert np.allclose(shrink_covariance_to_diagonal(sigma, -1.0), sigma)
    assert np.allclose(shrink_covariance_to_diagonal(sigma, 2.0), np.diag(np.diag(sigma)))


def test_optimal_shrinkage_intensity_matches_hand_formula():
    returns = pd.DataFrame({
        "A": [0.02, -0.01, 0.03, 0.00, 0.01],
        "B": [0.01, 0.02, -0.02, 0.01, 0.03],
        "C": [-0.01, 0.00, 0.02, 0.02, -0.01],
    })

    intensity = optimal_shrinkage_intensity(returns)

    x = returns.to_numpy() - returns.to_numpy().mean(axis=0)
    t, n = x.shape
    s = (x.T @ x) / t
    off_diag = ~np.eye(n, dtype=bool)
    outer = np.einsum("ti,tj->tij", x, x)
    pi = ((outer - s) ** 2).mean(axis=0)
    expected = np.clip(pi[off_diag].sum() / (s[off_diag] ** 2).sum() / t, 0.0, 1.0)

    assert intensity == pytest.approx(expected)
    assert 0.0 <= intensity <= 1.0


def test_optimal_shrinkage_intensity_too_few_periods_is_zero():
    returns = pd.DataFrame({"A": [0.01, 0.02], "B": [0.02, -0.01]})
    assert optimal_shrinkage_intensity(returns) == 0.0


def test_annualized_mean_covariance_shrinkage_only_affects_off_diagonal():
    # A and B are perfectly correlated here (nonzero covariance), unlike the orthogonal
    # fixture used elsewhere, so shrinking actually has something to shrink.
    returns = pd.DataFrame({
        "A": [0.04, -0.02, 0.04, -0.02],
        "B": [0.14, 0.02, 0.14, 0.02],
    })

    mu_raw, sigma_raw = annualized_mean_covariance(returns, shrinkage=0.0)
    mu_shrunk, sigma_shrunk = annualized_mean_covariance(returns, shrinkage=0.5)

    assert np.allclose(mu_raw, mu_shrunk)  # mean is never shrunk
    assert sigma_raw[0, 0] == pytest.approx(sigma_shrunk[0, 0])  # diagonal untouched
    assert not np.allclose(sigma_raw, sigma_shrunk)  # off-diagonal changed


# --- minimum_variance_weights / risk_parity_weights ----------------------------------------


def test_minimum_variance_weights_matches_closed_form():
    returns = _two_asset_returns_fixture()
    var_a, var_b = returns["A"].var(), returns["B"].var()
    w_a_expected = var_b / (var_a + var_b)

    weights = minimum_variance_weights(returns)

    assert weights["A"] == pytest.approx(w_a_expected, abs=1e-3)
    assert weights["B"] == pytest.approx(1 - w_a_expected, abs=1e-3)


def test_minimum_variance_weights_respects_max_weight_cap():
    returns = _two_asset_returns_fixture()  # unconstrained optimum is ~69%/31%

    weights = minimum_variance_weights(returns, max_weight=0.6)

    assert (weights <= 0.6 + 1e-4).all()
    assert weights.sum() == pytest.approx(1.0, abs=1e-4)


def test_minimum_variance_weights_respects_sector_cap():
    returns = pd.DataFrame({
        "A": [0.04, -0.02, 0.04, -0.02],  # low variance, naturally strongly preferred
        "B": [0.14, 0.02, 0.14, 0.02],  # perfectly correlated with A, higher variance
        "C": [0.5, -0.5, 0.5, -0.5],  # uncorrelated with A/B, but far higher variance -> naturally avoided
    })
    sectors = pd.Series(["X", "X", "Y"], index=returns.columns)
    # max_sector_weight applies to every distinct sector uniformly (both X and Y here), so it
    # must stay >= 0.5 for X+Y to still be able to reach 1.0 total; 0.6 is tight enough to bind
    # (the optimizer naturally wants ~100% in X) while staying feasible.

    capped = minimum_variance_weights(returns, sector_by_symbol=sectors, max_sector_weight=0.6)

    # Without the cap, the optimizer would put ~100% into sector X (A); the cap forces exactly
    # 0.6 there and pushes the rest into the otherwise-clearly-worse C instead.
    assert capped[["A", "B"]].sum() == pytest.approx(0.6, abs=1e-3)
    assert capped.sum() == pytest.approx(1.0, abs=1e-4)


def test_minimum_variance_weights_too_few_assets_is_empty():
    returns = pd.DataFrame({"A": [0.01, 0.02, -0.01, 0.03]})
    assert minimum_variance_weights(returns).empty


def test_risk_parity_weights_two_asset_matches_inverse_volatility_closed_form():
    # For exactly 2 assets, equal risk contribution reduces to inverse-volatility weighting
    # regardless of correlation (the cross/covariance term cancels algebraically).
    returns = _two_asset_returns_fixture()
    std_a, std_b = returns["A"].std(), returns["B"].std()
    w_a_expected = std_b / (std_a + std_b)

    weights = risk_parity_weights(returns)

    assert weights["A"] == pytest.approx(w_a_expected, abs=1e-3)
    assert weights["B"] == pytest.approx(1 - w_a_expected, abs=1e-3)


def test_risk_parity_weights_respects_max_weight_cap():
    returns = _two_asset_returns_fixture()  # unconstrained optimum is ~60%/40%
    # For 2 assets, _portfolio_optimization_constraints auto-raises any cap below 1/n=0.5 to
    # 0.5 (otherwise the budget constraint sum(w)==1 could never be met) — so the cap has to
    # sit strictly between 0.5 and the natural 0.6 optimum to actually test binding behavior.

    weights = risk_parity_weights(returns, max_weight=0.55)

    assert weights["A"] == pytest.approx(0.55, abs=1e-3)
    assert weights.sum() == pytest.approx(1.0, abs=1e-4)


def test_risk_parity_weights_too_few_assets_is_empty():
    returns = pd.DataFrame({"A": [0.01, 0.02, -0.01, 0.03]})
    assert risk_parity_weights(returns).empty


# --- efficient_frontier_from_returns: caps, shrinkage, infeasibility -----------------------


def test_efficient_frontier_from_returns_respects_max_weight_cap():
    returns = pd.DataFrame({
        "A": [0.04, -0.02, 0.04, -0.02],
        "B": [0.14, 0.02, 0.14, 0.02],
        "C": [0.01, 0.01, -0.01, -0.01],
    })

    frontier = efficient_frontier_from_returns(returns, num_points=10, max_weight=0.5)

    assert not frontier.empty
    for symbol in ["A", "B", "C"]:
        assert (frontier[symbol] <= 0.5 + 1e-4).all()


def test_efficient_frontier_from_returns_shrinkage_changes_min_variance_point():
    returns = pd.DataFrame({
        "A": [0.04, -0.02, 0.04, -0.02],
        "B": [0.14, 0.02, 0.14, 0.02],
    })

    unshrunk = efficient_frontier_from_returns(returns, num_points=5, shrinkage=0.0)
    shrunk = efficient_frontier_from_returns(returns, num_points=5, shrinkage=0.9)

    assert not unshrunk.empty and not shrunk.empty
    unshrunk_min_var = unshrunk.sort_values("Volatility (%)").iloc[0]
    shrunk_min_var = shrunk.sort_values("Volatility (%)").iloc[0]
    # A and B are perfectly correlated; heavily shrinking that correlation toward 0 changes
    # what the minimum-variance point actually is.
    assert shrunk_min_var["Volatility (%)"] != pytest.approx(unshrunk_min_var["Volatility (%)"], abs=0.01)


def test_efficient_frontier_from_returns_infeasible_sector_caps_returns_empty():
    returns = pd.DataFrame({
        "A": [0.04, -0.02, 0.04, -0.02],
        "B": [0.14, 0.02, 0.14, 0.02],
        "C": [0.01, 0.01, -0.01, -0.01],
    })
    sectors = pd.Series(["X", "X", "Y"], index=returns.columns)
    # Both sectors capped at 0.1 -> at most 0.2 total weight achievable, can never sum to 1.
    frontier = efficient_frontier_from_returns(returns, sector_by_symbol=sectors, max_sector_weight=0.1)
    assert frontier.empty


# --- scalar_metric_passes ---------------------------------------------------------

def test_scalar_metric_passes_higher_direction():
    values = pd.Series([20.0, 10.0, float("nan")])

    result = scalar_metric_passes(values, threshold=15.0, direction="higher")

    assert result.iloc[0] is True
    assert result.iloc[1] is False
    assert pd.isna(result.iloc[2])


def test_scalar_metric_passes_lower_direction():
    values = pd.Series([0.5, 1.5])

    result = scalar_metric_passes(values, threshold=1.0, direction="lower")

    assert result.iloc[0] is True
    assert result.iloc[1] is False


def test_scalar_metric_passes_per_company_series_threshold():
    # Each company compared against its own threshold, not one shared value.
    values = pd.Series([20.0, 20.0], index=["A", "B"])
    thresholds = pd.Series([15.0, 25.0], index=["A", "B"])

    result = scalar_metric_passes(values, threshold=thresholds, direction="higher")

    assert result.loc["A"] is True   # 20 > 15
    assert result.loc["B"] is False  # 20 > 25 is False


# --- vijay_malik_passes -------------------------------------------------------------

def _vm_universe(**overrides) -> pd.DataFrame:
    row = {
        "Symbol": ["AAA"],
        "Rev 10Y CAGR (%)": [20.0],
        "Net 10Y CAGR (%)": [40.0],
        "DebtEquity Latest (%)": [40.0],
        "CFO Latest (Cr)": [50.0],
        "Market Cap (Cr)": [1000.0],
    }
    row.update({k: [v] for k, v in overrides.items()})
    return pd.DataFrame(row)


def test_vijay_malik_passes_all_clear_default_thresholds():
    universe = _vm_universe()

    per_check, combined = vijay_malik_passes(universe, {})

    assert combined.iloc[0] is True
    assert all(series.iloc[0] is True for series in per_check.values())


def test_vijay_malik_passes_one_failure_dominates():
    universe = _vm_universe(**{"DebtEquity Latest (%)": 150.0})

    per_check, combined = vijay_malik_passes(universe, {})

    assert per_check["debt_equity"].iloc[0] is False
    assert combined.iloc[0] is False


def test_vijay_malik_passes_missing_value_is_na_unless_another_check_fails():
    universe = _vm_universe(**{"CFO Latest (Cr)": float("nan")})

    per_check, combined = vijay_malik_passes(universe, {})

    assert pd.isna(per_check["cfo"].iloc[0])
    assert pd.isna(combined.iloc[0])


# --- vijay_malik_pro_passes -----------------------------------------------------------

def _vmp_universe(**overrides) -> pd.DataFrame:
    row = {
        "Symbol": ["AAA"],
        "Rev 10Y CAGR (%)": [20.0],
        "Net 10Y CAGR (%)": [40.0],
        "DebtEquity Latest (%)": [40.0],
        "Market Cap (Cr)": [1000.0],
        "TaxPayoutRatio Latest (%)": [27.0],
        "InterestCoverage Latest (x)": [5.0],
        "CurrentRatio Latest (x)": [1.5],
    }
    npm_values = overrides.pop("NPM", [30.0] * 10)
    cfo_values = overrides.pop("CFO", [100.0] * 10)
    for y in range(1, 11):
        row[f"NPM Y{y} (%)"] = [npm_values[y - 1]]
        row[f"CFO Y{y} (Cr)"] = [cfo_values[y - 1]]
    row.update({k: [v] for k, v in overrides.items()})
    return pd.DataFrame(row)


def test_vijay_malik_pro_passes_all_clear_scores_nine():
    universe = _vmp_universe()

    per_check = vijay_malik_pro_passes(universe, {})

    assert all(series.iloc[0] is True for series in per_check.values())
    assert moat_score(per_check).iloc[0] == 9


def test_vijay_malik_pro_passes_scalar_failure():
    universe = _vmp_universe(**{"Market Cap (Cr)": 10.0})

    per_check = vijay_malik_pro_passes(universe, {})

    assert per_check["market_cap"].iloc[0] is False
    assert moat_score(per_check).iloc[0] == 8


def test_vijay_malik_pro_passes_consistency_failure_one_bad_year():
    universe = _vmp_universe(NPM=[30.0, 30.0, 30.0, 2.0, 30.0, 30.0, 30.0, 30.0, 30.0, 30.0])

    per_check = vijay_malik_pro_passes(universe, {})

    assert per_check["npm"].iloc[0] is False
    assert moat_score(per_check).iloc[0] == 8


def test_vijay_malik_pro_passes_tax_payout_range_fails_below_and_above():
    per_check_low = vijay_malik_pro_passes(_vmp_universe(**{"TaxPayoutRatio Latest (%)": 5.0}), {})
    assert per_check_low["tax_payout"].iloc[0] is False

    per_check_high = vijay_malik_pro_passes(_vmp_universe(**{"TaxPayoutRatio Latest (%)": 60.0}), {})
    assert per_check_high["tax_payout"].iloc[0] is False


def test_vijay_malik_pro_passes_custom_thresholds():
    universe = _vmp_universe()

    per_check = vijay_malik_pro_passes(universe, {"market_cap": 5000.0, "tax_payout_min": 30.0})

    assert per_check["market_cap"].iloc[0] is False  # 1000 < 5000
    assert per_check["tax_payout"].iloc[0] is False  # 27 < 30


# --- net_net_passes -----------------------------------------------------------------

def test_net_net_passes_mcap_below_ncav():
    universe = pd.DataFrame({"Market Cap (Cr)": [100.0], "NCAV Latest (Cr)": [200.0]})
    assert net_net_passes(universe, "NCAV Latest (Cr)").iloc[0] is True


def test_net_net_passes_mcap_above_ncav():
    universe = pd.DataFrame({"Market Cap (Cr)": [300.0], "NCAV Latest (Cr)": [200.0]})
    assert net_net_passes(universe, "NCAV Latest (Cr)").iloc[0] is False


def test_net_net_passes_negative_ncav_always_fails():
    # Market Cap is always positive for a listed company, so it can never be
    # below a negative NCAV — no separate "NCAV > 0" gate is needed.
    universe = pd.DataFrame({"Market Cap (Cr)": [50.0], "NCAV Latest (Cr)": [-20.0]})
    assert net_net_passes(universe, "NCAV Latest (Cr)").iloc[0] is False


def test_net_net_passes_missing_value_is_na():
    universe = pd.DataFrame({"Market Cap (Cr)": [float("nan")], "NCAV Latest (Cr)": [200.0]})
    assert pd.isna(net_net_passes(universe, "NCAV Latest (Cr)").iloc[0])


def test_net_net_passes_uses_the_given_ncav_column():
    # Same Market Cap, different results depending on which NCAV basis is used.
    universe = pd.DataFrame({
        "Market Cap (Cr)": [150.0],
        "NCAV Latest (Cr)": [200.0],
        "NCAVCashInvRec Latest (Cr)": [100.0],
    })
    assert net_net_passes(universe, "NCAV Latest (Cr)").iloc[0] is True
    assert net_net_passes(universe, "NCAVCashInvRec Latest (Cr)").iloc[0] is False


# --- weighted_average_by_year -------------------------------------------------------

def test_weighted_average_by_year_decay_weighting():
    universe = pd.DataFrame({"CFO Y1 (Cr)": [30.0], "CFO Y2 (Cr)": [20.0], "CFO Y3 (Cr)": [10.0]})

    result = weighted_average_by_year(universe, "CFO", "Cr", decay=0.5, years=3)

    # weights 1, 0.5, 0.25 (sum 1.75) -> (30*1 + 20*0.5 + 10*0.25) / 1.75
    assert result.iloc[0] == pytest.approx((30 + 10 + 2.5) / 1.75)


def test_weighted_average_by_year_missing_year_is_nan():
    universe = pd.DataFrame({"CFO Y1 (Cr)": [30.0], "CFO Y2 (Cr)": [float("nan")], "CFO Y3 (Cr)": [10.0]})
    result = weighted_average_by_year(universe, "CFO", "Cr", decay=0.5, years=3)
    assert pd.isna(result.iloc[0])


# --- aggregate_universe_by_year / bottom_up_aggregate_table / bottom_up_borr_vs_nb --

def test_aggregate_universe_by_year_sums_skipna_per_year():
    # Company 3 has no Y1 value, company 2 has no Y2 value -> each year's sum
    # only includes whoever reports that year, not zeroed or excluded overall.
    universe = pd.DataFrame({
        "Rev Y1 (Cr)": [100.0, 50.0, float("nan")],
        "Rev Y2 (Cr)": [90.0, float("nan"), 20.0],
    })
    result = aggregate_universe_by_year(universe, "Rev", "Cr", years=2)
    assert result["Y1"] == pytest.approx(150.0)
    assert result["Y2"] == pytest.approx(110.0)


def test_annual_period_labels_reads_real_fy_from_is_sheet():
    sheets = {"IS": pd.DataFrame({
        "Symbol": ["AAA"], "Rev-26": [100.0], "Rev-25": [90.0], "Rev-24": [80.0],
    })}
    assert annual_period_labels(sheets, years=3) == ["FY26", "FY25", "FY24"]
    # Asking for more years than the sheet has just returns what exists.
    assert annual_period_labels(sheets, years=10) == ["FY26", "FY25", "FY24"]


def test_bottom_up_aggregate_table_derives_margins_from_aggregate_totals():
    # Two companies with very different individual margins (40% and 10% OPM).
    universe = pd.DataFrame({
        "Rev Y1 (Cr)": [100.0, 50.0], "Exp Y1 (Cr)": [60.0, 45.0], "OP Y1 (Cr)": [40.0, 5.0],
        "Int Y1 (Cr)": [0.0, 0.0], "Dep Y1 (Cr)": [0.0, 0.0],
        "PBT Y1 (Cr)": [40.0, 5.0], "Net Y1 (Cr)": [30.0, 4.0], "Capex Y1 (Cr)": [10.0, 5.0],
    })
    result = bottom_up_aggregate_table(universe, period_labels=["FY24"], years=1)
    assert list(result.index) == ["FY24"]
    assert result.loc["FY24", "Rev"] == pytest.approx(150.0)
    assert result.loc["FY24", "OP"] == pytest.approx(45.0)
    # sum(OP)=45, sum(Rev)=150 -> aggregate OPM = 30%, NOT the simple average
    # of each company's own OPM (40% and 10% -> average 25%).
    assert result.loc["FY24", "OPM"] == pytest.approx(30.0)
    assert result.loc["FY24", "NPM"] == pytest.approx(34.0 / 150.0 * 100.0)
    # sum(Capex)=15, sum(Rev)=150 -> aggregate CapexIntensity = 10%.
    assert result.loc["FY24", "Capex"] == pytest.approx(15.0)
    assert result.loc["FY24", "CapexIntensity"] == pytest.approx(10.0)
    assert "OI" not in result.columns


def test_bottom_up_aggregate_table_is_chronological_with_partial_history():
    # Company B only reports Y1 (its Y2 columns are simply absent from the
    # cache, same as a real company with less than a full 10Y history) -> it
    # should still contribute to Y1's sum without breaking Y2's.
    universe = pd.DataFrame({
        "Rev Y1 (Cr)": [100.0, 20.0], "Rev Y2 (Cr)": [80.0, float("nan")],
        "Exp Y1 (Cr)": [60.0, 12.0], "Exp Y2 (Cr)": [50.0, float("nan")],
        "OP Y1 (Cr)": [40.0, 8.0], "OP Y2 (Cr)": [30.0, float("nan")],
        "Int Y1 (Cr)": [0.0, 0.0], "Int Y2 (Cr)": [0.0, float("nan")],
        "Dep Y1 (Cr)": [0.0, 0.0], "Dep Y2 (Cr)": [0.0, float("nan")],
        "PBT Y1 (Cr)": [40.0, 8.0], "PBT Y2 (Cr)": [30.0, float("nan")],
        "Net Y1 (Cr)": [30.0, 6.0], "Net Y2 (Cr)": [20.0, float("nan")],
        "Capex Y1 (Cr)": [10.0, 4.0], "Capex Y2 (Cr)": [8.0, float("nan")],
    })
    result = bottom_up_aggregate_table(universe, period_labels=["FY25", "FY24"], years=2)
    assert list(result.index) == ["FY24", "FY25"]
    assert result.loc["FY24", "Rev"] == pytest.approx(80.0)
    assert result.loc["FY25", "Rev"] == pytest.approx(120.0)
    assert result.loc["FY24", "Capex"] == pytest.approx(8.0)
    assert result.loc["FY25", "Capex"] == pytest.approx(14.0)


def test_bottom_up_borr_vs_nb_matches_hand_computed_sums():
    universe = pd.DataFrame({"Borr Y1 (Cr)": [100.0, 50.0], "NB Y1 (Cr)": [20.0, 5.0]})
    result = bottom_up_borr_vs_nb(universe, period_labels=["FY24"], years=1)
    assert list(result.index) == ["FY24"]
    assert result.loc["FY24", "Borr"] == pytest.approx(150.0)
    assert result.loc["FY24", "NB"] == pytest.approx(25.0)


# --- vantage_metrics ----------------------------------------------------------------

def _vantage_universe(cfo: float, interest: float, cash: float, market_cap: float) -> pd.DataFrame:
    row = {"Cash Latest (Cr)": [cash], "Market Cap (Cr)": [market_cap]}
    for y in range(1, 11):
        row[f"CFO Y{y} (Cr)"] = [cfo]
        row[f"Int Y{y} (Cr)"] = [interest]
    return pd.DataFrame(row)


def test_vantage_metrics_matches_hand_computed_values():
    universe = _vantage_universe(cfo=500.0, interest=50.0, cash=200.0, market_cap=1000.0)

    result = vantage_metrics(universe, decay=0.85, rate=0.10)

    assert result.loc[0, "WA CFO (Cr)"] == 500.0
    assert result.loc[0, "WA Interest (Cr)"] == 50.0
    assert result.loc[0, "Cashflow (Cr)"] == 450.0
    assert result.loc[0, "Interest Serviceable (Cr)"] == 150.0
    assert result.loc[0, "Loan (Cr)"] == 1500.0
    assert result.loc[0, "Total Value (Cr)"] == 1700.0
    assert result.loc[0, "Multiple"] == pytest.approx(round(1000 / 1700, 2))


def test_vantage_metrics_negative_total_value_gives_negative_multiple():
    # Interest exceeds CFO -> Cashflow/InterestServiceable/Loan all negative;
    # Loan swamps Cash -> Total Value negative -> Multiple negative (not masked).
    universe = _vantage_universe(cfo=10.0, interest=100.0, cash=50.0, market_cap=1000.0)

    result = vantage_metrics(universe, decay=0.85, rate=0.10)

    assert result.loc[0, "Cashflow (Cr)"] == -90.0
    assert result.loc[0, "Total Value (Cr)"] == pytest.approx(-250.0)
    assert result.loc[0, "Multiple"] == pytest.approx(-4.0)
    assert scalar_metric_passes(result["Multiple"], 0.0, "higher").iloc[0] is False


# --- company_vantage_metrics ---------------------------------------------------------

def test_company_vantage_metrics_matches_hand_computed_values():
    years = [str(y) for y in range(26, 16, -1)]
    is_table = make_table({"Int": [50.0] * 10}, columns=years)
    bs_table = make_table({"CFO": [500.0] * 10, "Cash": [200.0] * 10, "NOS": [10_000_000.0] * 10}, columns=years)

    result = company_vantage_metrics(is_table, bs_table, price=850.0, decay=0.85, rate=0.10)

    assert result["wa_cfo"] == 500.0
    assert result["wa_interest"] == 50.0
    assert result["cashflow"] == 450.0
    assert result["interest_serviceable"] == 150.0
    assert result["loan"] == 1500.0
    assert result["cash"] == 200.0
    assert result["total_value"] == 1700.0
    assert result["value_per_share"] == pytest.approx(1700.0)  # 1 crore shares -> Cr value == per-share value
    assert result["multiple"] == pytest.approx(0.5)  # 850/1700


def test_company_vantage_metrics_interim_bs_column_used_for_balances_not_flows():
    # An interim half-year column ("27H1") is pasted in ahead of the full FY27
    # close, same shape as test_company_vantage_metrics_matches_hand_computed_values
    # but with one extra BS-only column at the front. Cash/NOS (point-in-time)
    # should pick it up immediately; CFO (a flow) must be skipped in favor of
    # the last complete annual column, so WA CFO/Cashflow/Loan are unaffected —
    # and, just as important, Int stays paired with the *same* fiscal year's
    # CFO instead of silently shifting by one year.
    years = [str(y) for y in range(26, 16, -1)]
    is_table = make_table({"Int": [50.0] * 10}, columns=years)
    bs_table = make_table(
        {"CFO": [999.0, 500.0, 500.0, 500.0, 500.0, 500.0, 500.0, 500.0, 500.0, 500.0, 500.0],
         "Cash": [777.0, 200.0, 200.0, 200.0, 200.0, 200.0, 200.0, 200.0, 200.0, 200.0, 200.0],
         "NOS": [10_000_000.0] * 11},
        columns=["27H1"] + years,
    )

    result = company_vantage_metrics(is_table, bs_table, price=850.0, decay=0.85, rate=0.10)

    assert result["cash"] == 777.0  # point-in-time: picked up immediately
    assert result["wa_cfo"] == 500.0  # flow: interim column skipped, stays aligned with Int
    assert result["wa_interest"] == 50.0
    assert result["cashflow"] == 450.0
    assert result["loan"] == 1500.0
    assert result["total_value"] == 2277.0  # 1500 loan + 777 cash
    assert result["multiple"] == pytest.approx(850.0 / 2277.0)


# --- magic_formula_ranking -----------------------------------------------------------

def _magic_formula_universe(companies: dict) -> pd.DataFrame:
    """companies: {Symbol: {"market_cap", "ebit", optional "borr", "cash", "nb", "wc",
    "sector", "ttm" (False -> annual EBIT only), "oi", "pbit"}}."""
    rows = []
    for symbol, c in companies.items():
        ttm = c.get("ttm", True)
        rows.append({
            "Symbol": symbol,
            "Industry": "Ind X",
            "Sector": c.get("sector", "Sector X"),
            "Market Cap (Cr)": c["market_cap"],
            "OpEBIT TTM (Cr)": c["ebit"] if ttm else float("nan"),
            "OpEBIT Latest (Cr)": c["ebit"],
            "OpEBIT Basis": "TTM" if ttm else "Annual FY26",
            "Borr Latest (Cr)": c.get("borr", 0.0),
            "Cash Latest (Cr)": c.get("cash", 0.0),
            "NB Latest (Cr)": c.get("nb", 100.0),
            "WC Latest (Cr)": c.get("wc", 0.0),
            "Invest Latest (Cr)": 0.0,
            "PBIT Latest (Cr)": c.get("pbit", c["ebit"]),
            "OI Y1 (Cr)": c.get("oi", 0.0),
        })
    return pd.DataFrame(rows)


def test_magic_formula_ranking_matches_hand_computed_ranks():
    universe = _magic_formula_universe({
        # EV = Market Cap + Borr - Cash; ROC = EBIT / (NB + WC).
        "A": {"market_cap": 1000.0, "ebit": 200.0, "nb": 400.0},                  # EY 20%, ROC 50%
        "B": {"market_cap": 2000.0, "ebit": 200.0, "nb": 500.0},                  # EY 10%, ROC 40%
        "C": {"market_cap": 500.0, "ebit": 150.0, "borr": 500.0, "nb": 500.0},    # EY 15%, ROC 30%
    })

    result = magic_formula_ranking(universe, "plain", min_market_cap=0.0)
    by_symbol = result.set_index("Symbol")

    assert by_symbol.loc["A", "Earnings Yield (%)"] == 20.0
    assert by_symbol.loc["B", "Earnings Yield (%)"] == 10.0
    assert by_symbol.loc["C", "Earnings Yield (%)"] == 15.0
    assert by_symbol.loc["A", "ROC (%)"] == 50.0

    # EY ranks (desc): A=1, C=2, B=3. ROC ranks (desc): A=1, B=2, C=3.
    assert by_symbol.loc["A", "Total Rank"] == 2.0
    assert by_symbol.loc["B", "Total Rank"] == 5.0
    assert by_symbol.loc["C", "Total Rank"] == 5.0
    assert by_symbol.loc["A", "Magic Rank"] == 1.0
    assert by_symbol.loc["B", "Magic Rank"] == 2.0  # tied with C, method="min"
    assert by_symbol.loc["C", "Magic Rank"] == 2.0


def test_magic_formula_ranking_market_cap_floor_excludes_company():
    universe = _magic_formula_universe({
        "BIG": {"market_cap": 1000.0, "ebit": 100.0},
        "TINY": {"market_cap": 50.0, "ebit": 10.0},
    })
    result = magic_formula_ranking(universe, "plain", min_market_cap=100.0)
    assert list(result["Symbol"]) == ["BIG"]
    assert result.set_index("Symbol").loc["BIG", "Magic Rank"] == 1.0
    # Below the floor isn't an "exclusion": it's simply not a candidate.
    assert magic_formula_excluded(universe, "plain", 100.0).empty


def test_magic_formula_ranking_missing_capital_excludes_company_only():
    universe = _magic_formula_universe({
        "OK": {"market_cap": 1000.0, "ebit": 100.0},
        "NODATA": {"market_cap": 1000.0, "ebit": 100.0, "nb": float("nan")},
    })
    result = magic_formula_ranking(universe, "plain", min_market_cap=0.0)
    assert list(result["Symbol"]) == ["OK"]
    excluded = magic_formula_excluded(universe, "plain", 0.0).set_index("Symbol")
    assert excluded.loc["NODATA", "Exclusion"] == "Missing data"


def test_magic_formula_ev_uses_debt_minus_cash_not_operating_liabilities():
    # Borr 100, OL 500 (only inside WC, never in EV), Cash 300, Market Cap 1,000 -> EV 800.
    universe = _magic_formula_universe({"X": {"market_cap": 1000.0, "ebit": 80.0, "borr": 100.0, "cash": 300.0}})
    universe["TotalLiabExEquity Latest (Cr)"] = 600.0  # Borr + OL: no longer read
    inputs = magic_formula_inputs(universe, "plain").iloc[0]
    assert inputs["EV (Cr)"] == 800.0
    assert inputs["Earnings Yield (%)"] == 10.0


def test_magic_formula_ex_cash_capital_and_negative_capital_is_excluded():
    universe = _magic_formula_universe({
        "X": {"market_cap": 1000.0, "ebit": 100.0, "nb": 300.0, "wc": 100.0, "cash": 200.0},
        "NEG": {"market_cap": 1000.0, "ebit": 100.0, "nb": 50.0, "wc": -100.0},
    })
    plain = magic_formula_inputs(universe, "plain").set_index(universe["Symbol"])
    ex_cash = magic_formula_inputs(universe, "ex_cash").set_index(universe["Symbol"])
    assert plain.loc["X", "ROC (%)"] == 25.0      # 100 / 400
    assert ex_cash.loc["X", "ROC (%)"] == 50.0    # 100 / (400 - 200)
    assert np.isnan(plain.loc["NEG", "ROC (%)"])  # no ROC for capital <= 0
    assert plain.loc["NEG", "Exclusion"] == "Capital ≤ 0 (ROC not meaningful)"
    assert plain.loc["NEG", "Flag"] == ""


# --- Magic Formula ROC ranking (SPEC - Magic Formula ROC ranking.md) ------------------

def test_magic_formula_roc_is_ranked_uncapped():
    # Same EY (same EBIT, same EV); raw ROC 300% vs 250% used to tie at the 200% cap.
    universe = _magic_formula_universe({
        "HIGH": {"market_cap": 1000.0, "ebit": 150.0, "nb": 50.0},  # ROC 300%
        "MID": {"market_cap": 1000.0, "ebit": 150.0, "nb": 60.0},   # ROC 250%
    })
    ranked = magic_formula_ranking(universe, "plain", 0.0).set_index("Symbol")
    assert ranked.loc["HIGH", "ROC (%)"] == 300.0
    assert ranked.loc["MID", "ROC (%)"] == 250.0
    assert ranked.loc["HIGH", "ROC Rank"] == 1.0
    assert ranked.loc["MID", "ROC Rank"] == 2.0


def test_magic_formula_capital_zero_or_negative_is_excluded_without_moving_ranks():
    base = {
        "A": {"market_cap": 1000.0, "ebit": 200.0, "nb": 400.0},
        "B": {"market_cap": 2000.0, "ebit": 200.0, "nb": 500.0},
        "C": {"market_cap": 500.0, "ebit": 150.0, "borr": 500.0, "nb": 500.0},
    }
    extra = {
        "ZERO": {"market_cap": 1000.0, "ebit": 100.0, "nb": 100.0, "wc": -100.0},
        "NEG": {"market_cap": 1000.0, "ebit": 100.0, "nb": 50.0, "wc": -100.0},
    }
    alone = magic_formula_ranking(_magic_formula_universe(base), "plain", 0.0).set_index("Symbol")
    universe = _magic_formula_universe({**base, **extra})
    ranked = magic_formula_ranking(universe, "plain", 0.0).set_index("Symbol")
    assert set(ranked.index) == {"A", "B", "C"}
    for column in ["EY Rank", "ROC Rank", "Magic Rank"]:
        assert ranked[column].to_dict() == alone[column].to_dict()
    reasons = magic_formula_excluded(universe, "plain", 0.0).set_index("Symbol")["Exclusion"]
    assert reasons["ZERO"] == reasons["NEG"] == "Capital ≤ 0 (ROC not meaningful)"


def test_magic_formula_capital_positive_plain_but_not_ex_cash():
    universe = _magic_formula_universe({
        "OK": {"market_cap": 1000.0, "ebit": 100.0, "nb": 400.0},
        "CASHY": {"market_cap": 1000.0, "ebit": 100.0, "nb": 100.0, "wc": 100.0, "cash": 300.0},
    })
    assert "CASHY" in set(magic_formula_ranking(universe, "plain", 0.0)["Symbol"])
    assert "CASHY" not in set(magic_formula_ranking(universe, "ex_cash", 0.0)["Symbol"])
    reasons = magic_formula_excluded(universe, "ex_cash", 0.0).set_index("Symbol")["Exclusion"]
    assert reasons["CASHY"] == "Capital ≤ 0 (ROC not meaningful)"
    row = universe.set_index("Symbol").loc["CASHY"]
    row["Symbol"] = "CASHY"
    detail = magic_formula_exclusion_detail(row, "ex_cash", 0.0)
    assert detail == (
        "excluded: capital (Net Block + Working Capital − Cash) is ₹-100 Cr, not positive, "
        "so return on capital isn't meaningful"
    )


def test_magic_formula_very_small_capital_base_flag():
    universe = _magic_formula_universe({
        "TINY": {"market_cap": 1000.0, "ebit": 100.0, "nb": 40.0},   # ROC 250%
        "SMALL": {"market_cap": 1000.0, "ebit": 150.0, "nb": 100.0}, # ROC 150%
    })
    ranked = magic_formula_ranking(universe, "plain", 0.0).set_index("Symbol")
    assert ranked.loc["TINY", "Flag"] == "Very small capital base (ROC 250%)"
    assert ranked.loc["SMALL", "Flag"] == ""


def test_magic_formula_exclusions_by_sector_ev_and_ebit_dont_move_other_ranks():
    base = {
        "A": {"market_cap": 1000.0, "ebit": 200.0, "nb": 400.0},
        "B": {"market_cap": 2000.0, "ebit": 200.0, "nb": 500.0},
    }
    extra = {
        "BANK": {"market_cap": 1000.0, "ebit": 900.0, "sector": "Financial Services"},
        "POWERCO": {"market_cap": 1000.0, "ebit": 900.0, "sector": "Power"},
        "CASHBOX": {"market_cap": 1000.0, "ebit": 900.0, "cash": 1500.0},
        "LOSS": {"market_cap": 1000.0, "ebit": -50.0},
    }
    alone = magic_formula_ranking(_magic_formula_universe(base), "plain", 0.0).set_index("Symbol")
    universe = _magic_formula_universe({**base, **extra})
    ranked = magic_formula_ranking(universe, "plain", 0.0).set_index("Symbol")
    assert set(ranked.index) == {"A", "B"}
    assert ranked["Magic Rank"].to_dict() == alone["Magic Rank"].to_dict()
    reasons = magic_formula_excluded(universe, "plain", 0.0).set_index("Symbol")["Exclusion"]
    assert reasons["BANK"] == reasons["POWERCO"] == "Financial, power or utility sector"
    assert reasons["CASHBOX"] == "Net cash exceeds market cap"
    assert reasons["LOSS"] == "EBIT ≤ 0"


def test_magic_formula_one_off_other_income_doesnt_change_rank_but_is_flagged():
    universe = _magic_formula_universe({
        "CLEAN": {"market_cap": 1000.0, "ebit": 100.0, "pbit": 110.0, "oi": 10.0},
        "ONEOFF": {"market_cap": 1000.0, "ebit": 100.0, "pbit": 1100.0, "oi": 1000.0},  # OI = 10x EBIT
    })
    ranked = magic_formula_ranking(universe, "plain", 0.0).set_index("Symbol")
    assert ranked.loc["CLEAN", "Earnings Yield (%)"] == ranked.loc["ONEOFF", "Earnings Yield (%)"]
    assert ranked.loc["CLEAN", "ROC (%)"] == ranked.loc["ONEOFF", "ROC (%)"]
    assert "OI > 50% of PBIT" in ranked.loc["ONEOFF", "Flag"]
    assert ranked.loc["CLEAN", "Flag"] == ""
    assert ranked.loc["ONEOFF", "OI share (%)"] == pytest.approx(90.9, abs=0.1)


def test_magic_formula_annual_fallback_is_flagged():
    universe = _magic_formula_universe({"OLD": {"market_cap": 1000.0, "ebit": 100.0, "ttm": False}})
    row = magic_formula_ranking(universe, "plain", 0.0).iloc[0]
    assert row["EBIT Basis"] == "Annual FY26"
    assert row["EBIT Used (Cr)"] == 100.0
    assert "Annual EBIT (no TTM)" in row["Flag"]


def test_op_ebit_row_and_ttm_with_leading_empty_quarter_and_fallback():
    quarterly = make_table(
        {"Rev": [np.nan, 100.0, 100.0, 100.0, 100.0, 100.0], "Exp": [np.nan, 70.0, 70.0, 70.0, 70.0, 70.0],
         "OI": [np.nan, 50.0, 0.0, 0.0, 0.0, 0.0], "Int": [np.nan, 1.0, 1.0, 1.0, 1.0, 1.0],
         "Dep": [np.nan, 10.0, 10.0, 10.0, 10.0, 10.0], "Net": [np.nan, 15.0, 15.0, 15.0, 15.0, 15.0]},
        columns=["Q227", "Q127", "Q426", "Q326", "Q226", "Q126"],
    )
    quarterly = add_derived_metrics(quarterly, {})
    assert quarterly.loc["OpEBIT", "Q127"] == 20.0     # OP 30 - Dep 10
    assert quarterly.loc["PBIT", "Q127"] == 70.0       # unchanged: OP + OI - Dep
    assert op_ebit_ttm(quarterly) == 80.0              # Q227 empty -> Q127..Q226
    assert np.isnan(op_ebit_ttm(quarterly.iloc[:, :4]))  # empty + only 3 quarters left -> annual fallback
    zero_filled = quarterly.copy()
    zero_filled.loc[["Rev", "Exp", "OI", "Dep", "Net"], "Q326"] = 0.0
    assert np.isnan(op_ebit_ttm(zero_filled))          # a zero-filled quarter inside the window


# --- moat_score -------------------------------------------------------------------

def test_moat_score_counts_true_only_and_treats_na_as_zero():
    index = pd.RangeIndex(3)  # PERFECT, PARTIAL, NONE
    passes_by_metric = {
        "OPM": pd.Series([True, True, False], index=index, dtype=object),
        "NPM": pd.Series([True, False, pd.NA], index=index, dtype=object),
        "ROE": pd.Series([True, pd.NA, False], index=index, dtype=object),
    }

    score = moat_score(passes_by_metric)

    assert score.tolist() == [3, 1, 0]


# --- and_tri_state ---------------------------------------------------------------

def test_and_tri_state_all_combinations():
    a = pd.Series([True, True, pd.NA, pd.NA, False], dtype=object)
    b = pd.Series([True, False, True, pd.NA, pd.NA], dtype=object)

    result = and_tri_state(a, b)

    assert result.iloc[0] is True          # True AND True -> True
    assert result.iloc[1] is False         # True AND False -> False
    assert pd.isna(result.iloc[2])         # NA AND True -> NA
    assert pd.isna(result.iloc[3])         # NA AND NA -> NA
    assert result.iloc[4] is False         # False AND NA -> False (False dominates)


# --- failure_detail --------------------------------------------------------------

def test_failure_detail_all_years_lists_failing_years():
    values = pd.Series([25.0, 25.0, 10.0, 25.0, 25.0, 25.0, 8.0, 25.0, 25.0, 25.0])

    result = failure_detail(values, threshold=20.0, direction="higher", consistency="all_years")

    assert result == "fails in 2/10 year(s): Y3 (10.00%), Y7 (8.00%)"


def test_failure_detail_median():
    values = pd.Series([10.0, 20.0, 30.0])

    result = failure_detail(values, threshold=25.0, direction="higher", consistency="median")

    assert result == "median 20.00% vs threshold 25.00%"


# --- evaluate_screens_for_company --------------------------------------------------

# Constant-per-year values comfortably on the "passing" side of every screen's default
# threshold, so a company built from these alone passes everything; tests override just
# the row(s) they care about.
_COMFORTABLE_PASS_VALUES = {
    "OPM": 50.0, "NPM": 30.0, "LowDebt": 5.0, "LowCapex": 3.0, "CapexNI": 10.0,
    "LiabEquity": 40.0, "ROE": 25.0, "ROCE": 30.0, "ROCEExCash": 35.0, "RevGrowth": 20.0,
}


def make_universe_df(companies: list[dict]) -> pd.DataFrame:
    """Build a synthetic universe-cache-shaped DataFrame. Each company dict needs
    "Symbol"/"Industry", optionally "ssgr_pct"/"rev_cagr"/"ssgr_passes"/
    "net_cagr"/"debt_equity"/"cfo"/"market_cap"/"ncav"/"ncav_cash_inv_rec"/
    "cash_latest"/"vantage_cfo"/"vantage_int" (the last two as 10-value lists)/
    "pbit"/"total_liab_ex_equity"/"magic_roc"/"magic_roc_ex_cash"/
    "tax_payout_ratio"/"interest_coverage"/"current_ratio"/"basic_industry"
    (defaults to the same value as "Industry" when omitted, so every existing
    fixture that doesn't care about the Basic Industry/Industry distinction
    keeps behaving identically), and optionally a list of 10 values for any
    key in _COMFORTABLE_PASS_VALUES to override that row (everything else
    defaults to a flat comfortable-pass value). For the Underestimated screen:
    "sector" (defaults to "Sector X" — non-financial; pass "Financial
    Services" for the financial track), "rev"/"net" (8-value lists, Y1..Y8
    (Cr); flat by default — deterministic, not tuned to pass every
    Underestimated gate, same spirit as everything else here) and the
    scalars "net_worth_y1"/"net_worth_y8"/"oi_y1"/"op_y1"/"rev_ttm"/
    "net_ttm"/"exp_ttm"/"rev_prior_ttm"/"net_prior_ttm".
    """
    records = []
    for company in companies:
        record = {
            "Symbol": company["Symbol"],
            "Industry": company["Industry"],
            "Basic Industry": company.get("basic_industry", company["Industry"]),
            # Non-financial by default — "sector" overrides to "Financial Services"
            # for a test that needs the Underestimated screen's financial track.
            "Sector": company.get("sector", "Sector X"),
            "SSGR (%)": company.get("ssgr_pct", 50.0),
            "Rev 10Y CAGR (%)": company.get("rev_cagr", 20.0),  # >15 (Vijay Malik) and <50 (SSGR default)
            "SSGR Passes": company.get("ssgr_passes", True),
            "Net 10Y CAGR (%)": company.get("net_cagr", 40.0),
            "DebtEquity Latest (%)": company.get("debt_equity", 40.0),
            "CFO Latest (Cr)": company.get("cfo", 50.0),
            "Market Cap (Cr)": company.get("market_cap", 1000.0),
            "NCAV Latest (Cr)": company.get("ncav", 2000.0),  # > Market Cap default (1000.0), so Net-Net passes
            "NCAVCashInvRec Latest (Cr)": company.get("ncav_cash_inv_rec", 2000.0),
            # Flat CFO=500/Int=50/Cash=200 -> Cashflow=450, InterestServiceable=150,
            # Loan=1500 (at the default 10% rate), TotalValue=1700 -> Multiple ~0.59
            # (comfortably inside the default 0..1 Vantage pass range vs. Market Cap 1000.0).
            "Cash Latest (Cr)": company.get("cash_latest", 200.0),
            # Magic Formula: PBIT=200, TotalLiabExEquity=300 -> EV=1300, EY~15.38%;
            # MagicROC/ExCash are just non-NaN placeholders — with only one company
            # in these fixtures it's always rank #1 as long as it's not excluded.
            "PBIT Latest (Cr)": company.get("pbit", 200.0),
            "TotalLiabExEquity Latest (Cr)": company.get("total_liab_ex_equity", 300.0),
            "MagicROC Latest (%)": company.get("magic_roc", 25.0),
            "MagicROCExCash Latest (%)": company.get("magic_roc_ex_cash", 30.0),
            # Magic Formula inputs (SPEC - Magic Formula inputs.md): operating EBIT
            # defaults to "pbit" so a fixture that varies "pbit" still varies EBIT.
            # EV = 1000 + 300 - 200 (cash) = 1100; capital = 500 + 300 = 800.
            "OpEBIT TTM (Cr)": company.get("op_ebit_ttm", company.get("pbit", 200.0)),
            "OpEBIT Latest (Cr)": company.get("op_ebit_latest", company.get("pbit", 200.0)),
            "OpEBIT Basis": company.get("op_ebit_basis", "TTM"),
            "Borr Latest (Cr)": company.get("borr_latest", 300.0),
            "NB Latest (Cr)": company.get("nb_latest", 500.0),
            "WC Latest (Cr)": company.get("wc_latest", 300.0),
            "Invest Latest (Cr)": company.get("invest_latest", 0.0),
            # Vijay Malik Pro's 3 new scalar checks: comfortably inside their default bars
            # (Tax Payout 20-35%, Interest Coverage >3x, Current Ratio >1.25x).
            "TaxPayoutRatio Latest (%)": company.get("tax_payout_ratio", 27.0),
            "InterestCoverage Latest (x)": company.get("interest_coverage", 5.0),
            "CurrentRatio Latest (x)": company.get("current_ratio", 1.5),
            # Relative Valuation (P/E): comfortably below the 20.0 thin-industry
            # fallback used by relative_valuation_passes.
            "PE": company.get("pe", 10.0),
        }
        # Market Share screen: flat Y1-Y6 revenue by default (every company in a
        # fixture with equal "rev" shares alike -> Share Delta 0.0, a definite
        # value, not NaN) — override via "rev" (a list of 8 values, Y1..Y8 — Y7/Y8
        # only matter to the Underestimated screen's 7-year gates) for a test
        # that needs a known Share Delta or a known Underestimated verdict.
        rev = company.get("rev", [1000.0] * 8)
        for y in range(1, 9):
            record[f"Rev Y{y} (Cr)"] = rev[y - 1]
        vantage_cfo = company.get("vantage_cfo", [500.0] * 10)
        vantage_int = company.get("vantage_int", [50.0] * 10)
        for y in range(1, 11):
            record[f"CFO Y{y} (Cr)"] = vantage_cfo[y - 1]
            record[f"Int Y{y} (Cr)"] = vantage_int[y - 1]
        for row, default_val in _COMFORTABLE_PASS_VALUES.items():
            values = company.get(row, [default_val] * 10)
            for y in range(1, 11):
                record[f"{row} Y{y} (%)"] = values[y - 1]
        # Underestimated screen (SPEC - Underestimated screen.md): "net" is a
        # list of 8 values, Y1..Y8 (Cr) — flat by default, same "deterministic
        # but not tuned to pass" spirit as the flat "rev" default above.
        net = company.get("net", [100.0] * 8)
        for y in range(1, 9):
            record[f"Net Y{y} (Cr)"] = net[y - 1]
        record["NetWorth Y1 (Cr)"] = company.get("net_worth_y1", 1000.0)
        record["NetWorth Y8 (Cr)"] = company.get("net_worth_y8", 1000.0)
        record["OI Y1 (Cr)"] = company.get("oi_y1", 20.0)
        record["OP Y1 (Cr)"] = company.get("op_y1", 150.0)
        record["Rev TTM (Cr)"] = company.get("rev_ttm", rev[0])
        record["Net TTM (Cr)"] = company.get("net_ttm", net[0])
        record["Exp TTM (Cr)"] = company.get("exp_ttm", rev[0] - 150.0)
        record["Rev Prior TTM (Cr)"] = company.get("rev_prior_ttm", rev[0])
        record["Net Prior TTM (Cr)"] = company.get("net_prior_ttm", net[0])
        records.append(record)
    return pd.DataFrame(records)


def _default_overrides() -> dict:
    overrides = {key: {"use_industry": True, "manual": cfg["default"]} for key, cfg in MOAT_METRIC_CONFIG.items()}
    overrides["ccp"] = {"roce": 15, "growth": 10, "years": 10}
    overrides["vijay_malik"] = {"sales_cagr": 15, "net_cagr": 30, "debt_equity": 100, "cfo": 0, "market_cap": 500}
    overrides["vijay_malik_pro"] = {
        "sales_cagr": 15, "npm": 8, "net_cagr": 30, "debt_equity": 50, "cfo": 0, "market_cap": 25,
        "tax_payout_min": 20, "tax_payout_max": 35, "interest_coverage": 3, "current_ratio": 1.25,
    }
    overrides["net_net"] = {"min_mcap": 0.0}
    overrides["vantage"] = {"decay": 0.85, "rate": 0.10, "min_threshold": 0.0, "max_threshold": 1.0}
    overrides["magic_formula"] = {"min_market_cap": 0.0}
    overrides["relative_valuation"] = {"percentile": 0.25, "min_market_cap": 0.0}
    overrides["market_share"] = {"growing_threshold": 1.0, "declining_threshold": -1.0}
    return overrides


def test_evaluate_screens_for_company_all_pass():
    # Alone in its "industry" (well below min_companies=5), so every industry
    # threshold falls back to each screen's flat default -> deterministic. The
    # two Market Share rows are one exception: alone, this company has no
    # Basic Industry peers at all, so company_market_share_summary excludes it
    # and both rows come back "not enough peer data" rather than a pass.
    # "Underestimated" is the other exception: make_universe_df's default
    # flat "rev" (Y1..Y8 all 1000.0, for Market Share's own zero-delta
    # default) gives a 7-year revenue CAGR of exactly 0%, so this company
    # fails gate 3 ("Revenue growth") deterministically.
    universe = make_universe_df([{"Symbol": "PASSER", "Industry": "Ind X"}])

    result = evaluate_screens_for_company(universe, "PASSER", _default_overrides())

    assert len(result) == 35  # SSGR + 7 moats + 4 nalanda + 2 nalanda funnel + 2 ccp + vijay malik + 9 vm pro + 2 net-net + vantage + 2 magic formula + relative valuation + 2 market share + underestimated
    is_market_share = result["Filter"].str.startswith("Market Share")
    is_underestimated = result["Filter"] == "Underestimated"
    # The Nalanda Funnel: the fixture's D/E of 40% fails D1 (default 0.30x),
    # and a definite fail outranks the missing ownership columns.
    is_funnel = result["Group"] == "Nalanda Funnel"
    assert (result.loc[is_funnel, "Passes"] == False).all()  # noqa: E712
    assert result.loc[is_funnel, "Detail"].str.contains("D/E 0.40x").all()
    is_exempt = is_market_share | is_underestimated | is_funnel
    assert (result.loc[~is_exempt, "Passes"] == True).all()  # noqa: E712
    assert (result.loc[~is_exempt, "Detail"] == "—").all()
    assert result.loc[is_market_share, "Passes"].isna().all()
    assert (result.loc[is_market_share, "Detail"] == "not enough peer data in this Basic Industry").all()
    ue_row = result.loc[is_underestimated].iloc[0]
    assert ue_row["Passes"] == False  # noqa: E712
    assert "Revenue growth" in ue_row["Detail"]


def test_evaluate_screens_for_company_reports_failing_years():
    universe = make_universe_df([
        {"Symbol": "PASSER", "Industry": "Ind X"},
        {"Symbol": "FAILER", "Industry": "Ind X",
         "OPM": [50.0, 50.0, 10.0, 50.0, 50.0, 50.0, 8.0, 50.0, 50.0, 50.0]},
    ])

    result = evaluate_screens_for_company(universe, "FAILER", _default_overrides())

    opm_row = result[result["Filter"] == "Operating Margin"].iloc[0]
    assert opm_row["Passes"] == False  # noqa: E712 (a homogeneous True/False column may be bool dtype, not object)
    assert opm_row["Detail"] == "fails in 2/10 year(s): Y3 (10.00%), Y7 (8.00%)"


def test_evaluate_screens_for_company_missing_year_is_not_enough_history():
    universe = make_universe_df([
        {"Symbol": "MISSING", "Industry": "Ind X",
         "OPM": [50.0, 50.0, 50.0, 50.0, 50.0, 50.0, 50.0, 50.0, 50.0, float("nan")]},
    ])

    result = evaluate_screens_for_company(universe, "MISSING", _default_overrides())

    opm_row = result[result["Filter"] == "Operating Margin"].iloc[0]
    assert pd.isna(opm_row["Passes"])
    assert opm_row["Detail"] == "not enough history"


def test_evaluate_screens_for_company_ccp_names_the_failing_sub_check():
    universe = make_universe_df([
        {"Symbol": "GROWTHFAIL", "Industry": "Ind X",
         "RevGrowth": [20.0, 20.0, 5.0, 20.0, 20.0, 20.0, 3.0, 20.0, 20.0, 20.0]},
    ])

    result = evaluate_screens_for_company(universe, "GROWTHFAIL", _default_overrides())

    ccp_row = result[result["Filter"] == "CCP – Regular ROCE"].iloc[0]
    assert ccp_row["Passes"] == False  # noqa: E712 (a homogeneous True/False column may be bool dtype, not object)
    assert "Revenue growth" in ccp_row["Detail"]
    assert "ROCE" not in ccp_row["Detail"]


def test_evaluate_screens_for_company_vijay_malik_names_the_failing_check():
    universe = make_universe_df([
        {"Symbol": "LEVERED", "Industry": "Ind X", "debt_equity": 150.0},
    ])

    result = evaluate_screens_for_company(universe, "LEVERED", _default_overrides())

    vm_row = result[result["Filter"] == "Vijay Malik"].iloc[0]
    assert vm_row["Passes"] == False  # noqa: E712 (a homogeneous True/False column may be bool dtype, not object)
    assert "Debt/Equity" in vm_row["Detail"]
    assert "Sales CAGR" not in vm_row["Detail"]


def test_evaluate_screens_for_company_vijay_malik_missing_data_is_not_enough():
    universe = make_universe_df([
        {"Symbol": "NODATA", "Industry": "Ind X", "cfo": float("nan")},
    ])

    result = evaluate_screens_for_company(universe, "NODATA", _default_overrides())

    vm_row = result[result["Filter"] == "Vijay Malik"].iloc[0]
    assert pd.isna(vm_row["Passes"])
    assert vm_row["Detail"] == "not enough data"


def test_evaluate_screens_for_company_vijay_malik_pro_has_9_independent_rows():
    universe = make_universe_df([
        {"Symbol": "MOSTLY_GOOD", "Industry": "Ind X", "market_cap": 5.0},
    ])

    result = evaluate_screens_for_company(universe, "MOSTLY_GOOD", _default_overrides())
    vmp_rows = result[result["Group"] == "Vijay Malik Pro"]

    assert len(vmp_rows) == 9
    mcap_row = vmp_rows[vmp_rows["Filter"] == "Market Cap"].iloc[0]
    assert mcap_row["Passes"] == False  # noqa: E712 (a homogeneous True/False column may be bool dtype, not object)
    assert "Market Cap" in mcap_row["Detail"]
    # Every other check should still pass — a scalar failure doesn't cascade
    # into the other 8 checks, unlike the AND-based Vijay Malik screen.
    other_rows = vmp_rows[vmp_rows["Filter"] != "Market Cap"]
    assert (other_rows["Passes"] == True).all()  # noqa: E712


def test_evaluate_screens_for_company_vijay_malik_pro_range_check_names_the_bound():
    universe = make_universe_df([
        {"Symbol": "LOWTAX", "Industry": "Ind X", "tax_payout_ratio": 5.0},
    ])

    result = evaluate_screens_for_company(universe, "LOWTAX", _default_overrides())

    tax_row = result[result["Filter"] == "Tax Payout Ratio"].iloc[0]
    assert tax_row["Passes"] == False  # noqa: E712 (a homogeneous True/False column may be bool dtype, not object)
    assert "not above" in tax_row["Detail"]


def test_evaluate_screens_for_company_vijay_malik_pro_consistency_check_reports_failing_years():
    universe = make_universe_df([
        {"Symbol": "BADYEAR", "Industry": "Ind X",
         "NPM": [30.0, 30.0, 30.0, 2.0, 30.0, 30.0, 30.0, 30.0, 30.0, 30.0]},
    ])

    result = evaluate_screens_for_company(universe, "BADYEAR", _default_overrides())

    npm_row = result[result["Filter"] == "NPM (every year)"].iloc[0]
    assert npm_row["Passes"] == False  # noqa: E712 (a homogeneous True/False column may be bool dtype, not object)
    assert "fails in 1/10 year(s)" in npm_row["Detail"]


def test_evaluate_screens_for_company_net_net_fails_when_mcap_above_ncav():
    universe = make_universe_df([
        {"Symbol": "PRICEY", "Industry": "Ind X", "market_cap": 3000.0, "ncav": 2000.0, "ncav_cash_inv_rec": 2500.0},
    ])

    result = evaluate_screens_for_company(universe, "PRICEY", _default_overrides())

    full_row = result[result["Filter"] == "Net-Net – Full Current Assets"].iloc[0]
    assert full_row["Passes"] == False  # noqa: E712 (a homogeneous True/False column may be bool dtype, not object)
    assert "3000.00" in full_row["Detail"]
    assert "2000.00" in full_row["Detail"]

    quick_row = result[result["Filter"] == "Net-Net – Cash+Inv+Rec"].iloc[0]
    assert quick_row["Passes"] == False  # noqa: E712
    assert "2500.00" in quick_row["Detail"]


def test_evaluate_screens_for_company_net_net_market_cap_floor():
    # Clears Mcap < NCAV comfortably, but Market Cap is below the configured floor.
    universe = make_universe_df([{"Symbol": "TOOSMALL", "Industry": "Ind X"}])
    overrides = _default_overrides()
    overrides["net_net"] = {"min_mcap": 5000.0}  # default Market Cap (1000.0) is below this

    result = evaluate_screens_for_company(universe, "TOOSMALL", overrides)

    full_row = result[result["Filter"] == "Net-Net – Full Current Assets"].iloc[0]
    assert full_row["Passes"] == False  # noqa: E712
    assert "floor" in full_row["Detail"]
    assert "5000.00" in full_row["Detail"]


def test_evaluate_screens_for_company_vantage_fails_when_multiple_too_high():
    # Comfortable-pass Vantage inputs (CFO=500/Int=50/Cash=200 -> Total Value 1700)
    # but a Market Cap well above Total Value -> Multiple > 1.
    universe = make_universe_df([{"Symbol": "PRICEY", "Industry": "Ind X", "market_cap": 3000.0}])

    result = evaluate_screens_for_company(universe, "PRICEY", _default_overrides())

    vantage_row = result[result["Filter"] == "Vantage"].iloc[0]
    assert vantage_row["Passes"] == False  # noqa: E712
    assert "not below 1.00" in vantage_row["Detail"]


def test_evaluate_screens_for_company_vantage_fails_when_loan_swamps_cash():
    # Interest far exceeds CFO -> Cashflow/Loan negative -> Total Value negative
    # -> Multiple negative -> fails the "> 0" lower bound specifically.
    universe = make_universe_df([
        {"Symbol": "DISTRESSED", "Industry": "Ind X", "vantage_int": [1000.0] * 10},
    ])

    result = evaluate_screens_for_company(universe, "DISTRESSED", _default_overrides())

    vantage_row = result[result["Filter"] == "Vantage"].iloc[0]
    assert vantage_row["Passes"] == False  # noqa: E712
    assert "Loan swamps Cash" in vantage_row["Detail"]


def test_evaluate_screens_for_company_vantage_missing_year_is_not_enough_data():
    universe = make_universe_df([
        {"Symbol": "MISSING", "Industry": "Ind X", "vantage_cfo": [500.0] * 9 + [float("nan")]},
    ])

    result = evaluate_screens_for_company(universe, "MISSING", _default_overrides())

    vantage_row = result[result["Filter"] == "Vantage"].iloc[0]
    assert pd.isna(vantage_row["Passes"])
    assert vantage_row["Detail"] == "not enough data"


def test_evaluate_screens_for_company_magic_formula_outside_top_10():
    # 10 companies with a strong, identical PBIT (so they all out-rank the 11th
    # on Earnings Yield) plus one much weaker company that should rank last.
    companies = [{"Symbol": f"C{i}", "Industry": "Ind X", "pbit": 1000.0} for i in range(1, 11)]
    companies.append({"Symbol": "WORST", "Industry": "Ind X", "pbit": 1.0})
    universe = make_universe_df(companies)

    result = evaluate_screens_for_company(universe, "WORST", _default_overrides())

    row = result[result["Filter"] == "Magic Formula – Plain WC"].iloc[0]
    assert row["Passes"] == False  # noqa: E712 (a homogeneous True/False column may be bool dtype, not object)
    assert "outside the top 10" in row["Detail"]
    assert "#11" in row["Detail"]


def test_evaluate_screens_for_company_magic_formula_market_cap_floor():
    universe = make_universe_df([{"Symbol": "TOOSMALL", "Industry": "Ind X", "market_cap": 50.0}])
    overrides = _default_overrides()
    overrides["magic_formula"] = {"min_market_cap": 100.0}

    result = evaluate_screens_for_company(universe, "TOOSMALL", overrides)

    row = result[result["Filter"] == "Magic Formula – Plain WC"].iloc[0]
    assert pd.isna(row["Passes"])
    assert "floor" in row["Detail"]
    assert "100.00" in row["Detail"]


def test_evaluate_screens_for_company_relative_valuation_fails_with_detail():
    # 5 peers so the 25th-percentile threshold is a real industry figure, not
    # the flat fallback; PRICEY's own PE (40.0) sits above it.
    companies = [{"Symbol": f"C{i}", "Industry": "Ind X", "pe": pe} for i, pe in enumerate([10.0, 20.0, 30.0, 40.0, 50.0])]
    universe = make_universe_df(companies)

    result = evaluate_screens_for_company(universe, "C3", _default_overrides())  # PE=40.0

    row = result[result["Filter"] == "Relative Valuation (P/E)"].iloc[0]
    assert row["Passes"] == False  # noqa: E712 (a homogeneous True/False column may be bool dtype, not object)
    assert "PE" in row["Detail"]
    assert "percentile" in row["Detail"]


def test_evaluate_screens_for_company_relative_valuation_not_enough_data_when_pe_missing():
    universe = make_universe_df([{"Symbol": "NOPE", "Industry": "Ind X", "pe": float("nan")}])

    result = evaluate_screens_for_company(universe, "NOPE", _default_overrides())

    row = result[result["Filter"] == "Relative Valuation (P/E)"].iloc[0]
    assert pd.isna(row["Passes"])
    assert row["Detail"] == "not enough data"


def test_evaluate_screens_for_company_symbol_not_in_universe():
    universe = make_universe_df([{"Symbol": "PASSER", "Industry": "Ind X"}])

    result = evaluate_screens_for_company(universe, "NOT_THERE", _default_overrides())

    assert len(result) == 35
    assert result["Passes"].isna().all()
    assert (result["Detail"] == "not in Screens cache — click Refresh on the Screens page").all()


# --- portfolio_screen_overlay ----------------------------------------------------

def test_portfolio_screen_overlay_matches_evaluate_screens_for_company():
    # Same "alone in its industry" shape as test_evaluate_screens_for_company_all_pass,
    # so every screen should pass for both holdings — except the two Market Share
    # rows, which come back NA (no Basic Industry peers), same as that test.
    universe = make_universe_df([
        {"Symbol": "PASSER", "Industry": "Ind X"},
        {"Symbol": "ALSO_GOOD", "Industry": "Ind Y"},
    ])
    holdings = pd.DataFrame({"Symbol": ["PASSER", "ALSO_GOOD"]})

    overlay = portfolio_screen_overlay(universe, holdings, _default_overrides())
    screen_columns = [c for c in overlay.columns if c not in ("Symbol", "Screens Passed")]

    assert len(overlay) == 2
    for symbol in ["PASSER", "ALSO_GOOD"]:
        single = evaluate_screens_for_company(universe, symbol, _default_overrides())
        overlay_row = overlay[overlay["Symbol"] == symbol].iloc[0]
        for _, single_row in single.iterrows():
            overlay_val = overlay_row[single_row["Filter"]]
            single_val = single_row["Passes"]
            if pd.isna(single_val):
                assert pd.isna(overlay_val)
            else:
                assert overlay_val == single_val
        assert overlay_row["Screens Passed"] == (single["Passes"] == True).sum()  # noqa: E712


def test_portfolio_screen_overlay_unknown_symbol_is_all_na():
    universe = make_universe_df([{"Symbol": "PASSER", "Industry": "Ind X"}])
    holdings = pd.DataFrame({"Symbol": ["NOT_IN_UNIVERSE"]})

    overlay = portfolio_screen_overlay(universe, holdings)

    row = overlay.iloc[0]
    screen_columns = [c for c in overlay.columns if c not in ("Symbol", "Screens Passed")]
    assert all(pd.isna(row[c]) for c in screen_columns)
    assert row["Screens Passed"] == 0


def test_portfolio_screen_overlay_screens_passed_counts_true_only():
    universe = make_universe_df([
        {"Symbol": "MOSTLY_GOOD", "Industry": "Ind X", "market_cap": 5.0},  # fails Vijay Malik Pro's Market Cap check
    ])
    holdings = pd.DataFrame({"Symbol": ["MOSTLY_GOOD"]})

    overlay = portfolio_screen_overlay(universe, holdings, _default_overrides())
    screen_columns = [c for c in overlay.columns if c not in ("Symbol", "Screens Passed")]

    row = overlay.iloc[0]
    assert row["Market Cap"] == False  # noqa: E712
    assert row["Screens Passed"] == sum(1 for c in screen_columns if pd.notna(row[c]) and row[c] == True)  # noqa: E712
    assert row["Screens Passed"] < len(screen_columns)


# --- Underestimated screen (SPEC - Underestimated screen.md) ------------------

def _ue_geometric(latest: float, rate: float, years: int = 8) -> list[float]:
    """Y1..Y{years} (most-recent-first) growing backward at a constant `rate`
    per year, so CAGR7(Y1, Y8) == `rate` exactly (and so does any other
    sub-window's CAGR, since a pure geometric sequence has a constant growth
    rate) — a convenient way to build fixtures with a known, exact CAGR.
    """
    return [round(latest / (1 + rate) ** k, 6) for k in range(years)]


def _ue_value(series: pd.Series, universe: pd.DataFrame, symbol: str):
    """Read one company's value out of a gate Series returned by
    underestimated_passes(), by Symbol rather than by raw positional index.
    """
    idx = universe.index[universe["Symbol"] == symbol][0]
    return series.loc[idx]


# A "comfortable pass" baseline for every one of the 14 non-financial gates
# (and, since gates 1-7 are shared, most of the financial ones too) — every
# gate test below starts from this and perturbs exactly one field, so a
# failure can be attributed to that one gate with confidence. Revenue/Net
# grow at a clean, constant rate (so CAGR7 is exact and every year is "up",
# satisfying the consistency gates too); NetWorth Y1/Y8 default flat (so
# gate 12/F10's fresh-equity ratio clips to exactly 0%, always passing
# regardless of the Net path a given test overrides); TTM/Prior TTM are
# explicitly set above/below Y1 (gate 8/F8 need real deltas, not the
# coincidental equal default make_universe_df otherwise gives every "rev"/
# "net"-overriding fixture, which would make gate 8 spuriously fail).
_UE_REV = _ue_geometric(2000.0, 0.15)  # CAGR7 = 15% > the 10% default
_UE_NET = _ue_geometric(300.0, 0.20)  # CAGR7 = 20% > the 12% default
_UE_PASS_OVERRIDES = {
    "rev": _UE_REV,
    "net": _UE_NET,
    "rev_ttm": _UE_REV[0] * 1.05,
    "rev_prior_ttm": _UE_REV[0] * 0.95,
    "net_ttm": _UE_NET[0] * 1.05,
    "net_prior_ttm": _UE_NET[0] * 0.95,
}


def test_underestimated_mcap_floor_gate_inclusive_and_fails_below():
    universe = make_universe_df([
        {"Symbol": "LOW", "Industry": "Ind X", **_UE_PASS_OVERRIDES, "market_cap": 499.0},
        {"Symbol": "EXACT", "Industry": "Ind X", **_UE_PASS_OVERRIDES, "market_cap": 500.0},
    ])
    gates = underestimated_passes(universe, {})
    assert _ue_value(gates["nonfin"]["mcap_floor"], universe, "LOW") == False  # noqa: E712
    assert _ue_value(gates["nonfin"]["mcap_floor"], universe, "EXACT") == True  # noqa: E712 (inclusive >=)
    assert _ue_value(gates["nonfin_combined"], universe, "EXACT") == True  # noqa: E712
    assert _ue_value(gates["nonfin_combined"], universe, "LOW") == False  # noqa: E712


def test_underestimated_history_window_gate_is_na_not_false_when_y8_missing():
    rev_short = _UE_PASS_OVERRIDES["rev"][:7] + [float("nan")]
    universe = make_universe_df([
        {"Symbol": "SHORT", "Industry": "Ind X", **_UE_PASS_OVERRIDES, "rev": rev_short},
    ])
    gates = underestimated_passes(universe, {})
    assert pd.isna(_ue_value(gates["nonfin"]["history_window"], universe, "SHORT"))
    assert pd.isna(_ue_value(gates["nonfin"]["rev_growth"], universe, "SHORT"))  # CAGR7(Rev) also NaN


def test_underestimated_combined_verdict_is_na_when_window_incomplete_and_nothing_else_fails():
    rev_short = _UE_PASS_OVERRIDES["rev"][:7] + [float("nan")]
    net_short = _UE_PASS_OVERRIDES["net"][:7] + [float("nan")]
    universe = make_universe_df([
        {"Symbol": "SHORT", "Industry": "Ind X", **_UE_PASS_OVERRIDES, "rev": rev_short, "net": net_short},
    ])
    gates = underestimated_passes(universe, {})
    assert pd.isna(_ue_value(gates["nonfin_combined"], universe, "SHORT"))


def test_underestimated_growth_gates_fail_below_threshold():
    universe = make_universe_df([
        {"Symbol": "SLOWREV", "Industry": "Ind X", **_UE_PASS_OVERRIDES, "rev": _ue_geometric(2000.0, 0.05)},
        {"Symbol": "SLOWNET", "Industry": "Ind X", **_UE_PASS_OVERRIDES, "net": _ue_geometric(300.0, 0.05)},
    ])
    gates = underestimated_passes(universe, {})
    assert _ue_value(gates["nonfin"]["rev_growth"], universe, "SLOWREV") == False  # noqa: E712
    assert _ue_value(gates["nonfin"]["net_growth"], universe, "SLOWNET") == False  # noqa: E712


def test_underestimated_consistency_gates_count_up_years():
    dippy_rev = [1000.0, 1100.0, 900.0, 1200.0, 800.0, 1300.0, 700.0, 1400.0]  # 3 of 7 up -> fails (< 5)
    gappy_rev = [1000.0, 1100.0, float("nan"), 1200.0, 800.0, 1300.0, 700.0, 1400.0]
    dippy_net = [100.0, 110.0, 120.0, 130.0, 140.0, 90.0, 80.0, 70.0]  # 3 of 7 up -> fails (< 4)
    universe = make_universe_df([
        {"Symbol": "DIPPYREV", "Industry": "Ind X", **_UE_PASS_OVERRIDES, "rev": dippy_rev},
        {"Symbol": "STEADY", "Industry": "Ind X", **_UE_PASS_OVERRIDES},  # baseline: 7 of 7 up
        {"Symbol": "GAPPYREV", "Industry": "Ind X", **_UE_PASS_OVERRIDES, "rev": gappy_rev},
        {"Symbol": "DIPPYNET", "Industry": "Ind X", **_UE_PASS_OVERRIDES, "net": dippy_net},
    ])
    gates = underestimated_passes(universe, {})
    assert _ue_value(gates["nonfin"]["rev_consistency"], universe, "DIPPYREV") == False  # noqa: E712
    assert _ue_value(gates["nonfin"]["rev_consistency"], universe, "STEADY") == True  # noqa: E712
    assert pd.isna(_ue_value(gates["nonfin"]["rev_consistency"], universe, "GAPPYREV"))
    assert _ue_value(gates["nonfin"]["profit_consistency"], universe, "DIPPYNET") == False  # noqa: E712


def test_underestimated_always_profitable_gate_checks_only_y1_to_y7():
    net_losing_y3 = list(_UE_NET)
    net_losing_y3[2] = -5.0  # a Y3 loss, inside the gate's own 7-year window
    net_losing_y8_only = list(_UE_NET)
    net_losing_y8_only[7] = -5.0  # Y8 is outside gate 6's window (Y1..Y7 only)
    universe = make_universe_df([
        {"Symbol": "LOSSY3", "Industry": "Ind X", **_UE_PASS_OVERRIDES, "net": net_losing_y3},
        {"Symbol": "LOSSY8", "Industry": "Ind X", **_UE_PASS_OVERRIDES, "net": net_losing_y8_only},
    ])
    gates = underestimated_passes(universe, {})
    assert _ue_value(gates["nonfin"]["always_profitable"], universe, "LOSSY3") == False  # noqa: E712
    assert _ue_value(gates["nonfin"]["always_profitable"], universe, "LOSSY8") == True  # noqa: E712


def test_underestimated_growth_not_stalled_gate_fails_when_prior_net_not_positive():
    universe = make_universe_df([
        {"Symbol": "OK", "Industry": "Ind X", **_UE_PASS_OVERRIDES},
        {"Symbol": "STALLED", "Industry": "Ind X", **_UE_PASS_OVERRIDES, "net_ttm": 50.0, "net_prior_ttm": 100.0},
        # Loss-making a year ago: decided with the user to be a definite
        # FAIL (not pd.NA), since the data to evaluate the precondition exists.
        {"Symbol": "TURNAROUND", "Industry": "Ind X", **_UE_PASS_OVERRIDES, "net_prior_ttm": -10.0},
    ])
    gates = underestimated_passes(universe, {})
    assert _ue_value(gates["nonfin"]["growth_not_stalled"], universe, "OK") == True  # noqa: E712
    assert _ue_value(gates["nonfin"]["growth_not_stalled"], universe, "STALLED") == False  # noqa: E712
    assert _ue_value(gates["nonfin"]["growth_not_stalled"], universe, "TURNAROUND") is False


def test_underestimated_cash_backing_gate_inclusive_threshold():
    universe = make_universe_df([
        {"Symbol": "OK", "Industry": "Ind X", **_UE_PASS_OVERRIDES, "vantage_cfo": [70.0] * 10, "net": [100.0] * 8},
        {"Symbol": "LOW", "Industry": "Ind X", **_UE_PASS_OVERRIDES, "vantage_cfo": [69.0] * 10, "net": [100.0] * 8},
    ])
    gates = underestimated_passes(universe, {})
    assert _ue_value(gates["nonfin"]["cash_backing"], universe, "OK") == True  # noqa: E712 (ratio exactly 0.70)
    assert _ue_value(gates["nonfin"]["cash_backing"], universe, "LOW") == False  # noqa: E712


def test_underestimated_roce_gate_uses_7_year_median():
    universe = make_universe_df([
        {
            "Symbol": "OK", "Industry": "Ind X", **_UE_PASS_OVERRIDES,
            "ROCEExCash": [25.0, 25.0, 25.0, 25.0, 10.0, 10.0, 10.0, 10.0, 10.0, 10.0],  # median Y1-Y7 = 25
        },
        {"Symbol": "LOW", "Industry": "Ind X", **_UE_PASS_OVERRIDES, "ROCEExCash": [10.0] * 10},
    ])
    gates = underestimated_passes(universe, {})
    assert _ue_value(gates["nonfin"]["roce"], universe, "OK") == True  # noqa: E712
    assert _ue_value(gates["nonfin"]["roce"], universe, "LOW") == False  # noqa: E712


def test_underestimated_low_debt_gate_inclusive_multiple_of_networth():
    universe = make_universe_df([
        {"Symbol": "OK", "Industry": "Ind X", **_UE_PASS_OVERRIDES, "debt_equity": 100.0},  # exactly 1.0x
        {"Symbol": "HIGH", "Industry": "Ind X", **_UE_PASS_OVERRIDES, "debt_equity": 100.01},
    ])
    gates = underestimated_passes(universe, {})
    assert _ue_value(gates["nonfin"]["low_debt"], universe, "OK") == True  # noqa: E712 (inclusive <=)
    assert _ue_value(gates["nonfin"]["low_debt"], universe, "HIGH") == False  # noqa: E712


def test_underestimated_fresh_equity_gate_with_and_without_equity_raise():
    universe = make_universe_df([
        # NetWorth grew by exactly Σ Net Y1..Y7 (700) -> 0% fresh equity.
        {
            "Symbol": "RETAINED", "Industry": "Ind X", **_UE_PASS_OVERRIDES,
            "net_worth_y1": 1700.0, "net_worth_y8": 1000.0, "net": [100.0] * 8,
        },
        # Grew by 1000, only 700 from profit -> 300/2000 = 15% <= the 20% default.
        {
            "Symbol": "RAISED", "Industry": "Ind X", **_UE_PASS_OVERRIDES,
            "net_worth_y1": 2000.0, "net_worth_y8": 1000.0, "net": [100.0] * 8,
        },
        # Grew by 1500, only 700 from profit -> 800/2500 = 32% > 20%.
        {
            "Symbol": "RAISEDALOT", "Industry": "Ind X", **_UE_PASS_OVERRIDES,
            "net_worth_y1": 2500.0, "net_worth_y8": 1000.0, "net": [100.0] * 8,
        },
    ])
    gates = underestimated_passes(universe, {})
    assert _ue_value(gates["nonfin"]["fresh_equity_nonfin"], universe, "RETAINED") == True  # noqa: E712
    assert _ue_value(gates["nonfin"]["fresh_equity_nonfin"], universe, "RAISED") == True  # noqa: E712
    assert _ue_value(gates["nonfin"]["fresh_equity_nonfin"], universe, "RAISEDALOT") == False  # noqa: E712


def test_underestimated_cyclical_peak_gate_uses_10_year_opm_median():
    universe = make_universe_df([
        {
            "Symbol": "NORMAL", "Industry": "Ind X", **_UE_PASS_OVERRIDES,
            "OPM": [20.0] * 10, "rev_ttm": 1000.0, "exp_ttm": 780.0,  # TTM OPM 22% <= 1.3x20% = 26%
        },
        {
            "Symbol": "PEAK", "Industry": "Ind X", **_UE_PASS_OVERRIDES,
            "OPM": [20.0] * 10, "rev_ttm": 1000.0, "exp_ttm": 700.0,  # TTM OPM 30% > 26%
        },
    ])
    gates = underestimated_passes(universe, {})
    assert _ue_value(gates["nonfin"]["cyclical_multiple"], universe, "NORMAL") == True  # noqa: E712
    assert _ue_value(gates["nonfin"]["cyclical_multiple"], universe, "PEAK") == False  # noqa: E712


def test_underestimated_one_off_gate_fails_denominator_non_positive_not_na():
    universe = make_universe_df([
        {"Symbol": "OK", "Industry": "Ind X", **_UE_PASS_OVERRIDES, "op_y1": 150.0, "oi_y1": 20.0},  # 11.76%
        {"Symbol": "ONEOFF", "Industry": "Ind X", **_UE_PASS_OVERRIDES, "op_y1": 50.0, "oi_y1": 40.0},  # 44.4%
        # The spec's one explicit exception to the house NA convention.
        {"Symbol": "NEGDENOM", "Industry": "Ind X", **_UE_PASS_OVERRIDES, "op_y1": -50.0, "oi_y1": 20.0},
    ])
    gates = underestimated_passes(universe, {})
    assert _ue_value(gates["nonfin"]["one_off"], universe, "OK") == True  # noqa: E712
    assert _ue_value(gates["nonfin"]["one_off"], universe, "ONEOFF") == False  # noqa: E712
    assert _ue_value(gates["nonfin"]["one_off"], universe, "NEGDENOM") is False


def test_underestimated_financial_track_skips_nonfinancial_only_gates():
    universe = make_universe_df([
        {
            "Symbol": "BANK", "Industry": "Ind X", "sector": "Financial Services", **_UE_PASS_OVERRIDES,
            "debt_equity": 500.0,  # would fail gate 11 if it applied to financials -- it doesn't
            "ROE": [15.0] * 10,
        },
    ])
    gates = underestimated_passes(universe, {})
    assert "low_debt" not in gates["fin"]
    assert "roce" not in gates["fin"]
    assert "cash_backing" not in gates["fin"]
    assert _ue_value(gates["fin"]["roe"], universe, "BANK") == True  # noqa: E712
    assert _ue_value(gates["fin_combined"], universe, "BANK") == True  # noqa: E712

    result = evaluate_screens_for_company(universe, "BANK", _default_overrides())
    ue_row = result[result["Filter"] == "Underestimated"].iloc[0]
    assert ue_row["Passes"] == True  # noqa: E712


def test_cagr_series_matches_cagr_pct_elementwise():
    latest = pd.Series([1000.0, 500.0, float("nan")])
    base = pd.Series([500.0, 1000.0, 100.0])

    result = cagr_series(latest, base, 7)

    expected = [_cagr_pct(1000.0, 500.0, 7), _cagr_pct(500.0, 1000.0, 7), _cagr_pct(float("nan"), 100.0, 7)]
    for r, e in zip(result, expected):
        if pd.isna(e):
            assert pd.isna(r)
        else:
            assert r == pytest.approx(e)


def test_underestimated_ranking_peg_uses_lower_of_7y_and_3y_growth():
    # Net 7Y CAGR (Y1 vs Y8) is higher than the 3Y figure (Y1 vs Y4) -> PEG
    # should use the lower (3Y) growth, not the 7Y one.
    net_path = [300.0, 280.0, 260.0, 200.0, 180.0, 150.0, 120.0, 100.0]
    universe = make_universe_df([
        {"Symbol": "DIVERGENT", "Industry": "Ind X", **_UE_PASS_OVERRIDES, "net": net_path, "market_cap": 1000.0},
    ])

    nonfin_frame, _fin_frame = underestimated_ranking(universe, {})

    assert "DIVERGENT" in list(nonfin_frame["Symbol"])
    row = nonfin_frame[nonfin_frame["Symbol"] == "DIVERGENT"].iloc[0]
    net_ttm = universe.loc[universe["Symbol"] == "DIVERGENT", "Net TTM (Cr)"].iloc[0]
    own_pe = 1000.0 / net_ttm
    cagr7 = _cagr_pct(300.0, 100.0, 7)
    cagr3 = _cagr_pct(300.0, 200.0, 3)
    expected_growth = min(cagr7, cagr3)
    assert cagr3 < cagr7  # confirms this fixture actually exercises the "lower of the two" rule
    assert row["PEG"] == pytest.approx(own_pe / expected_growth, rel=1e-3)


def test_underestimated_ranking_nan_peg_ranks_last():
    # A recent-3-year dip (Y1 < Y4) even though the 7-year trend and every
    # gate still pass -> Growth for PEG is <= 0 -> PEG is NaN (per the spec's
    # own rule), yet the company still appears in the ranking.
    net_path = [170.0, 180.0, 190.0, 200.0, 160.0, 140.0, 120.0, 70.0]
    universe = make_universe_df([
        {"Symbol": "CHEAP", "Industry": "Ind X", **_UE_PASS_OVERRIDES, "market_cap": 500.0},
        {"Symbol": "PRICEY", "Industry": "Ind X", **_UE_PASS_OVERRIDES, "market_cap": 5000.0},
        {"Symbol": "NOPEG", "Industry": "Ind X", **_UE_PASS_OVERRIDES, "net": net_path, "market_cap": 1000.0},
    ])

    nonfin_frame, _fin_frame = underestimated_ranking(universe, {})

    assert set(nonfin_frame["Symbol"]) == {"CHEAP", "PRICEY", "NOPEG"}
    nopeg_row = nonfin_frame[nonfin_frame["Symbol"] == "NOPEG"].iloc[0]
    assert pd.isna(nopeg_row["PEG"])
    assert nopeg_row["Rank"] == nonfin_frame["Rank"].max()


def test_underestimated_ranking_restricts_each_table_to_its_own_sector():
    # The comfortable-pass baseline happens to clear every financial-track
    # gate too (gates 1-7 are shared, and the flat NetWorth/ROE defaults
    # satisfy F8/F9/F10) -- but this company's Sector is non-financial, so
    # it must appear only in the Non-financials table, never in Financials.
    universe = make_universe_df([
        {"Symbol": "NONFIN", "Industry": "Ind X", **_UE_PASS_OVERRIDES},
        {"Symbol": "BANK", "Industry": "Ind X", "sector": "Financial Services", **_UE_PASS_OVERRIDES},
    ])

    nonfin_frame, fin_frame = underestimated_ranking(universe, {})

    assert "NONFIN" in list(nonfin_frame["Symbol"])
    assert "NONFIN" not in list(fin_frame["Symbol"])
    assert "BANK" in list(fin_frame["Symbol"])
    assert "BANK" not in list(nonfin_frame["Symbol"])


def test_peer_median_with_fallback_returns_nan_when_value_missing_everywhere():
    # Even the Sector-level fallback has no data to work with -- the
    # degenerate case peer_median_with_fallback must still survive without
    # crashing or returning a bogus value. (In practice this can't happen
    # for an actual Underestimated survivor — gate 8/F8 already force a
    # positive Net TTM, and gate F10 already forces a positive NetWorth Y1,
    # before a company can reach the ranking step at all — but the helper
    # itself must still degrade gracefully for a column with no data.)
    universe = pd.DataFrame([
        {"Symbol": "ONLY", "Basic Industry": "BI", "Industry": "IND", "Sector": "SEC", "_Value": float("nan")},
    ])

    result = peer_median_with_fallback(universe, "_Value", min_companies=5)

    assert pd.isna(result.iloc[0])


def test_peer_median_with_fallback_cascades_through_three_levels():
    rows = []
    for i in range(6):  # BI1 alone has 6 peers (>= 5) -> uses its own Basic Industry median
        rows.append({"Symbol": f"BI1_{i}", "Basic Industry": "BI1", "Industry": "IND1", "Sector": "SEC1", "_Value": 10.0 + i})
    for i in range(3):  # BI2A (3) + BI2B (3) share IND2 (6) -> BI2A falls to the Industry median
        rows.append({"Symbol": f"BI2A_{i}", "Basic Industry": "BI2A", "Industry": "IND2", "Sector": "SEC2", "_Value": 20.0 + i})
    for i in range(3):
        rows.append({"Symbol": f"BI2B_{i}", "Basic Industry": "BI2B", "Industry": "IND2", "Sector": "SEC2", "_Value": 30.0 + i})
    for i in range(3):  # BI3/IND3 (3 each) but SEC3 = IND3 + IND4 (6) -> falls all the way to Sector
        rows.append({"Symbol": f"BI3_{i}", "Basic Industry": "BI3", "Industry": "IND3", "Sector": "SEC3", "_Value": 40.0 + i})
    for i in range(3):
        rows.append({"Symbol": f"BI4_{i}", "Basic Industry": "BI4", "Industry": "IND4", "Sector": "SEC3", "_Value": 50.0 + i})
    universe = pd.DataFrame(rows)

    result = peer_median_with_fallback(universe, "_Value", min_companies=5)

    assert result[universe["Symbol"] == "BI1_0"].iloc[0] == pytest.approx(pd.Series([10.0, 11.0, 12.0, 13.0, 14.0, 15.0]).median())
    ind2_median = pd.Series([20.0, 21.0, 22.0, 30.0, 31.0, 32.0]).median()
    assert result[universe["Symbol"] == "BI2A_0"].iloc[0] == pytest.approx(ind2_median)
    sec3_median = pd.Series([40.0, 41.0, 42.0, 50.0, 51.0, 52.0]).median()
    assert result[universe["Symbol"] == "BI3_0"].iloc[0] == pytest.approx(sec3_median)


def test_underestimated_funnel_counts_decrease_monotonically_and_split_by_track():
    universe = make_universe_df([
        {"Symbol": "PASSNONFIN", "Industry": "Ind X", **_UE_PASS_OVERRIDES},
        {"Symbol": "FAILMCAP", "Industry": "Ind X", **_UE_PASS_OVERRIDES, "market_cap": 1.0},
        {"Symbol": "BANK", "Industry": "Ind X", "sector": "Financial Services", **_UE_PASS_OVERRIDES, "ROE": [15.0] * 10},
    ])

    funnel = underestimated_funnel(universe, {})

    mcap_row = funnel[funnel["Gate"].str.contains("Market Cap floor")].iloc[0]
    assert mcap_row["Non-financials remaining"] == 1  # PASSNONFIN only; FAILMCAP dropped at gate 1
    assert mcap_row["Financials remaining"] == 1  # BANK, the only financial-track company

    one_off_row = funnel[funnel["Gate"].str.contains("Not a one-off")].iloc[0]
    assert one_off_row["Non-financials remaining"] == 1
    assert pd.isna(one_off_row["Financials remaining"])  # gate 14 doesn't apply to financials

    f10_row = funnel[funnel["Gate"].str.contains("F10")].iloc[0]
    assert f10_row["Financials remaining"] == 1
    assert pd.isna(f10_row["Non-financials remaining"])  # F10 doesn't apply to non-financials


def test_evaluate_screens_for_company_underestimated_names_first_failing_gate():
    # Gates 1 (Market Cap) and 11 (Low debt) both fail; gate 1 comes first in
    # NONFIN_GATE_ORDER, so it -- not gate 11 -- should be named.
    universe = make_universe_df([
        {"Symbol": "DOUBLEFAIL", "Industry": "Ind X", **_UE_PASS_OVERRIDES, "market_cap": 1.0, "debt_equity": 500.0},
    ])

    result = evaluate_screens_for_company(universe, "DOUBLEFAIL", _default_overrides())

    ue_row = result[result["Filter"] == "Underestimated"].iloc[0]
    assert ue_row["Passes"] == False  # noqa: E712
    assert "Market Cap floor" in ue_row["Detail"]
    assert "Low debt" not in ue_row["Detail"]


def test_portfolio_screen_overlay_includes_underestimated_column():
    universe = make_universe_df([{"Symbol": "HOLDING", "Industry": "Ind X", **_UE_PASS_OVERRIDES}])
    holdings = pd.DataFrame({"Symbol": ["HOLDING"]})

    overlay = portfolio_screen_overlay(universe, holdings, _default_overrides())

    assert "Underestimated" in overlay.columns
    assert overlay.iloc[0]["Underestimated"] == True  # noqa: E712


# --- macro_trend_frame ---------------------------------------------------------

def test_macro_trend_frame_orders_chronologically():
    table = pd.DataFrame({"IIP": [130.0, 125.0, 120.0]}, index=["26-03", "26-02", "26-01"])

    result = macro_trend_frame(table, ["IIP"])

    assert list(result.index) == ["26-01", "26-02", "26-03"]
    assert result.loc["26-01", "IIP"] == 120.0
    assert result.loc["26-02", "IIP"] == 125.0
    assert result.loc["26-03", "IIP"] == 130.0


def test_macro_trend_frame_missing_column_is_all_nan():
    table = pd.DataFrame({"IIP": [130.0, 125.0]}, index=["26-02", "26-01"])

    result = macro_trend_frame(table, ["IIP", "GDP"])

    assert list(result.columns) == ["IIP", "GDP"]
    assert result["GDP"].isna().all()


# --- macro_yoy_frame -----------------------------------------------------------

def test_macro_yoy_frame_computes_pct_change_after_enough_periods():
    # periods_back=2: the 3rd (chronologically) reading is comparable to the 1st.
    table = pd.DataFrame({"IIP": [110.0, 105.0, 100.0]}, index=["26-03", "26-02", "26-01"])

    result = macro_yoy_frame(table, ["IIP"], periods_back=2)

    assert list(result.index) == ["26-01", "26-02", "26-03"]
    assert pd.isna(result.loc["26-01", "IIP"])
    assert pd.isna(result.loc["26-02", "IIP"])
    assert result.loc["26-03", "IIP"] == pytest.approx((110.0 - 100.0) / 100.0 * 100)


def test_macro_yoy_frame_nan_when_not_enough_periods_yet():
    # Only 3 months of data, periods_back=12 (a real YoY window) -> nothing comparable yet.
    table = pd.DataFrame({"IIP": [110.0, 105.0, 100.0]}, index=["26-03", "26-02", "26-01"])

    result = macro_yoy_frame(table, ["IIP"], periods_back=12)

    assert result["IIP"].isna().all()


def test_macro_yoy_frame_missing_column_is_all_nan():
    table = pd.DataFrame({"IIP": [130.0, 125.0]}, index=["26-02", "26-01"])

    result = macro_yoy_frame(table, ["IIP", "GDP"], periods_back=1)

    assert list(result.columns) == ["IIP", "GDP"]
    assert result["GDP"].isna().all()


def test_macro_yoy_frame_zero_prior_value_is_nan_not_crash():
    table = pd.DataFrame({"CPI": [10.0, 0.0]}, index=["26-02", "26-01"])

    result = macro_yoy_frame(table, ["CPI"], periods_back=1)

    assert pd.isna(result.loc["26-02", "CPI"])


# --- macro_latest_snapshot -------------------------------------------------------

def test_macro_latest_snapshot_matches_hand_computed_values():
    table = pd.DataFrame({"FX reserves - USD Bn": [640.0, 620.0, 600.0]}, index=["26-03", "26-02", "26-01"])

    result = macro_latest_snapshot(table)
    row = result[result["Parameter"] == "FX reserves - USD Bn"].iloc[0]

    assert row["Latest Date"] == "26-03"
    assert row["Latest Value"] == 640.0
    assert row["Prior Date"] == "26-02"
    assert row["Prior Value"] == 620.0
    assert row["Change"] == 20.0
    assert row["Change (%)"] == pytest.approx(20 / 620 * 100, abs=0.01)


def test_macro_latest_snapshot_falls_back_past_nan_latest_column():
    # GDP-style: most-recent column is NaN (quarterly data lagging a monthly sheet).
    table = pd.DataFrame({"GDP": [float("nan"), 0.078, 0.075]}, index=["26-03", "26-02", "26-01"])

    result = macro_latest_snapshot(table)
    row = result[result["Parameter"] == "GDP"].iloc[0]

    assert row["Latest Date"] == "26-02"
    assert row["Latest Value"] == 0.078
    assert row["Prior Date"] == "26-01"
    assert row["Prior Value"] == 0.075


def test_macro_latest_snapshot_fewer_than_two_readings_is_nan():
    table = pd.DataFrame({"Manufacturing PMI": [55.0, float("nan"), float("nan")]}, index=["26-03", "26-02", "26-01"])

    result = macro_latest_snapshot(table)
    row = result[result["Parameter"] == "Manufacturing PMI"].iloc[0]

    assert row["Latest Value"] == 55.0
    assert pd.isna(row["Prior Value"])
    assert pd.isna(row["Change"])
    assert pd.isna(row["Change (%)"])


def test_macro_latest_snapshot_all_nan_parameter():
    table = pd.DataFrame({"Services PMI": [float("nan"), float("nan")]}, index=["26-02", "26-01"])

    result = macro_latest_snapshot(table)
    row = result[result["Parameter"] == "Services PMI"].iloc[0]

    assert pd.isna(row["Latest Value"])
    assert pd.isna(row["Latest Date"])
    assert pd.isna(row["Prior Value"])


def test_macro_latest_snapshot_zero_prior_value_change_pct_is_nan():
    table = pd.DataFrame({"CPI": [10.0, 0.0]}, index=["26-02", "26-01"])

    result = macro_latest_snapshot(table)
    row = result[result["Parameter"] == "CPI"].iloc[0]

    assert row["Change"] == 10.0
    assert pd.isna(row["Change (%)"])


# --- cpi_basket_ranking ----------------------------------------------------------

def test_cpi_basket_ranking_orders_by_cumulative_pct_change_descending():
    table = pd.DataFrame({
        "Food and beverages": [112.0, 108.0, 100.0],  # +12% earliest(100)->latest(112)
        "Health": [103.0, 101.0, 100.0],               # +3%
        "Transport": [95.0, 98.0, 100.0],              # -5%
    }, index=["26-03", "26-02", "26-01"])

    result = cpi_basket_ranking(table)
    ranked = result[result["Change (%)"].notna()]

    assert list(ranked["Category"]) == ["Food and beverages", "Health", "Transport"]
    assert ranked.iloc[0]["Change (%)"] == pytest.approx(12.0)
    assert ranked.iloc[1]["Change (%)"] == pytest.approx(3.0)
    assert ranked.iloc[2]["Change (%)"] == pytest.approx(-5.0)
    assert ranked.iloc[0]["Earliest Date"] == "26-01"
    assert ranked.iloc[0]["Latest Date"] == "26-03"


def test_cpi_basket_ranking_missing_category_is_nan_and_sorted_last():
    table = pd.DataFrame({"Food and beverages": [112.0, 100.0]}, index=["26-02", "26-01"])
    # every other CPI_BASKET_CATEGORIES entry is absent from `table`

    result = cpi_basket_ranking(table)

    assert result.iloc[0]["Category"] == "Food and beverages"
    assert result.iloc[0]["Change (%)"] == pytest.approx(12.0)
    assert result["Change (%)"].iloc[1:].isna().all()
    assert set(result["Category"]) == set(CPI_BASKET_CATEGORIES)
    assert len(result) == len(CPI_BASKET_CATEGORIES)


def test_cpi_basket_ranking_single_reading_is_nan():
    table = pd.DataFrame({"Health": [100.0]}, index=["26-01"])

    result = cpi_basket_ranking(table)
    row = result[result["Category"] == "Health"].iloc[0]

    assert pd.isna(row["Change (%)"])
    assert row["Latest Value"] == 100.0
    assert pd.isna(row["Earliest Value"])


# --- pmi_status --------------------------------------------------------------------

def test_pmi_status_expansion():
    assert pmi_status(54.3) == "Expansion"


def test_pmi_status_contraction():
    assert pmi_status(47.8) == "Contraction"


def test_pmi_status_no_change():
    assert pmi_status(50.0) == "No Change"


def test_pmi_status_nan():
    assert pmi_status(float("nan")) == "—"


# --- Nalanda Funnel (SPEC - Nalanda's F risk gates (owners and accounts).md) ---

from itertools import product  # noqa: E402

from data_loader import (  # noqa: E402
    CSCORE_COMPONENTS,
    NALANDA_FUNNEL_ROCE_FILTERS,
    NALANDA_FUNNEL_SHOW_OPTIONS,
    NALANDA_RISK_GATES,
    compute_universe_screens,
    cscore_components,
    cscore_verdict,
    merge_ownership_data,
    nalanda_company_summary,
    nalanda_funnel,
    nalanda_funnel_counts,
    nalanda_funnel_table,
    nalanda_funnel_view_mask,
)
from overrides import resolve_overrides  # noqa: E402


def _funnel_universe(companies: list[dict]) -> pd.DataFrame:
    """A universe with ownership and C-score columns already merged. Every
    company defaults to passing every risk gate: an Indian promoter with 50%,
    no pledge, no selling, no C-score red flags, D/E 10%, NetWorth 1000,
    Borr 50 vs Cash 200. Keys: owner/group/diversified/holding/pledge/change,
    debt_equity, net_worth_y1, borr_y1, cash_latest, sector, cscore (a dict
    {"C1 Y1": True, ...}), de_years / net_worth_years (10-value lists)."""
    base = make_universe_df([
        {
            "Symbol": c["Symbol"], "Industry": c.get("industry", "Ind X"),
            "debt_equity": c.get("debt_equity", 10.0), "net_worth_y1": c.get("net_worth_y1", 1000.0),
            "cash_latest": c.get("cash_latest", 200.0), "sector": c.get("sector", "Sector X"),
            **({"ROCEExCash": c["roce_ex_cash"]} if "roce_ex_cash" in c else {}),
        }
        for c in companies
    ])
    for i, c in enumerate(companies):
        base.loc[i, "Owner type"] = c.get("owner", "Indian promoter")
        base.loc[i, "Group"] = c.get("group", pd.NA)
        base.loc[i, "Diversified / holdco"] = c.get("diversified", "N")
        base.loc[i, "Promoter holding"] = c.get("holding", 50.0)
        base.loc[i, "Pledged percentage"] = c.get("pledge", 0.0)
        base.loc[i, "Change in promoter holding"] = c.get("change", 0.0)
        base.loc[i, "Borr Y1 (Cr)"] = c.get("borr_y1", 50.0)
        de_years = c.get("de_years", [c.get("debt_equity", 10.0)] * 10)
        nw_years = c.get("net_worth_years", [c.get("net_worth_y1", 1000.0)] * 10)
        for y in range(1, 11):
            base.loc[i, f"DebtEquity Y{y} (%)"] = de_years[y - 1]
            base.loc[i, f"NetWorth Y{y} (Cr)"] = nw_years[y - 1]
        flags = c.get("cscore", {})
        for k in range(1, 4):
            for comp in CSCORE_COMPONENTS:
                base.loc[i, f"CScore {comp} Y{k}"] = flags.get(f"{comp} Y{k}", False)
    for col in ["Owner type", "Group", "Diversified / holdco"] + [
        f"CScore {comp} Y{k}" for k in range(1, 4) for comp in CSCORE_COMPONENTS
    ]:
        base[col] = base[col].astype(object)
    return base


def _gate(universe: pd.DataFrame, key: str, **settings) -> tuple[pd.Series, pd.Series]:
    funnel = nalanda_funnel(universe, {"roce_filter": None, **settings})
    return funnel["gates"][key]


# merge_ownership_data

def _ownership_sheets(industry: pd.DataFrame | None) -> dict:
    return {} if industry is None else {"Industry": industry}


def test_merge_ownership_data_normal_merge_and_unmatched_symbol():
    universe = pd.DataFrame({"Symbol": ["AAA", "BBB", "ZZZ"]})
    industry = pd.DataFrame({
        "Symbol": ["AAA", "BBB"], "Industry": ["I", "I"],
        "Owner type": ["Indian promoter", "Government"], "Group": ["Tata", None],
        "Diversified / holdco": ["N", "Y"], "Promoter holding": [45.0, 0.0],
        "Pledged percentage": [2.5, 0.0], "Change in promoter holding": [-1.5, 0.0],
    })
    result = merge_ownership_data(universe, _ownership_sheets(industry))
    assert list(result["Symbol"]) == ["AAA", "BBB", "ZZZ"]
    assert result.loc[0, "Owner type"] == "Indian promoter"
    assert result.loc[0, "Group"] == "Tata"
    assert result.loc[1, "Diversified / holdco"] == "Y"
    assert result.loc[0, "Promoter holding"] == 45.0
    assert result.loc[0, "Change in promoter holding"] == -1.5
    assert pd.isna(result.loc[2, "Owner type"]) and pd.isna(result.loc[2, "Promoter holding"])
    assert "Industry" not in result.columns  # only the six ownership columns are merged


def test_merge_ownership_data_missing_sheet_gives_na_columns_and_na_gates():
    universe = make_universe_df([{"Symbol": "AAA", "Industry": "Ind X"}])
    result = merge_ownership_data(universe, _ownership_sheets(None))
    for col in ["Owner type", "Group", "Diversified / holdco", "Promoter holding",
                "Pledged percentage", "Change in promoter holding"]:
        assert col in result.columns and result[col].isna().all()
    funnel = nalanda_funnel(result, {"d1_enabled": False, "o5_enabled": False, "roce_filter": None})
    for key in ["O1", "O2", "O3", "O4"]:
        assert pd.isna(funnel["gates"][key][0].iloc[0])
    assert pd.isna(funnel["risk"].iloc[0])


def test_merge_ownership_data_missing_single_column():
    universe = pd.DataFrame({"Symbol": ["AAA"]})
    industry = pd.DataFrame({"Symbol": ["AAA"], "Owner type": ["Indian promoter"], "Promoter holding": [40.0]})
    result = merge_ownership_data(universe, _ownership_sheets(industry))
    assert result["Pledged percentage"].isna().all()
    assert result.loc[0, "Promoter holding"] == 40.0
    passes, detail = _gate(result, "O3")
    assert pd.isna(passes.iloc[0]) and detail.iloc[0] == "pledged percentage missing"


def test_merge_ownership_data_strips_and_matches_case_insensitively():
    universe = pd.DataFrame({"Symbol": ["A", "B", "C", "D", "E"]})
    industry = pd.DataFrame({
        "Symbol": ["A", "B", "C", "D", "E"],
        "Owner type": ["  government ", "indian PROMOTER", "MNC Subsidiary", "Trust", "   "],
        "Diversified / holdco": [" y ", "n", "Y", "", None],
        "Group": [" Tata ", "", None, "x", "y"],
    })
    result = merge_ownership_data(universe, _ownership_sheets(industry))
    assert list(result["Owner type"][:4]) == ["Government", "Indian promoter", "MNC subsidiary", "Trust"]
    assert pd.isna(result.loc[4, "Owner type"])
    assert list(result["Diversified / holdco"][:3]) == ["Y", "N", "Y"]
    assert pd.isna(result.loc[3, "Diversified / holdco"]) and pd.isna(result.loc[4, "Diversified / holdco"])
    assert result.loc[0, "Group"] == "Tata" and pd.isna(result.loc[1, "Group"])


def test_merge_ownership_data_coerces_non_numeric_values():
    universe = pd.DataFrame({"Symbol": ["A", "B", "C"]})
    industry = pd.DataFrame({
        "Symbol": ["A", "B", "C"],
        "Promoter holding": [" 45.5 ", "abc", 30],
        "Pledged percentage": ["-", "2", None],
        "Change in promoter holding": ["-1.25", "n/a", 0],
    })
    result = merge_ownership_data(universe, _ownership_sheets(industry))
    assert result.loc[0, "Promoter holding"] == 45.5
    assert pd.isna(result.loc[1, "Promoter holding"])
    assert pd.isna(result.loc[0, "Pledged percentage"]) and result.loc[1, "Pledged percentage"] == 2.0
    assert result.loc[0, "Change in promoter holding"] == -1.25 and pd.isna(result.loc[1, "Change in promoter holding"])


# O1

def test_o1_each_reason_on_and_off():
    universe = _funnel_universe([
        {"Symbol": "GOV", "owner": "Government"},
        {"Symbol": "MNC", "owner": "MNC subsidiary"},
        {"Symbol": "HOLD", "diversified": "Y"},
        {"Symbol": "OK"},
    ])
    passes, detail = _gate(universe, "O1")
    assert list(passes) == [False, False, False, True]
    assert list(detail[:3]) == ["Government", "MNC subsidiary", "Diversified / holdco"]

    assert list(_gate(universe, "O1", o1_government=False)[0]) == [True, False, False, True]
    assert list(_gate(universe, "O1", o1_mnc=False)[0]) == [False, True, False, True]
    assert list(_gate(universe, "O1", o1_diversified=False)[0]) == [False, False, True, True]


def test_o1_records_every_reason_that_triggered():
    universe = _funnel_universe([{"Symbol": "GOVHOLD", "owner": "Government", "diversified": "Y"}])
    passes, detail = _gate(universe, "O1")
    assert passes.iloc[0] is False
    assert detail.iloc[0] == "Government; Diversified / holdco"


def test_o1_unknown_or_blank_owner_type_is_na():
    universe = _funnel_universe([{"Symbol": "UNK", "owner": "Trust"}, {"Symbol": "BLANK", "owner": pd.NA}])
    passes, detail = _gate(universe, "O1")
    assert passes.isna().all()
    assert detail.iloc[0] == "unknown owner type 'Trust'"
    assert detail.iloc[1] == "owner type missing"


# O2-O4

def test_o2_not_applicable_owner_types_pass():
    universe = _funnel_universe([
        {"Symbol": "NOPROM", "owner": "No promoter", "holding": 0.0},
        {"Symbol": "PE", "owner": "PE / financial investor", "holding": 10.0},
        {"Symbol": "GOV", "owner": "Government", "holding": 5.0},
    ])
    passes, detail = _gate(universe, "O2")
    assert (passes == True).all()  # noqa: E712
    assert detail.str.startswith("n/a").all()


def test_o2_boundary_and_missing():
    universe = _funnel_universe([
        {"Symbol": "EXACT", "holding": 26.0},
        {"Symbol": "BELOW", "holding": 25.99},
        {"Symbol": "FOREIGN", "owner": "Foreign promoter (non-MNC)", "holding": 20.0},
        {"Symbol": "MISSING", "holding": np.nan},
    ])
    passes, detail = _gate(universe, "O2")
    assert passes.iloc[0] is True
    assert passes.iloc[1] is False and detail.iloc[1].startswith("Promoter holding 26.0%")
    assert passes.iloc[2] is False  # non-MNC foreign promoters are tested too
    assert pd.isna(passes.iloc[3])


def test_o3_pledging_boundary_not_applicable_and_missing():
    universe = _funnel_universe([
        {"Symbol": "EXACT", "pledge": 5.0},
        {"Symbol": "ABOVE", "pledge": 18.0},
        {"Symbol": "NOPROM", "owner": "No promoter", "holding": 0.0, "pledge": np.nan},
        {"Symbol": "MISSING", "pledge": np.nan},
        {"Symbol": "NOHOLD", "holding": np.nan},
    ])
    passes, detail = _gate(universe, "O3")
    assert passes.iloc[0] is True
    assert passes.iloc[1] is False and detail.iloc[1] == "Pledge 18.0%"
    assert passes.iloc[2] is True and detail.iloc[2] == "n/a (no promoter holding)"
    assert pd.isna(passes.iloc[3]) and pd.isna(passes.iloc[4])


def test_o4_selling_boundary_not_applicable_and_missing():
    universe = _funnel_universe([
        {"Symbol": "EXACT", "change": -5.0},
        {"Symbol": "SOLD", "change": -5.01},
        {"Symbol": "BOUGHT", "change": 3.0},
        {"Symbol": "NOPROM", "owner": "No promoter", "holding": 0.0, "change": -20.0},
        {"Symbol": "MISSING", "change": np.nan},
    ])
    passes, detail = _gate(universe, "O4")
    assert list(passes[:4]) == [True, False, True, True]
    assert detail.iloc[1] == "Promoter selling -5.0pp"
    assert pd.isna(passes.iloc[4])


# C-score components

def _cscore_tables(is_values: dict, bs_values: dict, periods=("26", "25"), bs_periods=None):
    is_table = pd.DataFrame(is_values, index=list(periods)).T
    bs_table = pd.DataFrame(bs_values, index=list(bs_periods or periods)).T
    return is_table, bs_table


_FLAT_IS = {"Rev": [1000.0, 1000.0], "Exp": [800.0, 800.0], "Net": [100.0, 100.0], "Dep": [50.0, 50.0]}
_FLAT_BS = {
    "CFO": [120.0, 120.0], "Rec": [100.0, 100.0], "Inv": [80.0, 80.0], "OA": [400.0, 400.0],
    "Cash": [50.0, 50.0], "NB": [500.0, 500.0], "WIP": [0.0, 0.0], "Invest": [0.0, 0.0],
}


def _components(is_changes=None, bs_changes=None, bs_periods=None, bs_base=None):
    is_values = {k: list(v) for k, v in _FLAT_IS.items()}
    bs_values = {k: list(v) for k, v in (bs_base or _FLAT_BS).items()}
    for k, v in (is_changes or {}).items():
        is_values[k] = v
    for k, v in (bs_changes or {}).items():
        bs_values[k] = v
    is_table, bs_table = _cscore_tables(is_values, bs_values, bs_periods=bs_periods)
    return cscore_components(is_table, bs_table)


def test_cscore_flat_company_has_no_red_flags():
    result = _components()
    assert list(result.index) == CSCORE_COMPONENTS
    assert all(result.loc[c, "26"] is False for c in CSCORE_COMPONENTS)
    assert result["25"].isna().all()  # oldest year: nothing to compare against


@pytest.mark.parametrize("component, is_changes, bs_changes", [
    ("C1", {"Net": [130.0, 100.0]}, {}),                       # Net - CFO: 10 vs -20
    ("C2", {}, {"Rec": [150.0, 100.0]}),                       # receivable days up
    ("C3", {}, {"Inv": [120.0, 80.0]}),                        # inventory days up
    ("C4", {}, {"OA": [500.0, 400.0]}),                        # other current assets up
    ("C5", {"Dep": [40.0, 50.0]}, {}),                         # depreciation / NB down
    ("C6", {}, {"NB": [600.0, 500.0], "OA": [400.0, 400.0]}),  # TA 1000 vs 900: +11%
])
def test_cscore_each_component_flag_present(component, is_changes, bs_changes):
    result = _components(is_changes, bs_changes)
    assert result.loc[component, "26"] is True


@pytest.mark.parametrize("component, is_changes, bs_changes", [
    ("C1", {"Net": [90.0, 100.0]}, {}),
    ("C2", {}, {"Rec": [90.0, 100.0]}),
    ("C3", {}, {"Inv": [70.0, 80.0]}),
    ("C4", {}, {"OA": [380.0, 400.0]}),
    ("C5", {"Dep": [60.0, 50.0]}, {}),
    ("C6", {}, {"NB": [540.0, 500.0]}),  # TA 940 vs 900: +4.4%, under 10%
])
def test_cscore_each_component_flag_absent(component, is_changes, bs_changes):
    result = _components(is_changes, bs_changes)
    assert result.loc[component, "26"] is False


@pytest.mark.parametrize("component, is_changes, bs_changes", [
    ("C1", {"Net": [np.nan, 100.0]}, {}),       # missing input
    ("C2", {"Rev": [0.0, 1000.0]}, {}),         # zero revenue
    ("C3", {"Exp": [800.0, 0.0]}, {}),          # zero expenses in the prior year
    ("C4", {"Rev": [-5.0, 1000.0]}, {}),        # negative revenue
    ("C5", {}, {"NB": [0.0, 500.0]}),           # zero net block
    ("C6", {}, {"NB": [500.0, -400.0], "OA": [400.0, 0.0]}),  # prior TA <= 0
])
def test_cscore_each_component_na_from_bad_denominator_or_missing(component, is_changes, bs_changes):
    result = _components(is_changes, bs_changes)
    assert pd.isna(result.loc[component, "26"])


def test_cscore_zero_receivables_and_inventory_are_real_zeros():
    result = _components(bs_changes={"Rec": [0.0, 0.0], "Inv": [0.0, 0.0]})
    assert result.loc["C2", "26"] is False and result.loc["C3", "26"] is False


def test_cscore_front_loaded_h1_bs_column_does_not_shift_the_series():
    # A "27H1" BS column with wild values in front: every component must
    # still compare FY26 with FY25, exactly as without it.
    with_h1 = {k: [v[0] * 7 + 13, *v] for k, v in _FLAT_BS.items()}
    with_h1["Rec"] = [999.0, 150.0, 100.0]  # FY26 receivables up -> C2 flags
    with_h1["CFO"] = [5.0, 120.0, 120.0]
    result = _components(bs_periods=("27H1", "26", "25"), bs_base=with_h1)
    assert list(result.columns) == ["26", "25"]
    assert result.loc["C2", "26"] is True
    assert result.loc["C1", "26"] is False  # the H1 CFO (5) was not used
    assert all(result.loc[c, "26"] is False for c in ["C3", "C4", "C5", "C6"])


def test_build_universe_cache_stores_cscore_flags_as_nullable_boolean():
    years = ["26", "25", "24"]
    sheets = {
        "Industry": pd.DataFrame({
            "Symbol": ["CCC"], "Basic Industry": ["B"], "Industry": ["I"], "Sector": ["S"],
            "Macro-economic Sector": ["M"],
        }),
        "Quarter": make_wide_sheet("CCC", {"Rev": [50.0] * 4, "Exp": [30.0] * 4, "OI": [0.0] * 4,
                                           "Int": [0.0] * 4, "Dep": [2.0] * 4, "Net": [5.0] * 4},
                                   ["Q127", "Q426", "Q326", "Q226"]),
        "IS": make_wide_sheet("CCC", {"Rev": [1000.0] * 3, "Exp": [800.0] * 3, "OI": [0.0] * 3, "Int": [0.0] * 3,
                                      "Dep": [50.0] * 3, "Net": [100.0] * 3, "Div": [0.0] * 3}, years),
        "BS": make_wide_sheet("CCC", {"Rec": [150.0, 100.0, 100.0], "Inv": [80.0] * 3, "OA": [400.0] * 3,
                                      "Cash": [50.0] * 3, "NB": [500.0] * 3, "WIP": [0.0] * 3,
                                      "Invest": [0.0] * 3, "CFO": [120.0] * 3, "NOS": [10.0] * 3,
                                      "Eq": [100.0] * 3, "Res": [400.0] * 3, "Borr": [0.0] * 3,
                                      "OL": [0.0] * 3}, years),
    }
    result = build_universe_cache(sheets)
    assert str(result["CScore C2 Y1"].dtype) == "boolean"
    assert result.loc[0, "CScore C2 Y1"] == True  # noqa: E712
    assert result.loc[0, "CScore C2 Y2"] == False  # noqa: E712
    assert pd.isna(result.loc[0, "CScore C2 Y3"])  # FY24 has no FY23 to compare with
    assert result.loc[0, "NetWorth Y3 (Cr)"] == 500.0


# O5 verdict

@pytest.mark.parametrize("years_state", list(product(["F", "ok", "U"], repeat=3)))
def test_o5_verdict_every_flagged_unknown_combination(years_state):
    score = {"F": 5, "ok": 1, "U": pd.NA}
    scores = pd.DataFrame({f"C-score Y{k}": pd.array([score[s]], dtype="Int64") for k, s in enumerate(years_state, 1)})
    verdict = cscore_verdict(scores, cutoff=4, min_flagged=2, years=3).iloc[0]
    flagged, unknown = years_state.count("F"), years_state.count("U")
    if flagged >= 2:
        assert verdict is False
    elif flagged + unknown < 2:
        assert verdict is True
    else:
        assert pd.isna(verdict)


def test_o5_c6_toggle_changes_score_and_cutoff():
    # C1-C3 and C6 flagged in Y1 and Y2: 3 of 5 without C6, 4 of 6 with it.
    flags = {f"{c} Y{k}": True for c in ["C1", "C2", "C3", "C6"] for k in [1, 2]}
    universe = _funnel_universe([{"Symbol": "AAA", "cscore": flags}])
    assert _gate(universe, "O5")[0].iloc[0] is True                                  # 3 < 4
    assert _gate(universe, "O5", o5_use_c6=True, o5_cutoff=5)[0].iloc[0] is True     # 4 < 5
    passes, detail = _gate(universe, "O5", o5_use_c6=True, o5_cutoff=4)
    assert passes.iloc[0] is False and "Y1 4, Y2 4, Y3 0" in detail.iloc[0]
    scores = nalanda_funnel(universe, {"o5_use_c6": True})["cscore_scores"]
    assert list(scores.iloc[0]) == [4, 4, 0]


def test_o5_financial_sector_is_not_applicable():
    flags = {f"{c} Y{k}": True for c in CSCORE_COMPONENTS for k in [1, 2, 3]}
    universe = _funnel_universe([{"Symbol": "BANK", "sector": "Financial Services", "cscore": flags}])
    passes, detail = _gate(universe, "O5")
    assert passes.iloc[0] is True and detail.iloc[0] == "n/a (financial)"


def test_o5_missing_cache_columns_give_na():
    universe = make_universe_df([{"Symbol": "AAA", "Industry": "Ind X"}])  # no CScore columns at all
    assert pd.isna(_gate(universe, "O5")[0].iloc[0])


# D1

def test_d1_financial_is_not_applicable():
    universe = _funnel_universe([{"Symbol": "BANK", "sector": "Financial Services", "debt_equity": 900.0}])
    passes, detail = _gate(universe, "D1")
    assert passes.iloc[0] is True and detail.iloc[0] == "n/a (financial)"


@pytest.mark.parametrize("mode", ["D/E", "Net cash"])
def test_d1_negative_net_worth_fails_in_both_modes(mode):
    universe = _funnel_universe([{"Symbol": "NEG", "net_worth_y1": -10.0, "debt_equity": -50.0, "borr_y1": 0.0}])
    passes, detail = _gate(universe, "D1", d1_mode=mode)
    assert passes.iloc[0] is False and detail.iloc[0] == "Net worth ≤ 0"


def test_d1_de_exactly_at_threshold_passes():
    universe = _funnel_universe([{"Symbol": "EXACT", "debt_equity": 30.0}, {"Symbol": "OVER", "debt_equity": 30.01}])
    passes, detail = _gate(universe, "D1")
    assert list(passes) == [True, False]
    assert detail.iloc[1] == "D/E 0.30x (> 0.30x)"


def test_d1_net_cash_mode_borrowings_equal_to_cash_passes():
    universe = _funnel_universe([
        {"Symbol": "EQUAL", "borr_y1": 200.0, "cash_latest": 200.0, "debt_equity": 300.0},
        {"Symbol": "MORE", "borr_y1": 201.0, "cash_latest": 200.0, "debt_equity": 0.0},
    ])
    passes, _ = _gate(universe, "D1", d1_mode="Net cash")
    assert list(passes) == [True, False]


def test_d1_every_year_fails_a_bad_year_inside_n_and_ignores_years_outside():
    inside = [10.0, 10.0, 50.0, 10.0, 10.0, 10.0, 10.0, 10.0, 10.0, 10.0]   # Y3 bad
    outside = [10.0] * 5 + [90.0] * 5                                       # Y6-Y10 bad
    neg_nw = [1000.0, 1000.0, 1000.0, -5.0] + [1000.0] * 6                  # Y4 net worth <= 0
    universe = _funnel_universe([
        {"Symbol": "INSIDE", "de_years": inside},
        {"Symbol": "OUTSIDE", "de_years": outside},
        {"Symbol": "NEGNW", "net_worth_years": neg_nw},
    ])
    assert list(_gate(universe, "D1")[0]) == [True, True, True]  # toggle off: latest year only
    passes, detail = _gate(universe, "D1", d1_every_year=True, d1_every_year_n=5)
    assert list(passes) == [False, True, False]
    assert detail.iloc[0].endswith("in Y3") and detail.iloc[2].endswith("in Y4")


# Combining the gates

def test_risk_gates_and_combination_across_all_six_including_a_disabled_gate():
    universe = _funnel_universe([
        {"Symbol": "CLEAN"},
        {"Symbol": "PLEDGED", "pledge": 40.0},
        {"Symbol": "UNKNOWN", "owner": "Trust"},
        {"Symbol": "UNKNOWN_AND_DEBT", "owner": "Trust", "debt_equity": 90.0},
    ])
    funnel = nalanda_funnel(universe, {"roce_filter": None})
    assert funnel["risk"].iloc[0] is True
    assert funnel["risk"].iloc[1] is False
    assert pd.isna(funnel["risk"].iloc[2])         # NA with no definite fail elsewhere
    assert funnel["risk"].iloc[3] is False         # a definite fail beats NA
    assert funnel["failed_because"].iloc[1] == "Pledge 40.0%"
    assert funnel["failed_because"].iloc[2] == "not enough data: O1, O2"
    assert funnel["failed_because"].iloc[3] == "D/E 0.90x (> 0.30x)"

    off = nalanda_funnel(universe, {"roce_filter": None, "o3_enabled": False})
    assert off["risk"].iloc[1] is True
    assert (off["gates"]["O3"][0] == True).all()  # noqa: E712 (disabled = True for everyone)
    assert len(NALANDA_RISK_GATES) == 6


# Funnel

def _funnel_mix() -> pd.DataFrame:
    return _funnel_universe([
        {"Symbol": "BOTH"},                                              # passes everything
        {"Symbol": "RISKY", "owner": "Government"},                      # fails risk gates
        {"Symbol": "WEAKROCE", "roce_ex_cash": [35.0] * 9 + [12.0]},     # one bad ROCE ex-cash year
        {"Symbol": "LOWROCE", "roce_ex_cash": [15.0] * 10},              # fails every-year and median
        {"Symbol": "NODATA", "owner": pd.NA},                            # risk gates NA
    ])


@pytest.mark.parametrize("roce_filter", NALANDA_FUNNEL_ROCE_FILTERS)
def test_funnel_final_is_risk_and_roce_for_each_filter(roce_filter):
    universe = _funnel_mix()
    funnel = nalanda_funnel(universe, {"roce_filter": roce_filter})
    if roce_filter is None:
        assert funnel["roce"] is None
        assert funnel["final"].equals(funnel["risk"])
    else:
        assert funnel["final"].equals(and_tri_state(funnel["risk"], funnel["roce"]))
        config = MOAT_METRIC_CONFIG[roce_filter]
        expected = metric_moat_passes(
            universe, config["row"], pd.Series(config["default"], index=universe.index),
            config["direction"], config["consistency"],
        )
        assert funnel["roce"].equals(expected)


def test_funnel_known_outcomes_and_failed_because_text():
    funnel = nalanda_funnel(_funnel_mix(), {})  # default: Nalanda's F (10Y) > 20%
    assert list(funnel["final"][:4]) == [True, False, False, False]
    assert funnel["failed_because"].iloc[1] == "Government"
    assert funnel["failed_because"].iloc[2] == "ROCE ex-cash not above 20% in 1/10 yrs (low 12.0%)"
    median = nalanda_funnel(_funnel_mix(), {"roce_filter": "NalandaFMedian"})
    assert median["final"].iloc[2] is True  # one bad year doesn't move the median
    assert median["failed_because"].iloc[3] == "ROCE ex-cash median 15.0%"


def test_funnel_counts_add_up():
    funnel = nalanda_funnel(_funnel_mix(), {})
    counts = nalanda_funnel_counts(funnel)
    assert counts["total"] == 5
    assert counts["risk_pass"] + counts["risk_fail"] + counts["risk_unknown"] == counts["total"]
    assert counts["final_pass"] <= counts["risk_pass"]
    assert counts == {**counts, "risk_pass": 3, "risk_fail": 1, "risk_unknown": 1, "final_pass": 1}
    assert counts["gate_fails"]["O1"] == 1 and sum(counts["gate_fails"].values()) == 1


def test_funnel_view_masks_and_table():
    universe = _funnel_mix()
    funnel = nalanda_funnel(universe, {})
    symbols = {show: list(universe.loc[nalanda_funnel_view_mask(funnel, show), "Symbol"])
               for show in NALANDA_FUNNEL_SHOW_OPTIONS}
    assert symbols["Final list"] == ["BOTH"]
    assert symbols["Failed risk gates"] == ["RISKY"]
    assert symbols["Passed risk gates, failed ROCE"] == ["WEAKROCE", "LOWROCE"]
    assert symbols["Not enough data"] == ["NODATA"]
    assert len(symbols["All"]) == 5

    table = nalanda_funnel_table(universe, funnel)
    for col in ["Symbol", "Industry", "Owner type", "Group", "Promoter holding", "Pledged percentage",
                "Change in promoter holding", "C-score Y1", "C-score Y2", "C-score Y3",
                "O1 Unaligned owner", "D1 Debt", "Risk gates passed", "Nalanda's F (10Y)",
                "Nalanda's F (10Y) – lowest year (%)", "ROCEExCash Y10 (%)", "Final", "Failed because"]:
        assert col in table.columns
    assert table.loc[2, "Nalanda's F (10Y) – lowest year (%)"] == 12.0


def test_funnel_threshold_is_independent_of_the_nalanda_f_tab():
    universe = _funnel_universe([{"Symbol": "AAA"}])  # ROCEExCash 35% every year
    base_state = {"NalandaFAllYears_use_industry_saved": False}

    tab_strict = resolve_overrides({**base_state, "NalandaFAllYears_manual_saved": 50,
                                    "nalanda_funnel_NalandaFAllYears_manual_saved": 10})
    shared = compute_universe_screens(universe, tab_strict)
    assert shared["moat"]["NalandaFAllYears"][1].iloc[0] is False  # tab: 35 is not above 50
    assert shared["nalanda_funnel"]["roce"].iloc[0] is True        # funnel: 35 is above 10
    assert tab_strict["NalandaFAllYears"]["manual"] == 50

    funnel_strict = resolve_overrides({**base_state, "NalandaFAllYears_manual_saved": 10,
                                       "nalanda_funnel_NalandaFAllYears_manual_saved": 50})
    shared = compute_universe_screens(universe, funnel_strict)
    assert shared["moat"]["NalandaFAllYears"][1].iloc[0] is True
    assert shared["nalanda_funnel"]["roce"].iloc[0] is False
    assert funnel_strict["NalandaFAllYears"]["manual"] == 10
    assert funnel_strict["nalanda_funnel"]["roce_threshold"] == 50


def test_resolve_overrides_nalanda_funnel_defaults_and_saved_values():
    defaults = resolve_overrides({})["nalanda_funnel"]
    assert defaults["roce_filter"] == "NalandaFAllYears" and defaults["roce_threshold"] == 20
    assert defaults["o2_min_holding"] == 26.0 and defaults["d1_mode"] == "D/E"
    custom = resolve_overrides({
        "nalanda_funnel_roce_filter_saved": None, "nalanda_funnel_o3_max_pledge_saved": 12.0,
    })["nalanda_funnel"]
    assert custom["roce_filter"] is None and custom["roce_threshold"] is None
    assert custom["o3_max_pledge"] == 12.0


def test_evaluate_screens_and_company_summary_report_the_funnel():
    universe = _funnel_mix()
    result = evaluate_screens_for_company(universe, "RISKY", {})
    rows = result.set_index("Filter")
    assert rows.loc["Nalanda Risk Gates", "Passes"] is False and rows.loc["Nalanda Risk Gates", "Detail"] == "Government"
    assert rows.loc["Nalanda Final", "Group"] == "Nalanda Funnel"
    assert rows.loc["Nalanda's F (10Y)", "Group"] == "Nalanda's F"  # the four Nalanda's F rows stay

    summary = nalanda_company_summary(universe, "RISKY", {})
    assert summary["Owner type"] == "Government" and summary["risk"] is False
    assert summary["failed_because"] == "Government" and summary["C-score Y1"] == 0
    assert nalanda_company_summary(universe, "NOT_THERE", {}) is None


def test_evaluate_screens_for_company_magic_formula_explains_new_exclusions():
    universe = make_universe_df([
        {"Symbol": "BANKCO", "Industry": "Banks", "sector": "Financial Services"},
        {"Symbol": "CASHCO", "Industry": "Ind X", "cash_latest": 5000.0},
        {"Symbol": "LOSSCO", "Industry": "Ind X", "pbit": -10.0},
    ])
    overrides = _default_overrides()
    overrides["magic_formula"] = {"min_market_cap": 0.0}
    details = {}
    for symbol in ["BANKCO", "CASHCO", "LOSSCO"]:
        result = evaluate_screens_for_company(universe, symbol, overrides)
        row = result[result["Filter"] == "Magic Formula – Ex Cash"].iloc[0]
        assert pd.isna(row["Passes"])
        details[symbol] = row["Detail"]
    assert "Financial Services sector" in details["BANKCO"]
    assert "net cash exceeds market cap" in details["CASHCO"]
    assert "operating EBIT" in details["LOSSCO"]


# --- Portfolio holdings redesign: rupee formats, earnings PE, gain split, size bands ---

from tables import inr, inr_short  # noqa: E402


def _holdings(rows):
    return pd.DataFrame(rows, columns=["Symbol", "Invested", "Current Value", "Gain/Loss"])


@pytest.mark.parametrize("value, plain, signed", [
    (0, "₹0", "₹0"), (-0.3, "₹0", "₹0"), (999, "₹999", "+₹999"), (1000, "₹1,000", "+₹1,000"),
    (123456, "₹1,23,456", "+₹1,23,456"), (12345678, "₹1,23,45,678", "+₹1,23,45,678"),
    (-1997.45, "−₹1,997", "−₹1,997"), (float("nan"), "—", "—"),
])
def test_inr_groups_in_lakhs_and_crores(value, plain, signed):
    assert inr(value) == plain
    assert inr(value, signed=True) == signed


def test_inr_short_picks_the_unit():
    assert inr_short(99_999) == "₹99,999"
    assert inr_short(100_000) == "₹1.00 L"
    assert inr_short(5_500_000) == "₹55.00 L"
    assert inr_short(9_999_999) == "₹1.00 Cr"  # never "₹100.00 L"
    assert inr_short(-250_000, signed=True) == "−₹2.50 L"


def test_earnings_pe_is_value_over_earnings_and_skips_loss_makers():
    holdings = pd.DataFrame({"Current Value": [1200.0, 800.0, 500.0], "PE": [20.0, 40.0, 0.0]})
    pe, used, coverage = portfolio_earnings_pe(holdings)
    assert pe == pytest.approx(2000 / (60 + 20))  # 25.0, not the weighted average 28.0
    assert (used, coverage) == (2, pytest.approx(80.0))


def test_earnings_pe_no_usable_pe_is_nan():
    pe, used, coverage = portfolio_earnings_pe(pd.DataFrame({"Current Value": [100.0], "PE": [float("nan")]}))
    assert pd.isna(pe) and used == 0 and coverage == 0


def test_gain_split_drivers_come_from_gain_not_size():
    # C is the smallest holding but the second-biggest gain, so it must be a driver.
    h = _holdings([["A", 100, 500, 400], ["B", 290, 300, 10], ["C", 20, 100, 80], ["D", 90, 100, 10]])
    split = portfolio_gain_split(h, drivers=2, top=3)
    assert split["Group"].tolist() == ["A", "C", "Rest of top 3", "Other 1"]
    assert split["Holdings"].tolist() == [1, 1, 1, 1]
    assert split["Value share (%)"].tolist() == pytest.approx([50, 10, 30, 10])
    assert split["Gain share (%)"].tolist() == pytest.approx([80, 16, 2, 2])


def test_gain_split_net_loss_has_no_gain_share():
    h = _holdings([["A", 600, 500, -100], ["B", 90, 100, 10]])
    split = portfolio_gain_split(h)
    assert split["Group"].tolist() == ["B", "Rest of top 10"]
    assert split["Gain share (%)"].isna().all()


def test_size_bands_and_summary():
    h = _holdings([["A", 400, 600, 200], ["B", 400, 300, -100], ["C", 90, 95, 5], ["D", 10, 5, -5]])
    assert portfolio_size_band(h, top=2).tolist() == ["Top 10", "Top 10", "1% and above", "Under 1%"]
    summary = portfolio_size_summary(h, top=2).set_index("Size")
    assert summary["Holdings"].tolist() == [2, 1, 1]
    assert summary["Value share (%)"].tolist() == pytest.approx([90, 9.5, 0.5])
    assert summary["Gain share (%)"].tolist() == pytest.approx([100, 5, -5])
    assert summary.loc["Top 10", "Gain (%)"] == pytest.approx(12.5)


def test_size_summary_drops_empty_bands():
    assert portfolio_size_summary(_holdings([["A", 1, 2, 1]]))["Size"].tolist() == ["Top 10"]


# --- portfolio quality -------------------------------------------------------------

def _quality_universe():
    """AAA, BBB, EEE, FFF are ordinary companies, CCC a lender, NEG has negative net worth."""
    symbols = ["AAA", "BBB", "EEE", "FFF", "CCC", "NEG"]
    data = {
        "Symbol": symbols,
        "Macro-economic Sector": ["Industrials"] * 4 + ["Financial Services", "Industrials"],
        "Rev 10Y CAGR (%)": [10.0] * 6,
        "Net 10Y CAGR (%)": [10.0] * 6,
        "SSGR (%)": [5.0, 5.0, 5.0, 5.0, 5000.0, 5.0],
        "DebtEquity Latest (%)": [10.0, 50.0, 30.0, 40.0, 900.0, -500.0],
        "InterestCoverage Latest (x)": [5.0] * 6,
        "CurrentRatio Latest (x)": [2.0] * 6,
    }
    for y in range(1, 11):
        data[f"ROCE Y{y} (%)"] = [30.0, 12.0, 8.0, 10.0, 6.0, float("nan")]
        data[f"ROE Y{y} (%)"] = [20.0, 10.0, 8.0, 9.0, 15.0, 200.0]
        data[f"NetWorth Y{y} (Cr)"] = [100.0, 100.0, 100.0, 100.0, 100.0, -50.0]
        for row in ("ROCEExCash", "OPM", "NPM"):
            data[f"{row} Y{y} (%)"] = [10.0] * 6
    return pd.DataFrame(data)


def _quality_inputs():
    holdings = pd.DataFrame({
        "Symbol": ["AAA", "BBB", "CCC", "NEG", "ZZZ"],  # ZZZ isn't in the universe
        "Industry": ["X"] * 5,
        "Current Value": [500.0, 200.0, 200.0, 60.0, 40.0],
        "Weight (%)": [50.0, 20.0, 20.0, 6.0, 4.0],
    })
    universe = mask_negative_net_worth(_quality_universe())
    return portfolio_quality_frame(holdings, universe), universe


def test_value_weighted_median_ignores_an_extreme_value():
    weights = pd.Series([40.0, 40.0, 20.0])
    assert value_weighted_median(pd.Series([10.0, 20.0, 5000.0]), weights) == 20.0
    assert value_weighted_median(pd.Series([10.0, 20.0, 21.0]), weights) == 20.0


def test_value_weighted_median_skips_missing_and_unweighted_values():
    values = pd.Series([1.0, float("nan"), 3.0, 99.0])
    assert value_weighted_median(values, pd.Series([1.0, 50.0, 2.0, 0.0])) == 3.0
    assert pd.isna(value_weighted_median(pd.Series([float("nan")]), pd.Series([1.0])))


def test_mask_negative_net_worth_blanks_roe_and_debt_only_there():
    original = _quality_universe()
    masked = mask_negative_net_worth(original).set_index("Symbol")
    assert pd.isna(masked.loc["NEG", "ROE Y1 (%)"]) and pd.isna(masked.loc["NEG", "DebtEquity Latest (%)"])
    assert masked.loc["AAA", "ROE Y1 (%)"] == 20.0
    assert original["ROE Y1 (%)"].notna().all()  # the caller's frame is untouched


def test_portfolio_roce_bands():
    quality, _ = _quality_inputs()
    bands = portfolio_roce_bands(quality).set_index("Band")
    assert bands.index.tolist() == ["20% and above", "10% to 20%", "Financials", "No ROCE"]  # "Below 10%" is empty
    assert bands["Holdings"].tolist() == [1, 1, 1, 2]
    assert bands["Value share (%)"].tolist() == pytest.approx([50, 20, 20, 10])
    assert bands.loc["No ROCE", "Largest"] == "NEG"


@pytest.mark.parametrize("roce, band", [(9.99, "Below 10%"), (10.0, "10% to 20%"), (20.0, "20% and above")])
def test_portfolio_quality_frame_band_edges(roce, band):
    universe = _quality_universe()
    universe.loc[0, "ROCE Y1 (%)"] = roce
    holdings = pd.DataFrame({"Symbol": ["AAA"], "Industry": ["X"], "Current Value": [1.0], "Weight (%)": [100.0]})
    assert portfolio_quality_frame(holdings, universe)["Band"].tolist() == [band]


def test_portfolio_quality_table_leaves_out_financials():
    quality, universe = _quality_inputs()
    table = portfolio_quality_table(quality, universe, financial=False).set_index("Measure")
    assert table.loc["ROCE", "Yours"] == 30.0  # 500 of the 700 with a ROCE
    assert table.loc["ROCE", "All listed"] == 11.0  # median of 30, 12, 8, 10
    assert table.loc["ROCE", "Ahead (%)"] == pytest.approx(100.0)
    assert table.loc["ROCE", "Coverage"] == "2 of 4"
    assert table.loc["SSGR", "Yours"] == 5.0  # the lender's 5000 never enters
    # Debt: lower is better, and NEG's negative ratio doesn't count as "less debt".
    assert table.loc["Debt to equity", "All listed"] == 35.0
    assert table.loc["Debt to equity", "Ahead (%)"] == pytest.approx(500 / 700 * 100)


def test_portfolio_quality_table_for_financials():
    quality, universe = _quality_inputs()
    table = portfolio_quality_table(quality, universe, financial=True).set_index("Measure")
    assert table.index.tolist() == ["ROE", "Net margin", "Revenue growth, 10Y", "Profit growth, 10Y"]
    assert table.loc["ROE", "Yours"] == 15.0
    assert table.loc["ROE", "Ahead (%)"] == 0.0  # equal to the typical one isn't ahead


def test_portfolio_quality_table_with_no_matching_holdings_is_nan():
    quality, universe = _quality_inputs()
    table = portfolio_quality_table(quality[quality["Financial"]], universe, financial=False)
    assert table["Yours"].isna().all() and table["Ahead (%)"].isna().all()


def test_portfolio_quality_trend_is_chronological_with_real_years():
    quality, universe = _quality_inputs()
    universe.loc[universe["Symbol"] == "AAA", "ROCE Y10 (%)"] = 3.0
    quality.loc[quality["Symbol"] == "AAA", "ROCE Y10 (%)"] = 3.0
    trend = portfolio_quality_trend(quality, universe, "ROCE", [f"FY{y}" for y in range(26, 16, -1)])
    assert trend.index.tolist() == [f"FY{y}" for y in range(17, 27)]
    assert trend.loc["FY17", "Yours"] == 3.0 and trend.loc["FY26", "Yours"] == 30.0
    assert trend.loc["FY26", "All listed"] == 11.0


def test_screen_family_scores_count_true_only():
    overlay = pd.DataFrame({"Symbol": ["AAA"], **{label: [pd.NA] for label, _ in SCREEN_LABELS}})
    moats = [label for label, group in SCREEN_LABELS if group == "Moats"]
    overlay[moats[0]], overlay[moats[1]] = True, False
    overlay["Market Share – Declining"] = True  # not a quality check, so never counted
    scores = screen_family_scores(overlay).iloc[0]
    assert (scores["Moats"], scores["Nalanda's F"], scores["Vijay Malik Pro"]) == (1, 0, 0)


# --- portfolio diversification -------------------------------------------------------

def _div_holdings():
    return pd.DataFrame({
        "Symbol": ["AAA", "BBB", "CCC"],
        "Industry": ["Banks", "Finance", "Steel"],
        "Invested": [400.0, 100.0, 300.0],
        "Current Value": [500.0, 300.0, 200.0],
        "Gain/Loss": [100.0, 200.0, -100.0],
        "Weight (%)": [50.0, 30.0, 20.0],
    })


def _div_industry_sheet():
    return pd.DataFrame({
        "Symbol": ["AAA", "BBB"],  # CCC isn't in the sheet
        "Macro-economic Sector": ["Financial Services", "Financial Services"],
    })


def test_portfolio_swings_of_unrelated_holdings():
    # Two equal holdings with the same size of move and zero covariance: swing falls by a factor of sqrt(2).
    returns = pd.DataFrame({"AAA": [0.01, 0.01, -0.01, -0.01], "BBB": [0.01, -0.01, 0.01, -0.01]})
    holdings = pd.DataFrame({"Symbol": ["AAA", "BBB", "NOPRICE"], "Current Value": [100.0, 100.0, 50.0]})
    result = portfolio_swings(returns, holdings)
    alone = returns["AAA"].std() * 52 ** 0.5 * 100
    assert result["curve"]["Holdings"].tolist() == [1, 2]
    assert result["curve"]["Swing (%)"].tolist() == pytest.approx([alone, alone / 2 ** 0.5])
    assert result["swing"] == pytest.approx(alone / 2 ** 0.5)
    assert result["sources"]["Share of swings (%)"].tolist() == pytest.approx([50.0, 50.0])
    assert result["covered"] == pytest.approx(80.0)
    assert pd.isna(result["market_swing"]) and pd.isna(result["market_share"])


def test_portfolio_swings_adds_the_largest_holding_first():
    returns = pd.DataFrame({"AAA": [0.01, -0.01, 0.01], "BBB": [0.04, -0.04, 0.04]})
    holdings = pd.DataFrame({"Symbol": ["AAA", "BBB"], "Current Value": [100.0, 300.0]})
    result = portfolio_swings(returns, holdings)
    assert result["curve"]["Swing (%)"].iloc[0] == pytest.approx(returns["BBB"].std() * 52 ** 0.5 * 100)
    assert result["sources"]["Symbol"].tolist() == ["BBB", "AAA"]
    assert result["sources"]["Share of swings (%)"].sum() == pytest.approx(100.0)


def test_portfolio_swings_share_with_the_market():
    dates = pd.date_range("2026-01-01", periods=5, freq="7D")
    market = pd.Series([100.0, 110.0, 99.0, 108.9, 98.01], index=dates)  # +10%, -10%, +10%, -10%
    index = market.pct_change().dropna()
    holdings = pd.DataFrame({"Symbol": ["AAA"], "Current Value": [1.0]})
    follows = portfolio_swings(pd.DataFrame({"AAA": index * 2}), holdings, market)
    assert follows["market_share"] == pytest.approx(100.0)
    assert follows["market_swing"] == pytest.approx(index.std() * 52 ** 0.5 * 100)
    unrelated = pd.DataFrame({"AAA": [0.01, 0.01, -0.01, -0.01]}, index=index.index)
    assert portfolio_swings(unrelated, holdings, market)["market_share"] == pytest.approx(0.0, abs=1e-9)


def test_portfolio_swings_without_prices_is_none():
    returns = pd.DataFrame({"OTHER": [0.01, -0.01]})
    assert portfolio_swings(returns, pd.DataFrame({"Symbol": ["AAA"], "Current Value": [1.0]})) is None


def test_equal_holdings():
    assert equal_holdings(pd.Series([10.0] * 4)) == pytest.approx(4.0)
    assert equal_holdings(pd.Series([50.0, 25.0, 25.0, 0.0])) == pytest.approx(1 / 0.375)
    assert pd.isna(equal_holdings(pd.Series([0.0])))


def test_portfolio_sector_exposure_against_the_market():
    universe = pd.DataFrame({
        "Macro-economic Sector": ["Financial Services", "Industrials", "Diversified", "Industrials"],
        "Market Cap (Cr)": [400.0, 500.0, 5.0, 95.0],
    })
    holdings = add_macro_sector(_div_holdings(), _div_industry_sheet())
    result = portfolio_sector_exposure(holdings, universe).set_index("Sector")
    # Industrials isn't held but is large; Diversified isn't held and is under 1% of the market, so it's left out.
    assert result.index.tolist() == ["Financial Services", "Unknown", "Industrials"]
    assert result["Holdings"].tolist() == [2, 1, 0]
    assert result["You (%)"].tolist() == pytest.approx([80, 20, 0])
    assert result["Market (%)"].tolist() == pytest.approx([40, 0, 59.5])
    assert result["Difference (pp)"].tolist() == pytest.approx([40, 20, -59.5])


def test_portfolio_industry_exposure_groups_and_weights():
    holdings = add_macro_sector(_div_holdings().assign(Industry=["Banks", "Steel", "Banks"]), _div_industry_sheet())
    result = portfolio_industry_exposure(holdings)
    assert list(result.columns) == PORTFOLIO_INDUSTRY_COLUMNS
    banks = result.iloc[0]
    assert (banks["Industry"], banks["Sector"], banks["Holdings"]) == ("Banks", "Financial Services", 2)
    assert banks["Weight (%)"] == pytest.approx(70.0)
    assert banks["Gain/Loss"] == 0.0 and banks["Gain (%)"] == 0.0  # 700 invested, 700 now
    assert result.iloc[1]["Gain (%)"] == pytest.approx(200.0)


def test_portfolio_industry_exposure_empty_holdings():
    result = portfolio_industry_exposure(pd.DataFrame(columns=PORTFOLIO_VIEW_COLUMNS))
    assert result.empty and list(result.columns) == PORTFOLIO_INDUSTRY_COLUMNS


def test_market_share_bands_and_summary():
    change = pd.Series([1.0, 1.01, -1.0, -1.01, float("nan")])
    band = market_share_band(change)
    assert band.tolist() == ["Steady", "Gaining", "Steady", "Losing", "No figure"]  # exactly 1 point is steady
    frame = pd.DataFrame({"Symbol": list("abcde"), "Current Value": [10.0, 40.0, 10.0, 15.0, 25.0], "Band": band})
    summary = portfolio_band_summary(frame, MARKET_SHARE_BANDS)
    assert summary["Band"].tolist() == MARKET_SHARE_BANDS
    assert summary["Holdings"].tolist() == [1, 2, 1, 1]
    assert summary["Value share (%)"].tolist() == pytest.approx([40, 20, 15, 25])
    assert portfolio_band_summary(frame[frame["Band"] == "Losing"], MARKET_SHARE_BANDS)["Band"].tolist() == ["Losing"]


# --- calmer portfolio ----------------------------------------------------------------

def _calmer_inputs(weeks=200, seed=1):
    """AAA swings a lot; BBB, CCC, DDD are calm and unrelated. AAA is 70% of the portfolio."""
    rng = np.random.default_rng(seed)
    returns = pd.DataFrame(
        rng.normal(0.0, [0.06, 0.02, 0.02, 0.02], size=(weeks, 4)), columns=["AAA", "BBB", "CCC", "DDD"],
        index=pd.date_range("2020-01-02", periods=weeks, freq="7D"),
    )
    holdings = pd.DataFrame({
        "Symbol": ["AAA", "BBB", "CCC", "DDD", "NOPRICE"],
        "Industry": ["X", "Y", "Y", "Z", "Z"],
        "Current Value": [700.0, 100.0, 100.0, 100.0, 500.0],
        "Gain/Loss": [350.0, 0.0, -50.0, 10.0, 0.0],
        "CMP": [10.0, 20.0, 25.0, 50.0, 1.0],
    })
    return returns, holdings


def test_calmer_portfolio_swap_moves_exactly_the_amount():
    returns, holdings = _calmer_inputs()
    plan = calmer_portfolio(returns, holdings, 0.2, selling=True, max_weight=0.5, max_industry=1.0)
    trades = plan["trades"]
    assert plan["value"] == 1000.0  # NOPRICE isn't measured
    assert plan["after"] < plan["now"]
    assert plan["weights"].sum() == pytest.approx(1.0)
    assert trades.loc[trades["Change"] == "Buy", "Amount"].sum() == pytest.approx(200.0)
    assert trades.iloc[0]["Symbol"] == "AAA" and trades.iloc[0]["Change"] == "Sell"
    assert trades.iloc[0]["Amount"] == pytest.approx(200.0)
    assert trades.iloc[0]["Shares"] == pytest.approx(20.0)
    assert trades.iloc[0]["Gain booked"] == pytest.approx(100.0)  # 200 of 700 sold, so 2/7 of the 350 gain
    assert trades.loc[trades["Change"] == "Buy", "Gain booked"].isna().all()


def test_calmer_portfolio_now_matches_portfolio_swings():
    returns, holdings = _calmer_inputs()
    plan = calmer_portfolio(returns, holdings, 0.1, max_weight=0.5, max_industry=1.0)
    assert plan["now"] == pytest.approx(portfolio_swings(returns, holdings)["swing"])


def test_calmer_portfolio_new_money_sells_nothing():
    returns, holdings = _calmer_inputs()
    plan = calmer_portfolio(returns, holdings, 0.2, selling=False, max_weight=0.5, max_industry=1.0)
    assert (plan["trades"]["Change"] == "Buy").all()
    assert plan["trades"]["Amount"].sum() == pytest.approx(200.0)
    assert plan["weights"].sum() == pytest.approx(1.0)
    assert plan["weights"]["AAA"] == pytest.approx(700 / 1200)


def test_calmer_portfolio_respects_the_caps():
    returns, holdings = _calmer_inputs()
    plan = calmer_portfolio(returns, holdings, 0.2, max_weight=0.25, max_industry=0.3)
    weights = plan["weights"]
    assert weights[["BBB", "CCC", "DDD"]].max() <= 0.25 + 1e-6
    assert weights["BBB"] + weights["CCC"] <= 0.3 + 1e-6
    # 20% can't fit when nothing may be bought above 12%: only 3 x 2% of room.
    assert calmer_portfolio(returns, holdings, 0.2, max_weight=0.12, max_industry=1.0) is None


def test_calmer_portfolio_leaves_out_tiny_trades():
    returns, holdings = _calmer_inputs()
    plan = calmer_portfolio(returns, holdings, 0.2, max_weight=0.5, max_industry=1.0, min_trade=0.05)
    assert (plan["trades"]["Amount"] >= 0.05 * 1000 - 0.01).all()


def test_calmer_portfolio_needs_two_holdings_and_a_move():
    returns, holdings = _calmer_inputs()
    assert calmer_portfolio(returns, holdings.head(1), 0.1) is None
    assert calmer_portfolio(returns, holdings, 0.0) is None


def test_calmer_backtest_chooses_from_the_past_only():
    returns, holdings = _calmer_inputs(weeks=320)
    prices = ((1 + returns).cumprod() * 100).rename_axis("Date").reset_index()
    kwargs = dict(move=0.1, tests=8, years=3, max_weight=0.5, max_industry=1.0, min_holdings=2)
    result = calmer_backtest(prices, holdings, **kwargs)
    assert len(result) == 3  # just over 6 years of prices: 3 to learn from, then 3 full years to check
    assert result["Start"].is_monotonic_increasing
    assert (result["Swing after moving (%)"] < result["Swing left alone (%)"]).all()

    # Changing prices after a test's own year can't change that test.
    cutoff = result["Start"].iloc[0] + pd.DateOffset(years=1, days=1)
    changed = prices.copy()
    changed.loc[changed["Date"] > cutoff, ["AAA", "BBB"]] *= 3.0
    again = calmer_backtest(changed, holdings, **kwargs)
    pd.testing.assert_series_equal(again.iloc[0], result.iloc[0])


def test_calmer_backtest_without_enough_history_is_empty():
    returns, holdings = _calmer_inputs(weeks=60)
    prices = ((1 + returns).cumprod() * 100).rename_axis("Date").reset_index()
    assert calmer_backtest(prices, holdings, min_holdings=2).empty


def test_past_yearly_return_compounds_fixed_weights():
    returns = pd.DataFrame({"AAA": [0.01] * 104, "BBB": [0.03] * 104})
    assert past_yearly_return(returns, np.array([0.5, 0.5])) == pytest.approx((1.02 ** 52 - 1) * 100)
    gap = pd.DataFrame({"AAA": [0.10, float("nan")]})  # no price = no change
    assert past_yearly_return(gap, np.array([1.0])) == pytest.approx((1.10 ** 26 - 1) * 100)


def test_calmer_portfolio_reports_past_return_without_using_it():
    returns, holdings = _calmer_inputs()
    plan = calmer_portfolio(returns, holdings, 0.2, max_weight=0.5, max_industry=1.0)
    symbols = plan["weights"].index.tolist()
    start = np.array([0.7, 0.1, 0.1, 0.1])
    assert plan["past_now"] == pytest.approx(past_yearly_return(returns[symbols], start))
    assert plan["past_after"] == pytest.approx(past_yearly_return(returns[symbols], plan["weights"].to_numpy()))

    # A steady extra gain changes the past return, but no covariance, so the trades stay the same.
    lucky = returns.assign(BBB=returns["BBB"] + 0.01)
    again = calmer_portfolio(lucky, holdings, 0.2, max_weight=0.5, max_industry=1.0)
    pd.testing.assert_series_equal(again["weights"], plan["weights"], atol=1e-3)
    assert again["past_after"] > plan["past_after"]
