# Spec: Nalanda Funnel tab, part A: risk gates for owners and accounts

Status: criteria agreed with Nachiket on 21 Nov 2026. Not yet built.
Audience: Claude Code, working in this repo. Read `CLAUDE.md` first; this spec follows its conventions. **Implement code only. Do not fetch or invent data.** All ownership data is supplied by Nachiket in `Raw data.xlsx`.

## 1. Purpose

Pulak Prasad's *What I Learned About Investing from Darwin* (Nalanda Capital) starts with "avoid big risks": a set of businesses Nalanda refuses to own, applied before any quality test. This spec adds a **new Screens tab, "Nalanda Funnel"**, placed right after the existing **Nalanda's F** tab. It runs risk gates first, then the existing ROCE test. The first two exclusions it covers are:

1. **Unaligned owners.** In Chapter 1 ("Don't Align with Unaligned Owners") Prasad names three: government-owned businesses, listed subsidiaries of global giants (MNCs), and conglomerates.
2. **Crooks.** This is approximated with promoter-behaviour data (stake, pledging, selling) plus an accounting red-flag score (Montier's C-score).

It also adds the book's **debt** exclusion (gate D1). Nachiket has decided not to screen turnarounds, M&A junkies or fast-changing industries in code. He'll check those by hand on the final list. Still, build the gates as a registry so one could be added later without reworking the page.

Shape: **gates, not a score.** A company must pass every enabled gate. Each gate gives a tri-state verdict (`True` / `False` / `pd.NA`), like `metric_moat_passes`. Combine gates with `and_tri_state`.

## 2. Data inputs

### 2.1 Ownership columns (new, in the `Industry` sheet)

Nachiket added these columns to the existing `Industry` sheet, after `Macro-economic Sector`:

| Column | Type | Values |
|---|---|---|
| `Owner type` | text | `Government`, `MNC subsidiary`, `Indian promoter`, `No promoter`, `PE / financial investor`, `Foreign promoter (non-MNC)` |
| `Group` | text, often blank | Business-house tag (e.g. `Tata`, `Murugappa`). For display only. Never a gate. |
| `Diversified / holdco` | `Y` / `N` | `Y` means the company itself runs unrelated businesses, or is a holding company |
| `Promoter holding` | number, % (0–100) | 0 for no-promoter companies |
| `Pledged percentage` | number, % of promoter holding pledged (0–100) | |
| `Change in promoter holding` | number, percentage points (can be negative) | Change over roughly the last year (vendor export) |

There is **no `Excluded` column, on purpose.** Exclusion is derived in code from the columns above (§3, gate O1), so changing one input changes the verdict.

**Cadence: treat these like the `Market` sheet, not like fundamentals.** Nachiket will edit ownership data far more often than once a year. Do **not** put it into `universe_cache.csv`. Add `merge_ownership_data(universe, sheets)` in `data_loader.py`, modelled on `merge_market_data`: an uncached left-merge by `Symbol` of the six columns, called in `pages/screens.py` right after `merge_market_data`. Requirements:
- If the sheet or any column is missing, add that column as all-NaN rather than raising. The gates that depend on it then return `pd.NA`.
- Strip whitespace from text values, compare `Owner type` case-insensitively, and read `Diversified / holdco` as `Y` if it equals `y`/`Y` after stripping.
- Coerce the three numeric columns with `pd.to_numeric(errors="coerce")`.
- `get_company_view()` / `build_universe_cache()` keep reading only the four classification columns from `Industry`. Don't widen them.

### 2.2 C-score inputs (existing data)

All inputs already exist in the workbook: `Rev`, `Exp`, `Net`, `Dep` (IS), `CFO`, `Rec`, `Inv`, `OA`, `Cash`, `NB` (BS), and `TA` (from `add_bs_totals`). The C-score components have **no user-adjustable thresholds**, so cache the per-year component flags in `universe_cache.csv` (see §4). Only the cut-off is adjustable, and it's applied at runtime.

Respect the interim-period rules in `CLAUDE.md`: `CFO` is a flow and must use `_annual_flow_cols()`. The point-in-time rows (`Rec`, `Inv`, `OA`, `Cash`, `NB`, `TA`) are compared within the same completed fiscal years as the IS rows (Y1..Y4), **not** against an H1 column. Use the same label alignment `add_roce()` uses, and add a test proving a front-loaded `-27H1` BS column doesn't shift the series.

## 3. Risk gates (ownership, promoter behaviour, accounts, debt)

Defaults are the agreed starting values. Every threshold and on/off switch is adjustable in the UI.

| # | Gate | Definition | Default |
|---|---|---|---|
| O1 | Unaligned owner | Fails if any enabled reason applies: (a) `Owner type == Government`; (b) `Owner type == MNC subsidiary`; (c) `Diversified / holdco == Y`. Passes if `Owner type` is one of the six known values and no enabled reason applies. `pd.NA` if `Owner type` is blank or an unknown value. | All three reasons on |
| O2 | Promoter skin in the game | Applies only when `Owner type ∈ {Indian promoter, Foreign promoter (non-MNC)}`: passes if `Promoter holding ≥ threshold`. Other owner types: `True` (not applicable). `pd.NA` if the holding is missing. | 26% |
| O3 | Promoter pledging | Applies when `Promoter holding > 0`: passes if `Pledged percentage ≤ threshold`. `Promoter holding == 0`: `True` (not applicable). `pd.NA` if missing. | 5% |
| O4 | Promoter selling | Applies when `Promoter holding > 0`: passes if `Change in promoter holding ≥ −threshold` (percentage points over about one year). `Promoter holding == 0`: `True`. `pd.NA` if missing. | 5 pp |
| O5 | Accounting red flags (C-score) | See §4. | Fails if the score is ≥ 4 of 5 in at least 2 of the last 3 years |
| D1 | Debt | Non-financials only (`Sector != "Financial Services"`); financials get `True` with detail "n/a (financial)". Fails if `NetWorth Y1 ≤ 0`, whatever the debt (a negative net worth makes the ratio negative, which would otherwise pass). Two modes, chosen in the UI: **D/E** passes if `DebtEquity Latest (%) ≤ threshold`; **Net cash** passes if `Borr Y1 ≤ Cash Latest`. Optional "every year" toggle: when on, the D/E test must also hold in each of the last N years (needs `DebtEquity Y1..Y10 (%)`, see note). `pd.NA` if an input is missing. | D/E mode, 30% (0.3×), latest year only; every-year toggle off, N = 5 |

Notes:
- **D1 is the book's rule.** Only three of Nalanda's ~30 holdings have any debt, and the highest debt/equity among them is 0.3. That's where the default comes from. `DebtEquity` (= `Borr / NetWorth × 100`, from `add_capex_and_ratios`) and `Borr Y1..Y10 (Cr)` already exist. For the every-year toggle, add `DebtEquity` to the cached Y1..Y10 families (the same way `CCP_EXTRA_CACHE_ROWS` adds rows). Per year, a `NetWorth ≤ 0` fails that year. Help text must say that `Borr` includes whatever the vendor puts in borrowings (lease liabilities may be included).
- **O1 is the book's rule.** O2–O4 are Nachiket's proxies for "crooks" and owner alignment. Keep their help text honest: "proxy, not from the book".
- For O1, record **which** reason(s) triggered, for display (§5).
- A gate switched off in the UI counts as `True` for every company.
- "Not applicable" verdicts are `True` (they mustn't knock a company out). The detail text says "n/a" so it's visible.

## 4. Gate O5: C-score

This is Montier's C-score, already used in `Fundamental/5. Investment screeners.xlsx` (`C-score` sheet), with two agreed changes: the asset-growth test is **off by default** (it penalises the compounders this screen is meant to find), and the score is checked over **several years**, not just FY26 vs FY25.

### 4.1 Components, for year Yk compared with Y(k+1)

`True` means the red flag is present.

| Key | Red flag | Definition |
|---|---|---|
| C1 | Earnings outrunning cash | `(Net_k − CFO_k) > (Net_{k+1} − CFO_{k+1})` |
| C2 | Receivable days rising | `Rec_k / Rev_k > Rec_{k+1} / Rev_{k+1}` |
| C3 | Inventory days rising | `Inv_k / Exp_k > Inv_{k+1} / Exp_{k+1}`. `Exp` stands in for cost of goods sold, which the workbook doesn't have. |
| C4 | Other current assets rising vs revenue | `OtherCA_k / Rev_k > OtherCA_{k+1} / Rev_{k+1}`, where `OtherCA = OA − Rec − Inv − Cash` |
| C5 | Depreciation falling vs fixed assets | `Dep_k / NB_k < Dep_{k+1} / NB_{k+1}` |
| C6 | Rapid asset growth (optional) | `TA_k / TA_{k+1} − 1 > 10%` |

Rules:
- A component is `pd.NA` if any input is missing, or if a ratio's denominator is ≤ 0 (`Rev`, `Exp`, `NB`; `TA_{k+1}` for C6). `Inv = 0` or `Rec = 0` are valid zeros, not missing.
- Before finalising C4, check how `OA` is defined (see the `OA`/`WC`/`NCAV` notes in `CLAUDE.md`). If `OA` doesn't include `Cash`, `Inv` and `Rec`, adjust the formula and say so in the PR. Compare a sample of companies against the Excel `C-score` sheet's FY26 column and report how well they match. An exact match isn't required; the definitions differ slightly.
- Compute components for k = 1, 2, 3 (needs Y1..Y4). Cache them as `CScore C1 Y1` … `CScore C6 Y3`, using the nullable boolean dtype, read back as tri-state.

### 4.2 Year score and gate verdict (runtime)

- **Year score** for Yk = the number of enabled components (C1–C5, plus C6 if switched on) that are `True`. It's `pd.NA` if any enabled component is `pd.NA`.
- A year is **flagged** if its score ≥ cut-off. The default cut-off is 4 with C6 off and 5 with C6 on. When the user toggles C6, reset the cut-off slider's default to match (the slider's max equals the number of enabled components).
- Over the last N years (default 3), with F = flagged years and U = `pd.NA` years: **fail** if `F ≥ M` (default M = 2); **pass** if `F + U < M`; otherwise `pd.NA`.
- **Financials** (`Sector == "Financial Services"`): `True` with detail "n/a (financial)". Receivables, inventory and depreciation don't mean anything useful for lenders.
- UI controls: C6 toggle, cut-off slider, M and N sliders (N from 1 to 3, M from 1 to N).

## 5. UI: new "Nalanda Funnel" tab

Add a new tab, `Nalanda Funnel`, directly after `Nalanda's F` in the `st.tabs` list in `pages/screens.py`, rendered by a new `render_nalanda_funnel_tab(universe)`. **Leave the existing `Nalanda's F` tab exactly as it is.** Nachiket still wants to see ROCE quality across every company, MNCs and PSUs included. The new tab is **one funnel and one result table**. The order matches the book: avoid big risks first, then require quality. Both stages are pure AND filters, so the order doesn't change who survives. It only changes how the counts read.

**Stage 1: "Avoid big risks"** (gates O1–O5 and D1 in §3–§4)
- A short caption explaining Prasad's three unaligned owners, and that O2–O4 are proxies.
- A "Configure risk gates" expander with one compact row per gate: an on/off checkbox plus that gate's threshold(s). O1 gets three checkboxes, one per reason. O5 gets the controls in §4.2.
- Build this so any later gate adds a row to the same expander and a gate to the same AND. A small registry list in `data_loader.py` (key, label, verdict function, detail function) is enough. Don't hard-code five gates into the page.

**Stage 2: "Quality: ROCE"**
- A select box: **ROCE filter**, listing the four existing `nalanda` entries of `MOAT_METRIC_CONFIG` in this order: `Nalanda's F (10Y)` (`NalandaFAllYears`, **the default**), `Nalanda's F (Median)` (`NalandaFMedian`), `ROCE (10Y)` (`ROCEAllYears`), `ROCE (Median)` (`ROCEMedian`). Then `None (risk gates only)` last. Use the configs' own `label`s. Nachiket's reference: on 21 Nov 2026 data, the default (before C-score and his data fixes) leaves about 88 companies, which he'll review by hand. He's comfortable with 100–150.
- Below it, a threshold control for the chosen filter only. Use **its own widget keys** (prefix `nalanda_funnel_`), so moving this slider doesn't move the Nalanda's F tab's slider, and the reverse. Default each threshold to the same value its Nalanda's F counterpart defaults to. Reuse `render_threshold_controls(..., allow_industry=False)` if it can take a key prefix; otherwise add an optional `key_prefix` parameter that defaults to today's behaviour.
- Compute the ROCE verdict with `metric_moat_passes` from the selected config and this tab's own threshold.

**Funnel line**, directly above the table, e.g.:
`2,808 companies → 1,412 pass risk gates → 163 also pass median ROCE ex-cash ≥ 20%`
Under it, one small line of per-gate failure counts (`O1 211 · O2 168 · O3 300 · O4 60 · O5 … · D1 … · not enough data …`). A company failing several gates counts under each.

**Result table**
- One row per company, columns: `Symbol`, `Industry`, `Owner type`, `Group`, `Promoter holding`, `Pledged percentage`, `Change in promoter holding`, `C-score Y1/Y2/Y3`, one tri-state column per gate, `Risk gates passed`, the chosen ROCE filter's value(s) (as the current section tables show them) and its verdict, `Final` (the AND of risk gates and ROCE), and `Failed because`.
- `Failed because` is a short text built from every failing stage, e.g. `Government; Pledge 18%; ROCE ex-cash median 14%`. Use `failure_detail`-style helpers in `data_loader.py` (extend `failure_detail` for the ROCE part). No string-building in the page.
- A radio, **Show**: `Final list` (default) / `Failed risk gates` / `Passed risk gates, failed ROCE` / `Not enough data` / `All`. Plus the usual symbol/industry search. Rows drill through to Data Explorer via `drill_through`.
- Sorting: `Final list` sorts by the chosen ROCE value, best first. The other views sort by `Symbol`.

**Settings persistence**: follow the `_saved` shadow-key pattern in `CLAUDE.md` for every new widget (gate toggles, thresholds, the ROCE select box, the Show radio), and add them to `overrides.resolve_overrides()` so Data Explorer, Portfolio, Insights and the snapshot button all see the current settings.

**Data Explorer**: add a small "Ownership and accounts" row for the selected company: Owner type, Group, Diversified/holdco, Promoter holding, Pledge, Change in holding, the three C-score year scores, the risk-gates verdict and the `Failed because` text. Leave the existing Filters section's four Nalanda's F verdicts as they are; add the Nalanda Funnel `Final` verdict alongside them.

**Screen history**: keep every existing Nalanda's F column in `SCREEN_LABELS` unchanged, so old and new snapshots stay comparable. Add two tri-state columns: `Nalanda Risk Gates` and `Nalanda Final` (risk gates AND the funnel's selected ROCE filter, under the funnel tab's settings in force when the snapshot is taken; record the selected filter and its threshold in the snapshot JSON's `overrides`). Older snapshots without these columns must still load (a missing column is read as all `pd.NA`). Check that Track Record can pick `Nalanda Final` as a list.

