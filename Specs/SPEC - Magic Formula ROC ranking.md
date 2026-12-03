# Spec: Magic Formula ROC ranking (uncapped ROC, no negative capital)

Status: agreed with Nachiket on 3 Dec 2026. Not yet built.
Audience: Claude Code, working in this repo. Read `CLAUDE.md` first. Follows "SPEC - Magic Formula inputs.md" (already built: `MAGIC_FORMULA_VERSION = 2`).
Scope: `magic_formula_inputs()`, `magic_formula_ranking()` and what displays them. No change to `_bounded_return_ratio`, ROCE/ROE, or any other screen.

## 1. Problem

`magic_formula_inputs()` computes ROC with `_bounded_return_ratio`, so ROC is capped at 200% and every company with capital ≤ 0 is also set to 200%. The ranking then treats all of them as equally best on ROC.

On the 3 Dec 2026 data (₹2,000 Cr floor, 952 ranked):

| Basis | Tied at 200% ROC | Of which capital ≤ 0 | Capital > 0 but ROC > 200% |
|---|---|---|---|
| Plain WC | 48 | 43 | 5 |
| Ex Cash | 68 | 58 | 10 |

Effects:
- About 68 companies share the best ROC rank (34.5 in Ex Cash), so among them only Earnings Yield decides the order. Four of the Ex Cash top 10 sit at exactly 200% (SPARC, VEDL, SENCO, MSTCLTD).
- Companies with capital ≤ 0 (SENCO, MSTCLTD, RITES, NUVOCO, LLOYDSME, SPORTKING, UNIPARTS in the Ex Cash top 30) are ranked as if they had the best ROC. Their ROC isn't a comparable number at all.
- Companies with a tiny positive capital base (SPARC 1,123%, VEDL 863% in Ex Cash) show as 200% with no flag, so they look ordinary.

The cap exists to keep charts and the "every year above X" checks sane (Spec 1). A ranking only uses order, so extreme values do no harm there; the cap only destroys information.

## 2. Changes

### 2.1 Rank on uncapped ROC

In `magic_formula_inputs()`, keep the raw ratio that `_bounded_return_ratio` already returns (`roc, roc_raw = ...`) and use it:

- `ROC (%)` = raw ROC = EBIT used ÷ Capital × 100, unrounded for ranking, rounded to 2 dp for display. Defined only where Capital > 0.
- `ROC Rank` ranks this raw value (descending, average rank for ties, as today).
- Keep the bounded value as `ROC capped (%)` only if something else reads it; otherwise drop it from this frame.

### 2.2 Exclude capital ≤ 0

Add an exclusion reason, checked after the existing four:

```python
MAGIC_FORMULA_EXCLUSION_REASONS = [
    "Financial, power or utility sector",
    "Missing data",
    "Net cash exceeds market cap",
    "EBIT ≤ 0",
    "Capital ≤ 0 (ROC not meaningful)",
]
```

- A company is excluded when Capital ≤ 0 for that basis. So a company can be ranked in Plain WC but excluded in Ex Cash (cash pushed its capital below zero), and that is expected.
- It appears in the "Excluded" expander with this reason, and `magic_formula_exclusion_detail()` explains it: "excluded: capital (Net Block + Working Capital[ − Cash]) is ₹X Cr, not positive, so return on capital isn't meaningful".
- Like every exclusion, it is applied before ranking, so it doesn't move anyone else's rank.
- Remove the now-unreachable "Negative capital (ROC capped)" flag.

### 2.3 Flag very high ROC

New constant `MAGIC_FORMULA_HIGH_ROC_FLAG = 200.0` (%). When raw ROC > that value, add the flag `Very small capital base (ROC X%)`, with X rounded to a whole number. Flag only; no effect on the rank.

### 2.4 Version

Ranks change, so bump `MAGIC_FORMULA_VERSION` to 3 and update its comment ("3: ROC ranked uncapped; capital ≤ 0 excluded"). `history.magic_formula_version_note()` already handles any start version below the end version; check its wording still reads well for 2 → 3 (e.g. "Magic Formula definition changed on <date>").

## 3. Display

- Magic Formula tab: `ROC (%)` shows the raw value (e.g. 1,123.00%). Add the new flag to the `Flag` column. Update the caption's ROC sentence to: "Return on Capital = operating EBIT ÷ (Net Block + Working Capital), with or without cash; companies whose capital is zero or negative aren't ranked."
- Data Explorer Filters row: unchanged apart from the new exclusion reason text.
- `CLAUDE.md`: update the Magic Formula section (ROC uncapped for ranking, new exclusion, new flag, version 3), and remove the line saying Magic Formula ROC ranks often tie at 200%.

## 4. Tests

- Two companies, same EY, raw ROC 300% and 250% (capital > 0): the 300% one has the better ROC Rank (today they tie).
- Capital = 0 and capital < 0 with EBIT > 0: both excluded with reason "Capital ≤ 0 (ROC not meaningful)"; neither appears in the ranked frame; the remaining companies' ranks are the same as when those two are removed from the input entirely.
- A company with capital > 0 in Plain WC and ≤ 0 in Ex Cash: ranked in Plain WC, excluded in Ex Cash.
- Raw ROC 250%: flag "Very small capital base (ROC 250%)"; raw ROC 150%: no such flag.
- `_bounded_return_ratio` and ROCE/ROE results unchanged (existing tests still pass).
- Snapshot JSON written after the change carries `"magic_formula_version": 3`.

## 5. Acceptance on the real data

After the change, default ₹2,000 Cr floor, data as of 3 Dec 2026. From a script outside the app; small rank differences are fine, the points below are not.

Ex Cash:
- 58 companies excluded for capital ≤ 0; 894 ranked.
- SENCO and MSTCLTD are excluded (they were #3 and #6).
- Top 10 roughly: SPARC, VEDL, BBTC, NATIONALUM, HINDZINC, COALINDIA, CHENNPETRO, KERNEX, WEBELSOLAR, PANAMAPET.
- SPARC (ROC ~1,123%) and VEDL (~863%) carry the "Very small capital base" flag.

Plain WC:
- 43 excluded for capital ≤ 0; 909 ranked.
- SENCO excluded (was #2).
- Top 10 roughly: VEDL, SPARC, BBTC, CHENNPETRO, HINDZINC, KERNEX, NATIONALUM, PANAMAPET, WEBELSOLAR, SOTL.

## 6. Known, not fixed here

- VEDL: profit from before its demerger measured against post-demerger capital (hence the tiny capital base). The new flag makes it visible; a restructuring exclusion was deferred.
- BBTC: holding company; consolidated profit vs its own market cap overstates EY. Deferred (minority-interest or manual exclusion).
- SPARC: licensing income booked as revenue. Not detectable from the workbook.
