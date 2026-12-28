import streamlit as st

from trade_performer.application.use_cases.research import CLEARED, RESEARCH_TYPES, STRATEGY_TYPES, DocumentInfo
from trade_performer.ui.common import get_app, page_header, sentence, session_picker, show_errors, source_link

app = get_app()
session_picker(app)
page_header("Knowledge base", "Published market evidence and trading rules that the assistant draws on. Every statement it takes from here links back to its source.")
NEAR = 0.8          # Part of the similarity limit that is enough to be shown as a near match
STATUS = {"READY": "Available", "NOT_CLEARED": "Not used: permission not confirmed", "FAILED": "Could not be read", "REGISTERED": "Not read yet"}
KINDS = {"RESEARCH_PAPER": "Market evidence", "JOURNAL": "Market evidence (peer-reviewed)"}
PERMISSION = {"NOT_CLEARED": "Not confirmed", "OPEN_LICENSE": "Open licence", "OWN_WORK": "Own work", "PERMISSION_GRANTED": "Permission granted",
              "PERSONAL_STUDY": "Personal use only"}


def kind_text(kind: str) -> str:
    return KINDS.get(kind, sentence(kind))


documents = app.research.documents()
manifest = app.research.index.manifest()
query = st.text_input("Search the knowledge base", placeholder="For example: intraday volume near the close, or price impact of large orders", icon=":material/search:")
if query.strip():
    with show_errors():
        found = app.research.search(query, RESEARCH_TYPES + STRATEGY_TYPES)
        if not found:           # A reader can judge a weaker match. The assistant never gets these.
            found = app.research.search(query, RESEARCH_TYPES + STRATEGY_TYPES, top_k=3, min_similarity=NEAR * app.research.min_similarity)
            st.info("No close match. These passages come nearest." if found else "The knowledge base has nothing on this topic. Try a longer description.")
        for e in found:
            with st.expander(f"{e.title}, p. {e.page_start}"):
                st.text(e.text)
                st.caption(f"{e.reference} · {source_link(e.source_uri)} · Relevance {e.similarity:.2f}")

st.subheader(f"Sources ({len(documents)})", anchor=False)
if documents:
    # Only those who manage the documents need the full reference.
    shown = ["Title", "Category", "Date", "Link"] + (["Status", "Author", "Publisher", "Notes"] if app.settings.is_maintainer else [])
    if not app.settings.is_maintainer and any(d.status != "READY" for d in documents):
        shown.append("Status")
    st.dataframe([{"Title": d.title, "Category": kind_text(d.doc_type), "Date": d.publication_date, "Link": d.source_uri, "Status": STATUS.get(d.status, d.status),
                   "Author": d.authors, "Publisher": d.publication, "Notes": "; ".join(d.warnings)} for d in documents], hide_index=True, column_order=shown,
                 column_config={"Title": st.column_config.TextColumn(width=640), "Category": st.column_config.TextColumn(width=120),
                                "Date": st.column_config.DateColumn(format="YYYY-MM", width=80), "Link": st.column_config.LinkColumn(display_text="Open source", width=100)})
else:
    st.info("The knowledge base is empty. An administrator can add documents.")
if not manifest:
    st.warning("The knowledge base has not been indexed yet, so the assistant cannot search it.")

if app.settings.is_maintainer:
    st.subheader("Administration", anchor=False)
    if manifest:
        st.caption(f"Index: {manifest['chunk_count']:,} passages, model {manifest['embedding_model']}")
    with st.expander("Add a document", icon=":material/add:"), st.form("add", border=False), show_errors():
        file = st.file_uploader("PDF", type="pdf")
        a, b = st.columns(2)
        title, authors = a.text_input("Title"), b.text_input("Author")
        publication, source = a.text_input("Publisher"), b.text_input("Link or source")
        published, kind = a.date_input("Date", value=None), b.selectbox("Category", RESEARCH_TYPES[::-1] + STRATEGY_TYPES, format_func=kind_text)
        permission = st.selectbox("Permission", ["NOT_CLEARED", *sorted(CLEARED)], format_func=PERMISSION.get,
                                  help="Documents without a confirmed permission are not searched. Personal use only: the document may be read here, but the file must not be passed on.")
        if st.form_submit_button("Add document", type="primary"):
            if not (file and title.strip() and authors.strip() and source.strip()):
                st.warning("Add the PDF, title, author, and source.")
            else:
                d = app.research.ingest(DocumentInfo(title, authors, publication, source, kind, published, permission), file.getvalue())
                st.success(f"{d.title}: {STATUS[d.status]}. Rebuild the index to search it.")
    if documents:
        with st.expander("Remove a document", icon=":material/delete:"), show_errors():
            chosen = st.selectbox("Document", documents, format_func=lambda d: d.title)
            st.caption("If the document is listed in catalogue.yaml in the data folder, remove it there too. Otherwise the next indexing adds it again.")
            sure = st.checkbox("Yes, remove it from the knowledge base", key=f"sure_{chosen.document_id}")
            if st.button("Remove document", disabled=not sure):
                app.research.delete(chosen.document_id)
                st.rerun()
    if st.button("Rebuild the index", icon=":material/refresh:"):
        with show_errors(), st.spinner("This can take a few minutes…"):
            st.success(f"Indexed {app.research.rebuild_index():,} passages.")
    now = app.flags.is_enabled()
    if st.toggle("Show historical events in the menu", value=now) != now:
        app.flags.set(not now, True)
        st.rerun()
