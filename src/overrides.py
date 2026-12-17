"""Resolve every screen's current threshold settings from session state.

Streamlit-aware in what it reads (a `st.session_state`-like mapping), but it
creates no widgets and never imports streamlit itself, so it can be called
from any page — and from tests, with a plain dict.

It reads only the plain `*_saved` shadow keys that pages/screens.py's widgets
copy themselves into on every run, never the raw widget-bound keys: those can
reset to their `value=` default once the Screens page stops rendering them
(see the cross-page-sync note in CLAUDE.md). A key that isn't there yet (the
Screens page hasn't been opened this session) falls back to that screen's own
default.
"""

from collections.abc import Mapping

from data_loader import (
    MAGIC_FORMULA_DEFAULT_MIN_MARKET_CAP,
    MOAT_METRIC_CONFIG,
    NALANDA_FUNNEL_DEFAULTS,
    UNDERESTIMATED_CHECKS,
    UNDERESTIMATED_FIN_CHECKS,
    VIJAY_MALIK_CHECKS,
    VIJAY_MALIK_PRO_CHECKS,
)


def resolve_overrides(session_state: Mapping, include_underestimated: bool = False) -> dict:
    """The `overrides` dict compute_universe_screens() and its callers take.

    `include_underestimated=False` returns exactly the dict Data Explorer and
    Portfolio built inline before this helper existed (they never read the
    Underestimated tab's settings, so compute_universe_screens() uses that
    screen's defaults for them). The screen-history snapshot passes True, so
    it records the Underestimated thresholds the Screens page is showing too.
    """
    get = session_state.get

    overrides: dict = {
        key: {
            "use_industry": get(f"{key}_use_industry_saved", True),
            "manual": get(f"{key}_manual_saved", int(config["default"])),
        }
        for key, config in MOAT_METRIC_CONFIG.items()
    }
    overrides["ccp"] = {
        "roce": get("ccp_roce_threshold_saved", 15),
        "growth": get("ccp_growth_threshold_saved", 10),
        "years": get("ccp_years_saved", 10),
    }
    overrides["vijay_malik"] = {
        check["key"]: get(f"vm_{check['key']}_saved", check["default"]) for check in VIJAY_MALIK_CHECKS
    }
    overrides["vijay_malik_pro"] = {}
    for check in VIJAY_MALIK_PRO_CHECKS:
        key = check["key"]
        if check["type"] == "range":
            overrides["vijay_malik_pro"][f"{key}_min"] = get(f"vmpro_{key}_min_saved", check["default_min"])
            overrides["vijay_malik_pro"][f"{key}_max"] = get(f"vmpro_{key}_max_saved", check["default_max"])
        else:
            overrides["vijay_malik_pro"][key] = get(f"vmpro_{key}_saved", check["default"])
    overrides["net_net"] = {"min_mcap": get("net_net_min_mcap_saved", 0.0)}
    overrides["vantage"] = {
        "decay": get("vantage_decay_saved", 0.85),
        "rate": get("vantage_rate_saved", 0.10),
        "min_threshold": get("vantage_min_threshold_saved", 0.0),
        "max_threshold": get("vantage_max_threshold_saved", 1.0),
    }
    overrides["magic_formula"] = {"min_market_cap": get("magic_formula_min_market_cap_saved", MAGIC_FORMULA_DEFAULT_MIN_MARKET_CAP)}
    overrides["relative_valuation"] = {
        "percentile": get("relval_percentile_saved", 0.25),
        "min_market_cap": get("relval_min_market_cap_saved", 0.0),
    }
    overrides["market_share"] = {
        "growing_threshold": get("market_share_growing_threshold_saved", 1.0),
        "declining_threshold": get("market_share_declining_threshold_saved", -1.0),
    }
    overrides["nalanda_funnel"] = resolve_nalanda_funnel_settings(session_state)
    if include_underestimated:
        overrides["underestimated"] = {
            check["key"]: get(f"underestimated_{check['key']}_saved", check["default"])
            for check in UNDERESTIMATED_CHECKS + UNDERESTIMATED_FIN_CHECKS
        }
    return overrides


def resolve_nalanda_funnel_settings(session_state: Mapping) -> dict:
    """The Nalanda Funnel tab's settings: every NALANDA_FUNNEL_DEFAULTS key
    from its `nalanda_funnel_{key}_saved` shadow key, plus `roce_threshold`
    for the chosen ROCE filter — saved per filter by
    render_threshold_controls(key_prefix="nalanda_funnel_"), so it is
    independent of the Nalanda's F tab's own slider for the same filter.
    """
    get = session_state.get
    settings = {key: get(f"nalanda_funnel_{key}_saved", default) for key, default in NALANDA_FUNNEL_DEFAULTS.items()}
    roce_filter = settings["roce_filter"]
    settings["roce_threshold"] = (
        get(f"nalanda_funnel_{roce_filter}_manual_saved", int(MOAT_METRIC_CONFIG[roce_filter]["default"]))
        if roce_filter
        else None
    )
    return settings
