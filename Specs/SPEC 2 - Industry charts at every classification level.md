# Spec 2 of 4: Industry charts at every classification level (groundwork)

Status: agreed with Nachiket on 23 Nov 2026. Not yet built.
Audience: Claude Code, working in this repo. Read `CLAUDE.md` first; this spec follows its conventions.
Order: after Spec 1 (return ratios). Specs 3 (heatmap) and 4 (spread) build on the shared pieces added here, so build this one before them.

## 1. Problem

The Industries page has a **Classification level** selector (`LIFECYCLE_LEVELS`: Basic Industry, Industry, Sector, Macro-economic Sector), and the heatmap and spread charts already accept `group_col`. But they only read well at the Industry level. On 20 Nov 2026 data, groups with at least 5 companies:

| Level | Groups | With ≥ 5 companies |
|---|---|---|
| Sector | 22 | 22 |
| Industry | 57 | 54 |
| Basic Industry | 180 | 125 |

At Basic Industry, both charts would need 125 rows. Today's chart helpers also cap height at 900 px (`min(900, 20 × rows)`), which already makes Altair skip every second label at the Industry level, and they cut long names ("Non - Ferrous Met…").

This spec adds the shared controls and layout rules so both charts work at **every** level, including Basic Industry. It does not redesign the charts themselves (Specs 3 and 4 do).

## 2. Shared "Show" controls

One row of controls above the heatmap, applying to both the heatmap and the spread chart (so they always show the same set of groups). Use `st.columns`. Keys prefixed `industries_show_`.

| Control | Shown when | Options | Default |
|---|---|---|---|
| **Sector** | Level is Basic Industry or Industry | Multiselect of sectors | All |
| **Minimum companies** | Always | Number input, 3–20 | 5 |
| **Rows** | Always | "All", or a number (10–100) | All for Sector, Macro-economic Sector and Industry; **40** for Basic Industry |

Rules:
- **Sector filter** keeps groups whose companies mostly belong to the chosen sectors. Build a mapping `group → Sector` from the universe (the most common Sector among the group's companies; at Basic Industry and Industry this should be unique, but don't assume it). Put this in `data_loader.py` as `group_parent_sector(universe, group_col) -> pd.Series`.
- **Minimum companies** replaces the hard-coded `min_companies=5` passed to `industry_metric_heatmap_frame` and `industry_metric_spread_frame`. Count is per metric (as today): a group can qualify for one metric and not another.
- **Rows**, when a number N: each chart applies its own sort (Specs 3 and 4 define the sorts), then shows the **first N/2 and last N/2** rows, so you always see both the best and the worst. Between them, a single non-data row labelled "··· 45 more ···" (the count hidden). If the filtered set has N or fewer rows, show all of them and no gap row.
- The Rows limit only decides which rows are **drawn**. Anything computed across groups (ranks, colours, the universe median) must be computed on all eligible groups before filtering, so filtering never changes a cell's colour or rank. Specs 3 and 4 rely on this.

Below the controls, one caption: "Showing 40 of 125 basic industries with at least 5 companies (sector filter: Capital Goods, Chemicals)." Use the level's own name, lower-cased and pluralised ("basic industries", "industries", "sectors", "macro-economic sectors").

## 3. Shared chart layout rules (`charts.py`)

Apply to `render_heatmap_chart` now; Spec 4's new spread chart must follow the same rules.
- **Row height** 22 px per row, plus a fixed allowance for axes. **Remove the 900 px cap**: with the Rows control there's no need for it, and the cap is what makes labels disappear. If more than 120 rows would be drawn, show an `st.caption` suggesting the Rows or Sector controls, but still draw them all.
- **Every row labelled**: set the y-axis `labelOverlap=False`, and `labelLimit` to 260 px so most names fit. Longer names are cut with "…", and the full name is always in the tooltip.
- **Axis title**: the level's name ("Basic Industry"), not blank, so it's clear which level is shown.
- Put the helper for height and axis settings in one place (e.g. `_category_axis(order, level_name)` and `_category_height(n_rows)`), so Specs 3 and 4 reuse it.

## 4. Financials helper

Several metrics don't apply to lenders and insurers (Liabilities/Equity and Interest/Op. Profit in the heatmap; Spec 3 uses this). Add, in `data_loader.py`:
- `FINANCIAL_SECTOR = "Financial Services"` and switch the three existing `universe["Sector"] == "Financial Services"` comparisons (Underestimated) to use it.
- `is_financial_group(universe, group_col) -> pd.Series[bool]`: True where `group_parent_sector` is `FINANCIAL_SECTOR`. At Macro-economic Sector level, check the group name instead (it is also "Financial Services" there).

## 5. Everything else on the page

The other sections (scorecard, relative size, growth trajectory, competitive intensity, deep dive) **don't** use the new controls in this spec. Leave them as they are. If one of them already becomes unreadable at Basic Industry (e.g. the Relative size bar chart with 180 bars), list it in your summary for Nachiket, but don't change it.

## 6. Tests

- `group_parent_sector`: a group whose companies are split 3/1 across two sectors maps to the majority sector; one with a single sector maps to it.
- `is_financial_group` at all four levels.
- Row selection helper (put it in `data_loader.py` so it's testable, e.g. `select_display_rows(ordered_groups, n) -> (shown, hidden_count)`): N = all; N larger than the group count; N odd (first ⌈N/2⌉, last ⌊N/2⌋); hidden count correct.
- The Minimum companies value reaches both frame functions (a group with 4 companies appears at minimum 3, not at minimum 5).

Also run the page by hand at all four levels (and with a sector filter at Basic Industry), and confirm no errors and that every drawn row is labelled. Say in your summary which levels you checked.

## 7. Docs

`CLAUDE.md`: a short "Industries page: shared Show controls" section covering the controls, the "compute on all, then filter for drawing" rule, and the layout helpers.
