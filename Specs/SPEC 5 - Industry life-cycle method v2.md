# Spec 5 of 7: Industry life-cycle method, version 2

Status: agreed with Nachiket on 23 Nov 2026. Not yet built.
Audience: Claude Code, working in this repo. Read `CLAUDE.md` first; this spec follows its conventions.
Order: after Specs 1–4. Specs 6 (industry map) and 7 (timeline and page layout) use this method's output, so build this first.

## 1. Purpose

The Industries page should tell Nachiket, at a glance, where each industry (at any classification level) is in its life cycle and which way it's heading. Today's method (`industry_lifecycle_trend`) is too fragile to rely on. This spec replaces the method; it changes the page only where the method is shown today (deep dive, life-cycle summary). Specs 6 and 7 add the new views.

## 2. Problems with today's method

`industry_lifecycle_trend` classifies each year from the growth of **summed** revenue across the group, with a fixed 8% bar, plus the direction of revenue-share HHI.

1. **The set of companies changes from year to year.** Summing whichever companies report each year picks up gaps and listings, not real growth. Across the whole universe, the latest year's revenue growth is 14.8% when you simply sum revenue, but 9.5% when you only count companies with data in both years.
2. **8% is a fixed nominal bar.** India's nominal GDP grows around 10–11%. An industry growing 9% is losing ground to the economy but is called Growth or Mature depending on a hard-coded number.
3. **Single years are noisy.** One bad year (FY21 COVID, a commodity downturn) flips a group to Decline.
4. **Cyclical industries get forced into the life cycle.** Metals, chemicals, fertilisers and oil swing between 25% growth and negative growth as commodity prices move. That's a cycle, not ageing, and the current method calls them Declining.
5. **No explanation.** A phase appears with no sign of why.
6. **One company can be "the industry."** Where one company makes most of the revenue, the group's life cycle is really that company's story, with no warning.

## 3. Definitions

