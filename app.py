"""TRADE PERFORMER: start with `streamlit run app.py`."""
import streamlit as st

from trade_performer.infrastructure.persistence import repository as repo
from trade_performer.ui.common import get_app, local_time, session_picker, show_errors, user_id

st.set_page_config(page_title="TRADE PERFORMER", page_icon=":material/query_stats:", layout="wide")


STATUS = {"COMPLETED": "Imported", "NOTHING_ACCEPTED": "No usable rows", "FAILED": "Failed, nothing stored"}


def home() -> None:
    app = get_app()
    st.title("TRADE PERFORMER")
    st.write("Import your US equity trades, check how they were executed, and ask questions about the results. "
             "This is a course project for learning. It does not place orders or give investment advice.")
    session_id = session_picker(app)
    with st.form("new_session", clear_on_submit=True, border=True):
        st.subheader("New session")
        name = st.text_input("Name", placeholder="January review")
        practice = st.checkbox("Practice trades", help="Marks the session as paper or practice trading")
        if st.form_submit_button("Create session", type="primary"):
            if name.strip():
                with app.db.session() as s:
                    st.session_state.session_id = repo.create_session(s, user_id(app), name.strip(), practice).session_id
                st.session_state.pop("run_id", None)
                st.rerun()
            st.warning("Give the session a name.")
    if session_id is None:
        return
    with st.expander("Delete this session"), show_errors():
        st.write("This removes the session's imports, results, and conversations. It cannot be undone. Your original files are not touched.")
        sure = st.checkbox("Yes, delete everything in this session", key=f"sure_{session_id}")
        if st.button("Delete the session", disabled=not sure):
            with app.db.session() as s:
                repo.delete_session(s, user_id(app), session_id)
            for key in ("session_id", "run_id", "conversation_id", "preview"):
                st.session_state.pop(key, None)
            st.rerun()
    with show_errors(), app.db.session() as s:
        imports, runs = repo.list_imports(s, session_id), repo.list_runs(s, session_id)
    left, right = st.columns(2)
    with left:
        st.subheader("Imported data")
        if imports:
            st.dataframe([{"File": i.file_name, "Format": i.source_format, "Status": STATUS.get(i.status, i.status), "Accepted": i.accepted_count, "Rejected": i.rejected_count,
                           "Duplicates": i.duplicate_count, "Synthetic": i.is_synthetic, "Imported": local_time(i.created_at)} for i in imports],
                         hide_index=True)
        else:
            st.info("No data yet. Go to Data Import.")
    with right:
        st.subheader("Recent analysis runs")
        if runs:
            st.dataframe([{"Started": local_time(r.started_at), "Type": r.run_type.replace("_", " ").capitalize(), "Status": r.status.capitalize(),
                           "Warnings": len(r.warnings)} for r in runs[:10]], hide_index=True)
        else:
            st.info("No analysis yet.")


# The files are in `views/` because Streamlit builds its own menu from any folder called `pages`, whatever is chosen here.
pages = [st.Page(home, title="Home", icon=":material/home:", default=True),
         st.Page("views/01_Data_Import.py", title="Data Import", icon=":material/upload_file:"),
         st.Page("views/02_Analysis.py", title="Analysis", icon=":material/monitoring:"),
         st.Page("views/03_Research_Library.py", title="Research Library", icon=":material/library_books:"),
         st.Page("views/04_Assistant.py", title="Assistant", icon=":material/forum:")]
if get_app().flags.is_enabled():
    pages.append(st.Page("views/05_Historical_Events.py", title="Historical Events", icon=":material/history:"))
st.navigation(pages).run()
