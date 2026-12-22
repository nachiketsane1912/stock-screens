# Stock Fundamentals Explorer

A Streamlit app for exploring the fundamentals of a universe of stocks (quarterly and annual financials, balance sheets, derived ratios) and screening them against a set of quality/moat criteria — all driven from a single Excel workbook.

## Features

- **Data Explorer** — search companies by symbol or industry, then drill into one company's quarterly financials, annual income statement, and balance sheet, plus derived metrics: OP, OPM, PBIT, PBT, NPM, EPS, TTM figures, CAGR (1/3/5/10 years and 1/3/5/10 quarters), SSGR, capex/debt/equity ratios, and ROCE. A **Trends** section charts Revenue/OP, margins, returns (ROE/ROCE), EPS, and leverage over the last 10 fiscal years. Return ratios are bounded to −100%…200%; a negative capital base is shown as the bound, not a misleading negative figure.
- **Screens** — run the same metrics across the entire universe of companies. The page opens on an **Overview** tab: a card for each main screen (Magic Formula, Vijay Malik Pro, CCP, Underestimated) with what joined or left its list since the last snapshot and its best names, the companies that pass three or more screens, and a quick check of any one company. The main screens follow as tabs, and the rest sit under **More screens**:
  - **SSGR** — Self-Sustainable Growth Rate vs. 10-year revenue CAGR (did the company grow organically, without needing external capital?).
  - **Moats** — 7 quality screens (Operating Margin, Net Margin, Interest/Operating Profit, Capex/Revenue, Capex/Net Income, Liabilities/Equity, ROE), each checked for consistency over the last 10 fiscal years, with a combined 0–7 score and ranking.
  - **Nalanda's F** — 4 ROCE-based filters (ROCE and ROCE excluding excess cash and investments, each checked as a 10-year median and as an every-year-of-10 bar), against a manual threshold.
  - **Nalanda Funnel** — Pulak Prasad's "avoid big risks" first, then quality. Risk gates (all adjustable, each can be switched off): no government-owned companies, MNC subsidiaries or conglomerates/holdcos; promoter holding, pledging and selling limits; accounting red flags (Montier's C-score over several years); and little or no debt. The survivors must then clear one of the Nalanda's F ROCE filters. Shows a funnel line with per-gate failure counts, and a table that says why each company failed. Ownership data comes from extra columns in the `Industry` sheet (see below).
  - **CCP (Coffee Can Portfolio)** — ROCE (regular and excluding excess cash) AND revenue growth, both above a bar every year for a configurable number of years. Two lists, fixed absolute thresholds.
  - **Vijay Malik** — a 5-parameter checklist: Sales CAGR, Net Profit CAGR (both 10-year), Debt/Equity and CFO (latest year), and Market Cap — all 5 must pass.
  - **Vijay Malik Pro** — a more detailed, 9-parameter version scored 0–9 (one point per check cleared) and ranked, instead of requiring every check to pass: Sales CAGR, Net Profit CAGR (10Y), NPM above a bar every year, CFO positive every year, Debt/Equity, Market Cap, Tax Payout Ratio (a 20–35% range), Interest Coverage, and Current Ratio.
  - **Net-Net** — Benjamin Graham's screen: Market Cap below Net Current Asset Value (current assets minus total liabilities excluding equity). Two lists (one using all current assets, one using only Cash + Inventory + Receivables) sharing a configurable minimum Market Cap floor — sorted by biggest discount to NCAV first.
  - **Vantage** — Sanjay Bakshi's banker's-valuation screen: a decay-weighted 10-year average of CFO and Interest gives a Cashflow, a third of which (Interest Serviceable) divided by a configurable lending rate gives the Loan a banker would extend; adding Cash gives Total Value. Passes when Market Cap / Total Value falls in a configurable range (default 0 to 1) — the lower bound rules out companies whose Loan capacity has gone negative (Loan swamps Cash) from ever looking "cheap."
  - **Magic Formula** — Joel Greenblatt's rank-and-sum screen: companies are ranked by Earnings Yield (operating EBIT over the last twelve months ÷ (Market Cap + Debt − Cash)) and by Return on Capital (operating EBIT ÷ (Net Block + Working Capital)), the two ranks are added together, and that sum is ranked again to surface the top 10. Other income (which can hide one-off gains) is left out, and financial, power and utility companies aren't ranked. Two lists (Working Capital with or without cash) share one Market Cap floor; each shows the EBIT basis, other income's share of profit and warning flags, plus an "Excluded" list with reasons.
  - **Underestimated** — gated, then ranked: every one of 14 growth-and-quality gates (7-year revenue/profit growth and consistency, cash backing, return on capital, debt, fresh-equity dilution, cyclicality) must pass before a company is ranked by cheapness (PEG and P/E relative to industry peers). A separate, weaker set of rules applies to Financial Services companies (banks, NBFCs, insurers), using ROE and P/B instead of ROCE/CFO/P-E. Shows a funnel of how many companies survive each gate, and two ranked tables (Non-financials, Financials).
  - Moats thresholds default to your own industry peers' percentile, with a manual override slider; every other screen uses fixed/manual thresholds only (no industry-relative option). Click any row in a results table to jump straight to that company in the Data Explorer.
  - **Data Explorer** also shows a **Filters** section: every screen's pass/fail verdict for the one company you're viewing, with the specific reason for any failure.
  - An optional **Market** sheet (see below) supplies live Price/P·E/Market Cap, used by the Vijay Malik and Net-Net screens and shown on the Data Explorer page.
