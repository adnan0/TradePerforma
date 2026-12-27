import streamlit as st

from trade_performer.ui.common import get_app, require_session, run_picker, show_errors

app = get_app()
session_id = require_session(app)
st.title("Assistant")
run_id = run_picker(app, session_id)
st.caption("Numbers come from your selected analysis run and are checked before you see them. The assistant does not predict prices or give investment advice.")
if not (app.settings.llm_provider and app.settings.llm_model and app.settings.llm_api_key):
    st.info("The assistant is not set up yet. Add LLM_PROVIDER, LLM_MODEL, and LLM_API_KEY to the .env file and restart the app. The other pages work without it.")
    st.stop()
if run_id is None:
    st.info("Run an analysis to ask about your own trades. You can still ask about the research papers.")
if st.session_state.get("conversation_run") != run_id:              # Answers about one run must not become context for another
    st.session_state.conversation_run = run_id
    st.session_state.pop("conversation_id", None)
if st.sidebar.button("New conversation"):
    st.session_state.pop("conversation_id", None)
GROUNDING = {"PASSED": ":material/verified: Numbers and sources checked", "FAILED": ":material/warning: Showing results directly because the answer failed the check"}


def details(citations, tools, status) -> None:
    if status in GROUNDING:
        st.caption(GROUNDING[status])
    for c in citations:
        st.caption(f"[{c['id']}] {c['citation']}. {c['source']}")
    if tools:
        with st.expander("How this was answered"):
            for x in tools:
                st.markdown(f"**{x['tool'].replace('_', ' ').capitalize()}**" + ("" if x["ok"] else f": {x['error']}"))
                st.json({"arguments": x["arguments"], "result": x["data"]} if x["ok"] else {"arguments": x["arguments"]}, expanded=False)


conversation_id = st.session_state.get("conversation_id")
if conversation_id:
    with show_errors():
        for m in app.ask.messages(session_id, conversation_id):
            with st.chat_message(m.role):
                st.markdown(m.content.replace("$", r"\$"))
                if m.role == "assistant":
                    details(m.citations, m.tool_results, m.grounding_status)

question = st.chat_input("Ask about your results or the research papers", max_chars=2000)
if question:
    with st.chat_message("user"):
        st.markdown(question.replace("$", r"\$"))
    with st.chat_message("assistant"), show_errors(), st.spinner("Checking your results…"):
        answer = app.ask.execute(session_id, run_id, question, conversation_id)
        st.session_state.conversation_id = answer.conversation_id
        st.markdown(answer.text.replace("$", r"\$"))
        details(answer.citations, answer.tools, answer.grounding_status)
