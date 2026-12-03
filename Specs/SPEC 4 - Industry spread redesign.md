# Spec 4 of 4: Industry spread redesign

Status: agreed with Nachiket on 23 Nov 2026. Not yet built.
Audience: Claude Code, working in this repo. Read `CLAUDE.md` first; this spec follows its conventions.
Order: last. Needs Spec 1 (bounded return ratios), Spec 2 (shared Show controls, layout helpers). Independent of Spec 3.

## 1. Problem

The Industry spread chart is a box plot per industry. The x-axis runs from about −400 to 2,000 to fit a few outliers, while almost every company sits between −20% and 60%. Every box is squashed into the same thin strip, so you can't compare industries, which is the chart's whole point. The outlier dots add clutter but no information you can act on.

Spec 1 removes the worst outliers at the source (ROCE now ranges from −100 to 200). This spec makes the chart readable regardless.

## 2. New chart: a range chart instead of a box plot

One row per group (at the chosen classification level), showing:
- a **thin line** from the 10th to the 90th percentile
- a **thick bar** from the 25th to the 75th percentile (the middle half of companies)
- a **dot** at the median
- a **vertical reference line** at the median of **all companies in the universe** for this metric, labelled "All companies: 14%"

No whiskers, no outlier dots. A small key above the chart explains the marks: "dot = median · thick bar = middle 50% of companies · thin line = middle 80%".

Data function in `data_loader.py`: `industry_metric_spread_summary(universe, row, min_companies, group_col) -> DataFrame` with one row per group: `Industry` (the group, labelled "Industry" whatever the level, as the existing frame functions do), `Count`, `P10`, `P25`, `Median`, `P75`, `P90`, `IQR`, plus `Lowest`/`Highest` (symbol and value of the extreme companies, for the tooltip). Keep `industry_metric_spread_frame` (per-company rows) for the optional dots in section 4.

## 3. Axis range: fit the bulk of companies, not the extremes

- X-axis domain = the **2nd to 98th percentile of all companies in the universe** for this metric, rounded outwards to a tidy number (multiples of 5 or 10), and always including 0. Computed from the whole universe, so it doesn't jump when the Sector filter or Rows limit changes.
- Marks are clipped to the domain (`clip=True`). Where a group's P10 or P90 line runs past an edge, end it with a small arrowhead at the edge.
- **Edge counts**: at each end of a row, if any of that group's companies lie beyond the domain, show a small grey text like "2 ◂" on the left or "3 ▸" on the right. Tooltip on it: "3 companies above 120%: ABC 340%, DEF 210%, GHI 150%" (up to 5 symbols).
- A checkbox "Show full range", off by default, switches the domain to the true min/max for anyone who wants it.

Quantiles and IQR are always computed on **all** of the group's companies. Only the drawing is clipped.

## 4. Optional individual companies

Checkbox "Show individual companies" (off by default): adds each company as a small, faint dot on its group's row, with slight vertical jitter so they don't sit on top of each other. Tooltip: symbol and value. Companies beyond the axis domain still appear only in the edge counts. With this on, the Rows limit from Spec 2 still applies.

## 5. Sorting

Selectbox "Sort by" (key `industries_spread_sort`), next to the Metric selector:
- **Median, highest first** (default): which groups earn the most
- **Spread (IQR), widest first**: which groups are most mixed (today's only order)
- **Name**

For metrics where lower is better (none in `QUALITY_METRIC_OPTIONS` today), "highest first" should become "best first". Read the direction from the metric's config rather than assuming higher is better.

Then apply Spec 2's Rows limit (first N/2 and last N/2, with the "··· more ···" gap row).

## 6. Tooltip on each row

Group name (full), number of companies, P10 / P25 / median / P75 / P90, IQR, and the lowest and highest company (symbol and value).

## 7. Captions

Above the chart, replace today's caption with:

"How spread out each {level}'s companies are on one metric. A narrow bar means its companies look alike; a wide one means the median hides very different businesses. The axis covers 96% of all companies; the rest are counted at the edges."

Below it, keep the existing "most divergent / most convergent" line, using IQR over the **eligible** groups (before filtering), and add the highest and lowest median: "Highest median: Personal Products (38%). Lowest: Realty (4%)."

## 8. Code changes

- `charts.py`: new `render_range_chart(summary, edge_counts, domain, reference_value, order, show_dots=None)` built from Altair layers (rule for P10–P90, bar for P25–P75, point for median, rule for the reference line, text for edge counts). Uses Spec 2's height and label helpers.
- Remove `render_boxplot_chart` once nothing uses it (today only `pages/industries.py` does; grep to confirm).
- A helper for the axis domain and edge counts in `data_loader.py`, e.g. `spread_axis_domain(values, lo_pct=0.02, hi_pct=0.98) -> (lo, hi)` and `edge_counts(frame, domain) -> DataFrame`, so they're testable without Streamlit.

## 9. Tests

- `industry_metric_spread_summary`: quantiles for a hand-built group (e.g. values 1..10); a group below the minimum is excluded; `Lowest`/`Highest` correct.
- `spread_axis_domain`: rounds outward, always includes 0, ignores the top and bottom 2%; same result regardless of which groups are filtered for display.
- `edge_counts`: companies beyond each edge counted per group, with the right symbols listed (at most 5, most extreme first).
- Sorting: median, IQR and name orders; ties broken by name.

Then check the page by hand at Industry and Basic Industry, for ROCE and Operating Margin, and confirm the groups now spread across the width of the chart. Include a before/after note in your summary.

## 10. Docs

`CLAUDE.md`: replace the box-plot description in the Industries page section with the range chart, the clipped axis rule, and why (a few outliers squashed every box into one strip).
