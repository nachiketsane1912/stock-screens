import html
import math

import altair as alt
import numpy as np
import pandas as pd
import streamlit as st

from tables import STATUS_CRITICAL, STATUS_GOOD, STATUS_MUTED, inr_short

CHART_HEIGHT = 280
SERIES_COLOR_SCHEME = "set2"
HIGHLIGHT_COLOR = "#f5a623"
BASE_COLOR = "#4c78a8"


def render_trend_chart(frame: pd.DataFrame, x_field: str = "Date", x_type: str = "T") -> None:
    """One trend line chart, y-axis auto-scaled to the data's own range instead
    of anchored at 0 — a plain st.line_chart always starts at 0, which flattens
    series like PMI (~50-75) or FX reserves (~600-800) into a hard-to-read band
    near the top of the chart. Smoothed (monotone) lines with point markers and
    hover tooltips, on a distinct color palette from Streamlit's native chart
    default, make each series easier to read and compare at a glance.

    `x_field`/`x_type` default to a temporal "Date" axis; pass a categorical
    field instead (e.g. fiscal-year labels, not real dates) with `x_type="N"`,
    sorted to `frame`'s own (already-chronological) row order rather than
    alphabetically.
    """
    if frame.dropna(how="all").empty:
        st.caption("Not enough history")
        return

    long = frame.copy()
    long.index.name = x_field
    long = long.reset_index().melt(id_vars=x_field, var_name="Series", value_name="Value").dropna(subset=["Value"])

    x_kwargs = {"title": None}
    if x_type != "T":
        x_kwargs["sort"] = list(frame.index)
    chart = (
        alt.Chart(long)
        .mark_line(point=alt.OverlayMarkDef(size=55, filled=True), strokeWidth=2.5, interpolate="monotone")
        .encode(
            x=alt.X(f"{x_field}:{x_type}", **x_kwargs),
            y=alt.Y("Value:Q", title=None, scale=alt.Scale(zero=False)),
            color=alt.Color("Series:N", title=None, scale=alt.Scale(scheme=SERIES_COLOR_SCHEME)),
            tooltip=[x_field, "Series", "Value"],
        )
        .properties(height=CHART_HEIGHT)
    )
    st.altair_chart(chart, use_container_width=True)


def render_grouped_bar_chart(
    frame: pd.DataFrame, color_domain: list | None = None, color_range: list | None = None
) -> None:
    """Grouped bar chart: one FY on the x-axis, each of `frame`'s columns
    as its own bar offset side-by-side within that FY (Altair's xOffset —
    the native grouped-bar idiom; st.bar_chart only stacks, it can't group).
    Rounded bar tops and hover tooltips, on the same palette as the trend
    charts, for visual consistency across the app.

    `color_domain`/`color_range` (both or neither) override the default
    `SERIES_COLOR_SCHEME` with an explicit category->color mapping, same
    convention as `render_scatter_chart` — for a caller whose series already
    have an established color elsewhere on the page (e.g. the Industries
    page's Life Cycle Summary reusing the same phase colors as its Deep
    dive's phase timeline) rather than an arbitrary palette assignment.
    """
    if frame.dropna(how="all").empty:
        st.caption("Not enough history")
        return

    long = frame.copy()
    long.index.name = "FY"
    long = long.reset_index().melt(id_vars="FY", var_name="Series", value_name="Value").dropna(subset=["Value"])

    color_scale = (
        alt.Scale(domain=color_domain, range=color_range)
        if color_domain is not None and color_range is not None
        else alt.Scale(scheme=SERIES_COLOR_SCHEME)
    )
    chart = (
        alt.Chart(long)
        .mark_bar(cornerRadiusTopLeft=3, cornerRadiusTopRight=3)
        .encode(
            x=alt.X("FY:N", title=None, sort=list(frame.index)),
            xOffset=alt.XOffset("Series:N"),
            y=alt.Y("Value:Q", title=None),
            color=alt.Color("Series:N", title=None, scale=color_scale),
            tooltip=["FY", "Series", "Value"],
        )
        .properties(height=CHART_HEIGHT)
    )
    st.altair_chart(chart, use_container_width=True)


def render_scatter_chart(
    frame: pd.DataFrame,
    x_field: str,
    y_field: str,
    size_field: str | None = None,
    color_field: str | None = None,
    color_domain: list | None = None,
    color_range: list | None = None,
    tooltip_fields: list[str] | None = None,
) -> None:
    """Scatter/bubble chart for comparing two continuous metrics across many
    companies at once (e.g. quality vs valuation) — a shape none of the
    trend/bar charts above fit. Semi-transparent circles handle overplotting
    at universe scale (~1000s of points).

    `color_field` is meant for a small, fixed status split (e.g. pass/fail on
    a screen) — never a high-cardinality field like Industry, which would
    blow past the categorical color limit; scope those with a filter before
    calling this, not a color legend. `size_field` draws no legend of its own
    (a precise size reading isn't the point, just a visual cue).
    """
    if frame.dropna(subset=[x_field, y_field]).empty:
        st.caption("Not enough data")
        return

    encoding = {
        "x": alt.X(f"{x_field}:Q", scale=alt.Scale(zero=False)),
        "y": alt.Y(f"{y_field}:Q", scale=alt.Scale(zero=False)),
        "tooltip": tooltip_fields or [x_field, y_field],
    }
    if size_field:
        encoding["size"] = alt.Size(f"{size_field}:Q", legend=None)
    if color_field:
        scale_kwargs = {}
        if color_domain is not None:
            scale_kwargs["domain"] = color_domain
        if color_range is not None:
            scale_kwargs["range"] = color_range
        encoding["color"] = alt.Color(f"{color_field}:N", title=None, scale=alt.Scale(**scale_kwargs))

    chart = alt.Chart(frame).mark_circle(opacity=0.55).encode(**encoding).properties(height=CHART_HEIGHT)
    st.altair_chart(chart, use_container_width=True)


def render_frontier_chart(frontier: pd.DataFrame, holdings_points: pd.DataFrame, portfolio_point: dict) -> None:
    """Portfolio's Efficient Frontier chart: the long-only minimum-variance
    curve (a line), the individual holdings used to build it (a muted
    scatter, for context), and the portfolio's own actual-weights point
    (one highlighted mark) — three layers on the same Volatility/Return
    axes, sharing one legend via a common "Series" field/color scale so
    Altair merges them automatically. `Holdings` uses the neutral
    STATUS_MUTED (context, not the headline); `Your Portfolio` reuses
    HIGHLIGHT_COLOR, the same accent already used elsewhere in this app to
    pick the user's own position out of a backdrop (e.g. the Insights tab's
    portfolio markers over the universe score distribution).

    `holdings_points` (Symbol/Return (%)/Volatility (%)) and
    `portfolio_point` (a dict with NaN-able `return_pct`/`volatility_pct`)
    are both optional context layers — each is only drawn if it has usable
    data, so a thin/degenerate case still shows whatever is available.
    """
    if frontier.empty:
        st.caption("Not enough data")
        return

    color_scale = alt.Scale(
        domain=["Efficient Frontier", "Holdings", "Your Portfolio"], range=[BASE_COLOR, STATUS_MUTED, HIGHLIGHT_COLOR]
    )
    x_enc = alt.X("Volatility (%):Q", scale=alt.Scale(zero=False))
    y_enc = alt.Y("Return (%):Q", scale=alt.Scale(zero=False))

    layers = [
        alt.Chart(frontier.assign(Series="Efficient Frontier"))
        .mark_line(strokeWidth=2.5, interpolate="monotone")
        .encode(x=x_enc, y=y_enc, color=alt.Color("Series:N", title=None, scale=color_scale))
    ]

    if holdings_points is not None and not holdings_points.empty:
        layers.append(
            alt.Chart(holdings_points.assign(Series="Holdings"))
            .mark_circle(size=60, opacity=0.6)
            .encode(
                x=x_enc,
                y=y_enc,
                color=alt.Color("Series:N", title=None, scale=color_scale),
                tooltip=["Symbol", "Return (%)", "Volatility (%)"],
            )
        )

    if pd.notna(portfolio_point.get("return_pct")) and pd.notna(portfolio_point.get("volatility_pct")):
        portfolio_frame = pd.DataFrame([{
            "Return (%)": portfolio_point["return_pct"],
            "Volatility (%)": portfolio_point["volatility_pct"],
            "Series": "Your Portfolio",
        }])
        layers.append(
            alt.Chart(portfolio_frame)
            .mark_point(size=180, filled=True, shape="diamond")
            .encode(
                x=x_enc,
                y=y_enc,
                color=alt.Color("Series:N", title=None, scale=color_scale),
                tooltip=["Return (%)", "Volatility (%)"],
            )
        )

    chart = alt.layer(*layers).properties(height=CHART_HEIGHT)
    st.altair_chart(chart, use_container_width=True)