## 6. Tests (`tests/test_data_loader.py`)

- `merge_ownership_data`: normal merge; missing sheet; missing single column; whitespace and case in `Owner type` and `Diversified / holdco`; non-numeric values in numeric columns.
- O1: each reason on and off; unknown owner type gives `pd.NA`; a blank owner type gives `pd.NA`.
- O2–O4: the not-applicable branches return `True`; boundary values at exactly the threshold pass (`≥` / `≤`); a missing value gives `pd.NA`.
- C-score components: a hand-built two-year company for each component (flag present / absent / `pd.NA` from a zero denominator); the H1-column alignment test from §2.2.
- O5 verdict: every F/U combination for M = 2, N = 3; C6 toggled; a financial-sector company gives `True`.
- D1: a financial gives `True`; negative net worth fails in both modes; D/E exactly at the threshold passes; net-cash mode at `Borr == Cash` passes; the every-year toggle fails a company with one bad year inside N and ignores years outside N.
- `and_tri_state` combination across all six gates, including a disabled gate.
- Funnel: `Final` equals risk gates AND the selected ROCE filter for each select-box option; `None (risk gates only)` makes `Final == Risk gates passed`; the funnel counts add up.
- Independence: changing the funnel's ROCE threshold leaves the Nalanda's F tab's saved thresholds and verdicts unchanged, and the reverse.
- History: a snapshot written after this change has `Nalanda Risk Gates` and `Nalanda Final`; a snapshot from before it still loads.

## 7. Open points for Nachiket (do not block the build)

- The O2, O3 and O4 defaults (26%, 5%, 5 pp) are a starting point. Nachiket will tune them after seeing the pass counts.

## 8. Out of scope

Fetching or correcting any ownership data; turnaround, M&A and fast-changing-industry gates (Nachiket checks these by hand); the quality and price parts of the Nalanda framework. Any change to the existing `Nalanda's F` tab, or to how its four ROCE filters are defined or computed.
