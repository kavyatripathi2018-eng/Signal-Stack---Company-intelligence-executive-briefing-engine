# Signal Stack — Technical Documentation

## 1. Architecture

```
 Streamlit dashboard (app/)            APScheduler process (scheduler/)
        │                                       │
        ▼                                       ▼
 core/pipeline.py  ── job logging (JobRun), per-company locks ──────────────┐
        │                                                                     │
 research.py → interview.py → discovery.py → crawler.py → analysis.py → brief.py
                                   ▲              │            │
                         audit.py (monthly audit, context reassessment)     internal.py (uploads)
        │
 core/http.py  (robots.txt, per-domain rate limit, honest User-Agent)
 core/llm.py   (Groq free tier → Gemini free tier fallback, JSON mode, retry, SQLite cache)
        │
 SQLite via SQLModel (db/models.py) — single file signalstack.db
```

| Layer | Choice | Why |
|---|---|---|
| UI | Streamlit (10 pages) | Functional web app in pure Python; no separate frontend build |
| Storage | SQLite + SQLModel | Zero-ops, file-based, full history; additive auto-migration in `core/db.py` |
| LLM | Groq `openai/gpt-oss-120b` (free tier), Gemini Flash fallback | Free tiers; JSON mode; cached by prompt hash |
| Search | `ddgs` (DuckDuckGo metasearch) | Free, no API key |
| Monitoring feeds | Google News / Bing News RSS, site RSS/Atom, page change detection | Public, regularly updated, standards-based |
| Extraction | trafilatura, BeautifulSoup, feedparser, pypdf, pandas | Open source |
| Scheduling | APScheduler (cron + interval triggers) | In-process, time-zone aware, no external service |

Tables: `Company, ProfileItem, InterviewQA, Source, CrawlRun, Item (evidence), Signal (analysis),
Brief, ActionItem, InternalDoc, Setting, JobRun, AuditReport, LLMCache`. Evidence (`Item`) and
interpretation (`Signal`) are separate tables by design.

## 2. Company understanding & adaptive interview
- **Research** (`research.py`): fetches the homepage plus up to 5 relevant internal pages (about,
  products, pricing, customers, ...) and 4 web searches. The LLM builds a profile where each item is
  `verified` **only if** its `source_url` is one of the URLs we actually fetched; any other claimed URL
  is downgraded to `assumption` in code (guards against invented sources). Unknowns become `open_questions`.
- **Interview** (`interview.py`): one question at a time, generated from the profile, its open questions
  and unverified assumptions, and all previous answers. A coverage list (revenue, segments, problems,
  differentiation, competitors, market change, material developments, growth priorities, internal data,
  decisions) is tracked; when remaining questions = uncovered areas the model must pick an uncovered
  area. Follow-ups are allowed for vague/important answers (never two in a row). A fuzzy-match guard
  (rapidfuzz > 80) regenerates repeated questions. Skips are respected and never re-asked. Answers sync
  into the profile as `founder` items and can be edited later (Interview and Profile pages).

## 3. Source discovery & Signal Stack
`discovery.build_signal_stack()` — nothing is hard-coded to a company or industry:
1. LLM writes competitor-discovery queries from profile + interview; web search grounds them.
2. LLM plans the stack: 6–10 competitors/substitutes, customer problem phrases, community-search
   queries, subreddits, 8 market topics (regulatory/economic/technology/industry/consolidation) with
   official-source queries, internal data sources, and the news locale of the company's market.
3. **Competitors are verified**: a competitor is kept only if a live website whose domain matches its
   name is found. For each: own blog/news page (RSS auto-detected), a news-mentions feed, and a
   third-party reviews/complaints page (robots-allowed only).
4. Customer, market and official sources are created from the plan (news RSS with Google→Bing fallback,
   forums found by search, government/regulator pages).
5. **Probe** every candidate politely (robots.txt, rate limit): health, HTTP status, latest-entry date,
   sample titles. Login-walled social platforms are excluded.
6. **Score**: the LLM rates *specificity* and *credibility* and writes the *reason for inclusion*,
   constrained to describe only what the sample titles show. *Recency* is computed from feed dates.
7. **Decide** in code: approved if reachable, robots-allowed, specificity ≥ 0.45, credibility ≥ 0.5 and
   recently updated; otherwise `discovered` (awaits human approval) or `rejected` (blocked/dead).
8. Competitor profiles are written from homepage excerpts only; thin pages → "Insufficient evidence".

The Source Manager lets the founder approve/reject/remove/restore, add sources (probed and
duplicate-checked; a reason is mandatory), see per-source history, health and duplicates.

## 4. Crawling & monitoring
`crawler.crawl_company()` visits **approved, robots-allowed** sources only, through `polite_get`
(robots.txt checked per domain, ≥ 2 s between hits to the same host, honest User-Agent with contact,
no authentication bypass).
- **Concurrency**: sources, candidate probes and article pages on *different* hosts are fetched in
  parallel (8 workers); a per-host lock keeps requests to the *same* host sequential and ≥ 2 s apart, so
  parallelism never increases load on any single site. Database writes stay sequential.
- **Feeds**: one Item per entry within the age window; Bing redirect links resolved to the real article;
  up to 40 article pages fetched per run for full-text evidence.
- **Web pages**: first visit stores a *baseline* (not a development); later visits store "Page updated"
  items containing only the newly added sentences (≥ 120 chars of change).
- **Dedup**: normalised URL (tracking params stripped), then fuzzy headline match (≥ 90). Duplicates are
  stored and flagged, never double counted.
