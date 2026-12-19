import streamlit as st
from sqlmodel import select

from app.common import current_company, progress_box, STATUS_ICON, df, page_header
from core.db import session
from core.discovery import build_signal_stack, CATEGORIES
from db.models import Source, ProfileItem

comp = current_company()
page_header("Signal Stack", "Sources are discovered from the research profile and founder interview, verified live "
           "(robots.txt respected), scored for specificity, recency and credibility, and each one "
           "carries a reason for inclusion.", "layers", "Signal Stack")

with session() as s:
    srcs = s.exec(select(Source).where(Source.company_id == comp.id)).all()

c1, c2 = st.columns([3, 1])
with c2:
    mode = st.radio("Build mode", ["Add new sources", "Rebuild from scratch"], horizontal=False,
                    help="Rebuild deletes all current sources first.")
    if st.button("Build Signal Stack", type="primary"):
        box, progress = progress_box("Building the Signal Stack (takes a few minutes)...")
        try:
            res = build_signal_stack(comp.id, progress=progress, rebuild=mode.startswith("Rebuild"))
            box.update(label=f"Done: {res.get('approved', 0)} approved, {res.get('discovered', 0)} "
                             f"awaiting approval, {res.get('rejected', 0)} rejected", state="complete")
            st.rerun()
        except Exception as e:
            box.update(label="Failed", state="error")
            st.exception(e)

with c1:
    approved = [x for x in srcs if x.status == "approved"]
    m = st.columns(5)
    for i, cat in enumerate(CATEGORIES):
        m[i].metric(cat.title(), sum(x.category == cat for x in approved))
    m[4].metric("Awaiting approval", sum(x.status == "discovered" for x in srcs))

if not srcs:
    st.info("No sources yet. Complete the interview, then click **Build Signal Stack**.")
    st.stop()

tabs = st.tabs([f"{c.title()}" for c in CATEGORIES] + ["Competitor profiles"])
for tab, cat in zip(tabs, CATEGORIES):
    with tab:
        rows = [x for x in srcs if x.category == cat and x.status == "approved"]
        if not rows:
            st.caption("No approved sources in this category.")
        for x in sorted(rows, key=lambda r: -(r.specificity + r.credibility)):
            link = x.feed_url or x.url
            with st.container(border=True):
                st.markdown(f"**{x.name}** {STATUS_ICON.get(x.health, '')} `{x.health}`"
                            + (f" · watching **{x.entity}**" if x.entity else ""))
                if not link.startswith("upload://"):
                    st.caption(link)
                st.write(f"**Why monitored:** {x.reason}")
                if cat != "internal":
                    st.caption(f"Specificity {x.specificity:.2f} · Recency {x.recency:.2f} · "
                               f"Credibility {x.credibility:.2f} · last checked "
                               f"{x.last_checked:%Y-%m-%d %H:%M}" if x.last_checked else "")
                else:
                    st.caption("Internal source: upload files in **Internal Data**.")
with tabs[-1]:
    with session() as s:
        profs = s.exec(select(ProfileItem).where(ProfileItem.company_id == comp.id,
                                                 ProfileItem.section == "competitor_profile")).all()
    st.caption(f"{len(profs)} competitor / substitute profiles built from their live homepages. "
               "Facts come from the homepage; 'Why it matters' is the system's interpretation.")
    for p in profs:
        with st.container(border=True):
            st.markdown(f"**{p.label}** {STATUS_ICON.get(p.status, '')} — [{p.source_url}]({p.source_url})")
            for part in p.value.split(" | "):
                st.write("- " + part)