CATEGORY_ROW_HEIGHT = 22  # px per drawn row (heatmap, range chart)
CATEGORY_AXIS_ALLOWANCE = 70  # px for the axes/legend around the rows
CATEGORY_LABEL_LIMIT = 260  # px before a long group name is cut with "…"
MANY_ROWS_WARNING = 120

# Heatmap: worse -> middle -> better. If red/green proves hard to read, swap in
# HEATMAP_ALT_RANGE (blue-orange) here.
HEATMAP_NEUTRAL = "#e8e6e1"
HEATMAP_RANGE = [STATUS_CRITICAL, HEATMAP_NEUTRAL, STATUS_GOOD]
HEATMAP_ALT_RANGE = ["#e66101", HEATMAP_NEUTRAL, "#5e3c99"]
HEATMAP_STATUS_FILL = "#f1f0ec"  # n/a and few cells
TEXT_DARK = "#2b2b2b"
TEXT_LIGHT = "#ffffff"


def _category_height(n_rows: int) -> int:
    """Chart height for `n_rows` drawn category rows: a fixed 22 px per row
    plus room for the axes. No upper cap — the Rows/Sector controls keep the
    count sensible, and a cap is what made Altair drop every other label."""
    if n_rows > MANY_ROWS_WARNING:
        st.caption(
            f"{n_rows} rows drawn. Use the Rows or Sector controls above to narrow this down."
        )
    return CATEGORY_ROW_HEIGHT * max(n_rows, 1) + CATEGORY_AXIS_ALLOWANCE


def _category_axis(order: list[str], level_name: str, field: str = "Industry") -> alt.Y:
    """Y encoding for one row per group, in exactly `order` (gap rows included,
    so they get their own band even with no data). Every row is labelled;
    names longer than CATEGORY_LABEL_LIMIT are cut with "…" (the tooltip has
    the full name). The axis title is the classification level."""
    return alt.Y(
        f"{field}:N",
        sort=order,
        scale=alt.Scale(domain=order),
        title=level_name,
        axis=alt.Axis(labelOverlap=False, labelLimit=CATEGORY_LABEL_LIMIT, labelPadding=6),
    )


def _wrapped_label_expr(labels: list[str], width: int = 13) -> str:
    """A Vega labelExpr that breaks each of `labels` onto two lines when
    longer than `width` characters (Vega-Lite never wraps axis labels by
    itself)."""
    import json
    import textwrap

    expr = "datum.label"
    for label in labels:
        lines = textwrap.wrap(label, width=width, break_long_words=False)
        if len(lines) > 1:
            expr = f"datum.label == {json.dumps(label)} ? {json.dumps(lines)} : ({expr})"
    return expr


def render_heatmap_chart(frame: pd.DataFrame, order: list[str], x_order: list[str], level_name: str) -> None:
    """Group x metric heatmap from industry_metric_heatmap_frame. `order` is
    the y order to draw (already sorted and Rows-limited, with any gap row
    label included — it gets an empty band); `x_order` the metric column
    order. Colour is the column's percentile rank (`Normalized`, 0 = worst,
    1 = best) on a red-grey-green diverging scale; "n/a"/"few" cells are light
    grey. Every cell shows its median as text (white on a dark background)."""
    drawn = frame[frame["Industry"].isin(order)]
    if drawn.empty:
        st.caption("Not enough data")
        return

    height = _category_height(len(order))
    y = _category_axis(order, level_name)
    x = alt.X(
        "Metric:N",
        sort=x_order,
        scale=alt.Scale(domain=x_order),
        title=None,
        axis=alt.Axis(
            orient="top",
            labelAngle=0,
            labelOverlap=False,
            labelBaseline="bottom",
            labelLineHeight=12,
            labelFontSize=10,
            labelLimit=0,
            labelExpr=_wrapped_label_expr(x_order, width=12),
            # A wrapped label draws its second line below the first, so lift
            # the first line by one line height to keep both clear of the cells.
            labelPadding=16,
        ),
    )
    tooltip = [
        alt.Tooltip("Industry:N", title=level_name),
        alt.Tooltip("Metric:N"),
        alt.Tooltip("Label:N", title="Median"),
        alt.Tooltip("Note:N", title="Rank"),
        alt.Tooltip("Count:Q", title="Companies used"),
        alt.Tooltip("Universe Label:N", title="All companies (median)"),
    ]
    base = alt.Chart(drawn).encode(x=x, y=y, tooltip=tooltip)

    ok_cells = base.transform_filter(alt.datum.Status == "ok").mark_rect(stroke="white", strokeWidth=1).encode(
        color=alt.Color(
            "Normalized:Q",
            scale=alt.Scale(domain=[0, 0.5, 1], range=HEATMAP_RANGE),
            legend=alt.Legend(
                title=None,
                orient="bottom",
                values=[0, 0.5, 1],
                labelExpr="datum.value == 0 ? 'Worse' : datum.value == 1 ? 'Better' : 'Middle'",
                gradientLength=180,
            ),
        )
    )
    other_cells = base.transform_filter(alt.datum.Status != "ok").mark_rect(
        stroke="white", strokeWidth=1, color=HEATMAP_STATUS_FILL
    )
    text = base.mark_text(fontSize=11).encode(
        text="Label:N",
        color=alt.condition(
            (alt.datum.Status == "ok") & ((alt.datum.Normalized < 0.18) | (alt.datum.Normalized > 0.82)),
            alt.value(TEXT_LIGHT),
            alt.value(TEXT_DARK),
        ),
    )
    chart = alt.layer(ok_cells, other_cells, text).properties(height=height)
    st.altair_chart(chart, use_container_width=True)


def render_range_chart(
    summary: pd.DataFrame,
    edge_counts: pd.DataFrame,
    domain: tuple[float, float],
    reference_value: float,
    order: list[str],
    show_dots: pd.DataFrame | None = None,
    level_name: str = "Industry",
) -> None:
    """One row per group: a thin P10-P90 line, a thick P25-P75 bar, a dot at
    the median, and a vertical reference line at the all-company median.
    Marks are clipped to `domain`; a P10/P90 line running past an edge ends in
    a small arrowhead there, and `edge_counts` (from data_loader.edge_counts)
    adds "2 ◂" / "3 ▸" texts for companies beyond each edge. `order` is the y
    order to draw (gap row labels included). `show_dots`, if given, is the
    per-company frame (Symbol/Industry/Value) to add as faint jittered dots."""
    drawn = summary[summary["Industry"].isin(order)].copy()
    if drawn.empty:
        st.caption("Not enough data")
        return

    lo, hi = domain
    height = _category_height(len(order))
    y = _category_axis(order, level_name)
    x_scale = alt.Scale(domain=[lo, hi], nice=False, zero=False)
    x_axis = alt.Axis(title=None, labelExpr="datum.value + '%'", grid=True)

    for col in ["P10", "P25", "Median", "P75", "P90", "IQR"]:
        drawn[f"{col} text"] = drawn[col].map(lambda v: f"{v:.1f}%")
    drawn["Lowest text"] = drawn["Lowest"] + " (" + drawn["Lowest Value"].map(lambda v: f"{v:.1f}%") + ")"
    drawn["Highest text"] = drawn["Highest"] + " (" + drawn["Highest Value"].map(lambda v: f"{v:.1f}%") + ")"
    tooltip = [
        alt.Tooltip("Industry:N", title=level_name),
        alt.Tooltip("Count:Q", title="Companies"),
        alt.Tooltip("P10 text:N", title="P10"),
        alt.Tooltip("P25 text:N", title="P25"),
        alt.Tooltip("Median text:N", title="Median"),
        alt.Tooltip("P75 text:N", title="P75"),
        alt.Tooltip("P90 text:N", title="P90"),
        alt.Tooltip("IQR text:N", title="IQR"),
        alt.Tooltip("Lowest text:N", title="Lowest"),
        alt.Tooltip("Highest text:N", title="Highest"),
    ]
    base = alt.Chart(drawn).encode(y=y, tooltip=tooltip)

    layers = [
        base.mark_rule(color=BASE_COLOR, strokeWidth=1.5, opacity=0.7, clip=True).encode(
            x=alt.X("P10:Q", scale=x_scale, axis=x_axis), x2="P90:Q"
        ),
        base.mark_bar(color=BASE_COLOR, height=10, cornerRadius=2, clip=True).encode(
            x=alt.X("P25:Q", scale=x_scale), x2="P75:Q"
        ),
        base.mark_point(filled=True, size=55, color=HIGHLIGHT_COLOR, stroke="white", strokeWidth=1, clip=True).encode(
            x=alt.X("Median:Q", scale=x_scale)
        ),
    ]

    left_arrows = drawn[drawn["P10"] < lo].assign(Edge=lo)
    right_arrows = drawn[drawn["P90"] > hi].assign(Edge=hi)
    for arrows, shape in [(left_arrows, "triangle-left"), (right_arrows, "triangle-right")]:
        if not arrows.empty:
            layers.append(
                alt.Chart(arrows).mark_point(shape=shape, filled=True, size=40, color=BASE_COLOR).encode(
                    x=alt.X("Edge:Q", scale=x_scale), y=y, tooltip=tooltip
                )
            )

    if show_dots is not None and not show_dots.empty:
        dots = show_dots[
            show_dots["Industry"].isin(order) & (show_dots["Value"] >= lo) & (show_dots["Value"] <= hi)
        ]
        if not dots.empty:
            layers.insert(
                0,
                alt.Chart(dots)
                .transform_calculate(jitter="(random() - 0.5) * 12")
                .mark_circle(size=14, color=STATUS_MUTED, opacity=0.35)
                .encode(
                    x=alt.X("Value:Q", scale=x_scale),
                    y=y,
                    yOffset=alt.YOffset("jitter:Q", scale=alt.Scale(domain=[-6, 6], range=[-6, 6])),
                    tooltip=[alt.Tooltip("Symbol:N"), alt.Tooltip("Value:Q", format=".1f", title="Value (%)")],
                ),
            )

    if pd.notna(reference_value):
        ref = pd.DataFrame({"x": [reference_value], "label": [f"All companies: {reference_value:.0f}%"]})
        layers.append(
            alt.Chart(ref).mark_rule(color=STATUS_MUTED, strokeDash=[4, 3]).encode(x=alt.X("x:Q", scale=x_scale))
        )
        layers.append(
            alt.Chart(ref)
            .mark_text(align="left", baseline="bottom", dx=4, dy=-2, color=STATUS_MUTED, fontSize=11)
            .encode(x=alt.X("x:Q", scale=x_scale), y=alt.value(0), text="label:N")
        )

    edges = edge_counts[edge_counts["Industry"].isin(order)] if not edge_counts.empty else edge_counts
    if not edges.empty:
        left = edges[edges["Below"] > 0].assign(Edge=lo, Text=lambda f: f["Below"].astype(str) + " ◂")
        right = edges[edges["Above"] > 0].assign(Edge=hi, Text=lambda f: f["Above"].astype(str) + " ▸")
        for part, align, dx, detail in [(left, "left", 8, "Below Detail"), (right, "right", -8, "Above Detail")]:
            if part.empty:
                continue
            layers.append(
                alt.Chart(part)
                .mark_text(align=align, dx=dx, fontSize=10, color=STATUS_MUTED)
                .encode(
                    x=alt.X("Edge:Q", scale=x_scale),
                    y=y,
                    text="Text:N",
                    tooltip=[alt.Tooltip(f"{detail}:N", title="Beyond the axis")],
                )
            )

    chart = alt.layer(*layers).properties(height=height)
    st.altair_chart(chart, use_container_width=True)


