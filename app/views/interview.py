import streamlit as st
from sqlmodel import select

from app.common import current_company, page_header
from core.db import session
from core.interview import next_question, submit_answer, reset_interview, TOTAL_QUESTIONS, _history

comp = current_company()
page_header("Founder Interview", f"{TOTAL_QUESTIONS} questions generated one at a time from {comp.name}'s research profile "
           "and your previous answers. Skip anything confidential. You can edit answers later.", "chat", "Setup")

with session() as s:
    qas = _history(s, comp.id)
done = [q for q in qas if q.answer or q.skipped]
st.progress(len(done) / TOTAL_QUESTIONS, text=f"{len(done)} of {TOTAL_QUESTIONS} answered or skipped")

if len(done) < TOTAL_QUESTIONS:
    try:
        with st.spinner("Preparing the next question..."):
            q = next_question(comp.id)
    except Exception as e:
        st.error(f"Could not generate a question: {e}")
        q = None
    if q:
        tag = " · follow-up" if q.is_followup else ""
        st.subheader(f"Question {q.idx} of {TOTAL_QUESTIONS}{tag}")
        st.markdown(f"#### {q.question}")
        st.caption(f"Topic: {q.topic} · Why we ask: {q.why_asked}")
        with st.form(f"q{q.id}", clear_on_submit=True):
            ans = st.text_area("Your answer", height=140)
            c1, c2 = st.columns([1, 1])
            sub = c1.form_submit_button("Submit answer", type="primary")
            skip = c2.form_submit_button("Skip (confidential)")
        if sub:
            if not ans.strip():
                st.warning("Type an answer or choose Skip.")
            else:
                submit_answer(q.id, ans)
                st.rerun()
        if skip:
            submit_answer(q.id, skipped=True)
            st.rerun()
else:
    st.success("Interview complete. Your answers are part of the company profile. Next: build the "
               "**Signal Stack**.")

st.divider()
st.subheader("Previous answers (editable)")
for q in done:
    label = f"Q{q.idx}{' (follow-up)' if q.is_followup else ''}: {q.question}"
    with st.expander(label + ("  — skipped" if q.skipped else "")):
        st.caption(f"Covers: {q.covers} · why asked: {q.why_asked}")
        new = st.text_area("Answer", q.answer, key=f"edit{q.id}", height=120)
        c1, c2 = st.columns(2)
        if c1.button("Save", key=f"save{q.id}"):
            submit_answer(q.id, new, skipped=not new.strip())
            st.success("Saved and synced to the profile.")
        if not q.skipped and c2.button("Mark as skipped / confidential", key=f"skip{q.id}"):
            submit_answer(q.id, skipped=True)
            st.rerun()

with st.expander("Danger zone"):
    if st.button("Reset interview (delete all answers)"):
        reset_interview(comp.id)
        st.rerun()
