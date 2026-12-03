# Spec 3 of 4: Industry heatmap redesign

Status: agreed with Nachiket on 23 Nov 2026. Not yet built.
Audience: Claude Code, working in this repo. Read `CLAUDE.md` first; this spec follows its conventions.
Order: after Spec 1 (return ratios) and Spec 2 (shared Show controls, layout helpers, financials helper). Uses all of Spec 2.

## 1. Problem

The heatmap on the Industries page is "an ocean of blue":
- **Min-max scaling lets one industry set the scale.** `industry_metric_heatmap_frame` scales each column so the lowest median is 0 and the highest is 1. One extreme industry pushes everything else to one end: Interest/Op. Profit and Liabilities/Equity are almost solid dark blue, and SSGR is pale everywhere except Insurance.
- **One hue.** Shades of blue can't show "better or worse than typical", and 0.4 vs 0.5 is hard to see.
- **No numbers.** You can't tell what a cell means without hovering.
- **Financial metrics that don't apply.** Liabilities/Equity and Interest/Op. Profit are meaningless for banks and insurers but are coloured anyway.
- Missing cells are plain white, which looks like an error.
- Rows are sorted by average normalised score only.

## 2. Colour by percentile rank

Replace min-max scaling with **percentile rank within each column**:
- For each metric, rank the eligible groups' medians and convert to 0–1: `(rank − 1) / (n − 1)`, using average rank for ties (`Series.rank(method="average")`). With one eligible group, use 0.5.
- Flip for `direction="lower"` so 1.0 is always "best".
- Compute ranks over **all eligible groups at the chosen level** (enough companies, and not excluded as financials for that metric), **before** the Sector filter and Rows limit from Spec 2. Filtering must never change a cell's colour.
- Keep the column name `Normalized` for the 0–1 value. Add `Rank` (1 = best) and `Of` (number of eligible groups) for the tooltip.

Result: every column uses the full colour range, and no single outlier can wash out the rest.

## 3. Two-colour scale

- Diverging scale on `Normalized`, domain [0, 1], midpoint 0.5: worst = `STATUS_CRITICAL` red, middle = a light neutral grey, best = `STATUS_GOOD` green (both from `tables.py`, so the page matches the rest of the app's status colours).
- Legend: three labels only, "Worse", "Middle", "Better". Not 0.0–1.0.
- If red/green proves hard to read, a blue-orange alternative is fine; keep it a named constant in `charts.py`.

## 4. Numbers in the cells

- Each cell shows the group's **median** for that metric (`Value`), formatted per metric: percentages as `18%` (no decimals; one decimal if the absolute value is under 10), and the SSGR column the same way. Keep the format in a small per-metric config next to `heatmap_metrics`, not hard-coded in the chart.
- Text colour switches between dark and white depending on background, so it stays readable on dark red and dark green (an Altair `condition` on `Normalized` near 0 or 1 is enough).
- **Tooltip**: group name (full, not cut), metric, median, "Rank 12 of 54 (1 = best)", number of companies used, and the median across **all companies in the universe** for that metric (a fixed reference point).

## 5. Not applicable and missing cells

Three cases, all drawn as light grey with text:
- **"n/a"**: the metric doesn't apply. `Liabilities / Equity` and `Interest / Op. Profit` for financial groups (`is_financial_group` from Spec 2). Add a `skip_financials: True` flag to those two entries in `heatmap_metrics`.
- **"few"**: the group has fewer companies with this metric than the Minimum companies setting (Spec 2).
- Groups that are "few" in **every** column are dropped from the heatmap entirely (as today).

These cells are excluded from ranking (section 2), so financials don't distort the leverage columns' ranks for everyone else.

Tooltip for these cells explains which case it is.

## 6. Columns and sorting

- **Column order**, grouped by meaning, left to right: Operating Margin, Net Margin | ROE, Nalanda's F | Liabilities / Equity, Interest / Op. Profit | SSGR. A thin vertical gap or rule between the groups is nice to have, not required.
- **Column labels on top, horizontal** (`orient="top"`, `labelAngle=0`), wrapping onto two lines if needed. No more rotated labels at the bottom.
- **"Sort by" control** (selectbox, key `industries_heatmap_sort`) next to the heatmap: "Overall (average rank)" (default) or any one metric. Always best first.
  - Overall = mean of the group's `Normalized` values across its non-"n/a", non-"few" cells. Ties broken by group name.
- Then apply Spec 2's Rows limit (first N/2 and last N/2 of this order, with the "··· more ···" gap row). The gap row has no colour and no tooltip.

## 7. Caption

Replace the current caption with:

"Median of each metric for every {level} with at least {min} companies. Colour shows how each {level} ranks against the others on that metric: green is better, red is worse, grey is middle. Ranks are flipped for metrics where lower is better (debt). Financial-sector groups show n/a for the two debt columns, which don't apply to lenders."

(Use the Spec 2 level name.)

## 8. Code changes

- `industry_metric_heatmap_frame` (`data_loader.py`): percentile ranking, `Rank`/`Of`, the `skip_financials` handling, a `Status` column (`ok` / `n/a` / `few`), and the universe-wide median per metric. Keep its UI-free signature style; take `min_companies` from Spec 2's control.
- New `heatmap_sort_order(frame, sort_by) -> list[str]` in `data_loader.py`, so sorting is testable.
- `render_heatmap_chart` (`charts.py`): diverging scale, text layer, grey status cells, top-oriented x-axis, Spec 2's height and label helpers. It is only used by this page; check with grep before changing its signature.

## 9. Tests

- Ranking: four groups with medians 10, 11, 12, 500 get Normalized 0, ⅓, ⅔, 1. The outlier no longer squashes the others (today's scaling would give roughly 0, 0.002, 0.004, 1).
- Direction flip for a "lower" metric.
- Ties get equal Normalized values.
- One eligible group → 0.5.
- A financial group gets `n/a` for the two debt columns and is excluded from those columns' ranks; its other columns are ranked normally.
- A group below the minimum for one metric gets `few` there, and is dropped only when `few` everywhere.
- Ranks are identical whether or not a Sector filter or Rows limit is applied.
- `heatmap_sort_order`: Overall ignores `n/a`/`few` cells; single-metric sort puts the best first for both directions.

Then check the page by hand at Industry and Basic Industry (with the default 40-row limit), and confirm the two debt columns are no longer near-solid.

## 10. Docs

`CLAUDE.md`: replace the heatmap's "min-max normalized" description with percentile ranking, and explain why (one outlier set the scale).