def render_histogram_chart(series: pd.Series, bins: int = 20, markers: dict[str, float] | None = None) -> None:
    """Binned histogram of a single score/metric, with optional labeled
    vertical rule markers (e.g. a handful of portfolio holdings' own values)
    overlaid on the universe distribution — shows how selective a threshold
    is, and where specific companies sit in that spread.
    """
    values = series.dropna()
    if values.empty:
        st.caption("Not enough data")
        return

    frame = values.rename("Value").to_frame()
    chart = (
        alt.Chart(frame)
        .mark_bar(color=BASE_COLOR)
        .encode(
            x=alt.X("Value:Q", bin=alt.Bin(maxbins=bins), title=None),
            y=alt.Y("count()", title=None),
            tooltip=["count()"],
        )
        .properties(height=CHART_HEIGHT)
    )

    if markers:
        marker_frame = pd.DataFrame({"Label": list(markers.keys()), "Value": list(markers.values())}).dropna()
        if not marker_frame.empty:
            rules = (
                alt.Chart(marker_frame)
                .mark_rule(color=HIGHLIGHT_COLOR, strokeWidth=2)
                .encode(x="Value:Q", tooltip=["Label", "Value"])
            )
            chart = chart + rules

    st.altair_chart(chart, use_container_width=True)


# Life-cycle phase colours, shared by the deep dive, the timeline, the map and
# the life-cycle summary (moved here from pages/industries.py).
LIFECYCLE_PHASE_COLORS = {
    "Emergent": "#f5a623",  # amber: early, still uncertain
    "Growth": "#0ca30c",  # green (tables.py's STATUS_GOOD)
    "Mature": "#4c78a8",  # blue (BASE_COLOR)
    "Decline": "#d03b3b",  # red (tables.py's STATUS_CRITICAL)
}
NO_PHASE_COLOR = "#d9d7d1"
NO_PHASE_LABEL = "No phase"
EDGE_SHAPES = {"right": "triangle-right", "left": "triangle-left", "up": "triangle-up", "down": "triangle-down"}


def _phase_color_scale() -> alt.Scale:
    return alt.Scale(
        domain=list(LIFECYCLE_PHASE_COLORS) + [NO_PHASE_LABEL],
        range=list(LIFECYCLE_PHASE_COLORS.values()) + [NO_PHASE_COLOR],
    )


def _pct(value, digits: int = 1) -> str:
    return "—" if value is None or pd.isna(value) else f"{value:.{digits}f}%"


def _text_layer(row: dict, x_scale, y_scale, **mark) -> alt.Chart:
    return alt.Chart(pd.DataFrame([row])).mark_text(**mark).encode(
        x=alt.X("x:Q", scale=x_scale), y=alt.Y("y:Q", scale=y_scale), text="text:N"
    )


