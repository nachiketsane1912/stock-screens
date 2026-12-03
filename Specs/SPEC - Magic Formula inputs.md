# Spec: Magic Formula inputs (operating TTM EBIT, real enterprise value)

Status: agreed with Nachiket on 23 Nov 2026. Not yet built.
Audience: Claude Code, working in this repo. Read `CLAUDE.md` first; this spec follows its conventions.
Order: independent of Specs 1–7. Build after Spec 1 (return-ratio bounds) if that is not yet done, since it reuses `_bounded_return_ratio`.
Scope: the Magic Formula ranking only. Do not change `PBIT`, `ROCE`, `ROCEExCash`, `MagicROC`/`MagicROCExCash` as used by other screens, charts or Data Explorer. Add new rows and columns instead of redefining existing ones.

## 1. Problem

`magic_formula_ranking()` gets the method right (rank Earnings Yield, rank Return on Capital, sum, rank the sum, market-cap floor applied before ranking). Its inputs are wrong in two ways that change who comes out on top.

**1a. EBIT includes other income, including one-off gains.** `PBIT = OP + OI − Dep`, and `OI` in the workbook carries exceptional items. Greenblatt uses operating earnings. On the 23 Nov 2026 data, the current top 10 (Plain WC, ₹5,000 Cr floor) includes:

| Symbol | Current Magic Rank | OI as % of PBIT |
|---|---|---|
| RAYMOND | 1 | 98% |
| TMPV | 3 | 101% (operating loss) |
| JSWDULUX | 4 | 82% |

SIGNATURE (OI 106% of PBIT) reaches rank 7 once 1b is fixed alone.

**1b. Enterprise value counts operating liabilities as debt and ignores cash.** Today `EV = Market Cap + TotalLiabExEquity` where `TotalLiabExEquity = Borr + OL`. `OL` is payables, provisions and advances (median 58% of `Borr + OL` in the eligible universe), not interest-bearing debt. Cash is not subtracted. Greenblatt: `EV = Market Cap + interest-bearing debt − excess cash`. Effects: companies with large payables look expensive; cash-rich companies get no credit (COALINDIA, ₹67k Cr cash, shows EY 10.6% instead of ~23%); and `OL` is penalised twice, once in EV and once by reducing working capital in ROC.

**1c. Stale earnings.** EBIT and ROC come from the latest annual column, while market cap is today's. Greenblatt uses trailing-twelve-month EBIT.

**1d. Financials and utilities are not excluded.** Greenblatt excludes both. Banks don't currently reach the top 10 (their liabilities swamp EV), so this is correctness, not a visible fix today.

## 2. New definitions

All amounts in ₹ Cr. "Latest BS" = the most recent balance-sheet column, interim (`H1`/`H2`) included, as `Cash Latest (Cr)` already does.

```
OpEBIT (per period)   = OP − Dep                     (= PBIT − OI; excludes all other income)
OpEBIT TTM            = sum of OpEBIT over the 4 most recent quarters that have data
                        (skip a leading quarter that is entirely empty for this company,
                        e.g. results not yet filed; need 4 consecutive quarters after that)
EBIT used             = OpEBIT TTM if available, else OpEBIT of the latest annual column
EBIT basis            = "TTM" or "Annual FYxx" (which one was used)

Net Debt              = Borr (latest BS) − Cash (latest BS)
EV                    = Market Cap + Net Debt
Earnings Yield (%)    = EBIT used / EV × 100

Capital (Plain WC)    = NB + WC                      (latest BS; WC = OA − OL, unchanged)
Capital (Ex Cash)     = NB + WC − Cash               (latest BS)
ROC (%)               = _bounded_return_ratio(EBIT used, Capital)   (existing helper, same bounds)
```

Notes:
- Treat all `Cash` as excess cash. Do not subtract `Invest` (the workbook does not separate liquid from strategic investments). Make this a constant, `MAGIC_FORMULA_SUBTRACT_INVEST = False`, so it can be switched on later.
- `TotalLiabExEquity` stays as it is for any other use; the Magic Formula simply stops reading it.

## 3. Eligibility and ranking

Applied before any rank is computed (same "pre-filter, not post-filter" rule as today):

1. `Market Cap (Cr) > min_market_cap` (unchanged).
2. Exclude `Sector` in `MAGIC_FORMULA_EXCLUDED_SECTORS = ("Financial Services", "Power", "Utilities")`. Put the tuple next to `FINANCIAL_SECTOR` so it is easy to edit.
3. Exclude `EV ≤ 0` (net cash larger than market cap): Earnings Yield is not meaningful there. Count them in the excluded list (section 5) with reason "Net cash exceeds market cap".
4. Exclude `EBIT used ≤ 0`. Greenblatt's ranking assumes profitable companies; a negative yield ranks last anyway, but it should not consume a rank.
5. Exclude missing EV, EBIT or ROC (as today).

