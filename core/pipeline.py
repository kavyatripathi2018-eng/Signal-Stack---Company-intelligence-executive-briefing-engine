"""Job orchestration. Every job (scheduled or manual) is logged in JobRun so failures are visible
in the dashboard. A per-company lock prevents two crawls of the same company running at once."""
import threading
import traceback
from collections import defaultdict

from sqlmodel import select

from core.analysis import analyse_company
from core.audit import monthly_audit
from core.brief import generate_brief
from core.crawler import crawl_company
from core.db import session
from core.discovery import build_signal_stack
from db.models import JobRun, Setting, utcnow

_locks = defaultdict(threading.Lock)


def mark_stale_runs(hours=1):
    """Jobs/crawls still 'running' long after they started were killed (app closed, crash)."""
    from datetime import timedelta
    from db.models import CrawlRun
    cut = utcnow() - timedelta(hours=hours)
    with session() as s:
        for j in s.exec(select(JobRun).where(JobRun.status == "running", JobRun.started_at < cut)):
            j.status, j.finished_at = "failed", utcnow()
            j.error = j.error or "Interrupted: the process stopped before the job finished."
            s.add(j)
        for c in s.exec(select(CrawlRun).where(CrawlRun.status == "running", CrawlRun.started_at < cut)):
            c.status, c.finished_at = "failed", utcnow()
            c.error = c.error or "Interrupted: the process stopped before the crawl finished."
            s.add(c)
        s.commit()


def ensure_settings(company_id):
    with session() as s:
        st = s.exec(select(Setting).where(Setting.company_id == company_id)).first()
        if not st:
            st = Setting(company_id=company_id)
            s.add(st)
            s.commit()
            s.refresh(st)
        return st


def _run(job, company_id, trigger, fn, progress=print):
    with session() as s:
        jr = JobRun(company_id=company_id, job=job, trigger=trigger)
        s.add(jr)
        s.commit()
        s.refresh(jr)
        jid = jr.id
    lock = _locks[company_id]
    if not lock.acquire(blocking=False):
        _finish(jid, "failed", "", "Another job for this company is already running; skipped.")
        progress("Another job for this company is already running.")
        return None
    try:
        status, detail, result = fn()
        _finish(jid, status, detail, "")
        return result
    except Exception as e:
        _finish(jid, "failed", "", f"{e}\n{traceback.format_exc()[-1500:]}")
        progress(f"FAILED: {e}")
        if trigger == "manual":
            raise
        return None
    except BaseException:      # e.g. the dashboard page was rerun/closed mid-job (Streamlit StopException)
        _finish(jid, "failed", "", "Interrupted before finishing (page rerun, closed or app restarted).")
        raise
    finally:
        lock.release()


def _finish(jid, status, detail, error):
    with session() as s:
        jr = s.get(JobRun, jid)
        jr.finished_at, jr.status, jr.detail, jr.error = utcnow(), status, detail[:2000], error[:4000]
        s.add(jr)
        s.commit()


def run_monitor(company_id, trigger="manual", progress=print):
    def fn():
        c = crawl_company(company_id, kind="monitor", progress=progress)
        a = analyse_company(company_id, progress=progress)
        status = "success" if c["status"] == "success" else "partial" if c["status"] == "partial" else "failed"
        return status, f"crawl: {c} | analysis: {a}", (c, a)
    return _run("monitor", company_id, trigger, fn, progress)


def run_weekly_brief(company_id, trigger="manual", progress=print, crawl=True):
    """Weekly Intelligence Brief: check approved sources -> collect -> detect changes -> analyse ->
    generate and save the report (available in the dashboard and as email-ready HTML)."""
    def fn():
        c = crawl_company(company_id, kind="weekly", progress=progress) if crawl else {"status": "skipped"}
        a = analyse_company(company_id, progress=progress)
        bid = generate_brief(company_id, trigger=trigger, progress=progress)
        status = "partial" if c["status"] in ("partial", "failed") else "success"
        return status, f"brief #{bid} | crawl: {c} | analysis: {a}", bid
    return _run("weekly_brief", company_id, trigger, fn, progress)


def run_monthly_audit(company_id, trigger="manual", progress=print, discover_new=True):
    def fn():
        rid = monthly_audit(company_id, discover_new=discover_new, progress=progress, trigger=trigger)
        return "success", f"audit report #{rid}", rid
    return _run("monthly_audit", company_id, trigger, fn, progress)


def run_source_refresh(company_id, trigger="manual", progress=print):
    def fn():
        r = build_signal_stack(company_id, progress=progress, auto_approve=False, profile_competitors=False)
        return "success", f"new candidate sources awaiting approval: {r.get('discovered', 0)}", r
    return _run("source_refresh", company_id, trigger, fn, progress)


def company_data_counts(company_id):
    """What deleting a company would remove (shown in the confirmation)."""
    from sqlmodel import func
    from db.models import (ActionItem, AuditReport, Brief, CrawlRun, InterviewQA, InternalDoc, Item,
                           ProfileItem, Signal, Source)
    models = {"sources": Source, "collected records": Item, "signals": Signal, "briefs": Brief,
              "interview answers": InterviewQA, "profile items": ProfileItem, "crawl runs": CrawlRun,
              "job runs": JobRun, "audit reports": AuditReport, "actions": ActionItem,
              "internal documents": InternalDoc}
    with session() as s:
        return {k: s.exec(select(func.count()).select_from(m).where(m.company_id == company_id)).one()
                for k, m in models.items()}


def delete_company(company_id):
    """Permanently delete a company and ALL of its data (no undo). Refuses while a job is running."""
    from sqlmodel import delete
    from db.models import (ActionItem, AuditReport, Brief, Company, CrawlRun, InterviewQA, InternalDoc,
                           Item, ProfileItem, Signal, Source)
    lock = _locks[company_id]
    if not lock.acquire(blocking=False):
        raise RuntimeError("A job for this company is running; wait for it to finish, then delete.")
    try:
        with session() as s:
            for m in (Signal, Item, ActionItem, Brief, CrawlRun, JobRun, AuditReport, InternalDoc,
                      InterviewQA, ProfileItem, Source, Setting):
                s.exec(delete(m).where(m.company_id == company_id))
            s.exec(delete(Company).where(Company.id == company_id))
            s.commit()
    finally:
        lock.release()