def render_industry_map(
    frame: pd.DataFrame,
    x_domain: tuple[float, float],
    y_domain: tuple[float, float],
    ref: float,
    return_line: float,
    level_plural: str,
    return_label: str,
    show_trail: pd.Series,
    show_label: pd.Series,
    key: str,
    faded: pd.Series | None = None,
):
    """Industry map (Spec 6): one bubble per group at (growth now, return now),
    area = market cap, colour = life-cycle phase, diamond = cyclical. A thin
    line runs from a hollow dot (one window ago) to the bubble for rows where
    `show_trail` is True, and for any bubble under the pointer. Points beyond
    the axis range are drawn at the edge as an outward triangle. Dashed lines
    at the reference growth and at `return_line` split the four corners.
    Returns Streamlit's selection event (a click selects one group, under the
    selection name "pick"). Rows where `faded` is True are drawn small and grey, without a label or trail, so the
    others stand out against the whole field."""
    if frame.empty:
        st.caption("Not enough data")
        return None
    xlo, xhi = x_domain
    ylo, yhi = y_domain
    data = frame.copy()
    data["X"] = data["Growth Now (%)"].clip(xlo, xhi)
    data["Y"] = data["Return Now (%)"].clip(ylo, yhi)
    data["X0"] = data["Growth Then (%)"].clip(xlo, xhi)
    data["Y0"] = data["Return Then (%)"].clip(ylo, yhi)
    edge = pd.Series(None, index=data.index, dtype="object")
    edge[data["Return Now (%)"] < ylo] = EDGE_SHAPES["down"]
    edge[data["Return Now (%)"] > yhi] = EDGE_SHAPES["up"]
    edge[data["Growth Now (%)"] < xlo] = EDGE_SHAPES["left"]
    edge[data["Growth Now (%)"] > xhi] = EDGE_SHAPES["right"]
    data["Edge"] = edge
    data["Shape"] = data["Cyclical"].map({True: "Cyclical (diamond)", False: "Not cyclical (circle)"})
    data["Phase Colour"] = data["Phase"].fillna(NO_PHASE_LABEL)
    data["ShowTrail"] = show_trail.reindex(data.index).fillna(False).astype(bool)
    data["Faded"] = (faded if faded is not None else pd.Series(False, index=data.index)).reindex(data.index).fillna(False).astype(bool)
    data["ShowTrail"] &= ~data["Faded"]
    data["Label"] = show_label.reindex(data.index).fillna(False).astype(bool) & ~data["Faded"]
    data["Growth text"] = [
        f"{_pct(t)} → {_pct(n)} per year ({wt} → {wn})"
        for t, n, wt, wn in zip(
            data["Growth Then (%)"], data["Growth Now (%)"], data["Window Years Then"], data["Window Years"]
        )
    ]
    data["Return text"] = [f"{_pct(t)} → {_pct(n)}" for t, n in zip(data["Return Then (%)"], data["Return Now (%)"])]
    data["COVID text"] = data["COVID Window"].map({True: "Window includes FY21 (COVID)", False: ""})
    data["Market cap text"] = data["Market Cap (Cr)"].map(lambda v: "—" if pd.isna(v) else f"₹{v:,.0f} Cr")
    tooltip = [
        alt.Tooltip("Industry:N", title="Group"),
        alt.Tooltip("Parent Sector:N", title="Sector"),
        alt.Tooltip("Companies:Q"),
        alt.Tooltip("Market cap text:N", title="Market cap"),
        alt.Tooltip("Growth text:N", title="Growth"),
        alt.Tooltip("Return text:N", title=return_label),
        alt.Tooltip("Phase Label:N", title="Phase"),
        alt.Tooltip("Dominance:N", title="Note"),
        alt.Tooltip("COVID text:N", title="COVID"),
    ]
    x_scale = alt.Scale(domain=[xlo, xhi], nice=False, zero=False)
    y_scale = alt.Scale(domain=[ylo, yhi], nice=False, zero=False)
    window_title = data["Window Years"].mode().iloc[0] if data["Window Years"].notna().any() else ""
    x_axis = alt.Axis(title=f"Revenue growth per year, {window_title} (like-for-like)", labelExpr="datum.value + '%'")
    y_axis = alt.Axis(title=f"Median {return_label}, latest year", labelExpr="datum.value + '%'")
    x = alt.X("X:Q", scale=x_scale, axis=x_axis)
    y = alt.Y("Y:Q", scale=y_scale, axis=y_axis)

    hover = alt.selection_point(name="hover", on="pointerover", clear="pointerout", fields=["Industry"], empty=False)
    pick = alt.selection_point(name="pick", on="click", fields=["Industry"])
    background = data[data["Faded"] & data["Edge"].isna()]
    data = data[~data["Faded"]]
    with_then = data.dropna(subset=["X0", "Y0"])
    in_range = data[data["Edge"].isna()]
    off_range = data[data["Edge"].notna()]

    layers = []
    # Reference lines and corner labels first, so the bubbles draw on top.
    refs = pd.DataFrame({"x": [ref], "y": [return_line]})
    dashed = dict(color=STATUS_MUTED, strokeDash=[5, 4])
    layers.append(alt.Chart(refs).mark_rule(**dashed).encode(x=alt.X("x:Q", scale=x_scale)))
    layers.append(alt.Chart(refs).mark_rule(**dashed).encode(y=alt.Y("y:Q", scale=y_scale)))
    muted = dict(color=STATUS_MUTED, fontSize=10)
    layers.append(_text_layer(
        {"x": ref, "y": yhi, "text": f"Reference growth ({ref:.0f}%)"}, x_scale, y_scale,
        align="left", baseline="top", dx=4, dy=4, **muted,
    ))
    layers.append(_text_layer(
        {"x": xhi, "y": return_line, "text": f"Median of {level_plural}"}, x_scale, y_scale,
        align="right", baseline="bottom", dx=-4, dy=-4, **muted,
    ))
    corner_style = dict(color="#b0aea8", fontSize=12, fontWeight="bold")
    for cx, cy, text, align, baseline in [
        (xhi, yhi, "Compounders", "right", "top"),
        (xhi, ylo, "Capital-hungry growth", "right", "bottom"),
        (xlo, yhi, "Cash cows", "left", "top"),
        (xlo, ylo, "Struggling", "left", "bottom"),
    ]:
        layers.append(_text_layer(
            {"x": cx, "y": cy, "text": text}, x_scale, y_scale, align=align, baseline=baseline,
            dx=-6 if align == "right" else 6, dy=18 if baseline == "top" else -6, **corner_style,
        ))

    trail = dict(color=STATUS_MUTED, strokeWidth=1.3)
    then_x, then_y = alt.X("X0:Q", scale=x_scale), alt.Y("Y0:Q", scale=y_scale)
    shown = with_then[with_then["ShowTrail"]]
    if not shown.empty:
        layers.append(alt.Chart(shown).mark_rule(opacity=0.6, **trail).encode(x=then_x, y=then_y, x2="X", y2="Y"))
        layers.append(
            alt.Chart(shown).mark_point(filled=False, size=28, color=STATUS_MUTED, strokeWidth=1.2, opacity=0.9)
            .encode(x=then_x, y=then_y)
        )
    size = alt.Size("Market Cap (Cr):Q", scale=alt.Scale(type="sqrt", range=[25, 1400]), legend=None)
    if not background.empty:
        layers.append(alt.Chart(background).mark_point(filled=True, opacity=0.75, color="#C9CED6", size=55).encode(
            x=x, y=y, tooltip=tooltip[:1] + tooltip[4:7]))
    color = alt.Color("Phase Colour:N", scale=_phase_color_scale(), title="Life-cycle phase")
    bubbles = alt.Chart(in_range).mark_point(filled=True, opacity=0.7, stroke="white", strokeWidth=0.8).encode(
        x=x, y=y, size=size, color=color,
        shape=alt.Shape(
            "Shape:N",
            scale=alt.Scale(domain=["Not cyclical (circle)", "Cyclical (diamond)"], range=["circle", "diamond"]),
            title="Shape",
        ),
        tooltip=tooltip,
    ).add_params(hover, pick)
    # Trails for the bubble under the pointer, whatever the Trails setting.
    if not with_then.empty:
        layers.append(
            alt.Chart(with_then).mark_rule(**trail).encode(
                x=then_x, y=then_y, x2="X", y2="Y",
                opacity=alt.condition(hover, alt.value(0.95), alt.value(0.0)),
            )
        )
        layers.append(
            alt.Chart(with_then).mark_point(filled=False, size=28, color=STATUS_MUTED, strokeWidth=1.2).encode(
                x=then_x, y=then_y, opacity=alt.condition(hover, alt.value(0.95), alt.value(0.0)),
            )
        )
    layers.append(bubbles)
    # Off-chart groups: an outward triangle at the edge, one layer per direction
    # with a fixed mark shape so they don't share (and hide) the Shape legend.
    for edge_shape in EDGE_SHAPES.values():
        part = off_range[off_range["Edge"] == edge_shape]
        if not part.empty:
            layers.append(
                alt.Chart(part).mark_point(shape=edge_shape, filled=True, size=70, opacity=0.85).encode(
                    x=x, y=y, color=color, tooltip=tooltip,
                )
            )
    labelled = data[data["Label"] & data["Edge"].isna()]
    if not labelled.empty:
        layers.append(
            alt.Chart(labelled).mark_text(dy=-11, fontSize=10, color="#3a3a3a").encode(x=x, y=y, text="Industry:N")
        )
    chart = alt.layer(*layers).properties(height=560)
    return st.altair_chart(chart, width="stretch", on_select="rerun", selection_mode=["pick"], key=key)


def render_phase_timeline(
    panel: pd.DataFrame,
    order: list[str],
    row_labels: dict[str, str],
    years: list[str],
    level_name: str,
    latest_year: str,
    key: str,
):
    """Life-cycle timeline (Spec 7): one row per group, one column per fiscal
    year, coloured by phase (light grey where there is none). A small "c"
    marks cyclical groups' cells, a dot marks windows that include FY21, and
    the latest column shows ↗ / ↘ for speeding up / slowing. `order` is the
    group order to draw (gap rows included); `row_labels` maps each group to
    its y label (e.g. "Oil · cyclical"). Returns the selection event (click a
    cell to pick its group, selection name "pick")."""
    data = panel[panel["Industry"].isin(order) & panel["Year"].isin(years)].copy()
    if data.empty:
        st.caption("Not enough data")
        return None
    data["Row"] = data["Industry"].map(row_labels)
    y_order = [row_labels.get(g, g) for g in order]
    data["Phase Colour"] = data["Phase"].fillna(NO_PHASE_LABEL)
    data["Growth text"] = [
        f"{w}: {g:.1f}% per year" if pd.notna(g) else "not enough data"
        for w, g in zip(data["Window Years"], data["Window Growth (%)"])
    ]
    data["Qualifier text"] = data["Qualifier"].fillna("")
    data["Arrow"] = ""
    latest = data["Year"] == latest_year
    data.loc[latest & (data["Qualifier"] == "speeding up"), "Arrow"] = "↗"
    data.loc[latest & (data["Qualifier"] == "slowing"), "Arrow"] = "↘"
    data["C"] = data["Cyclical"].map({True: "c", False: ""})
    data["Dot"] = data["COVID Window"].map({True: "•", False: ""})
    if "Dominance" not in data.columns:
        data["Dominance"] = ""
    data["Dominance"] = data["Dominance"].fillna("")
    tooltip = [
        alt.Tooltip("Industry:N", title=level_name),
        alt.Tooltip("Year:N"),
        alt.Tooltip("Phase Colour:N", title="Phase"),
        alt.Tooltip("Growth text:N", title="Window growth"),
        alt.Tooltip("Qualifier text:N", title="Direction"),
        alt.Tooltip("Dominance:N", title="Note"),
    ]
    height = _category_height(len(y_order))
    x = alt.X("Year:N", sort=years, scale=alt.Scale(domain=years), title=None, axis=alt.Axis(orient="top", labelAngle=0))
    y = _category_axis(y_order, level_name, field="Row")
    pick = alt.selection_point(name="pick", on="click", fields=["Industry"])
    base = alt.Chart(data).encode(x=x, y=y, tooltip=tooltip)
    cells = base.mark_rect(stroke="white", strokeWidth=1).encode(
        color=alt.Color("Phase Colour:N", scale=_phase_color_scale(), title="Phase", legend=alt.Legend(orient="bottom"))
    ).add_params(pick)
    marker_color = alt.condition(
        alt.datum["Phase Colour"] == NO_PHASE_LABEL, alt.value(TEXT_DARK), alt.value(TEXT_LIGHT)
    )
    arrows = base.mark_text(fontSize=13, fontWeight="bold").encode(text="Arrow:N", color=marker_color)
    cyclical = base.mark_text(fontSize=9, dx=-14, dy=-5).encode(text="C:N", color=marker_color)
    dots = base.mark_text(fontSize=11, dx=14, dy=-4).encode(text="Dot:N", color=marker_color)
    chart = alt.layer(cells, arrows, cyclical, dots).properties(height=height)
    return st.altair_chart(chart, width="stretch", on_select="rerun", selection_mode=["pick"], key=key)


