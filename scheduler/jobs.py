"""APScheduler wiring. Two independent automated processes per company (plus optional monitoring):
  weekly_brief   - cron at the company's briefing day/time/time zone
  monthly_audit  - cron on the company's audit day of month
  monitor        - interval crawl + analysis between briefs (monitoring frequency)
  source_refresh - interval discovery of new candidate sources (source refresh frequency)
Jobs are re-synced from the Settings table every few minutes, so dashboard edits take effect without a
restart. Missed and failed runs are written to JobRun and shown in the dashboard."""
import json
from pathlib import Path

from apscheduler.events import EVENT_JOB_MISSED, EVENT_JOB_ERROR
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from sqlmodel import select

from core.config import ROOT
from core.db import init_db, session
from core.pipeline import (ensure_settings, run_weekly_brief, run_monthly_audit, run_monitor,
                           run_source_refresh)
from db.models import Company, JobRun, Setting, utcnow

STATE_FILE = Path(ROOT) / "scheduler_state.json"
COMMON = dict(replace_existing=True, coalesce=True, max_instances=1, misfire_grace_time=3600)


def _weekly(cid):
    run_weekly_brief(cid, trigger="scheduled")


def _audit(cid):
    run_monthly_audit(cid, trigger="scheduled")


def _monitor(cid):
    run_monitor(cid, trigger="scheduled")


def _refresh(cid):
    run_source_refresh(cid, trigger="scheduled")


def sync_jobs(sched):
    with session() as s:
        companies = s.exec(select(Company)).all()
    wanted = set()
    for c in companies:
        st = ensure_settings(c.id)
        hh, mm = (st.briefing_time or "08:00").split(":")[:2]
        tz = st.timezone or "UTC"
        jobs = {
            f"weekly_brief:{c.id}": (_weekly, CronTrigger(day_of_week=st.briefing_day or "mon",
                                                          hour=int(hh), minute=int(mm), timezone=tz)),
            f"monthly_audit:{c.id}": (_audit, CronTrigger(day=max(1, min(28, st.monthly_audit_day or 1)),
                                                          hour=6, minute=0, timezone=tz)),
        }
        if st.monitor_every_hours and st.monitor_every_hours > 0:
            jobs[f"monitor:{c.id}"] = (_monitor, IntervalTrigger(hours=st.monitor_every_hours, timezone=tz))
        if st.source_refresh_days and st.source_refresh_days > 0:
            jobs[f"source_refresh:{c.id}"] = (_refresh, IntervalTrigger(days=st.source_refresh_days, timezone=tz))
        for jid, (fn, trig) in jobs.items():
            wanted.add(jid)
            existing = sched.get_job(jid)
            if existing and str(existing.trigger) == str(trig):
                continue
            sched.add_job(fn, trig, id=jid, args=[c.id], name=f"{jid.split(':')[0]} - {c.name}", **COMMON)
    for j in sched.get_jobs():
        if ":" in j.id and j.id not in wanted:
            j.remove()
    write_state(sched)


def next_run(job):
    nrt = getattr(job, "next_run_time", None)
    if nrt is None:      # job not started yet: compute from the trigger
        from datetime import datetime, timezone
        nrt = job.trigger.get_next_fire_time(None, datetime.now(timezone.utc))
    return nrt


def write_state(sched):
    jobs = [{"id": j.id, "name": j.name, "next_run": str(next_run(j))} for j in sched.get_jobs()
            if ":" in j.id]
    STATE_FILE.write_text(json.dumps({"heartbeat": utcnow().isoformat(), "jobs": jobs}, indent=1))


def read_state():
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:
        return None


def _on_event(event):
    """Record missed runs (machine asleep, scheduler down) and unexpected crashes."""
    job, _, cid = (event.job_id or "").partition(":")
    if not cid.isdigit():
        return
    status = "missed" if event.code == EVENT_JOB_MISSED else "failed"
    with session() as s:
        s.add(JobRun(company_id=int(cid), job=job, trigger="scheduled", status=status,
                     finished_at=utcnow(),
                     error=f"Scheduled run {status} (was due {getattr(event, 'scheduled_run_time', '')}) "
                           f"{getattr(event, 'exception', '') or ''}"))
        s.commit()


def configure(sched):
    init_db()
    from core.pipeline import mark_stale_runs
    mark_stale_runs()
    sched.add_listener(_on_event, EVENT_JOB_MISSED | EVENT_JOB_ERROR)
    sched.add_job(sync_jobs, IntervalTrigger(minutes=5), args=[sched], id="sync", replace_existing=True)
    sync_jobs(sched)
    return sched
