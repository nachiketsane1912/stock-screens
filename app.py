import sys
from pathlib import Path

import streamlit as st

# The modules and pages live in src/; the pages import them by name (e.g. `from charts import ...`).
SRC = str(Path(__file__).resolve().parent / "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

st.set_page_config(page_title="Stock Fundamentals Explorer", layout="wide")

pg = st.navigation([
    st.Page("src/pages/macro.py", title="Macro", icon="🌐"),
    st.Page("src/pages/industries.py", title="Industries", icon="🏭"),
    st.Page("src/pages/screens.py", title="Screens", icon="🧮"),
    st.Page("src/pages/track_record.py", title="Track Record", icon="📈"),
    st.Page("src/pages/portfolio.py", title="Portfolio", icon="💼"),
    st.Page("src/pages/data_explorer.py", title="Data Explorer", icon="🔍"),
])
pg.run()
