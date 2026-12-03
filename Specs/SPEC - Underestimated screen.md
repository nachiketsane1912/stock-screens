# Spec: "Underestimated" screen (new Screens tab)

Status: criteria agreed with Nachiket on 17 Nov 2026. Not yet built.
Audience: Claude Code, working in this repo. Read `CLAUDE.md` first; this spec follows its conventions.

## 1. Purpose

Find companies that are growing consistently, whose growth is real, and whose price doesn't yet reflect it. Low P/E alone is not the goal: the screen first gates on growth and quality, then ranks the survivors by cheapness.

Shape: **gated, then ranked.** Every gate must pass. Survivors are ranked by a cheapness score. There is no 0–N score.

Two tracks with different rules:
- **Non-financials:** every company whose `Sector` is not `Financial Services`.
- **Financials:** `Sector == "Financial Services"` (banks, NBFCs, capital markets, insurers, fintech).

The window is a **strict 7 years**. A company without the full window fails (verdict `pd.NA`, same convention as `metric_moat_passes`). There is no 5-year fallback.

## 2. Notation

`Y1` is the latest completed fiscal year in the universe cache, `Y2` the year before, and so on (the existing `"{row} Y{n}"` columns). A 7-year window uses `Y1`..`Y8` (8 data points, 7 growth steps).

- `CAGR7(x) = (x_Y1 / x_Y8)^(1/7) − 1`, only when both values are > 0, else NaN. Reuse `_cagr_pct`.
- `TTM(x)` = sum of the latest 4 quarters; `PriorTTM(x)` = sum of the 4 quarters before those. Both need all 4 quarters present (same `min_count=4` rule as `add_ttm_column`).
- `NetWorth = Eq + Res` (already computed in `add_capex_and_ratios`).

## 3. Gates: non-financials

All must pass. Defaults are the agreed thresholds; each should be adjustable in the UI.

| # | Gate | Definition | Default |
|---|---|---|---|
| 1 | Market cap floor | `Market Cap (Cr)` ≥ threshold | 500 |
| 2 | 7-year history | `CAGR7(Rev)` and `CAGR7(Net)` both computable | n/a |
| 3 | Revenue growth | `CAGR7(Rev)` ≥ threshold | 10% |
| 4 | Profit growth | `CAGR7(Net)` ≥ threshold | 12% |
| 5 | Revenue consistency | count of k in 1..7 where `Rev Yk > Rev Y(k+1)` ≥ threshold | 5 of 7 |
| 6 | Always profitable | `Net Yk > 0` for all k in 1..7 | all 7 |
| 7 | Profit consistency | count of k in 1..7 where `Net Yk > Net Y(k+1)` ≥ threshold | 4 of 7 |
| 8 | Growth not stalled | `TTM(Rev) > PriorTTM(Rev)` and `TTM(Net) > PriorTTM(Net)`, with `PriorTTM(Net) > 0` | n/a |
| 9 | Cash backing | `Σ CFO Y1..Y7 / Σ Net Y1..Y7` ≥ threshold | 0.70 |
| 10 | Return on capital | median of `ROCEExCash Y1..Y7` ≥ threshold | 20% |
| 11 | Low debt | `Borr Y1 / NetWorth Y1` ≤ threshold (`DebtEquity Latest (%)` ≤ 100) | 1.0 |
| 12 | Little fresh equity | `max(0, (NetWorth Y1 − NetWorth Y8) − Σ Net Y1..Y7) / NetWorth Y1` ≤ threshold | 20% |
| 13 | Not a cyclical peak | `TTM OPM ≤ multiple × median(OPM Y1..Y10)`, where `TTM OPM = (TTM(Rev) − TTM(Exp)) / TTM(Rev)` | 1.3× |
| 14 | Not a one-off | `OI Y1 / (OP Y1 + OI Y1)` ≤ threshold; fail if the denominator is ≤ 0 | 25% |

