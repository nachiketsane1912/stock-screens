import altair as alt
import pandas as pd
import streamlit as st

from tables import STATUS_CRITICAL, STATUS_GOOD, STATUS_MUTED

CHART_HEIGHT = 280
SERIES_COLOR_SCHEME = "set2"
SEQUENTIAL_COLOR_SCHEME = "blues"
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


def render_bar_chart(series: pd.Series, highlight_top: int = 3, diverging: bool = False) -> None:
    """Single-series bar chart, sorted descending by value, with a hover
    tooltip on every bar — replaces st.bar_chart, which can't sort, color by
    a rule, or show a tooltip, and only draws flat, single-color bars.

    Default coloring is a "podium" look: the top `highlight_top` bars picked
    out in an accent color against a neutral blue for the rest — for a
    ranking (Allocation, Industry exposure), where "biggest" is what matters.

    `diverging=True` colors every bar green/red/gray by sign instead (the
    same status palette `tables.py`'s `style_diverging` already uses for
    gain/loss *tables*) — for a gain/loss metric like Share Δ, where the
    sign is what matters, not the rank.
    """
    if series.dropna().empty:
        st.caption("Not enough data")
        return

    x_field = series.index.name or "Category"
    frame = (
        series.rename("Value")
        .rename_axis(x_field)
        .reset_index()
        .sort_values("Value", ascending=False)
        .reset_index(drop=True)
    )

    if diverging:
        frame["Sign"] = frame["Value"].apply(lambda v: "Positive" if v > 0 else ("Negative" if v < 0 else "Flat"))
        color = alt.Color(
            "Sign:N",
            scale=alt.Scale(domain=["Positive", "Negative", "Flat"], range=[STATUS_GOOD, STATUS_CRITICAL, STATUS_MUTED]),
            legend=None,
        )
    else:
        frame["Highlight"] = frame.index < highlight_top
        color = alt.Color(
            "Highlight:N",
            scale=alt.Scale(domain=[True, False], range=[HIGHLIGHT_COLOR, BASE_COLOR]),
            legend=None,
        )

    chart = (
        alt.Chart(frame)
        .mark_bar(cornerRadiusTopLeft=3, cornerRadiusTopRight=3)
        .encode(
            x=alt.X(f"{x_field}:N", title=None, sort="-y"),
            y=alt.Y("Value:Q", title=None),
            color=color,
            tooltip=[x_field, "Value"],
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


def render_heatmap_chart(
    frame: pd.DataFrame,
    x_field: str,
    y_field: str,
    color_field: str,
    y_order: list[str] | None = None,
    tooltip_fields: list[str] | None = None,
) -> None:
    """Category x metric heatmap — a single sequential hue (light->dark) over
    an already 0-1-normalized `color_field`, so differently-scaled and
    differently-directioned metrics can share one color scale meaningfully
    (see industry_metric_heatmap_frame, which does that normalization).
    Never pass a raw mixed-unit value as `color_field` directly — the
    tooltip is where the real value belongs.
    """
    if frame.dropna(subset=[color_field]).empty:
        st.caption("Not enough data")
        return

    y_kwargs = {"title": None}
    if y_order is not None:
        y_kwargs["sort"] = y_order
    height = min(900, max(CHART_HEIGHT, 20 * frame[y_field].nunique()))

    chart = (
        alt.Chart(frame)
        .mark_rect()
        .encode(
            x=alt.X(f"{x_field}:N", title=None),
            y=alt.Y(f"{y_field}:N", **y_kwargs),
            color=alt.Color(f"{color_field}:Q", title=None, scale=alt.Scale(scheme=SEQUENTIAL_COLOR_SCHEME)),
            tooltip=tooltip_fields or [y_field, x_field, color_field],
        )
        .properties(height=height)
    )
    st.altair_chart(chart, use_container_width=True)


def render_boxplot_chart(
    frame: pd.DataFrame, category_field: str, value_field: str, category_order: list[str] | None = None
) -> None:
    """Box plot (median, IQR box, 1.5xIQR whiskers, outlier points) of
    `value_field` grouped by `category_field` — shows a distribution's
    *spread* (how convergent/divergent it is), not just its center, which
    neither a heatmap's single aggregated cell nor a bar chart's single bar
    can. Takes the raw per-row values (one row per company); Vega-Lite's
    composite boxplot mark computes the quartiles itself.
    """
    if frame.dropna(subset=[value_field]).empty:
        st.caption("Not enough data")
        return

    y_kwargs = {"title": None}
    if category_order is not None:
        y_kwargs["sort"] = category_order
    height = min(900, max(CHART_HEIGHT, 20 * frame[category_field].nunique()))

    chart = (
        alt.Chart(frame)
        .mark_boxplot(size=10, color=BASE_COLOR)
        .encode(
            x=alt.X(f"{value_field}:Q", scale=alt.Scale(zero=False)),
            y=alt.Y(f"{category_field}:N", **y_kwargs),
        )
        .properties(height=height)
    )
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
