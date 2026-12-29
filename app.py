"""TRADE PERFORMER: start with `streamlit run app.py`."""
import logging

import streamlit as st
from sqlalchemy.exc import OperationalError

from trade_performer.ui.common import DISCLAIMER, get_app, show_logo

st.set_page_config(page_title="TRADE PERFORMER", page_icon=":material/query_stats:", layout="wide")
show_logo()

try:
    show_events = get_app().flags.is_enabled()
except OperationalError as exc:                 # The first question to the database
    logging.getLogger("trade_performer").error("The database does not answer: %s", exc.orig)
    st.error("The app cannot reach its database. Start Docker Desktop, wait until it is running, and reload this page. If this does not help, or if you work without Docker, "
             "see \"Set up\" in README.md. The exact reason is in the terminal.")
    st.stop()

# The files are in `views/` because Streamlit builds its own menu from any folder called `pages`, whatever is chosen here.
analysis = [st.Page("views/01_Data_Import.py", title="Import", icon=":material/upload_file:", url_path="import"),
            st.Page("views/06_Blotter.py", title="Blotter", icon=":material/table_rows:", url_path="blotter"),
            st.Page("views/02_Analysis.py", title="Performance", icon=":material/monitoring:", url_path="performance")]
if show_events:
    analysis.append(st.Page("views/05_Historical_Events.py", title="Historical events", icon=":material/history:", url_path="historical-events"))
page = st.navigation({
    "": [st.Page("views/00_Overview.py", title="Overview", icon=":material/space_dashboard:", default=True)],
    "Trades": analysis,
    "Insights": [st.Page("views/04_Assistant.py", title="Assistant", icon=":material/forum:", url_path="assistant"),
                 st.Page("views/03_Knowledge_Base.py", title="Knowledge base", icon=":material/menu_book:", url_path="knowledge-base")],
})
try:
    page.run()
finally:                # Also shown when a page stops early
    st.caption(DISCLAIMER)