Notes:
- **Gate 10 uses the existing Nalanda's F row** (`ROCEExCash = PBIT / (NB + WIP + WC − Cash)`, from `add_roce`). Do not add a new ROCE definition. The 20% default matches `NalandaFMedian`. A year with zero or negative ex-cash capital used to give a meaningless ROCE; superseded by "SPEC 1 - Return ratios when capital is tiny or negative.md": such a year is now 200% (profitable) or −100% (loss-making), and every ratio is bounded to −100%…200%.
- **Gate 12 replaces a share-count dilution check on purpose.** `NOS` in the workbook is not adjusted for splits and bonuses (649 of 1,972 companies show share counts more than doubling in 7 years), so NOS growth cannot be used. Dividends are ignored in gate 12, which makes it slightly lenient.
- **Gate 13** uses the 10-year OPM median (not 7) because it is a cycle check; use whatever years are available if fewer than 10.

## 4. Gates: financials

Gates 1–7 are the same as non-financials. Then:

| # | Gate | Definition | Default |
|---|---|---|---|
| F8 | Profit not stalled | `TTM(Net) > PriorTTM(Net)`, with `PriorTTM(Net) > 0` | n/a |
| F9 | Return on equity | median of `ROE Y1..Y7` ≥ threshold | 12% |
| F10 | Little fresh equity | same formula as gate 12 | 30% |

Gates 9, 10, 11, 13 and 14 do not apply (cash flow, ROCE, debt and operating margin are not meaningful for lenders).

## 5. Valuation and ranking

Computed only for companies that pass every gate in their track.

- **Own P/E** = `Market Cap (Cr) / TTM(Net)`, only when `TTM(Net) > 0`. Use this, not the Market sheet's `PE`, so every company is measured the same way. (The two correlate at about 0.85.)
- **P/B** (financials) = `Market Cap (Cr) / NetWorth Y1`, only when `NetWorth Y1 > 0`.
- **Growth for PEG** = `min(CAGR7(Net), CAGR3(Net))`, where `CAGR3` uses `Y1` and `Y4`. If either is NaN use the other; if the result is ≤ 0, PEG is NaN.
- **PEG** = `Own P/E / Growth for PEG`.
- **Peer median** of a valuation measure: the median across the company's `Basic Industry` if at least 5 companies there have a usable value; otherwise its `Industry`; otherwise its `Sector`. The median is taken over the **whole universe** in that group, not only gate survivors.
- **Relative P/E** = `Own P/E / peer median P/E`. **Relative P/B** = `P/B / peer median P/B`.

Ranking (ascending = cheaper, rank 1 is best), computed within each track's survivors:
- Non-financials: `Cheapness = rank(PEG) + rank(Relative P/E)`
- Financials: `Cheapness = rank(PEG) + rank(Relative P/B)`
- A NaN PEG ranks last.

Also show two flags per row, for quick reading (not gates): `Below peer median` (relative measure < 1) and `PEG ≤ 1`.

## 6. Universe cache changes

Follow "One cache, many screens": store raw building blocks so thresholds can change without the slow rebuild. Check what `build_universe_cache()` already stores before adding anything. As of 17 Nov 2026 the cache already has `Rev/Net/CFO/OP/Exp/Borr Y1..Y10 (Cr)`, `ROCEExCash/ROE/OPM Y1..Y10 (%)` and `DebtEquity Latest (%)`. Likely additions:

- `NetWorth Y1 (Cr)` .. `NetWorth Y8 (Cr)` (or at least Y1 and Y8)
- `OI Y1 (Cr)`
- `Rev TTM (Cr)`, `Net TTM (Cr)`, `Exp TTM (Cr)`
- `Rev Prior TTM (Cr)`, `Net Prior TTM (Cr)`

Market cap comes from `merge_market_data()` as usual. The cache has no schema version, so note in `CLAUDE.md` that a **Refresh** is needed after this change.

## 7. Functions (`data_loader.py`)

Suggested, following existing patterns:
- `UNDERESTIMATED_CHECKS` / `UNDERESTIMATED_FIN_CHECKS`: config lists like `VIJAY_MALIK_PRO_CHECKS` (key, label, default, unit, direction).
- `underestimated_passes(universe, thresholds) -> dict[str, pd.Series]`: one tri-state Series per gate, per track; `pd.NA` where the inputs are missing.
- `underestimated_ranking(universe, thresholds) -> pd.DataFrame`: survivors with the valuation columns, flags and `Cheapness` rank; one frame per track or a `Track` column.
- A peer-median helper with the Basic Industry → Industry → Sector fallback. `industry_scalar_thresholds` does one level with a flat fallback; extend or wrap it rather than duplicating.
- Wire into `SCREEN_LABELS`, `compute_universe_screens()` and `evaluate_screens_for_company()` so Data Explorer's Filters section and the Portfolio overlay show the verdict and the first failing gate (`failure_detail` style).

