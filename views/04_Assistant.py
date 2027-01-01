import streamlit as st

from trade_performer.application.ports.assistant import tool_text
from trade_performer.ui.common import (
    get_app,
    page_header,
    page_link,
    require_session,
    run_picker,
    show_errors,
    source_link,
)

app = get_app()
session_id = require_session(app)
page_header("Assistant", "Ask about your results. Figures come from the selected analysis run, and each one is checked before you see it.")
run_id = run_picker(app, session_id)
if not (app.settings.llm_provider and app.settings.llm_model and app.settings.llm_api_key):
    st.info("The assistant is not available, because no language model is configured. Everything else works without it.")
    st.caption("Administrators: set LLM_PROVIDER, LLM_MODEL, and LLM_API_KEY, then restart the application.")
    st.stop()
if run_id is None:
    st.info("Run an analysis to ask about your own trades. You can already ask general questions about execution.")
    page_link("views/02_Analysis.py", "Go to Performance", ":material/arrow_forward:")
if st.session_state.get("conversation_run") != run_id:              # Answers about one run must not become context for another
    st.session_state.conversation_run = run_id
    st.session_state.pop("conversation_id", None)
if st.sidebar.button("New conversation", icon=":material/add_comment:", width="stretch"):
    st.session_state.pop("conversation_id", None)
cost = st.sidebar.empty()
AVATAR = {"user": ":material/person:", "assistant": ":material/query_stats:"}
CHECKED = {"PASSED": ":material/verified: Figures and sources verified",
           "FAILED": ":material/warning: The written answer did not pass verification, so the results are shown directly"}
OWN = ("How did I perform in peak hours compared with off-peak hours?", "Which strategy had the best and the worst results?", "Did trading with the market trend help my results?")
GENERAL = ("How does the tick size affect trading costs?", "What makes a large order expensive to execute?")
COST = ("What does a $10,000 order in NVDA usually cost?",) if app.order_cost else ()              # For any listed stock, also one that the user never traded


def show_cost() -> None:
    if app.budget.tracked:
        today, total = app.budget.used()
        cost.caption(rf"Usage today: \${today:.2f} of \${app.budget.per_day:.2f}. In total: \${total:.2f} of \${app.budget.in_total:.2f}.",
                     help="Cost of the language model in US dollars. The daily limit starts again at midnight UTC.")
    else:
        cost.caption("The price of this language model is not known, so its cost is not limited.")


def details(citations, tools, status) -> None:
    if status in CHECKED:
        st.caption(CHECKED[status])
    if citations:
        with st.expander(f"Sources ({len(citations)})", icon=":material/menu_book:"):
            for c in citations:
                st.caption(f"**{c['id']}** · {c.get('reference', c['citation'])} · {source_link(c['source'])}")
    if tools:
        with st.expander("Data behind this answer", icon=":material/database:"):
            for x in tools:
                st.markdown(f"**{tool_text(x['tool'])}**" + ("" if x["ok"] else f": {x['error']}"))
                st.json({"request": x["arguments"], "result": x["data"]} if x["ok"] else {"request": x["arguments"]}, expanded=False)


show_cost()
conversation_id = st.session_state.get("conversation_id")
if conversation_id:
    with show_errors():
        for m in app.ask.messages(session_id, conversation_id):
            with st.chat_message(m.role, avatar=AVATAR.get(m.role)):
                st.markdown(m.content.replace("$", r"\$"))
                if m.role == "assistant":
                    details(m.citations, m.tool_results, m.grounding_status)

question, start = st.chat_input("Ask about your results or about execution in general", max_chars=2000), st.empty()
if not conversation_id:
    with start.container():
        st.markdown("**Suggested questions**")
        for text in (*OWN, *COST, GENERAL[0]) if run_id else (*COST, *GENERAL):
            if st.button(text.replace("$", r"\$"), icon=":material/arrow_outward:"):
                question = text
if question:
    start.empty()
    with st.chat_message("user", avatar=AVATAR["user"]):
        st.markdown(question.replace("$", r"\$"))
    with st.chat_message("assistant", avatar=AVATAR["assistant"]), show_errors(), st.spinner("Checking your results…"):
        answer = app.ask.execute(session_id, run_id, question, conversation_id)
        st.session_state.conversation_id = answer.conversation_id
        st.markdown(answer.text.replace("$", r"\$"))
        details(answer.citations, answer.tools, answer.grounding_status)
        for w in answer.warnings:
            st.caption(w)
    show_cost()