Ranking itself is unchanged: `EY Rank` and `ROC Rank` descending (average rank for ties, as today), `Total Rank` = sum, `Magic Rank` = rank of the sum ascending with `method="min"`.

Negative capital: keep today's behaviour (bounded ROC = 200%, so it ranks at the top on ROC), but add a `Flag` column (section 5) so these are visible.

## 4. Cache changes (`build_universe_cache`)

Add these columns to the universe cache (latest values only, like the existing Magic Formula columns):

| Column | Source |
|---|---|
| `OpEBIT TTM (Cr)` | quarterly `OP − Dep`, summed per section 2 |
| `OpEBIT Latest (Cr)` | annual `OP − Dep`, latest annual column |
| `OpEBIT Basis` | `"TTM"` or `"Annual FYxx"` |
| `Borr Latest (Cr)` | latest BS column, interim included (the existing `Borr Y1` is annual-only) |
| `NB Latest (Cr)`, `WC Latest (Cr)` | latest BS column, interim included |

Compute the two ROC values in `magic_formula_ranking()` from these columns, not from the cached `MagicROC… Latest (%)` (those stay for other uses). Add `OpEBIT` as an IS/quarter row in `add_derived_metrics` so Data Explorer can show it.

The universe cache has no schema version: after this change, click Refresh on the Screens page (same note as Spec 1). Add the new columns to the cache-columns test.

## 5. Screens page: Magic Formula tab

Keep the two lists (Plain WC, Ex Cash) and both market-cap inputs. Changes:

- Table columns: `Symbol`, `Industry`, `Earnings Yield (%)`, `ROC (%)`, `EY Rank`, `ROC Rank`, `Magic Rank`, `EBIT Basis`, `OI share (%)`, `Flag`.
  - `OI share (%)` = latest annual `OI / PBIT × 100`. Not used in the ranking; shown so a large one-off is visible even though it no longer affects the rank.
  - `Flag`: empty, or any of `Negative capital (ROC capped)`, `Annual EBIT (no TTM)`, `OI > 50% of PBIT`.
- Below each list, a collapsed "Excluded" expander: count and table by reason (financial/power/utility sector, net cash exceeds market cap, EBIT ≤ 0, missing data).
- Update the caption: "Earnings Yield = operating EBIT (TTM) ÷ (Market Cap + Debt − Cash). Return on Capital = operating EBIT ÷ (Net Block + Working Capital), with or without cash. Other income is excluded; financial, power and utility companies are excluded."

Data Explorer's Filters row for Magic Formula and `evaluate_screens_for_company()` pick up the new ranking automatically; check the "excluded" reason text there covers the new reasons.

## 6. Screen history

Snapshots store `Magic Rank – Plain WC` / `– Ex Cash`. Ranks before and after this change are not comparable. Add `"magic_formula_version": 2` to each new snapshot's JSON. On the Track record page, when a Magic Formula list's start snapshot is version 1 (no key) and the end snapshot is version 2, show a one-line note under that list: "Magic Formula definition changed on <date>; earlier picks used the old inputs." Do not rewrite old snapshots.

## 7. Tests

- `OpEBIT` = `OP − Dep` on a hand-built IS and quarter table; `PBIT` unchanged.
- TTM: 4 quarters present → sum; latest quarter empty → uses the next 4; fewer than 4 → falls back to annual and `EBIT Basis` says so.
- EV: a company with Borr 100, OL 500, Cash 300, Market Cap 1,000 → EV 800 (not 1,600).
- Exclusions: a Financial Services company and a Power company are absent from the ranked frame and present in the excluded frame with the right reason; a company with EV ≤ 0 likewise; neither affects anyone else's rank.
- One-off: two companies identical except one has OI = 10× OP; their EY and ROC are identical, and the second shows the `OI > 50% of PBIT` flag.
- Existing ranking tests (hand-computed ranks, market-cap floor, missing ROC) still pass after updating their fixtures to the new input columns.

## 8. Acceptance on the real data

After Refresh, with the default ₹5,000 Cr floor, Ex Cash list. Check against these from a script run on 23 Nov 2026 (my approximation of ROC from cached figures, so small rank differences are fine; the large shifts below are not):

- RAYMOND, TMPV, JSWDULUX and SIGNATURE are not in the top 30.
- The top 10 is roughly: NATIONALUM, SPARC, HINDZINC, COALINDIA, VAML, TCS, INFY, GULFOILLUB, BLS, GOKULAGRO.
- No Financial Services, Power or Utilities company appears in either list.
- COALINDIA's Earnings Yield is in the high teens or above (not ~10.6%).
- SPARC stays near the top: its high profit is licensing income booked as revenue, which this spec does not try to detect. That is expected; it is why `OI share` and manual review stay.

## 9. Out of scope

- Detecting one-offs booked inside revenue or expenses (e.g. SPARC's licensing income).
- Splitting `Invest` into liquid and strategic.
- Changing the Magic Formula portfolio sleeve or its rules (top 3 per month, hold 12 months).