- Each run is a `CrawlRun`; failures increment `fail_count` and set health (`failing`, `dead` after 3,
  `blocked`, `inactive`). One failing source never stops the run.

## 5. AI analysis
`analysis.analyse_company()`:
1. **Event clustering** — the LLM groups headlines reporting the *same* development (validated by a
   minimum lexical overlap). One representative (richest text) is analysed; the others become
   corroborating links.
2. **Analysis** in batches of 6 against a 200-word company briefing (profile + founder priorities). For
   each development: *what happened* (evidence only), *event date*, *why it matters* (interpretation tied
   to the company and a named decision), business area, opportunity/threat/neutral, urgency 1–5,
   relevance, impact, evidence strength, materiality (material vs general news), significance (noise such
   as off-topic or evergreen content is filtered), publisher type, verbatim customer quote (dropped if it
   is not actually in the text), recommended action.
3. **Verification is decided in code, not by the model**: `verified` = official/government domain, or
   reported independently by ≥ 2 outlets (or ≥ 1 other with a credible publisher); `single_source` = one
   credible source; `unverified` = forums, blogs, low-credibility sources.

## 6. Ranking
Score (0–100) = 100 × (0.25·relevance + 0.20·impact + 0.15·urgency + 0.15·source credibility +
0.15·recency + 0.10·novelty), × 0.6 for general (non-material) news, × 0.25 for not-significant items.
- *Credibility*: official 0.95, company's own statement 0.75, established press 0.75, trade press 0.65,
  aggregator 0.6, blog 0.45, forum 0.4 (customer voice, not fact-checked).
- *Recency*: ≤7 d 1.0, ≤14 d 0.8, ≤30 d 0.6, ≤90 d 0.3, older 0.1.
- *Novelty*: fuzzy similarity to items seen in earlier crawls (first seen 1.0, near-repeat 0.15).
Every signal stores a plain-language explanation of its score. **Source reliability, evidence strength
and strategic relevance are stored as three separate fields** and shown separately in the Feed and the
brief appendix; none is presented as proof that an event happened.

## 7. Monday Morning Brief
`brief.generate_brief()` covers developments discovered since the previous brief (or a chosen window).
Sections 2–4 (Customers, Competitors, Market) are rendered **deterministically** from ranked signals,
each with *Evidence* (linked source, date, corroboration, customer language) and *Interpretation*.
The LLM writes only the synthesis (executive summary, opportunities, risks, actions with owner and
priority, watch list) and must cite signal IDs; **entries without a valid citation are dropped in code**.
The prompt forbids turning proposals into enacted facts and generic advice. Empty categories say so;
fewer than three opportunities are reported honestly. Section 5 uses analysed internal uploads (quotes
verified against the file). Section 10 is a source appendix: source, link (+ corroborating links),
publication date, discovery date, the snippet that best matches the headline, verification status and
the three separate measures. Actions are tracked (open/in progress/done); export as Markdown or
email-ready HTML.

## 8. Scheduling & automation
`scheduler/run_scheduler.py` runs APScheduler with per-company jobs built from the Settings table and
re-synced every 5 minutes:
- **weekly_brief** (cron: briefing day/time/time zone): crawl → analyse → brief → saved and downloadable.
- **monthly_audit** (cron: day of month): re-probe every source (dead URLs, robots changes), find
  duplicates, inactive sources (no entries for 120 days / nothing collected in 21 days), noisy sources
  (≥ 60 % of items not significant), mostly-duplicate sources and declining relevance (30-day average vs
  earlier); discovers new candidates (saved as `discovered`, never auto-approved); writes a source-health
  report with add/remove recommendations that the founder can apply in one click.
- **monitor** (interval) and **source_refresh** (interval) between briefs.
Every job writes a `JobRun` (success/partial/failed); APScheduler *missed* and *error* events are logged
too, and the dashboard shows failures and the scheduler heartbeat. `--once weekly|audit|monitor` runs a
job immediately (manual trigger, OS cron or CI). Briefs can also be triggered from the dashboard.

**Context change** (`audit.reassess_context`): the founder describes a change; it is stored in the
profile, every active source is re-scored against the new context, sources that no longer fit are
retired with a reason, new sources are discovered, and a report explains what changed.

## 9. Reliability & safeguards
- Polite crawling: robots.txt, rate limits, timeouts, no login-walled platforms, no bypassing protections.
- Fallbacks: Google News → Bing News feed; Groq model list → Gemini (a model whose daily quota is spent
  is skipped for an hour; when Groq asks to wait out a per-minute limit, the call goes to Gemini instead);
  reasoning effort is "low" for routine extraction/scoring and "medium" for planning and the brief; JSON-mode → plain JSON parsing;
  per-minute rate limits honoured by waiting the time the API requests.
- Anti-fabrication: verified facts must cite fetched URLs; competitors must have a live matching
  website; quotes must appear in the evidence; brief synthesis must cite signals; verification computed
  in code; noise filtered and counted.
- Isolation: one failing source or batch never aborts a run; failed analysis batches are retried next run.
- Concurrency: one job per company at a time (lock); WAL-free single-file SQLite is sufficient at this scale.
- Known limitations: free-tier LLM token limits slow large batches; news RSS returns headlines + snippets
  (full text fetched where allowed); JavaScript-only pages yield little text; Reddit RSS is often
  rate-limited/blocked for bots and is then marked unhealthy rather than worked around.
