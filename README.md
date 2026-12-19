# 📡 Signal Stack — Company Intelligence & Executive Briefing Engine

Enter a company name and website → the system researches the business, runs an adaptive 10-question
founder interview, discovers and justifies a Signal Stack (Customers, Competitors, Market, Internal),
crawls those sources politely, analyses and ranks what matters, and writes an evidence-linked
**Monday Morning Intelligence Brief** — weekly on a schedule, or on demand.

Nothing is hard-coded per company: competitors, sources, questions and briefs are generated from the
company's own research and interview, and every reported development links to its source.

## 📦 Submission at a glance

| Deliverable | Link |
|---|---|
| Live app | https://signal-stack---company-intelligence-executive-briefing-engine.streamlit.app/ (free hosting: if it is asleep, click “Yes, get this app back up” and wait ~30 s) |
| Demo video |https://youtu.be/aqrJnxR0YeE |
| Sample report: MeetUniversity Monday Brief | [Markdown](reports/meetuniversity_monday_brief.md) · [Email-ready HTML](reports/meetuniversity_monday_brief.html) |
| Sample report: MeetUniversity monthly source-health audit | [reports/meetuniversity_monthly_audit.md](reports/meetuniversity_monthly_audit.md) |
| Technical document (≤ 5 pages) | [docs/TECHNICAL.md](docs/TECHNICAL.md) |
| Cost statement (free tools only) | [docs/COST.md](docs/COST.md) |
| Test evidence (generated from the database) | [docs/TEST_EVIDENCE.md](docs/TEST_EVIDENCE.md) |
| Setup instructions | [Setup](#setup-windows--macos--linux-python-311) · [Deploy](#deploy-streamlit-community-cloud-free) |
| Demonstrated companies | MeetUniversity (mandatory) and Zerodha. See the [scope note](#demonstrated-companies-and-scope-note) |

## Features → where to find them

| Requirement | Implementation |
|---|---|
| Company setup & initial research (verified vs assumption) | `core/research.py` · page *Company Setup*, *Intelligence Profile* |
| Adaptive 10-question interview (one at a time, follow-ups, skip, edit later) | `core/interview.py` · page *AI Interview* |
| Signal Stack with a reason per source; 5–10 verified competitors + profiles | `core/discovery.py` · page *Signal Stack* |
| Source manager (add/remove/approve, health, history, duplicates) | page *Source Manager* |
| Internal intelligence (CSV, Excel, PDF, text uploads) | `core/internal.py` · page *Internal Data* |
| Crawler: robots.txt, rate limits, change detection, dedup, history | `core/http.py`, `core/crawler.py` |
| Analysis: evidence vs interpretation, verification, materiality | `core/analysis.py` · page *Intelligence Feed* (filters) |
| Ranking with explanation and separate reliability/evidence/relevance | `core/analysis.py` |
| Monday Brief (10 sections, appendix, actions, history, MD/HTML export) | `core/brief.py` · page *Monday Brief* |
| Weekly brief + monthly source-health audit scheduler, failure log | `scheduler/`, `core/pipeline.py`, `core/audit.py` · page *Automation & Health* |
| Context change → reassess sources and explain | `core/audit.py::reassess_context` · page *Intelligence Profile* |
| Settings (briefing time, time zone, frequencies, audit day) | page *Settings* |

Docs: [Technical documentation](docs/TECHNICAL.md) · [Cost statement](docs/COST.md) ·
[Test evidence](docs/TEST_EVIDENCE.md) · Sample reports in [`reports/`](reports/).

## Setup (Windows / macOS / Linux, Python 3.11+)

```bash
git clone <repo-url> && cd <repo>
python -m venv myenv
# Windows: myenv\Scripts\activate      macOS/Linux: source myenv/bin/activate
pip install -r requirements.txt
```

Create `.env` in the project root (free keys: https://console.groq.com/keys and
https://aistudio.google.com/apikey — Gemini is an optional fallback):

```
GROQ_API_KEY=your_groq_key
GROQ_MODEL=openai/gpt-oss-120b
GEMINI_API_KEY=optional_gemini_key
GEMINI_MODEL=gemini-3.8-flash
CONTACT_EMAIL=you@example.com      # sent in the crawler's User-Agent, as polite crawlers should
```

## Run

```bash
streamlit run app/main.py                 # dashboard at http://localhost:8501
python -m scheduler.run_scheduler         # in a second terminal: weekly briefs, monthly audits, monitoring
```

Alternatively set `EMBED_SCHEDULER=1` to run the scheduler inside the Streamlit process (single
container). One-off jobs (manual trigger, OS cron or CI):

```bash
python -m scheduler.run_scheduler --list
python -m scheduler.run_scheduler --once weekly  --company 1
python -m scheduler.run_scheduler --once audit   --company 1
python -m scheduler.run_scheduler --once monitor --company 1
```

## Reproduce the demonstration

1. The app opens on a **Welcome** page (project intro, how it works, live counts). Click **Get started**, or open
   **Company Setup** → `MeetUniversity`, `https://www.meetuniversity.com` → *Research company*.
2. **Intelligence Profile** → review verified facts (with links) vs assumptions; edit if needed.
3. **AI Interview** → answer the 10 generated questions (skip confidential ones).
4. **Signal Stack** → *Build Signal Stack* (~5 min): competitors verified live, sources probed, scored
   and justified. Approve extra candidates in **Source Manager**.
5. **Intelligence Feed** → *Crawl sources & analyse now*.
6. **Monday Brief** → *Brief from data already collected* (or *Run full weekly brief now*). Download
   Markdown / email-ready HTML; track actions.
7. **Automation & Health** → run the monthly audit; see job history and failures.
8. Repeat for two companies from other industries; on one, use **Intelligence Profile → Change the
   business context** and review the context-change report.
9. `python scripts/export_evidence.py` → refreshes `reports/` and `docs/TEST_EVIDENCE.md`.

### Demonstrated companies and scope note

| Company | Industry | Status |
|---|---|---|
| MeetUniversity (mandatory) | Study-abroad counselling / edtech | Full pipeline: profile, interview, Signal Stack, crawl, analysis, briefs, monthly audit |
| Zerodha | Fintech / stockbroking | Full pipeline: profile, interview, Signal Stack (6 verified competitors), crawl, analysis, brief |

The assignment asks for two companies besides MeetUniversity. This submission demonstrates **one**
(Zerodha). A third company was not completed because the free-tier LLM quotas (Groq daily token
limits, Gemini daily quota) were exhausted during testing. The system itself is company-agnostic, and
any further company follows the same steps 1–7 above with no code changes.

## Deploy (Streamlit Community Cloud, free)

1. Sign in at https://share.streamlit.io with GitHub → **Create app** → *Deploy a public app from GitHub*.
2. Repository: this repo · Branch: `main` · Main file path: `app/main.py`.
3. **Advanced settings** → Python 3.12 → **Secrets** (TOML):
   ```toml
   GROQ_API_KEY = "your-groq-key"
   GEMINI_API_KEY = "your-gemini-key"
   GROQ_MODEL = "openai/gpt-oss-120b"
   GEMINI_MODEL = "gemini-3.8-flash"
   CONTACT_EMAIL = "you@example.com"   # shown in the crawler's User-Agent
   EMBED_SCHEDULER = "1"               # run the weekly/monthly scheduler inside the web app
   ```
4. Deploy. The bundled `signalstack.db` holds the demonstration data, so the dashboard opens populated.
   Cloud storage is temporary: data added on the live app resets when the app restarts.

## Project layout

```
app/            Streamlit dashboard (main.py + views/)
core/           research, interview, discovery, crawler, analysis, brief, internal, audit, pipeline, llm, http
db/models.py    database schema (SQLModel → SQLite, auto-created + additive migration)
scheduler/      APScheduler jobs and runner
scripts/        CLI helpers (test_*.py step-by-step runs, export_evidence.py)
docs/           technical documentation, cost statement, test evidence
reports/        exported sample Monday Briefs and audit reports
```

## Responsible crawling

Only approved sources are visited; robots.txt is checked for every URL; ≥ 2 s between requests to the
same host; an honest User-Agent with a contact address; no logins, paywall or bot-protection bypass;
login-walled social networks are excluded.
