from datetime import datetime, timezone

import pandas as pd
import streamlit as st
from sqlmodel import select

from app.common import current_company, progress_box, grid, page_header
from core.audit import apply_recommendations
from core.db import session
from core.pipeline import run_monthly_audit, run_monitor, run_source_refresh
from db.models import AuditReport, CrawlRun, JobRun
from scheduler.jobs import read_state

comp = current_company()
page_header("Automation & Source Health", "Scheduler status, run history and monthly source-health audits.", "pulse", "Operations")

state = read_state()
if state:
    hb = datetime.fromisoformat(state["heartbeat"]).replace(tzinfo=timezone.utc)
    age = (datetime.now(timezone.utc) - hb).total_seconds() / 60
    alive = age < 10
    (st.success if alive else st.warning)(
        f"Scheduler {'running' if alive else 'NOT running'} — last heartbeat {age:.0f} min ago. "
        + ("" if alive else "Start it with `python -m scheduler.run_scheduler`."))
    jobs = [j for j in state["jobs"] if j["id"].endswith(f":{comp.id}")]
    if jobs:
        st.dataframe(pd.DataFrame(jobs), hide_index=True, width="stretch")
else:
    st.warning("Scheduler has never run on this machine. Start it with `python -m scheduler.run_scheduler`.")

st.subheader("Run now")
c1, c2, c3 = st.columns(3)
if c1.button("Monthly source-health audit", icon=":material/health_and_safety:"):
    box, progress = progress_box("Running audit (includes discovery of new sources; several minutes)...")
    try:
        run_monthly_audit(comp.id, trigger="manual", progress=progress)
        box.update(label="Audit complete", state="complete")
    except Exception as e:
        box.update(label="Failed", state="error")
        st.exception(e)
if c2.button("Monitoring crawl", icon=":material/sync:"):
    box, progress = progress_box("Crawling...")
    try:
        run_monitor(comp.id, trigger="manual", progress=progress)
        box.update(label="Done", state="complete")
    except Exception as e:
        box.update(label="Failed", state="error")
        st.exception(e)
if c3.button("Discover new candidate sources", icon=":material/travel_explore:"):
    box, progress = progress_box("Discovering...")
    try:
        run_source_refresh(comp.id, trigger="manual", progress=progress)
        box.update(label="Done — review them in Source Manager (status: discovered)", state="complete")
    except Exception as e:
        box.update(label="Failed", state="error")
        st.exception(e)

with session() as s:
    jobs = s.exec(select(JobRun).where(JobRun.company_id == comp.id).order_by(JobRun.id.desc()).limit(100)).all()
    crawls = s.exec(select(CrawlRun).where(CrawlRun.company_id == comp.id).order_by(CrawlRun.id.desc()).limit(50)).all()
    audits = s.exec(select(AuditReport).where(AuditReport.company_id == comp.id)
                    .order_by(AuditReport.id.desc())).all()

failed = [j for j in jobs if j.status in ("failed", "missed")]
st.subheader("Job history")
if failed:
    st.error(f"{len(failed)} failed or missed run(s). Latest: {failed[0].job} at "
             f"{failed[0].started_at:%Y-%m-%d %H:%M} UTC — {failed[0].error[:300]}")
if jobs:
    grid(pd.DataFrame([{"id": j.id, "job": j.job, "trigger": j.trigger, "status": j.status,
                        "started (UTC)": j.started_at, "finished (UTC)": j.finished_at,
                        "detail": j.detail, "error": j.error} for j in jobs]),
         key="jobs_grid", long=("detail", "error"))
else:
    st.caption("No jobs run yet.")

st.subheader("Crawl history")
if crawls:
    grid(pd.DataFrame([{"run": c.id, "kind": c.kind, "status": c.status, "started (UTC)": c.started_at,
                        "finished (UTC)": c.finished_at, "sources checked": c.sources_checked,
                        "new items": c.new_items, "errors": c.error} for c in crawls]),
         key="crawls_grid", long=("errors",))

st.subheader("Source-health audits & context changes")
if not audits:
    st.caption("No audits yet.")
for a in audits:
    title = "Monthly audit" if a.kind == "monthly_audit" else "Context change"
    with st.expander(f"#{a.id} · {title} · {a.created_at:%Y-%m-%d %H:%M} UTC"):
        st.markdown(a.markdown)
        if a.kind == "monthly_audit":
            b1, b2 = st.columns(2)
            if b1.button("Apply removals", key=f"rm{a.id}"):
                n, _ = apply_recommendations(a.id, removals=True, additions=False)
                st.success(f"{n} source(s) removed.")
            if b2.button("Approve recommended additions", key=f"add{a.id}"):
                _, n = apply_recommendations(a.id, removals=False, additions=True)
                st.success(f"{n} source(s) approved.")