SPLIT_DRIVER_COLORS = ["#C2410C", "#1E3A5F", "#3E7CB1"]
SPLIT_GROUP_COLORS = {"top": "#9DB4C8", "other": "#DCE4EA"}


def render_gain_split_chart(split):
    """Two stacked 100% bars (share of value, share of gain) over a legend row."""
    if split.empty or split["Value share (%)"].isna().all():
        st.caption("Not enough data")
        return
    groups = split["Group"].tolist()
    colors = [SPLIT_GROUP_COLORS.get(kind) or SPLIT_DRIVER_COLORS[i] for i, kind in enumerate(split["Kind"])]
    show_gain = bool(split["Gain share (%)"].ge(0).all())  # a group with a net loss can't be a slice of a bar
    measures = {"Value share (%)": "Share of value"}
    if show_gain:
        measures["Gain share (%)"] = "Share of gain"
    frame = split.assign(Order=range(len(split))).melt(
        id_vars=["Group", "Holdings", "Order"], value_vars=list(measures), var_name="Measure", value_name="Share (%)"
    )
    frame["Measure"] = frame["Measure"].map(measures)
    chart = (
        alt.Chart(frame)
        .mark_bar(stroke="white", strokeWidth=2, size=30)
        .encode(
            x=alt.X("Share (%):Q", stack="zero", scale=alt.Scale(domain=[0, 100], clamp=True), axis=None),
            y=alt.Y(
                "Measure:N", sort=list(measures.values()), title=None,
                axis=alt.Axis(ticks=False, domain=False, labelFontSize=14, labelPadding=12),
            ),
            color=alt.Color("Group:N", sort=groups, scale=alt.Scale(domain=groups, range=colors), legend=None),
            order=alt.Order("Order:Q"),
            tooltip=["Group", "Holdings", "Measure", alt.Tooltip("Share (%):Q", format=".1f")],
        )
        .properties(height=50 * len(measures))
        .configure_view(strokeWidth=0)
    )
    st.altair_chart(chart, width="stretch")
    for col, color, (_, row) in zip(st.columns(len(split)), colors, split.iterrows()):
        gain = f"{row['Gain share (%)']:.1f}% of gain" if show_gain else f"{inr_short(row['Gain/Loss'], signed=True)} gain"
        col.markdown(
            f'<span style="display:inline-block;width:12px;height:12px;border-radius:3px;background:{color}"></span> '
            f"**{html.escape(row['Group'])}**<br>{row['Value share (%)']:.1f}% of value<br>{gain}",
            unsafe_allow_html=True,
        )


ROCE_BAND_COLORS = {
    "20% and above": "#1E3A5F", "10% to 20%": "#6E9CC4", "Below 10%": "#C2410C", "Financials": "#B9C3CE", "No ROCE": "#DCE0E6",
}


def render_band_chart(bands, palette):
    """One stacked 100% bar: share of portfolio value per band, colored from `palette` (band -> color), over a legend row."""
    if bands.empty or bands["Value share (%)"].isna().all():
        st.caption("Not enough data")
        return
    names = bands["Band"].tolist()
    colors = [palette[name] for name in names]
    chart = (
        alt.Chart(bands.assign(Order=range(len(bands))))
        .mark_bar(stroke="white", strokeWidth=2, size=30)
        .encode(
            x=alt.X("Value share (%):Q", stack="zero", scale=alt.Scale(domain=[0, 100], clamp=True), axis=None),
            color=alt.Color("Band:N", sort=names, scale=alt.Scale(domain=names, range=colors), legend=None),
            order=alt.Order("Order:Q"),
            tooltip=["Band", "Holdings", alt.Tooltip("Value share (%):Q", format=".1f")],
        )
        .properties(height=50)
        .configure_view(strokeWidth=0)
    )
    st.altair_chart(chart, width="stretch")
    for col, color, (_, row) in zip(st.columns(len(bands)), colors, bands.iterrows()):
        noun = "holding" if row["Holdings"] == 1 else "holdings"
        col.markdown(
            f'<span style="display:inline-block;width:12px;height:12px;border-radius:3px;background:{color}"></span> '
            f"**{html.escape(row['Band'])}**<br>{row['Value share (%)']:.1f}% of value<br>{row['Holdings']} {noun}",
            unsafe_allow_html=True,
        )


def render_comparison_trend(frame):
    """Two lines (Yours solid, All listed dashed), labelled at their right-hand end."""
    if frame["Yours"].isna().all():
        st.caption("Not enough history")
        return
    years = frame.index.tolist()
    long = frame.rename_axis("Year").reset_index().melt("Year", var_name="Series", value_name="Value").dropna()
    series = ["Yours", "All listed"]
    color = alt.Color("Series:N", scale=alt.Scale(domain=series, range=["#1E3A5F", "#7A8494"]), legend=None)
    base = alt.Chart(long).encode(
        x=alt.X("Year:N", sort=years, title=None, axis=alt.Axis(labelAngle=0)),
        y=alt.Y("Value:Q", title=None, scale=alt.Scale(zero=True), axis=alt.Axis(labelExpr="datum.label + '%'", tickCount=6)),
        color=color,
    )
    lines = base.mark_line(strokeWidth=3).encode(
        strokeDash=alt.StrokeDash("Series:N", scale=alt.Scale(domain=series, range=[[1, 0], [6, 5]]), legend=None),
    )
    points = base.mark_point(size=50, filled=True).encode(tooltip=["Year", "Series", alt.Tooltip("Value:Q", format=".1f")])
    last = long.groupby("Series", as_index=False).tail(1)
    last = last.assign(Label=[f"{s} {v:.1f}%" for s, v in zip(last["Series"], last["Value"])])
    labels = (
        alt.Chart(last).mark_text(align="left", dx=10, fontSize=14, fontWeight="bold")
        .encode(x=alt.X("Year:N", sort=years), y="Value:Q", text="Label:N", color=color)
    )
    st.altair_chart(
        (lines + points + labels).properties(height=CHART_HEIGHT, padding={"right": 10}).configure_view(strokeWidth=0),
        width="stretch",
    )


MARKET_SHARE_COLORS = {"Gaining": "#1E3A5F", "Steady": "#9DB4C8", "Losing": "#C2410C", "No figure": "#DCE0E6"}
MARKET_LINE_COLOR = "#C05F1C"


def render_swing_curve(curve, market_swing, mark=20):
    """Yearly swing as holdings are added from largest to smallest, against the market index (dashed)."""
    last = int(curve["Holdings"].max())
    axis = alt.Axis(title="Number of holdings, largest first", tickMinStep=1, grid=False)
    x = alt.X("Holdings:Q", scale=alt.Scale(domain=[min(1, last - 1), last], nice=False), axis=axis)
    y = alt.Y("Swing (%):Q", title=None, scale=alt.Scale(zero=True), axis=alt.Axis(labelExpr="datum.label + '%'", tickCount=5))
    tooltip = ["Holdings", alt.Tooltip("Swing (%):Q", format=".1f")]
    layers = [alt.Chart(curve).mark_line(strokeWidth=3, color=SPLIT_DRIVER_COLORS[1]).encode(x=x, y=y, tooltip=tooltip)]

    marks = curve[curve["Holdings"].isin([mark, last] if mark < last else [last])].copy()
    marks["Label"] = [("All" if k == last else f"{k} holdings") + f": {v:.1f}%" for k, v in zip(marks["Holdings"], marks["Swing (%)"])]
    layers.append(alt.Chart(marks).mark_point(filled=True, size=90, opacity=1, color=SPLIT_DRIVER_COLORS[1]).encode(x=x, y=y, tooltip=tooltip))
    for frame, align in ((marks[marks["Holdings"] != last], "left"), (marks[marks["Holdings"] == last], "right")):
        layers.append(
            alt.Chart(frame).mark_text(align=align, dy=-16, fontSize=14, fontWeight="bold", color=SPLIT_DRIVER_COLORS[1])
            .encode(x=x, y=y, text="Label:N")
        )
    if pd.notna(market_swing):
        market = pd.DataFrame({"Holdings": [last], "Swing (%)": [market_swing], "Label": [f"Nifty 50: {market_swing:.1f}%"]})
        layers.append(alt.Chart(market).mark_rule(strokeDash=[6, 5], strokeWidth=2, color=MARKET_LINE_COLOR).encode(y=y))
        layers.append(
            alt.Chart(market).mark_text(align="right", dy=16, fontSize=14, color=MARKET_LINE_COLOR).encode(x=x, y=y, text="Label:N")
        )
    st.altair_chart(alt.layer(*layers).properties(height=320).configure_view(strokeWidth=0), width="stretch")


