# Spec 6 of 7: Industry map (growth vs returns, with trails)

Status: agreed with Nachiket on 23 Nov 2026, after reviewing a mock-up drawn from the 20 Nov data. Not yet built.
Audience: Claude Code, working in this repo. Read `CLAUDE.md` first; this spec follows its conventions.
Order: after Spec 5 (life-cycle method). Uses Spec 1 (bounded ROCE), Spec 2 (Show controls, financials helper, level handling) and Spec 5 (like-for-like growth, phases, cyclical flag).

## 1. Purpose

One chart that answers, at a glance, "how do industries compare, and which way is each one moving?" One bubble per group at the chosen classification level:

- **Across**: like-for-like revenue growth per year over the growth window (Spec 5).
- **Up**: median return in the latest year (ROCE; ROE for financials).
- **Size**: total market cap.
- **Colour**: current life-cycle phase (Spec 5).
- **Trail**: a line from where the group was one window ago to where it is now.

The reference lines split it into four corners: **Compounders** (high growth, high returns), **Capital-hungry growth** (high growth, low returns), **Cash cows** (low growth, high returns), **Struggling** (low growth, low returns).

What the mock-up showed on 20 Nov data, as a sanity check for the build: the commodity industries (chemicals, ferrous metals, fertilisers, gas, oil) all moved sharply left; electrical equipment moved right and up into Compounders; IT software slid left with steady ROCE (maturing); retailing's ROCE rose from about 5% to 12%.

## 2. Data

`industry_map_frame(universe, group_col, settings, min_companies, track) -> DataFrame`, one row per group:

| Column | Definition |
|---|---|
| `Industry` | group name (labelled "Industry" whatever the level, as elsewhere) |
| `Companies` | companies in the group |
| `Market Cap (Cr)` | sum, `min_count=1` |
| `Growth Now (%)` | LFL growth over the window ending at the latest year (Spec 5; cyclical groups use 5 years) |
| `Growth Then (%)` | LFL growth over the same-length window ending one window earlier |
| `Return Now (%)`, `Return Then (%)` | group median return in the latest year, and one window earlier |
| `Phase`, `Qualifier`, `Cyclical`, `Top Company Share (%)` | from Spec 5 |
| `Window Years` | text such as "FY23–FY26" and "FY20–FY23", for captions and tooltips |
| `COVID Window` | True if either window includes FY21 |

`track` is `"non_financial"` (ROCE, excludes financial groups) or `"financial"` (ROE, financial groups only). Never mix the two on one chart: ROE and ROCE aren't comparable.

Groups need at least *Minimum companies* (Spec 2) with values for **both** growth and return now; otherwise leave them out and count them in the caption.

## 3. Chart

Altair, built as layers in `charts.py` (`render_industry_map(...)`), following Spec 2's shared rules where they apply.

- **Bubbles**: area proportional to market cap (`scale type="sqrt"`), 70% opacity, thin surface-coloured outline. Colour by phase using `LIFECYCLE_PHASE_COLORS`.
- **Cyclical groups**: same phase colour but drawn as a **diamond** instead of a circle, and the legend explains it. Never colour alone.
- **Reference lines** (dashed, muted):
  - vertical at reference growth (Spec 5 setting, default 10%), labelled "Reference growth (10%)"
  - horizontal at the median of the groups' `Return Now`, labelled "Median of {level plural}"
- **Corner labels**: Compounders, Capital-hungry growth, Cash cows, Struggling, in muted text.
- **Axes**: "Revenue growth per year, {Window Years} (like-for-like)" and "Median ROCE, latest year" (or ROE). Percent ticks.
- **Axis range**: fit the 2nd–98th percentile of the plotted groups' now **and** then values, rounded outwards, always including the reference growth and 0. Groups outside are drawn at the edge as a small triangle pointing outwards, with the real value in the tooltip. Checkbox "Show full range" turns this off.

## 4. Trails

With every trail drawn, the long commodity trails dominate (seen in the mock-up). So:

- Control "Trails", radio: **Big movers** (default), **All**, **Selected**, **None**.
  - Big movers: groups whose growth changed by at least 8pp or whose return changed by at least 4pp (named constants).
  - Selected: groups picked in a multiselect next to the radio (also used for labels, section 5).
- A trail is a thin muted line from a small hollow dot (then) to the bubble (now). Altair has no arrowheads; the hollow start dot shows direction. Add one line to the legend: "○—● : one window ago → now".
- **Hovering** a bubble always shows its trail, whatever the radio says (Altair `selection_point(on="mouseover", fields=["Industry"])` driving trail opacity).

## 5. Labels

- Label the 12 largest groups by market cap, plus every group in the Selected multiselect. Checkbox "Labels" (on by default).
- At Basic Industry with many bubbles, labels can still overlap. Accept some overlap; don't build a label-placement algorithm. The Sector filter is the remedy, and the caption says so when more than 60 bubbles are shown.

## 6. Tooltip

Group name, parent sector (at Basic Industry and Industry level), companies, market cap, "Growth: 15.0% → 6.9% per year (FY20–FY23 → FY23–FY26)", "ROCE: 17.1% → 16.5%", phase with qualifier and "Cyclical" if so, the dominance warning if flagged, and "Window includes FY21 (COVID)" if flagged.

## 7. Controls and placement

- Placement: top of the page, directly under the level selector and Spec 2's Show controls. (Spec 7 moves it into a "Compare" tab.)
- Uses Spec 2's **Sector** filter and **Minimum companies**. The **Rows** limit doesn't apply to a scatter.
- Own controls, in one row: **Track** radio ("Non-financial (ROCE)" default / "Financial (ROE)"), **Trails** radio, **Selected** multiselect, **Labels** checkbox, **Show full range** checkbox.
- **Click to drill down**: clicking a bubble sets the deep-dive selection to that group (`st.altair_chart(..., on_select="rerun")` and the deep-dive selectbox's session key). If the installed Streamlit version doesn't support selection events, skip this and say so in your summary; don't upgrade Streamlit just for it.

## 8. Captions

Above: "Each bubble is a {level}. Across: like-for-like revenue growth per year over {Window Years}. Up: median ROCE. Size: market cap. Colour: life-cycle phase; diamonds are cyclical industries. Lines show where each one was one window earlier."

Below, generated from the data: the group that moved furthest towards Compounders, the one that moved furthest away, and counts per corner, e.g. "Compounders: 9 · Capital-hungry growth: 7 · Cash cows: 14 · Struggling: 16." Plus "{n} {level plural} left out: too few companies with data." If any window includes FY21, add: "The earlier window includes FY21 (COVID), so 'then' growth is distorted for some groups."

## 9. A data table to go with the map

Under the chart, an expander "Map data" with `industry_map_frame` as a sortable `st.dataframe` (number formats as the scorecard uses). This replaces the need for the separate growth, size and intensity charts that Spec 7 removes.

## 10. Tests

- `industry_map_frame`: then/now windows use the right years for w = 3 and w = 5, and a cyclical group uses 5 when the setting is 3; financial groups appear only in the financial track; groups below the minimum are excluded and counted.
- Big movers selection at the thresholds (8pp, 4pp, just under each).
- Axis range: includes the reference growth and 0; percentile clipping; the full-range switch.
- Corner counts add up to the plotted groups.

Then check the page by hand at Sector, Industry and Basic Industry (with and without a sector filter), and in both tracks. Compare the Industry-level picture with the observations in section 1.

## 11. Docs

`CLAUDE.md`: an "Industry map" section covering the axes, windows, trails rule, tracks, and why financials are separate.