## 8. UI (`pages/screens.py`)

A bespoke renderer, `render_underestimated_tab(universe)`, like `render_vijay_malik_pro_tab`:
- New tab **"Underestimated"**, placed before "Insights".
- A "Configure thresholds" expander with one control per gate (sliders for %, number inputs for Cr and ×). Shadow-copy each to a `_saved` session key (the cross-page sync pattern in `CLAUDE.md`).
- A **funnel table**: gate name and companies remaining after each gate, per track. This shows which rule is doing the cutting.
- Two ranked tables, **Non-financials** and **Financials**, sorted by `Cheapness`. Columns: Symbol, Basic Industry, Market Cap, Rev 7Y CAGR, Net 7Y CAGR, ROCE ex-cash (7Y median) or ROE (7Y median), CFO/Net, Own P/E (or P/B), Relative P/E (or P/B), PEG, the two flags, Rank. Row click drills through to Data Explorer.
- A caption on the Financials table: "Weaker than the non-financial track: the workbook has no bad-loan, margin or capital-adequacy data. Insurers are not well served by these rules."

## 9. Tests (`tests/test_data_loader.py`)

Synthetic sheets with hand-computable values, as elsewhere. Cover at least: each gate's pass, fail and `pd.NA` case; the 7-year CAGR using Y1 and Y8; a company with only 7 years of data failing gate 2; fresh-equity formula with and without an equity raise; PEG using the lower of the 7-year and 3-year growth; NaN PEG ranking last; peer-median fallback through all three levels; a financial company skipping gates 9–14.

## 10. Reference run (for validating the build)

Run by hand on `Raw data.xlsx` as of 17 Nov 2026 (2,829 companies; 2,534 non-financial, 295 financial). The app's numbers should be close; small differences are possible from how `Y1` is aligned for companies with a missing latest year.

Non-financials, companies remaining after each gate:

| Gate | Remaining |
|---|---|
| 1 Market cap ≥ 500 | 1,695 |
| 2 7-year history | 1,044 |
| 3 Rev CAGR ≥ 10% | 553 |
| 4 Net CAGR ≥ 12% | 421 |
| 5 Rev up ≥ 5 of 7 | 395 |
| 6 Profit positive all 7 | 343 |
| 7 Profit up ≥ 4 of 7 | 333 |
| 8 TTM growing | 235 |
| 9 CFO/Net ≥ 0.7 | 162 |
| 10 ROCE ex-cash median ≥ 20% | 96 |
| 11 D/E ≤ 1 | 95 |
| 12 Fresh equity ≤ 20% | 79 |
| 13 Margin not at peak | 63 |
| 14 Other income ≤ 25% | **60** |

Of the 60: 32 are below their peer-median P/E, and 9 of those also have PEG ≤ 1. Top of the ranking: KPEL, SHARDACROP, SHARDAMOTR, CHAMBLFERT, KOVAI, DYCL, SAKSOFT, ALLDIGI, MASTEK, SWARAJENG.

Financials: 231 → 155 → 117 → 87 → 78 → 78 → 67 (F8) → 43 (F9) → **38** (F10). Of the 38: 11 are below peer-median P/B, 17 have PEG ≤ 1, 7 have both. Top of the ranking: PFC, CSLFINANCE, MASTERTR, CHOLAHLDNG, HUDCO, BANKBARODA, APTUS.

## 11. Known limits and later improvements

- **No price history.** The best "underestimated" test is P/E below the company's own multi-year average, and price lagging profit growth. Year-end prices via Excel's `STOCKHISTORY` would enable this.
- **No promoter holding or pledge data.**
- **No 52-week high/low** to tell whether a re-rating has already started.
- **Financials** need bad-loan (GNPA/NNPA), net interest margin and capital-adequacy data; insurers need embedded value.
- The strict 7-year window removes about 650 otherwise-eligible companies (recent listings, or a loss in the base year). This is intended.
- The screen produces candidates for research, not buy recommendations.

## 12. Docs

Add a section to `CLAUDE.md` in the style of the other screen sections, and a bullet under Screens in `README.md`.