def render_sector_comparison(sectors, flag=5.0):
    """One bar per sector (yours) with a tick for the market, labelled with both. Gaps of `flag` points or more in orange."""
    frame = sectors.copy()
    frame["End"] = frame[["You (%)", "Market (%)"]].max(axis=1)
    frame["Label"] = [f"{you:.1f}%, market {market:.1f}%" for you, market in zip(frame["You (%)"], frame["Market (%)"])]
    frame["Gap"] = [f"{gap:+.1f}".replace("-", "−") for gap in frame["Difference (pp)"].round(1) + 0.0]
    frame["Wide"] = frame["Difference (pp)"].abs() >= flag
    y = alt.Y("Sector:N", sort=frame["Sector"].tolist(), title=None, axis=alt.Axis(labelLimit=260, labelFontSize=14, ticks=False, domain=False, labelPadding=10))
    scale = alt.Scale(domain=[0, float(frame["End"].max()) * 1.35], nice=False)
    tooltip = ["Sector", "Holdings", alt.Tooltip("You (%):Q", format=".1f"), alt.Tooltip("Market (%):Q", format=".1f"), alt.Tooltip("Gap:N", title="Difference, points")]
    base = alt.Chart(frame).encode(y=y, tooltip=tooltip)
    color = alt.condition("datum.Wide", alt.value("#B23A0A"), alt.value("#5F6473"))
    chart = alt.layer(
        base.mark_bar(height=14, color=SPLIT_DRIVER_COLORS[1]).encode(x=alt.X("You (%):Q", scale=scale, axis=None)),
        base.mark_tick(thickness=3, size=24, color=MARKET_LINE_COLOR).encode(x=alt.X("Market (%):Q", scale=scale)),
        base.mark_text(align="left", dx=12, fontSize=14).encode(x=alt.X("End:Q", scale=scale), text="Label:N", color=color),
    ).properties(height=30 * len(frame) + 10).configure_view(strokeWidth=0)
    st.altair_chart(chart, width="stretch")


def render_calmer_curve(curve, chosen, move):
    """Yearly swing by share moved or added. `curve`: Move (%), Swing (%), How. `chosen` is drawn solid, the other dashed,
    with a dot at `move` (%)."""
    names = list(dict.fromkeys(curve["How"]))
    colors = [SPLIT_DRIVER_COLORS[1] if name == chosen else "#7A8494" for name in names]
    low, high = curve["Swing (%)"].min(), curve["Swing (%)"].max()
    x = alt.X("Move (%):Q", title="Share of the portfolio moved or added", scale=alt.Scale(nice=False), axis=alt.Axis(labelExpr="datum.label + '%'", grid=False))
    y = alt.Y("Swing (%):Q", title=None, scale=alt.Scale(domain=[math.floor(low - 1), math.ceil(high + 0.5)]), axis=alt.Axis(labelExpr="datum.label + '%'", tickCount=5))
    color = alt.Color("How:N", scale=alt.Scale(domain=names, range=colors), legend=None)
    dash = alt.StrokeDash("How:N", scale=alt.Scale(domain=names, range=[[1, 0] if name == chosen else [6, 5] for name in names]), legend=None)
    tooltip = ["How", "Move (%)", alt.Tooltip("Swing (%):Q", format=".1f")]
    ends = curve.sort_values("Move (%)").groupby("How", as_index=False).tail(1)
    dot = curve[(curve["How"] == chosen) & (curve["Move (%)"] == move)].assign(Label=lambda f: [f"{v:.1f}%" for v in f["Swing (%)"]])
    chart = alt.layer(
        alt.Chart(curve).mark_line(strokeWidth=3).encode(x=x, y=y, color=color, strokeDash=dash, tooltip=tooltip),
        alt.Chart(ends).mark_text(align="left", dx=10, fontSize=14).encode(x=x, y=y, text="How:N", color=color),
        alt.Chart(dot).mark_point(filled=True, size=130, opacity=1, color="#C2410C").encode(x=x, y=y, tooltip=tooltip),
        alt.Chart(dot).mark_text(dy=22, fontSize=15, fontWeight="bold", color="#B23A0A").encode(x=x, y=y, text="Label:N"),
    ).properties(height=300, padding={"right": 10}).configure_view(strokeWidth=0)
    st.altair_chart(chart, width="stretch")


def render_backtest_swings(tests):
    """One row per test year: swing after moving (dark) against left alone (grey)."""
    frame = tests.assign(Year=tests["Start"].dt.year.astype(str))
    frame["Right"] = frame[["Swing left alone (%)", "Swing after moving (%)"]].max(axis=1)
    frame["Label"] = [f"{b:.1f}% from {a:.1f}%" for a, b in zip(frame["Swing left alone (%)"], frame["Swing after moving (%)"])]
    long = frame.melt(id_vars=["Year"], value_vars=["Swing left alone (%)", "Swing after moving (%)"], var_name="Portfolio", value_name="Swing")
    long["Portfolio"] = long["Portfolio"].map({"Swing left alone (%)": "Left alone", "Swing after moving (%)": "After moving"})
    scale = alt.Scale(domain=[0, float(frame["Right"].max()) * 1.35], nice=False)
    y = alt.Y("Year:N", title=None, sort=frame["Year"].tolist(), axis=alt.Axis(ticks=False, domain=False, labelFontSize=14, labelPadding=10))
    axis = alt.Axis(title=None, labelExpr="datum.label + '%'", tickCount=5)
    names = ["After moving", "Left alone"]
    chart = alt.layer(
        alt.Chart(frame).mark_rule(strokeWidth=4, color="#9DB4C8").encode(
            y=y, x=alt.X("Swing after moving (%):Q", scale=scale, axis=axis), x2="Swing left alone (%):Q"),
        alt.Chart(long).mark_point(filled=True, size=130, opacity=1).encode(
            y=y, x=alt.X("Swing:Q", scale=scale, axis=axis), tooltip=["Year", "Portfolio", alt.Tooltip("Swing:Q", format=".1f")],
            color=alt.Color("Portfolio:N", title=None, scale=alt.Scale(domain=names, range=[SPLIT_DRIVER_COLORS[1], "#8A94A3"]), legend=alt.Legend(orient="top"))),
        alt.Chart(frame).mark_text(align="left", dx=14, fontSize=13, color="#5F6473").encode(y=y, x=alt.X("Right:Q", scale=scale, axis=axis), text="Label:N"),
    ).properties(height=36 * len(frame) + 40).configure_view(strokeWidth=0)
    st.altair_chart(chart, width="stretch")


def render_promised_delivered(frame):
    """Two bars per approach. `frame`: Approach, Measure ("Promised"/"Delivered"), Return (%)."""
    approaches = list(dict.fromkeys(frame["Approach"]))
    frame = frame.assign(Label=[f"{v:.0f}%" for v in frame["Return (%)"]])
    y = alt.Y("Approach:N", sort=approaches, title=None, axis=alt.Axis(ticks=False, domain=False, labelFontSize=14, labelPadding=10, labelLimit=200))
    offset = alt.YOffset("Measure:N", sort=["Promised", "Delivered"])
    low, high = min(0.0, float(frame["Return (%)"].min())), max(0.0, float(frame["Return (%)"].max()))
    x = alt.X("Return (%):Q", axis=None, scale=alt.Scale(domain=[low * 1.2, high * 1.2], nice=False))
    chart = alt.layer(
        alt.Chart(frame).mark_bar().encode(
            x=x, y=y, yOffset=offset, tooltip=["Approach", "Measure", alt.Tooltip("Return (%):Q", format=".1f")],
            color=alt.Color("Measure:N", title=None, scale=alt.Scale(domain=["Promised", "Delivered"], range=["#C9D3DC", SPLIT_DRIVER_COLORS[1]]), legend=alt.Legend(orient="top"))),
        alt.Chart(frame).mark_text(align="left", dx=8, fontSize=14).encode(x=x, y=y, yOffset=offset, text="Label:N"),
    ).properties(height=80 * len(approaches) + 30).configure_view(strokeWidth=0)
    st.altair_chart(chart, width="stretch")


