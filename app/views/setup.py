import streamlit as st
from sqlmodel import select

from app.common import current_company, companies, progress_box, pipeline_status, _init, page_header
from core.db import session
from core.pipeline import ensure_settings
from core.research import research_company
from db.models import Company, ProfileItem

_init()
page_header("Company Setup", "Enter a company name and website. The system researches it, builds an initial profile "
           "(verified facts vs assumptions), then runs the founder interview.", "building", "Setup")

with st.form("new_company"):
    c1, c2 = st.columns(2)
    name = c1.text_input("Company name", placeholder="MeetUniversity")
    url = c2.text_input("Website", placeholder="https://www.meetuniversity.com")
    go = st.form_submit_button("Research company", type="primary")
if go:
    if not name.strip() or not url.strip():
        st.error("Both name and website are required.")
    else:
        url = url.strip()
        if not url.startswith("http"):
            url = "https://" + url
        box, progress = progress_box(f"Researching {name}...")
        progress("Fetching website pages (robots.txt respected) and searching public information...")
        try:
            cid = research_company(name.strip(), url)
            ensure_settings(cid)
            st.session_state["cid"] = cid
            box.update(label="Research complete", state="complete")
            st.success("Initial profile created. Review it in **Intelligence Profile**, then start the "
                       "**AI Interview**.")
        except Exception as e:
            box.update(label="Research failed", state="error")
            st.exception(e)

comp = current_company(required=False)
if comp:
    st.divider()
    st.subheader(f"{comp.name}")
    st.caption(comp.website)
    if comp.summary:
        st.write(comp.summary)
    with session() as s:
        items = s.exec(select(ProfileItem).where(ProfileItem.company_id == comp.id)).all()
    ver = sum(p.status == "verified" for p in items)
    ass = sum(p.status == "assumption" for p in items)
    c1, c2, c3 = st.columns(3)
    c1.metric("Verified facts", ver)
    c2.metric("Assumptions", ass)
    c3.metric("Founder inputs", sum(p.status == "founder" for p in items))

    st.subheader("Workflow progress")
    for label, done, detail in pipeline_status(comp.id):
        st.write(f"{'✅' if done else '⬜'} **{label}** {('— ' + detail) if detail else ''}")
    with st.expander("Re-run research for this company"):
        st.caption("Refreshes research items; founder answers are kept.")
        if st.button("Re-run research"):
            box, progress = progress_box("Researching...")
            research_company(comp.name, comp.website)
            box.update(label="Done", state="complete")
            st.rerun()

st.divider()
st.subheader("Configured companies")
for c in companies():
    st.write(f"- **{c.name}** — {c.website} (added {c.created_at:%Y-%m-%d})")
