"""Run the scheduler as its own process (recommended):

    python -m scheduler.run_scheduler                 # long-running: weekly briefs, monthly audits, monitoring
    python -m scheduler.run_scheduler --list          # show scheduled jobs and next run times
    python -m scheduler.run_scheduler --once weekly --company 1   # run one job now (cron / CI friendly)
    python -m scheduler.run_scheduler --once audit  --company 1
    python -m scheduler.run_scheduler --once monitor --company 1
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from apscheduler.schedulers.blocking import BlockingScheduler  # noqa: E402
from apscheduler.schedulers.background import BackgroundScheduler  # noqa: E402

from core.db import init_db  # noqa: E402
from core.pipeline import run_weekly_brief, run_monthly_audit, run_monitor, run_source_refresh  # noqa: E402
from scheduler.jobs import configure, write_state, next_run  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", choices=["weekly", "audit", "monitor", "refresh"])
    ap.add_argument("--company", type=int)
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()
    init_db()
    if a.once:
        if not a.company:
            ap.error("--company is required with --once")
        fn = {"weekly": run_weekly_brief, "audit": run_monthly_audit, "monitor": run_monitor,
              "refresh": run_source_refresh}[a.once]
        fn(a.company, trigger="scheduled")
        return
    if a.list:
        sched = configure(BackgroundScheduler())
        for j in sched.get_jobs():
            print(f"{j.id:28} next: {next_run(j)}  ({j.trigger})")
        return
    sched = configure(BlockingScheduler())
    sched.add_job(write_state, "interval", minutes=1, args=[sched], id="heartbeat", replace_existing=True)
    print("Scheduler running. Jobs:")
    for j in sched.get_jobs():
        print(f"  {j.id:28} next: {next_run(j)}")
    try:
        sched.start()
    except (KeyboardInterrupt, SystemExit):
        pass


if __name__ == "__main__":
    main()