INK, ALERT, MUTED, PALE = "#1E3A5F", "#B23A0A", "#7A8494", "#9DB4C8"


def render_sparkline(values, alert=False, mark=None):
    """A small line with a dot on the last value, for a tile. `mark` draws a dashed reference level (PMI's 50)."""
    frame = pd.DataFrame({"Month": values.index, "Value": values.to_numpy()})
    low, high = frame["Value"].min(), frame["Value"].max()
    if mark is not None:
        low, high = min(low, mark), max(high, mark)
    spread = max(high - low, abs(high) * 0.03)  # a nearly flat series should look flat
    scale = alt.Scale(domain=[(low + high - spread) / 2 - spread * 0.12, (low + high + spread) / 2 + spread * 0.12], nice=False, zero=False)
    color = ALERT if alert else INK
    base = alt.Chart(frame).encode(
        x=alt.X("Month:T", axis=None), y=alt.Y("Value:Q", axis=None, scale=scale),
        tooltip=[alt.Tooltip("Month:T", format="%b %Y"), alt.Tooltip("Value:Q", format=",.2f")])
    layers = [base.mark_line(color=color, strokeWidth=2.5), alt.Chart(frame.tail(1)).mark_point(filled=True, opacity=1, size=70, color=color).encode(
        x=alt.X("Month:T", axis=None), y=alt.Y("Value:Q", axis=None, scale=scale))]
    if mark is not None:
        layers.insert(0, alt.Chart(pd.DataFrame({"y": [mark]})).mark_rule(strokeDash=[4, 4], color="#A9B1BD").encode(y=alt.Y("y:Q", axis=None, scale=scale)))
    st.altair_chart(alt.layer(*layers).properties(height=64).configure_view(strokeWidth=0), width="stretch")


def render_profit_breadth(breadth):
    """Share of companies whose profit grew, by quarter: yours (solid) and all listed (dashed). From profit_breadth()."""
    frame = breadth.rename(columns={"Yours (%)": "Yours", "All listed (%)": "All listed"}).melt(
        id_vars="Quarter", value_vars=["Yours", "All listed"], var_name="Line", value_name="Share").dropna()
    order = breadth["Quarter"].tolist()
    low = math.floor((frame["Share"].min() - 4) / 10) * 10
    x = alt.X("Quarter:N", sort=order, title=None, axis=alt.Axis(values=order[::4] + order[-1:], labelAngle=0, ticks=False, labelPadding=8))
    y = alt.Y("Share:Q", title=None, scale=alt.Scale(domain=[max(low, 0), 100]), axis=alt.Axis(labelExpr="datum.label + '%'", tickCount=5))
    names = ["Yours", "All listed"]
    color = alt.Color("Line:N", scale=alt.Scale(domain=names, range=[INK, MUTED]), legend=None)
    dash = alt.StrokeDash("Line:N", scale=alt.Scale(domain=names, range=[[1, 0], [6, 5]]), legend=None)
    ends = frame[frame["Quarter"] == order[-1]].assign(Label=lambda f: [f"{n} {v:.0f}%" for n, v in zip(f["Line"], f["Share"])])
    chart = alt.layer(
        alt.Chart(frame).mark_line(strokeWidth=3).encode(x=x, y=y, color=color, strokeDash=dash, tooltip=["Quarter", "Line", alt.Tooltip("Share:Q", format=".0f", title="Profit grew, %")]),
        alt.Chart(ends).mark_text(align="left", dx=10, fontSize=14, fontWeight="bold").encode(x=x, y=y, text="Label:N", color=color),
    ).properties(height=300, padding={"right": 10}).configure_view(strokeWidth=0)
    st.altair_chart(chart, width="stretch")


def render_category_changes(changes, limit):
    """One bar per CPI category, labelled with its change; orange above `limit`. From cpi_category_changes()."""
    frame = changes.assign(Label=[f"{v:+.1f}%".replace("-", "−") for v in changes["Change (%)"]], Over=changes["Change (%)"] > limit)
    frame["End"] = frame["Change (%)"].clip(lower=0)
    low, high = min(0.0, float(frame["Change (%)"].min())), max(float(frame["Change (%)"].max()), 1.0)
    scale = alt.Scale(domain=[low * 1.1, high * 1.2], nice=False)
    y = alt.Y("Category:N", sort=frame["Category"].tolist(), title=None, axis=alt.Axis(labelLimit=200, labelFontSize=14, ticks=False, domain=False, labelPadding=10))
    base = alt.Chart(frame).encode(y=y, tooltip=["Category", alt.Tooltip("Change (%):Q", format="+.1f")])
    chart = alt.layer(
        base.mark_bar(height=14).encode(x=alt.X("Change (%):Q", scale=scale, axis=None), color=alt.condition("datum.Over", alt.value("#C2410C"), alt.value(PALE))),
        base.mark_text(align="left", dx=8, fontSize=14).encode(x=alt.X("End:Q", scale=scale), text="Label:N"),
    ).properties(height=30 * len(frame) + 10).configure_view(strokeWidth=0)
    st.altair_chart(chart, width="stretch")


def render_year_line(values, name):
    """One measure by fiscal year, in %, with the last value labelled."""
    frame = pd.DataFrame({"Year": [str(i) for i in values.index], "Value": values.to_numpy()}).dropna()
    low, high = frame["Value"].min(), frame["Value"].max()
    gap = max(high - low, 1) * 0.15
    x = alt.X("Year:N", sort=frame["Year"].tolist(), title=None, axis=alt.Axis(labelAngle=0, ticks=False, labelPadding=8, labelOverlap=True))
    y = alt.Y("Value:Q", title=None, scale=alt.Scale(domain=[low - gap, high + gap], zero=False), axis=alt.Axis(labelExpr="datum.label + '%'", tickCount=5))
    chart = alt.layer(
        alt.Chart(frame).mark_line(strokeWidth=3, color=INK).encode(x=x, y=y, tooltip=["Year", alt.Tooltip("Value:Q", format=".1f", title=name)]),
        alt.Chart(frame.tail(1).assign(Label=lambda f: [f"{v:.1f}%" for v in f["Value"]])).mark_text(align="left", dx=10, fontSize=14, fontWeight="bold", color=INK).encode(x=x, y=y, text="Label:N"),
    ).properties(height=330, padding={"right": 10}).configure_view(strokeWidth=0)
    st.altair_chart(chart, width="stretch")


def render_rate_history(lines, unit="%", steps=()):
    """Long daily or monthly lines, each labelled at its right end. `lines`: name -> Series by date; names in `steps` hold
    their value until the next change (the repo rate). unit "₹" puts the sign in front."""
    names = list(lines)
    frame = pd.concat([pd.DataFrame({"Date": s.index, "Value": s.to_numpy(), "Line": n}) for n, s in lines.items()], ignore_index=True)
    text = (lambda v: f"₹{v:.2f}") if unit == "₹" else (lambda v: f"{v:.2f}%")
    low, high = frame["Value"].min(), frame["Value"].max()
    gap = max(high - low, 0.5) * 0.08
    x = alt.X("Date:T", title=None, axis=alt.Axis(tickCount=6, grid=False))
    y = alt.Y("Value:Q", title=None, scale=alt.Scale(domain=[low - gap, high + gap], zero=False, nice=False),
              axis=alt.Axis(labelExpr="'₹' + datum.label" if unit == "₹" else "datum.label + '%'", tickCount=5))
    color = alt.Color("Line:N", scale=alt.Scale(domain=names, range=[INK, "#C05F1C"][:len(names)]), legend=None)
    ends = pd.DataFrame([{"Date": s.index[-1], "Value": s.iloc[-1], "Line": n, "Label": f"{n} {text(s.iloc[-1])}" if len(names) > 1 else text(s.iloc[-1])} for n, s in lines.items()])
    ends["Spot"] = ends["Value"]
    if len(ends) == 2 and abs(ends["Value"].diff().iloc[1]) < (high - low + 2 * gap) * 0.07:  # keep two labels apart
        push = (high - low + 2 * gap) * 0.035
        top = ends["Value"].idxmax()
        ends["Spot"] = [ends["Value"].mean() + (push if i == top else -push) for i in ends.index]
    tooltip = ["Line", alt.Tooltip("Date:T", format="%d %b %Y"), alt.Tooltip("Value:Q", format=".2f")]
    layers = [alt.Chart(frame[frame["Line"] == n]).mark_line(strokeWidth=2.5, interpolate="step-after" if n in steps else "linear").encode(
        x=x, y=y, color=color, tooltip=tooltip) for n in names]
    layers.append(alt.Chart(ends).mark_text(align="left", dx=8, fontSize=14, fontWeight="bold").encode(
        x=x, y=alt.Y("Spot:Q", scale=alt.Scale(domain=[low - gap, high + gap], zero=False, nice=False)), text="Label:N", color=color))
    st.altair_chart(alt.layer(*layers).properties(height=300, padding={"right": 10}).configure_view(strokeWidth=0), width="stretch")