**Like-for-like (LFL) growth** from year A to year B (B later) for a group: sum revenue in B and in A over **only the companies with revenue > 0 in both years**, then `(sum_B / sum_A)^(1/(B − A)) − 1`. NaN if fewer than *Minimum companies* (Spec 2's control) qualify. Use the cached `Rev Y1..Y10 (Cr)` columns.

**Growth window** `w`: 3 years by default (setting: 3 or 5). Cyclical groups always use 5 (section 5).

**Window growth** for year t: LFL growth from t − w to t. With 10 years of data and w = 3, phases exist for the latest 7 years; with w = 5, the latest 5.

**Reference growth** `ref`: a setting, default **10%** (a round number for India's long-run nominal GDP growth). The Macro sheet only holds about a year of GDP data, so it can't supply this. Caption the setting: "India's nominal GDP has grown roughly 10–11% a year over the last decade. An industry growing slower than this is losing share of the economy."

**Median return** for a group in year t: median across its companies of `ROCE Y·` (bounded, after Spec 1). For financial groups (`is_financial_group`, Spec 2) use `ROE Y·` instead.

## 4. Phase rule

For each group and each year t with a window growth `G`:

| Phase | Rule |
|---|---|
| **Decline** | `G < 0` |
| **Mature** | `0 ≤ G < ref` |
| **Emergent** | `G ≥ ref + emergent_margin` (setting, default 10pp, so 20% by default) **and** median return in t below the universe-wide median return in t **and** the group's revenue in t is under 1% of the universe's |
| **Growth** | `G ≥ ref`, and not Emergent |
| *(blank)* | `G` is NaN |

Emergent means growing very fast but still small and not yet earning good returns. In a listed-company universe this will be rare; that's expected.

**Direction qualifier** (latest year only, also computed per year for the timeline tooltip): compare `G` now with `G` three years earlier.
- `speeding up` if higher by at least `qualifier_pp` (setting, default 5pp)
- `slowing` if lower by at least `qualifier_pp`
- otherwise none

Display as e.g. "Growth, slowing" or "Mature, speeding up".

**COVID note**: when a window includes FY21 at either end, mark that year's cell with `covid_window = True`, so the views can show a small marker and the tooltip can say "Window includes FY21 (COVID), so growth may be distorted". Map fiscal-year labels the way the existing code does (`aggregate_universe_by_year` labels); don't hard-code that Y6 is FY21.

## 5. Cyclical industries

Use a curated list, not an automatic rule. On 20 Nov 2026 data, an automatic rule (growth volatility, years of decline, margin volatility) flagged Electrical Equipment and Banks but missed Fertilisers and Oil, so it isn't reliable enough on its own.

- New file `industry_config.py` (tracked in git) with `CYCLICAL_INDUSTRIES`, a set of **Industry-level** names. Default:
  `Ferrous Metals`, `Non - Ferrous Metals`, `Metals & Minerals Trading`, `Minerals & Mining`, `Chemicals & Petrochemicals`, `Fertilizers & Agrochemicals`, `Oil`, `Gas`, `Petroleum Products`, `Consumable Fuels`, `Paper, Forest & Jute Products`, `Textiles & Apparels`, `Cement & Cement Products`.
  Check every name against the `Industry` column (spelling and spaces exactly as in the workbook) and list any that don't match. Nachiket edits this file to change the list.
- Other levels:
  - Basic Industry: cyclical if its Industry (the most common one among its companies) is on the list.
  - Sector and Macro-economic Sector: cyclical if more than half of the group's latest revenue comes from cyclical Industries.
- Also add `CYCLICAL_BASIC_INDUSTRY_OVERRIDES: dict[str, bool]` (empty by default) to force a Basic Industry in or out, e.g. Sugar.
- Cyclical groups use a **5-year** window regardless of the setting, to look through the cycle, and are displayed as "Cyclical · Mature" etc.
- **Evidence column** (not used for classification): `Growth volatility (pp)` = standard deviation of the group's yearly LFL growth over the last 9 year-pairs, excluding the FY20→FY21 pair. Shown in tables and the deep dive so Nachiket can spot candidates for the list. In your summary, list the groups at Industry level with volatility ≥ 15pp that aren't on the list.

## 6. Dominance flag

`Top company share (%)` = the largest single company's share of the group's revenue in the latest year. If above 50%, flag the group: "One company makes {x}% of revenue, so this mostly reflects {SYMBOL}". Shown wherever a phase is shown (tooltip, deep dive). It doesn't change the phase.

## 7. Evidence signals (deep dive only)

Phases are decided by growth alone, which keeps them easy to understand. But maturity also shows in other signals. Compute these per group, latest year vs `w` years earlier, and show them in the deep dive as a small table: signal, then → now, a direction arrow and a plain-words reading.

| Signal | Measure | "Maturing" reading |
|---|---|---|
| Growth vs economy | window growth − ref | falling |
| Margins | median OPM | flat or falling after a rise |
| Reinvestment | summed Capex / summed Dep over the group's companies | falling towards 1× (maintenance, not expansion) |
| Returns | median ROCE (ROE for financials) | flat or falling |
| Concentration | revenue-share HHI (existing `industry_revenue_concentration_trend`) | rising (consolidation) |

Show a one-line summary under the table, e.g. "3 of 5 signals point to maturing." Don't fold these into the phase.

Dividend payout would be a useful sixth signal, but `Div` isn't in the universe cache. Leave it out and say so in `CLAUDE.md` as a possible later addition.

## 8. Code

- `lifecycle_panel(universe, group_col, settings, min_companies) -> DataFrame`, long format, one row per group × fiscal year: `Industry` (the group), `Year` (FY label), `Window Growth (%)`, `Window (y)`, `Phase`, `Qualifier`, `Cyclical`, `COVID Window`, `Median Return (%)`, `Revenue Share (%)`. Compute **all groups in one pass** with groupby on the cache, not a loop calling a per-group function. Specs 6 and 7 call this for every group at every level, and the current per-group loop (`industry_lifecycle_summary`) would be slow at Basic Industry. Wrap the call in `st.cache_data` in the page, keyed on level and settings.
- `lifecycle_group_facts(universe, group_col, settings) -> DataFrame` one row per group: current phase and qualifier, cyclical, growth volatility, top company share and symbol, evidence signals. (It can be split into two functions if cleaner.)
- `lfl_revenue_index(universe, group_col, group_value) -> Series`: a chained like-for-like revenue index (first year = 100, each year multiplied by that year's 1-year LFL growth). It replaces the summed-revenue S-curve in the deep dive, so the curve isn't distorted by the set of companies changing.
- Rewrite `industry_lifecycle_trend`, `industry_lifecycle_points` and `industry_lifecycle_summary` on top of `lifecycle_panel` (or replace them; keep the names if the page still uses them). `LIFECYCLE_PHASES` stays as is; "Cyclical" is a flag, not a fifth phase.
- **Settings**: replace both "Mature growth threshold" sliders (deep dive and life-cycle summary) with one page-level expander, "Life-cycle settings", next to Spec 2's Show controls: reference growth (default 10%), window (3 or 5 years), emergent margin (10pp), qualifier threshold (5pp). Use `_saved` session keys as elsewhere.

## 9. Page changes in this spec (only these)

- Deep dive: show "Currently in: Cyclical · Mature, slowing" (as applicable), the chained LFL revenue index in place of summed revenue, the evidence table, the growth volatility figure and any dominance warning. The phase timeline row and the transition points (Annealing, Shakeout, Disruption) stay, recomputed with the new method.
- Life-cycle summary: recomputed with the new method; add a "Cyclical" count column alongside the phases.

## 10. Before/after check (report to Nachiket)

At Industry level, a table of every group: old current phase, new current phase (with qualifier and cyclical flag), new window growth. Point out the biggest changes. Commodity industries moving from Decline to "Cyclical · …" and slow growers moving from Growth to Mature are expected.

## 11. Tests

- LFL growth: a company present only in the later year is excluded; a company with zero revenue in the base year is excluded; fewer than minimum companies → NaN.
- Each phase boundary: G = −0.1 (Decline), 0 (Mature), ref − 0.1 (Mature), ref (Growth), and Emergent with each of its three conditions failing in turn.
- Financial groups use ROE for the Emergent check.
- Qualifier: speeding up, slowing, none, and NaN when the earlier window is missing.
- Cyclical: Industry on the list; Basic Industry inheriting it; Sector by revenue majority (49% vs 51%); an override forcing in and out; cyclical groups using a 5-year window even when the setting is 3.
- COVID flag set for windows starting or ending at FY21 only.
- Growth volatility excludes the FY20→FY21 pair.
- Dominance flag at 50% (no flag) and 51% (flag).
- `lfl_revenue_index` starts at 100 and compounds correctly.
- `lifecycle_panel` gives the same result as computing one group alone.

## 12. Docs

`CLAUDE.md`: replace the life-cycle section with this method: definitions, phase rule, cyclical list and file, dominance flag, evidence signals, and why each change was made (section 2).