- **Track Record** — which screens are beating the market, and how recent picks are doing. The first snapshot saved each month (see *Saving a monthly snapshot* below) is one group of picks. Each is priced from the Market data store (adjusted for splits and bonuses) against the average of every company worth ₹500 Cr or more. The page shows a scoreboard of each screen's lead, each pick's return for any screen and month, and the lead after exactly 1, 3, 6 and 12 months once groups are old enough. Fewer than 12 monthly groups is too little to judge a screen.
- **Portfolio** — your own holdings (from an optional **Portfolio** sheet, see below): Current Value, Gain/Loss, Gain (%) and portfolio-weight per holding, computed automatically, plus Current value/Invested/Gain headline figures in lakhs and crores and a Portfolio PE (total value ÷ total earnings, from the optional **Market** sheet's PEs). The Holdings tab shows which few holdings made most of the gain, a holdings table you can narrow by size (top 10, 1% and above, under 1%) or search, and what the many small positions add up to. The Quality tab compares your companies with all listed ones (return on capital, margins, growth, debt; financials judged separately on the measures that suit lenders), using the middle of your money rather than an average a few extreme holdings can skew, plus a ten-year chart and a per-holding table. The Diversification tab shows how much the portfolio would have swung over the last 3 years as holdings are added largest first (against the Nifty 50), how many equal-sized holdings it amounts to, your sectors against the whole market, your industries, and how much of your money is in companies gaining or losing market share. The Optimization tab shows which trades would have cut the portfolio's swings most for a chosen amount (swapping between holdings or adding new money, 2% to 30%, using only how prices moved, never return forecasts), what that would have done to the past return, the trades and gain booked, and a test on past years; the old efficient-frontier optimizer is behind a switch. Click a row to jump to that company in the Data Explorer.
- **Industries** — treats each industry (at Basic Industry, Industry, Sector or Macro-economic Sector level) as the thing being measured. A **Show** switch narrows every chart to the industries worth a look (growing fast, earning well and not slowing), those that just changed life-cycle phase, the ones your money is in, or all of them. There are four views: **Compare** (an industry map of like-for-like revenue growth vs median ROCE, bubbles sized by market cap and coloured by life-cycle phase, with trails showing where each industry was one window earlier; a ranked heatmap of margins, returns, debt and SSGR; and a full scorecard), **Life cycle** (a timeline of every industry's phase, Emergent / Growth / Mature / Decline, year by year, plus counts at all four levels), **Deep dive** (one industry over 10 years: current phase and direction, a like-for-like revenue index, signs of maturing, concentration, margin and growth trends, company roster) and **Companies** (how spread out each industry's companies are, and who is gaining or losing market share). Commodity industries are flagged as cyclical from a hand-edited list in `src/industry_config.py`.
- **Macro** — what the economy could mean for your holdings. It opens with a one-line headline and tiles for growth, both PMIs, industrial output, consumer prices, the repo rate, the rupee and foreign reserves; orange means a figure is going the wrong way. Next come four pressures (rising costs, dearer borrowing, a weaker rupee, slowing activity), each marked Watch or Calm with the reason and the share of your money in the companies most open to it. Then the share of your money in companies whose profit grew last quarter, against all listed companies, with your largest holdings whose profit fell and a sector table. Last are the rupee and interest rates over 1, 5 or 10 years or all, consumer prices by category, and ten years of listed companies' margins, capex and debt (financials left out). The rupee and rates come from the Market data store (`fetch_macro.bat`), so there's nothing to type in each month.

## Getting started

### Prerequisites

- Python 3.10+
- Your own `Raw data.xlsx` workbook in the project root (see [Data file format](#data-file-format) below) — this file is **not included in the repo**.

### Install

```bash
pip install -r requirements.txt
```

### Run

```bash
streamlit run app.py
```

This opens the app at `http://localhost:8501`. The first time you open the **Screens** page, it computes results across the whole universe of companies (~1 minute for ~2000 companies) and caches them to `data/universe_cache.csv`; every later visit loads instantly from that cache until you click **Refresh**.

### Ownership data (Nalanda Funnel)

The Nalanda Funnel reads six columns you maintain in the `Industry` sheet, after `Macro-economic Sector`: `Owner type` (`Government`, `MNC subsidiary`, `Indian promoter`, `No promoter`, `PE / financial investor`, `Foreign promoter (non-MNC)`), `Group` (display only), `Diversified / holdco` (`Y`/`N`), `Promoter holding` (%), `Pledged percentage` (% of promoter holding) and `Change in promoter holding` (percentage points over about a year). They are read fresh on every page load, so editing them needs no **Refresh**. A missing column just leaves the gates that need it undecided.

### Saving a monthly snapshot

Once a month, ideally right after re-pasting the `Market` sheet, open **Screens** and click **Save monthly snapshot** at the bottom of the **Overview** tab. It records every screen's verdict for every company, with that day's Market Caps and the thresholds currently set on the page, to `data/screen_history/`. The **Track Record** page uses the first snapshot of each month and prices its picks from the Market data store, so it shows results from the first snapshot on. Nothing is saved automatically, and past snapshots can't be back-filled.

### Share prices (Market data store)

Daily share prices come from the shared store in `Finance\Market data` (run its `fetch_india.bat` weekly). The Portfolio page's Diversification and Optimization tabs use them (Diversification also reads the Nifty 50 index from the store, or the sheet's `NIFTY 50` column), falling back to an optional `Portfolio price history` sheet (Date + one column of weekly closes per symbol) for any holding the store doesn't have. **Data health: share prices** on the Data Explorer page shows how many companies are covered. Without the store the app still runs, just without these prices.

### Run the tests

```bash
pytest tests/ -v
```

## Data file format

The app reads everything from one Excel workbook, **`Raw data.xlsx`**, placed in the project root. It must contain five sheets: `Industry`, `Quarter`, `IS`, `BS`, `Macro`, plus an optional sixth, `Market`. The literal string `"NA"` anywhere in the workbook is treated as a missing value.

### `Industry` sheet

One row per company:

| Symbol | Industry |
|---|---|
| AAVAS | Banking Services |
| AARTIDRUGS | Pharmaceuticals |

### `Quarter`, `IS`, `BS` sheets ("wide" format)

One row per company (`Symbol` is the first column), with every other column named `Metric-Period`:

- In `Quarter`, `Period` looks like `Q127` (Q1 of FY27), `Q426` (Q4 of FY26), etc.
- In `IS` and `BS`, `Period` is just the two-digit fiscal year, e.g. `26` for FY26.
- **Columns must be ordered most-recent period first** — the app relies on column position (not the period label) to find "1 year ago," "the last 4 quarters," etc.

Example `IS` row:

| Symbol | Rev-26 | Rev-25 | Exp-26 | Exp-25 | Net-26 | Net-25 | ... |
|---|---|---|---|---|---|---|---|
| AAVAS | 2683.46 | 2354.51 | 706.45 | 581.91 | 654.88 | 574.11 | ... |

**Metric prefixes** (`Quarter` and `IS` share the first six; `BS` is separate):

| Prefix | Meaning | Sheet(s) | Units |
|---|---|---|---|
| `Rev` | Revenue | Quarter, IS | ₹ crore |
| `Exp` | Total expenses | Quarter, IS | ₹ crore |
| `OI` | Other income | Quarter, IS | ₹ crore |
| `Int` | Interest expense | Quarter, IS | ₹ crore |
| `Dep` | Depreciation | Quarter, IS | ₹ crore |
| `Net` | Net profit | Quarter, IS | ₹ crore |
| `Div` | Dividend | IS only | ₹ crore |
| `Eq` | Equity share capital | BS | ₹ crore |
| `Res` | Reserves | BS | ₹ crore |
| `Borr` | Borrowings | BS | ₹ crore |
| `OL` | Other liabilities | BS | ₹ crore |
| `NB` | Net block (fixed assets) | BS | ₹ crore |
| `WIP` | Capital work-in-progress | BS | ₹ crore |
| `Invest` | Investments | BS | ₹ crore |
| `OA` | Other assets | BS | ₹ crore |
| `Rec` | Receivables | BS | ₹ crore |
| `Inv` | Inventory | BS | ₹ crore |
| `Cash` | Cash & equivalents | BS | ₹ crore |
| `NOS` | Number of shares outstanding | BS | **absolute count, not crore** |
| `CFO` / `CFI` / `CFF` | Cash flow from operating / investing / financing activities | BS | ₹ crore |

> **Important:** `Rec`, `Inv` and `Cash` are informational sub-breakdowns already folded into `OA` — don't expect `OA` to equal `Rec + Inv + Cash + other assets` on top of itself; `OA` **is** the total, and `NB + WIP + Invest + OA` should balance against `Eq + Res + Borr + OL` (Total Assets = Total Liabilities).

### `Market` sheet (optional)

One row per company — typically pasted straight from a data vendor export, as often as you like (daily, if you want current P/E and Market Cap):

| Symbol | CMP | PE | Market cap (INR Cr) | Beta |
|---|---|---|---|---|
| AAVAS | 1450.5 | 22.3 | 11800.0 | 0.9 |

- `CMP`, `PE`, and `Market cap (INR Cr)` are read directly, as-is — the app doesn't recompute them from the annual financials (your vendor's numbers already reflect actual current shares outstanding and reported EPS, which this app can't reproduce as accurately). `Beta` isn't currently used by any screen.
- There's no date column — the app always uses whatever was last saved, so staleness is on you to manage, unlike the annual/quarterly sheets.
- If this sheet is missing entirely, or a symbol isn't in it, Price/Market Cap/P·E just show as unavailable — nothing else in the app depends on it.

### `Portfolio` sheet (optional)

One row per holding — your own portfolio, not the universe of all companies:

| Symbol | Quantity | Invested | CMP |
|---|---|---|---|
| AAVAS | 40 | 50000.0 | 1450.5 |

- `Symbol` must match `Industry`'s `Symbol` exactly.
- `Current Value` (`Quantity × CMP`), `Gain/Loss`, `Gain (%)` and each holding's `Weight (%)` of the portfolio are all computed by the app — don't add those columns yourself.
- If the optional `Market` sheet is present, each holding's `PE` is merged in from it by `Symbol`, and the page shows a Portfolio PE: total value ÷ total earnings, where a holding's earnings are its Current Value ÷ PE. Holdings with no PE, or a PE of 0 (loss-makers), are left out, not treated as zero.
- If this sheet is missing entirely, the **Portfolio** page just shows a prompt instead of a table.

### `Macro` sheet

One row per macro parameter, with one column per date:

| Parameter | 2026-07-01 | 2026-06-01 | ... |
|---|---|---|---|
| Manufacturing PMI | 56.0 | 57.1 | ... |

The page reads rows by their exact `Parameter` name (`GDP`, `Manufacturing PMI`, `Services PMI`, `IIP`, `CPI`, `FX reserves - USD Bn` and the CPI categories). Optional rows:

- `CPI inflation (% YoY)` — the official yearly inflation figure. Recommended: until the sheet holds 13 months of `CPI`, the page otherwise estimates inflation from the last three months.
- `USD/INR`, `Repo rate (%)`, `10-year bond yield (%)` — not needed; they only fill gaps the Market data store leaves.

## Project structure

```
app.py                     # run this: multipage entrypoint (navigation only)
Raw data.xlsx              # the workbook the app reads (not in the repo)
Portfolios raw data.xlsx   # your own workbook; the app doesn't read it (not in the repo)
src/                       # the app's code
  data_loader.py             # all data loading, reshaping, and derived-metric/screen logic
  lifecycle.py               # industry life-cycle method and industry map data
  industry_config.py         # hand-edited list of cyclical industries
  history.py                 # screen-history snapshots and track-record return math
  overrides.py               # resolves every screen's current thresholds from session state
  prices.py                  # share prices from the Market data store (Finance\Market data)
  charts.py, tables.py, layout.py, reports.py   # display helpers
  pages/                     # one file per page in the sidebar
data/                      # files the app generates (not in the repo)
  universe_cache.csv         # rebuilt by Refresh on the Screens page
  screen_history/            # monthly snapshots: can't be recreated, so keep them
reference/                 # side workbooks the app doesn't read (not in the repo)
Specs/                     # design notes for past changes (not in the repo)
tests/                     # pytest suite
CLAUDE.md                  # detailed architecture notes (formulas, caching, etc.)
```

For a deeper dive into how each metric and screen is computed, see `CLAUDE.md`.

## Notes

- Every Excel file (`*.xlsx`, `*.xlsm`, `*.xls`, including `Raw data.xlsx` and Excel's `~$` lock files), the `data/screen_history/` snapshot folder, and the generated `universe_cache.csv` / `ssgr_screen_cache.csv` are gitignored — they're either personal data or regenerable, not source code.
- If the workbook's data changes (new year, new companies) or the app's screen logic changes, click **Refresh** on the Screens page to recompute the cache — otherwise a schema mismatch will raise an error.
