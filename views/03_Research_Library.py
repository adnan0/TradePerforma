import streamlit as st

from trade_performer.application.use_cases.research import CLEARED, RESEARCH_TYPES, STRATEGY_TYPES, DocumentInfo
from trade_performer.ui.common import get_app, session_picker, show_errors

app = get_app()
session_picker(app)
st.title("Research Library")
st.write("The assistant searches only documents that you have marked as allowed to use.")
STATUS = {"READY": "Searchable", "NOT_CLEARED": "Not searched: permission not confirmed", "FAILED": "Could not be read", "REGISTERED": "Not read yet"}
documents = app.research.documents()
if documents:
    st.dataframe([{"Title": d.title, "Status": STATUS.get(d.status, d.status), "Authors": d.authors, "Published in": d.publication,
                   "Date": d.publication_date, "Type": d.doc_type.replace("_", " ").capitalize(), "Source": d.source_uri,
                   "Notes": "; ".join(d.warnings)} for d in documents], hide_index=True,
                 column_config={"Source": st.column_config.LinkColumn(), "Title": st.column_config.TextColumn(width="large")})
else:
    st.info("The library is empty. A maintainer can add documents, or run scripts/ingest_research.py.")
manifest = app.research.index.manifest()
st.caption(f"Index: {manifest['chunk_count']} passages, model {manifest['embedding_model']}." if manifest else "The search index has not been built.")

query = st.text_input("Search the papers", placeholder="intraday volume near the close")
if query.strip():
    with show_errors():
        found = app.research.search(query, RESEARCH_TYPES + STRATEGY_TYPES)
        if not found:
            st.info("The library has no passage about this.")
        for e in found:
            with st.expander(f"{e.title}, p. {e.page_start} (similarity {e.similarity:.2f})"):
                st.caption(e.citation)
                st.text(e.text)

if app.settings.is_maintainer:
    st.subheader("Add a document")
    with st.form("add"), show_errors():
        file = st.file_uploader("PDF", type="pdf")
        a, b = st.columns(2)
        title, authors = a.text_input("Title"), b.text_input("Authors")
        publication, source = a.text_input("Published in"), b.text_input("Link or source")
        published, kind = a.date_input("Date", value=None), b.selectbox("Type", RESEARCH_TYPES[::-1] + STRATEGY_TYPES)
        permission = st.selectbox("Permission", ["NOT_CLEARED", *sorted(CLEARED)], help="NOT_CLEARED documents are not searched. PERSONAL_STUDY means that you may read the document but not pass the file on.")
        if st.form_submit_button("Add", type="primary"):
            if not (file and title.strip() and authors.strip() and source.strip()):
                st.warning("Add the PDF, title, authors, and source.")
            else:
                d = app.research.ingest(DocumentInfo(title, authors, publication, source, kind, published, permission), file.getvalue())
                st.success(f"{d.title}: {STATUS[d.status]}. Rebuild the index to search it.")
    if st.button("Rebuild the index"):
        with show_errors(), st.spinner("This can take a few minutes…"):
            st.success(f"Indexed {app.research.rebuild_index()} passages.")
    if documents:
        with st.expander("Remove a document"), show_errors():
            chosen = st.selectbox("Document", documents, format_func=lambda d: d.title)
            st.caption("If the paper is listed in data/research/catalogue.yaml, remove it there too. Otherwise the next indexing adds it again.")
            sure = st.checkbox("Yes, remove it from the library and the search", key=f"sure_{chosen.document_id}")
            if st.button("Remove the document", disabled=not sure):
                app.research.delete(chosen.document_id)
                st.rerun()
    st.subheader("Settings")
    now = app.flags.is_enabled()
    if st.toggle("Show Historical Events", value=now) != now:
        app.flags.set(not now, True)
        st.rerun()
