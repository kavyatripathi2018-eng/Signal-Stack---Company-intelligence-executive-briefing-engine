# Cost statement

**Total running cost: ₹0 / $0.** Every component is open source or a genuinely free tier. No paid
APIs, paid scraping platforms or paid AI services are used.

| Component | What it is used for | Cost | Free-tier limitations |
|---|---|---|---|
| Groq API — `openai/gpt-oss-120b` (fallbacks: `gpt-oss-20b`, `qwen`) | All LLM reasoning (profile, interview, planning, scoring, analysis, brief) | Free tier | Per-minute token limit (~8K TPM on gpt-oss-120b) and daily token/request caps. The wrapper waits the time Groq asks for, falls back to other models, and caches every response in SQLite so re-runs cost no tokens. A full new-company setup uses roughly 60–120K tokens; heavy same-day testing of several companies can hit the daily cap — the app then falls back to Gemini. |
| Google Gemini API — `gemini-3.8-flash` | Fallback LLM | Free tier (Google AI Studio key) | Requests-per-minute/day caps; prompts may be used by Google to improve products on the free tier. |
| DuckDuckGo search via `ddgs` | Competitor, community and official-source discovery | Free, no key | Unofficial endpoint; occasionally rate-limits — retried with back-off, failures logged. |
| Google News RSS / Bing News RSS | News monitoring feeds | Free, public | Headlines + snippets only; per-IP throttling. Google News is tried first, but when its robots.txt disallows the search feed for our crawler the system respects that and uses the Bing News RSS alternate (this is the case in the current demo data). |
| Public websites / RSS feeds | Competitor sites, regulators, forums | Free | robots.txt and rate limits respected; blocked or login-walled sources are excluded, never bypassed. |
| Python libraries: Streamlit, SQLModel/SQLAlchemy, APScheduler, httpx, trafilatura, BeautifulSoup, feedparser, rapidfuzz, pandas, openpyxl, pypdf, markdown | App, storage, scheduling, extraction | Open source (MIT/BSD/Apache) | — |
| SQLite | Database | Open source | Single-writer; fine for this workload. |
| Hosting (optional) | Streamlit Community Cloud | Free tier | App sleeps when idle and the filesystem is ephemeral, so for continuous scheduling run the scheduler on a always-on machine (or `--once` from a free CI cron) and persist the database. |

API keys are read from `.env`, which is git-ignored.
