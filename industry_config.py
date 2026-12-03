"""Hand-maintained industry settings for the Industries page's life-cycle method.

Edit this file to change which industries are treated as cyclical. Names must
match the workbook's `Industry` column exactly (spelling and spaces).
"""

# Industry-level names (the `Industry` column, ~56 values). A cyclical industry
# swings with commodity prices rather than ageing through a life cycle, so it is
# read over a 5-year window and shown as "Cyclical · <phase>".
CYCLICAL_INDUSTRIES = {
    "Ferrous Metals",
    "Non - Ferrous Metals",
    "Metals & Minerals Trading",
    "Minerals & Mining",
    "Chemicals & Petrochemicals",
    "Fertilizers & Agrochemicals",
    "Oil",
    "Gas",
    "Petroleum Products",
    "Consumable Fuels",
    "Paper, Forest & Jute Products",
    "Textiles & Apparels",
    "Cement & Cement Products",
}

# Force a Basic Industry in (True) or out (False) regardless of its Industry,
# e.g. {"Sugar": True}.
CYCLICAL_BASIC_INDUSTRY_OVERRIDES: dict[str, bool] = {}
