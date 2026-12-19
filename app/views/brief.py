import json

import pandas as pd
import streamlit as st
from sqlmodel import select

from app.common import current_company, progress_box, full_text_picker, page_header
from core.brief import brief_html, generate_brief
from core.db import session
from core.pipeline import run_weekly_brief
from db.models import ActionItem, Brief

comp = current_company()
page_header("Monday Morning Brief", "A ranked, cited weekly brief with opportunities, risks and owned actions.", "doc", "Intelligence")

c1, c2, c3 = st.columns(3)
if c1.button("Run full weekly brief now", icon=":material/play_arrow:", type="primary",
             help="Crawl approved sources, analyse new developments, then write the brief."):
    box, progress = progress_box("Weekly brief run...")
    try:
        run_weekly_brief(comp.id, trigger="manual", progress=progress)
        box.update(label="Brief generated", state="complete")
    except Exception as e:
        box.update(label="Failed", state="error")
        st.exception(e)
if c2.button("Brief from data already collected", icon=":material/edit_note:",
             help="Skip crawling; analyse anything new and write the brief."):
    box, progress = progress_box("Generating brief...")
    try:
        run_weekly_brief(comp.id, trigger="manual", progress=progress, crawl=False)
        box.update(label="Brief generated", state="complete")
    except Exception as e:
        box.update(label="Failed", state="error")
        st.exception(e)
days = c3.number_input("Look-back window for a custom brief (days)", 1, 90, 7)
if c3.button("Generate with this window"):
    from datetime import timedelta
    from db.models import utcnow
    box, progress = progress_box("Generating brief...")
    generate_brief(comp.id, trigger="manual", since=utcnow() - timedelta(days=int(days)), progress=progress)
    box.update(label="Brief generated", state="complete")

with session() as s:
    briefs = s.exec(select(Brief).where(Brief.company_id == comp.id).order_by(Brief.created_at.desc())).all()
if not briefs:
    st.info("No brief yet. Run one above (the scheduler also creates one every week).")
    st.stop()

bid = st.selectbox("Brief history", [b.id for b in briefs], format_func=lambda i: next(
    f"#{b.id} · {b.created_at:%Y-%m-%d %H:%M} UTC · {b.trigger}" for b in briefs if b.id == i))
b = next(x for x in briefs if x.id == bid)
stats = json.loads(b.stats_json or "{}")
if stats:
    m = st.columns(5)
    m[0].metric("Developments analysed", stats.get("signals", 0))
    m[1].metric("Filtered as noise", stats.get("filtered", 0))
    m[2].metric("Opportunities", stats.get("opportunities", 0))
    m[3].metric("Risks", stats.get("risks", 0))
    m[4].metric("Sources cited", stats.get("cited", 0))

html = brief_html(b.markdown, f"{comp.name} — Monday Brief")
d1, d2, _ = st.columns([1, 1, 3])
d1.download_button("Markdown", b.markdown, icon=":material/download:", file_name=f"brief_{comp.name}_{b.created_at:%Y%m%d}.md")
d2.download_button("Email-ready HTML", html, icon=":material/mail:", file_name=f"brief_{comp.name}_{b.created_at:%Y%m%d}.html",
                   mime="text/html")

tab1, tab2 = st.tabs(["Brief", "Action tracking"])
with tab1:
    st.markdown(b.markdown, unsafe_allow_html=True)
with tab2:
    with session() as s:
        acts = s.exec(select(ActionItem).where(ActionItem.company_id == comp.id)
                      .order_by(ActionItem.id.desc())).all()
    if not acts:
        st.caption("No actions yet.")
    else:
        data = pd.DataFrame([{"id": a.id, "brief": a.brief_id, "action": a.action, "reason": a.reason,
                              "owner": a.owner, "priority": a.priority, "status": a.status} for a in acts])
        ed = st.data_editor(data, hide_index=True, width="stretch",
                            disabled=["id", "brief", "action", "reason"],
                            column_config={
                                "action": st.column_config.TextColumn("action", width=380, pinned=True),
                                "reason": st.column_config.TextColumn("reason", width=420),
                                "status": st.column_config.SelectboxColumn(
                                "status", options=["open", "in_progress", "done", "dropped"]),
                                "priority": st.column_config.SelectboxColumn(
                                "priority", options=["high", "medium", "low"])})
        full_text_picker(data, "act_full", "action", long=("action", "reason"),
                         title="Read an action in full")
        changed = ed[(ed["status"] != data["status"]) | (ed["owner"] != data["owner"]) |
                     (ed["priority"] != data["priority"])]
        if len(changed) and st.button("Save action updates"):
            with session() as s:
                for _, r in changed.iterrows():
                    a = s.get(ActionItem, int(r["id"]))
                    a.status, a.owner, a.priority = r["status"], r["owner"], r["priority"]
                    s.add(a)
                s.commit()
            st.success("Saved.")
            st.rerun()
