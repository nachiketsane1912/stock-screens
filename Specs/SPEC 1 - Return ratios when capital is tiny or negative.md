# Spec 1 of 4: Return ratios when capital is tiny or negative

Status: agreed with Nachiket on 23 Nov 2026. Not yet built.
Audience: Claude Code, working in this repo. Read `CLAUDE.md` first; this spec follows its conventions.
Order: build this first. Specs 2–4 (Industries page charts) assume it is done, because the extreme ROCE values are a main reason the Industry spread chart is unreadable.

## 1. Problem

`add_roce()` and `add_capex_and_ratios()` divide profit by a capital base with `_safe_divide`, which only guards against zero. When the base is negative or tiny, the result is wrong or extreme:

| Case | Example | Today | What it really means |
|---|---|---|---|
| Base ≤ 0, profit > 0 | HAL: customer advances make capital employed ex-cash negative | ROCE ex-cash −172%, −220%, −546% | Excellent: the business runs on other people's money |
| Base ≤ 0, profit ≤ 0 | Loss-making company with negative capital or negative net worth | A **positive** ratio (negative ÷ negative) | Bad |
| Base > 0 but tiny | COLPAL 954%, CASTROLIND 356%, one company ~1,900% | Huge number | Very high return, but the exact figure is meaningless |

Measured on the 20 Nov 2026 data: 493 companies have at least one year of negative ROCE ex-cash despite positive operating profit, and 67 have a 7-year median ROCE ex-cash above 100%. Effects:
- Wrong verdicts: such companies fail the ROCE checks in Moats, Nalanda's F, CCP, Underestimated (gate 10), and get poor Magic Formula (ex-cash) ranks.
- Unreadable charts: a handful of values at −200% or +1,900% stretch every chart axis (Industry spread, Data Explorer trends).

## 2. Ratios covered

| Row | Profit | Base | Where computed |
|---|---|---|---|
| `ROCE` | `PBIT` | `CapitalEmployed` | `add_roce` |
| `ROCEExCash` | `PBIT` | `CapitalEmployedExCash` | `add_roce` |
| `MagicROC` | `PBIT` | `NB + WC` | `add_roce` |
| `MagicROCExCash` | `PBIT` | `NB + WC − Cash` | `add_roce` |
| `ROE` | `Net` | `NetWorth` | `add_capex_and_ratios` |

Margins (OPM, NPM) are not covered: revenue is never negative, so they don't have this problem.

## 3. Rule

Two constants near the other config in `data_loader.py`:

```python
RETURN_RATIO_CAP = 200.0     # %: highest value any return ratio is reported as
RETURN_RATIO_FLOOR = -100.0  # %: lowest value
```

For each ratio, per year (and TTM, where the ratio has a TTM column):

| Base | Profit | Value stored under the existing row name | Flag |
|---|---|---|---|
| > 0 | any | `profit / base × 100`, then clipped to [FLOOR, CAP] | `capped` if clipping changed it, else none |
| ≤ 0 | > 0 | `CAP` | `negative capital, profitable` |
| ≤ 0 | ≤ 0 | `FLOOR` | `negative capital, loss-making` |
| missing | or missing | NaN (as today) | none |

Why cap rather than NaN: `metric_moat_passes` treats any missing year as "not enough history" (`pd.NA`). Using NaN would turn a strong company into an "unknown" rather than a pass. A capped value passes the "every year above X" and "median above X" checks naturally, sorts correctly, and keeps charts readable.

Keep the uncapped value too, as a row named `{ratio}Raw` (e.g. `ROCERaw`), so Data Explorer can show what was capped. `{ratio}Raw` is NaN where the base is ≤ 0 (there is no meaningful raw figure there).

Implement once, as a helper used for all five ratios, e.g. `_bounded_return_ratio(profit, base) -> (bounded, raw)`. Don't repeat the logic five times.

## 4. Downstream effects (expected, not bugs)

- Every screen and chart reads the existing row names, so all pick up the fix automatically. No screen code should need changing. **Check this**: grep for every use of the five row names and their cached `Y1..Y10` / `Latest` columns, and confirm none relies on the old negative values.
- **Magic Formula ranking**: several companies will tie at 200% ROC. Ties already get an average rank; keep that. Mention it in `CLAUDE.md`.
- **Industry thresholds** (`industry_metric_thresholds`, Moats percentile defaults): percentiles will shift slightly. Expected.
- **Underestimated spec, gate 10 note** ("A year with zero or negative ex-cash capital gives a meaningless ROCE; leave it as computed"): now superseded. Update that note in `SPEC - Underestimated screen.md` to point here.

## 5. Data Explorer

Where Data Explorer shows ROE, ROCE or ROCE ex-cash per year (the "Returns (%)" table and the Trends chart):
- Show the bounded value.
- Mark capped cells: `200 ▲` / `−100 ▼` in the table, with a caption underneath listing the years and why, e.g. "FY24: capital employed ex-cash was negative (−1,240 Cr) while PBIT was positive, so ROCE ex-cash is shown as 200% (the cap)". For `capped` cases, give the raw value: "FY26: raw ROCE 954%, shown as 200%".
- No change to the Trends chart beyond plotting the bounded values.

## 6. Cache

`build_universe_cache()` already stores `ROCE/ROCEExCash/ROE Y1..Y10 (%)` and the `MagicROC… Latest (%)` columns; they now hold bounded values. Don't add `Raw` columns to the cache unless a screen needs them (none does).

A **Refresh** of the universe cache is needed after this change. Note this in `CLAUDE.md`, as with earlier schema changes.

## 7. Before/after check (do this, then report to Nachiket)

Before changing code, build the universe cache from the current `Raw data.xlsx` and save every screen's pass list (one CSV, gitignored, in a temp folder). After the change, rebuild and compare. Report:
- for each screen in `SCREEN_LABELS`: count passing before → after, and the symbols that newly pass or newly fail
- the Underestimated funnel before → after (both tracks)
- Magic Formula top 10 (both lists) before → after
- spot checks: HAL and BSE ROCE ex-cash per year (should now be 200 where capital was negative); COLPAL (capped at 200); one loss-making company with negative net worth (ROE should be −100, not positive)

Large changes in the Moats ROE or Nalanda's F lists are expected. Anything else changing a lot: stop and explain why before committing.

## 8. Tests

Synthetic sheets with hand-computable values. Cover, for at least ROCE ex-cash and ROE:
- normal case: base > 0, value within bounds, unchanged from today's formula
- base > 0, value above the cap → 200, flag `capped`, raw kept
- base > 0, loss large enough to go below −100 → −100
- base < 0, profit > 0 → 200
- base < 0, profit < 0 → −100 (today's code gives a positive number: this is the regression test)
- base = 0 → same as base < 0
- missing profit or base → NaN
- a company with one negative-capital year now **passes** an "every year ROCE ex-cash ≥ 20%" Moats check that it failed before
- Magic Formula ranking with two companies tied at the cap gets equal (average) ranks

Existing tests that assert the old negative or positive-from-two-negatives values should be updated, with a comment pointing to this spec.

## 9. Docs

- `CLAUDE.md`: in the ROCE section and the ROE line, add the rule table from section 3 and the reason caps beat NaN.
- `README.md`: one line under Data Explorer: "Return ratios are bounded to −100%…200%; a negative capital base is shown as the bound, not a misleading negative figure."