def render_screen_agreement(agreement: pd.DataFrame, screens: list[str], held: set[str] | None = None) -> None:
    """A dot for every screen each company passes: one row per company (most screens first), one column per screen,
    the count at the right. Companies you hold are marked "· held". From history.screen_agreement()."""
    held = held or set()
    rows = [f"{s} · held" if s in held else s for s in agreement.index]
    long = agreement[screens].set_axis(rows).rename_axis("Company").reset_index().melt(id_vars="Company", var_name="Screen", value_name="Passes")
    y = alt.Y("Company:N", sort=rows, title=None, axis=alt.Axis(labelFontSize=13, labelLimit=220, ticks=False, domain=False))
    x = alt.X("Screen:N", sort=screens, title=None, axis=alt.Axis(orient="top", labelAngle=0, labelFontSize=12, ticks=False, domain=False, labelLimit=110))
    grid = alt.Chart(long).mark_point(size=60, color="#D5D8E0", filled=False).encode(x=x, y=y)
    dots = alt.Chart(long[long["Passes"]]).mark_circle(size=230, color="#1E3A5F", opacity=1).encode(x=x, y=y, tooltip=["Company", "Screen"])
    counts = pd.DataFrame({"Company": rows, "Screen": "Screens", "Text": agreement["Screens"].astype(int).astype(str).to_numpy()})
    total = alt.Chart(counts).mark_text(fontSize=14, fontWeight="bold", color="#1E3A5F").encode(
        x=alt.X("Screen:N", sort=screens + ["Screens"]), y=y, text="Text:N")
    chart = alt.layer(grid, dots, total).resolve_scale(x="shared").properties(height=34 * len(rows) + 40)
    st.altair_chart(chart.configure_view(strokeWidth=0), width="stretch")


TRACK_GREEN, TRACK_ORANGE, TRACK_GREY, TRACK_INK = "#2E7D4F", "#C2410C", "#B8BEC8", "#1E3A5F"


def render_screen_scoreboard(board: pd.DataFrame, per_cohort: pd.DataFrame, margin: float) -> None:
    """One bar per screen: its average lead over the market, in points (green ahead, orange behind, grey level within
    `margin`). A small dark dot per month shows whether the lead is steady. From history.screen_scoreboard()."""
    shown = board.dropna(subset=["Lead (pp)"]).copy()
    order = shown["Screen"].tolist()
    shown["Tone"] = ["Ahead" if v >= margin else "Behind" if v <= -margin else "Level" for v in shown["Lead (pp)"]]
    shown["Label"] = [f"{v:+.1f} pts · {a:.0f}% of picks ahead" for v, a in zip(shown["Lead (pp)"], shown["Ahead (%)"])]
    dots = per_cohort.dropna(subset=["Lead (pp)"]).assign(Month=lambda f: [f"{d:%b %Y}" for d in pd.to_datetime(f["Cohort"])])
    furthest = dots.groupby("Screen")["Lead (pp)"].max()  # the label starts right of the bar and of every dot
    shown["End"] = [max(lead, furthest.get(name, lead), 0) for name, lead in zip(shown["Screen"], shown["Lead (pp)"])]
    span = max(abs(dots["Lead (pp)"]).max() if len(dots) else 1, abs(shown["Lead (pp)"]).max() if len(shown) else 1, 1.0)
    scale = alt.Scale(domain=[-span * 1.15, span * 1.9], nice=False)
    y = alt.Y("Screen:N", sort=order, title=None, axis=alt.Axis(labelFontSize=14, ticks=False, domain=False, labelPadding=10, labelLimit=180))
    tone = alt.Color("Tone:N", scale=alt.Scale(domain=["Ahead", "Level", "Behind"], range=[TRACK_GREEN, TRACK_GREY, TRACK_ORANGE]), legend=None)
    bars = alt.Chart(shown).mark_bar(height=18, cornerRadius=2).encode(
        x=alt.X("Lead (pp):Q", scale=scale, title="Lead over the market, points", axis=alt.Axis(grid=False, tickCount=5)),
        y=y, color=tone, tooltip=["Screen", alt.Tooltip("Lead (pp):Q", format="+.1f"), alt.Tooltip("Ahead (%):Q", format=".0f"), "Cohorts"])
    month_dots = alt.Chart(dots[dots["Screen"].isin(order)]).mark_circle(size=55, color=TRACK_INK, opacity=0.9).encode(
        x=alt.X("Lead (pp):Q", scale=scale), y=y, tooltip=["Screen", "Month", alt.Tooltip("Lead (pp):Q", format="+.1f")])
    labels = alt.Chart(shown).mark_text(align="left", dx=12, fontSize=13, color="#4A5361").encode(
        x=alt.X("End:Q", scale=scale), y=y, text="Label:N")
    zero = alt.Chart(pd.DataFrame({"x": [0]})).mark_rule(color="#6B7280").encode(x=alt.X("x:Q", scale=scale))
    chart = alt.layer(bars, zero, month_dots, labels).properties(height=40 * len(order) + 30)
    st.altair_chart(chart.configure_view(strokeWidth=0), width="stretch")


def render_pick_returns(picks: pd.DataFrame, market: float, label_count: int = 3) -> None:
    """Each pick's return since it was picked, against the market's (dashed line). Up to 20 picks get a bar each;
    more are drawn as dots, with the best and worst few named. From history.cohort_picks()."""
    priced = picks.dropna(subset=["Return (%)"]).copy()
    if priced.empty:
        return
    priced["Ahead"] = priced["Return (%)"] > market
    priced["Text"] = [f"{v:+.1f}%".replace("-", "−") for v in priced["Return (%)"]]
    tone = alt.Color("Ahead:N", scale=alt.Scale(domain=[True, False], range=[TRACK_GREEN, TRACK_ORANGE]), legend=None)
    low, high = min(priced["Return (%)"].min(), market, 0), max(priced["Return (%)"].max(), market, 0)
    pad = max(high - low, 2) * 0.12
    scale = alt.Scale(domain=[low - pad * 2.5, high + pad * 2.5], nice=False)
    rule = alt.Chart(pd.DataFrame({"x": [market], "Text": [f"Market {market:+.1f}%"]}))
    tooltip = ["Symbol", "Basic Industry", alt.Tooltip("Return (%):Q", format="+.1f")]
    if len(priced) <= 20:
        order = priced["Symbol"].tolist()
        y = alt.Y("Symbol:N", sort=order, title=None, axis=alt.Axis(labelFontSize=13, ticks=False, domain=False, labelPadding=8))
        x = alt.X("Return (%):Q", scale=scale, title="Return since picked, %", axis=alt.Axis(grid=False, tickCount=8))
        layers = [
            alt.Chart(priced).mark_bar(height=14).encode(x=x, y=y, color=tone, tooltip=tooltip),
            alt.Chart(priced[priced["Return (%)"] >= 0]).mark_text(align="left", dx=6, fontSize=12, color="#4A5361").encode(
                x=alt.X("Return (%):Q", scale=scale), y=y, text="Text:N"),
            alt.Chart(priced[priced["Return (%)"] < 0]).mark_text(align="right", dx=-6, fontSize=12, color="#4A5361").encode(
                x=alt.X("Return (%):Q", scale=scale), y=y, text="Text:N"),
            rule.mark_rule(strokeDash=[5, 4], color=TRACK_INK).encode(x=alt.X("x:Q", scale=scale)),
        ]
        height = 26 * len(order) + 30
    else:
        priced["Row"] = (np.arange(len(priced)) % 7) - 3  # spread the dots so they don't sit on top of each other
        named = pd.concat([priced.nlargest(label_count, "Return (%)"), priced.nsmallest(label_count, "Return (%)")])
        x = alt.X("Return (%):Q", scale=scale, title="Return since picked, %", axis=alt.Axis(grid=False, tickCount=8))
        y = alt.Y("Row:Q", axis=None, scale=alt.Scale(domain=[-5, 5]))
        layers = [
            alt.Chart(priced).mark_circle(size=70, opacity=0.8).encode(x=x, y=y, color=tone, tooltip=tooltip),
            alt.Chart(named).mark_text(dy=-11, fontSize=12, color="#374151").encode(x=alt.X("Return (%):Q", scale=scale), y=y, text="Symbol:N"),
            rule.mark_rule(strokeDash=[5, 4], color=TRACK_INK).encode(x=alt.X("x:Q", scale=scale)),
        ]
        height = 220
    layers.append(rule.mark_text(align="left", dx=5, dy=-4, fontSize=12, color=TRACK_INK, baseline="bottom").encode(
        x=alt.X("x:Q", scale=scale), y=alt.value(0), text="Text:N"))
    st.altair_chart(alt.layer(*layers).properties(height=height).configure_view(strokeWidth=0), width="stretch")
