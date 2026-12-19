"""Signal Stack dashboard.   Run:  streamlit run app/main.py"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

st.set_page_config(page_title="Signal Stack", page_icon=":material/radar:", layout="wide")

# Markdown tables (brief, audit and context-change reports) are wider than the page: let them scroll
# horizontally instead of being cut off, and keep columns readable.
st.markdown("""<style>
[data-testid="stMarkdownContainer"] table {
    display: block; max-width: 100%; overflow-x: auto; -webkit-overflow-scrolling: touch;
}
[data-testid="stMarkdownContainer"] th, [data-testid="stMarkdownContainer"] td {
    min-width: 110px; vertical-align: top;
}
/* brief source appendix (8 columns): give the evidence snippet room */
[data-testid="stMarkdownContainer"] table:has(th:nth-child(8)) td:nth-child(6) { min-width: 300px; }
/* recommended-actions table (6 columns): action and reason columns */
[data-testid="stMarkdownContainer"] table:has(th:nth-child(6)):not(:has(th:nth-child(7))) td:nth-child(2),
[data-testid="stMarkdownContainer"] table:has(th:nth-child(6)):not(:has(th:nth-child(7))) td:nth-child(3) {
    min-width: 220px;
}

/* ---- shared look (matches the Welcome page) ---- */
.block-container {padding-top: 3.8rem; max-width: 1240px;}
.ph {display: flex; gap: 1rem; align-items: flex-start; padding-bottom: 1.2rem; margin-bottom: 1.4rem;
     border-bottom: 1px solid rgba(128,128,128,.2);}
.ph-ic {flex: none; width: 48px; height: 48px; border-radius: 13px; display: grid; place-items: center;
        color: #fff; background: linear-gradient(135deg, #6366f1, #0ea5e9);
        box-shadow: 0 6px 18px rgba(99,102,241,.28);}
.ph-k {font-size: .72rem; font-weight: 700; letter-spacing: .12em; text-transform: uppercase; color: #6366f1;}
.ph h1 {font-size: 1.95rem !important; font-weight: 720 !important; letter-spacing: -.015em;
        padding: .1rem 0 .25rem 0 !important; margin: 0 !important; line-height: 1.2 !important;}
.ph p {margin: 0; opacity: .68; font-size: .97rem; line-height: 1.55; max-width: 860px;}
h2, h3 {letter-spacing: -.01em;}
[data-testid="stHeadingWithActionElements"] h3 {font-weight: 680 !important;}
.stButton button, .stDownloadButton button, .stFormSubmitButton button {border-radius: 10px; font-weight: 600;}
[data-testid="stExpander"] details {border-radius: 12px;}
[data-testid="stMetric"] {border: 1px solid rgba(128,128,128,.22); border-radius: 14px; padding: .8rem 1rem;
                          background: rgba(128,128,128,.035);}
[data-testid="stMetricValue"] {font-weight: 720; letter-spacing: -.02em;}
</style>""", unsafe_allow_html=True)


@st.cache_resource
def _embedded_scheduler():
    """Optional: run the scheduler inside the web process (e.g. single-container deployments).
    The recommended local setup runs `python -m scheduler.run_scheduler` as its own process."""
    from apscheduler.schedulers.background import BackgroundScheduler
    from scheduler.jobs import configure, write_state
    sched = configure(BackgroundScheduler())
    sched.add_job(write_state, "interval", minutes=1, args=[sched], id="heartbeat", replace_existing=True)
    sched.start()
    return sched


if os.getenv("EMBED_SCHEDULER") == "1":
    _embedded_scheduler()

V = "views/"
pages = {
    "": [st.Page(V + "home.py", title="Welcome", icon=":material/home:", default=True)],
    "Setup": [st.Page(V + "setup.py", title="Company Setup", icon=":material/add_business:"),
              st.Page(V + "profile.py", title="Intelligence Profile", icon=":material/badge:"),
              st.Page(V + "interview.py", title="AI Interview", icon=":material/forum:")],
    "Signal Stack": [st.Page(V + "stack.py", title="Signal Stack", icon=":material/stacks:"),
                     st.Page(V + "sources.py", title="Source Manager", icon=":material/folder_managed:"),
                     st.Page(V + "internal.py", title="Internal Data", icon=":material/upload_file:")],
    "Intelligence": [st.Page(V + "feed.py", title="Intelligence Feed", icon=":material/feed:"),
                     st.Page(V + "brief.py", title="Monday Brief", icon=":material/summarize:")],
    "Operations": [st.Page(V + "automation.py", title="Automation & Health", icon=":material/monitor_heart:"),
                   st.Page(V + "settings.py", title="Settings", icon=":material/settings:")],
}
st.logo(str(ROOT / "app" / "assets" / "logo.svg"), size="large")
st.sidebar.caption("Company intelligence & executive briefing engine")
st.navigation(pages).run()
