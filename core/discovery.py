"""Signal Stack builder: discovers competitors and sources dynamically from the company profile +
founder interview, verifies them on the live web (robots.txt respected), scores each source and
writes a reason for inclusion. Nothing here is hard-coded to one industry or company."""
import json, re, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from urllib.parse import quote_plus, urljoin, urlparse

import feedparser
import trafilatura
from bs4 import BeautifulSoup
from ddgs import DDGS
from sqlmodel import select, delete

from core.db import session
from core.http import polite_get, robots_allowed
from core.interview import _profile_text, _history, _fmt_history
from core.llm import chat_json
from db.models import Company, ProfileItem, Source, utcnow

# login-walled / non-crawlable social platforms are never proposed as sources
BLOCKED_DOMAINS = {"facebook.com", "instagram.com", "linkedin.com", "twitter.com", "x.com",
                   "tiktok.com", "pinterest.com", "youtube.com", "youtu.be"}
FEED_TYPES = ("application/rss+xml", "application/atom+xml")
CATEGORIES = ["customers", "competitors", "market", "internal"]

PROBE_WORKERS = 8      # different sites in parallel; same site is still sequential (core/http.py)
SEARCH_WORKERS = 2     # keep web-search concurrency low to avoid search rate limits

# ----------------------------------------------------------------------------- prompts
Q_SYSTEM = ("Produce 3 web search queries that would discover the competitors AND substitutes of "
            "this company, based on its business and the founder interview. "
            'Return JSON {"queries": [str, str, str]}')

PLAN_SYSTEM = """You design a company-specific intelligence monitoring stack. Use ONLY the company
profile, founder interview and web search results provided. No fixed template: every item must follow
from THIS company's business and the founder's stated priorities.
Return JSON:
{
 "news_locale": {"hl": "en-IN", "gl": "IN", "ceid": "IN:en"},   // Google News locale of the company's main market
 "competitors": [6-10 x {"name": str, "type": "direct"|"substitute",
     "website": "https://..." ONLY if it appears in the search results or you are certain, else "",
     "why_relevant": str}],
 "customer": {"problem_phrases": [5 short KEYWORD queries (3-6 words, no years, no full
                 questions) describing the customers' problems, usable in a news search],
              "community_queries": [3-4 web search queries to find forums, Q&A or review sites where
                 customers discuss these problems],
              "subreddits": [0-3 relevant subreddit names, no 'r/']},
 "market": [8 x {"topic": str, "kind": "regulatory"|"economic"|"technology"|"industry"|"consolidation",
                 "news_query": short search query,
                 "official_source_query": query to find the official regulator / government / standards
                    body page for this topic, or "",
                 "why": str}],
 "internal": [4-5 x {"name": str, "description": str, "file_types": [str], "why": str}]
}
Include substitutes (non-obvious alternatives, e.g. DIY or AI tools) when the research or founder
indicates them. Never include the company itself as a competitor. Never put years in queries (the monitor always fetches the latest items)."""

SCORE_SYSTEM = """You judge whether a candidate monitoring source deserves a place in a company's
intelligence stack. For EACH candidate return:
- specificity 0-1: how directly it covers this company's real problem space (generic news = low)
- credibility 0-1: reliability for its type (official/regulator/primary > reputable press >
  company blog > forum/anonymous)
- reason: one or two sentences explaining why it should be monitored for THIS company, tied to the
  profile / founder priorities and what the sample titles actually show. If it is weak, say so. Describe ONLY what the URL and sample_titles actually show; never claim a page contains discussions, reviews or news unless the titles show it.
- For category "competitors", specificity means how well the source tracks THAT competitor's own moves
  (launches, pricing, partnerships, hiring, expansion, reviews). A verified competitor's own news feed,
  newsroom or blog is specific (0.6-0.9) even when individual posts are marketing; say why it matters.
Return JSON {"scores": [{"id": int, "specificity": float, "credibility": float, "reason": str}]}"""

PROFILE_SYSTEM = """Write factual competitor profiles from the homepage excerpts ONLY. For each
competitor give: offering, positioning, pricing_signals (only if stated, else "Not stated on
homepage"), strengths_observed, and why_it_matters_to_company (INTERPRETATION relating this
competitor to the company's profile and founder priorities). Never invent facts, numbers or customers, and do not use outside knowledge. If a homepage_excerpt is under 300 characters, return "Insufficient evidence" for EVERY field, including why_it_matters_to_company.
Return JSON {"profiles": [{"name","offering","positioning","pricing_signals","strengths_observed",
"why_it_matters_to_company"}]}"""


# ----------------------------------------------------------------------------- helpers
SEARCH_ENGINES = {"bing.com", "google.com", "duckduckgo.com", "mojeek.com", "yahoo.com", "baidu.com"}


BRIEF_SYSTEM = """Condense the company context into a 200-word analyst briefing: what the company sells,
to whom, where, its main competitors/substitutes, the founder's stated priorities, and the decisions the
founder wants help with. Only use the given material. Return JSON {"briefing": str}"""


def company_briefing(company_id):
    """Short (~300 token) company briefing, cached by the LLM cache until the profile changes.
    Used instead of the full profile+interview in repeated calls to save free-tier tokens."""
    ctx = _context(company_id)
    with session() as s:
        name = s.get(Company, company_id).name
    res = chat_json(BRIEF_SYSTEM, ctx[:9000], temperature=0.1)
    return f"Company: {name}\n{res.get('briefing', '')}"


def _search(q, n=5):
    err = ""
    for attempt in range(3):
        try:
            with DDGS() as d:
                res = d.text(q, max_results=n) or []
            time.sleep(1)
            if not res and attempt == 0:      # empty result under load: retry once
                time.sleep(3)
                continue
            out = []
            for r in res:
                u = r.get("href", "")
                dom = urlparse(u).netloc.lower().removeprefix("www.")
                if not u or any(dom.endswith(e) for e in SEARCH_ENGINES) or "/aclick" in u:
                    continue   # never treat search engines or ad redirects as sources
                out.append({"title": r.get("title", ""), "url": u, "snippet": r.get("body", "")})
            return out
        except Exception as e:
            err = str(e)[:80]
            time.sleep(2 * (attempt + 1))
    print(f"[search] failed for '{q}': {err}")
    return []


def _norm(url):
    p = urlparse(url.strip())
    q = "&".join(sorted(x for x in p.query.split("&") if x and not x.startswith("utm_")))
    return f"{p.netloc.lower().removeprefix('www.')}{p.path.rstrip('/')}" + (f"?{q}" if q else "")


def _dom(url):
    return urlparse(url).netloc.lower().removeprefix("www.")


def _context(company_id):
    with session() as s:
        profile = _profile_text(s, company_id)
        qas = [q for q in _history(s, company_id) if q.answer or q.skipped]
        history = _fmt_history(qas)
    return profile[:4000] + "\n\nFOUNDER INTERVIEW:\n" + history[:8000]


def _news_urls(query, loc):
    q = quote_plus(re.sub(r"\s+", " ", re.sub(r"\b20\d\d\b", "", query)).strip())
    google = (f"https://news.google.com/rss/search?q={q}&hl={loc['hl']}&gl={loc['gl']}"
              f"&ceid={loc['ceid']}")
    bing = f"https://www.bing.com/news/search?q={q}&format=rss"
    return google, bing


def _cand(category, entity, name, url, feed_url="", alt_feed="", note=""):
    return {"category": category, "entity": entity, "name": name, "url": url, "feed_url": feed_url,
            "alt_feed": alt_feed, "planner_note": note}


def find_feed(page_url, html):
    soup = BeautifulSoup(html, "html.parser")
    for l in soup.find_all("link", href=True):
        rel = [x.lower() for x in (l.get("rel") or [])]
        if "alternate" in rel and (l.get("type") or "").lower() in FEED_TYPES:
            return urljoin(page_url, l["href"])
    return ""


def find_news_page(page_url, html):
    soup = BeautifulSoup(html, "html.parser")
    host = _dom(page_url)
    for a in soup.find_all("a", href=True):
        u = urljoin(page_url, a["href"]).split("#")[0]
        if _dom(u) == host and re.search(r"/(blog|news|press|newsroom|updates|announcements)/?$", urlparse(u).path, re.I):
            return u
    return ""


def _parse_feed(content):
    entries = feedparser.parse(content).entries[:20]
    dates = []
    for e in entries:
        t = e.get("published_parsed") or e.get("updated_parsed")
        if t:
            try:
                dates.append(datetime(*t[:6]))
            except Exception:
                pass
    return entries, (max(dates) if dates else None)


def _from_entries(c, entries, latest):
    c.update(reachable=True, health="ok", latest=latest,
             samples=[e.get("title", "")[:120] for e in entries[:3]],
             days=(utcnow() - latest).days if latest else None)


def probe(c):
    """Politely fetch a candidate and record health + evidence of recency. Never bypasses robots.txt."""
    c.update(reachable=False, robots_ok=True, http_status=None, latest=None, samples=[],
             health="unknown", days=None)
    urls = [c.get("feed_url") or c["url"]] + ([c["alt_feed"]] if c.get("alt_feed") else [])
    r, why, first_fail = None, "", ""
    for i, u in enumerate(urls):
        r, why = polite_get(u)
        if i == 0 and not (r is not None and r.status_code == 200):
            first_fail = ("robots.txt" if why == "robots"
                          else f"HTTP {r.status_code}" if r is not None else why[:60])
        if r is not None and r.status_code == 200:
            if i > 0:
                c["feed_url"] = u
                c["note"] = f"primary feed unavailable ({first_fail}); using alternate provider"
            break
    if why == "robots":
        c.update(robots_ok=False, health="blocked")
        return
    if r is None:
        c.update(health="dead", error=why)
        return
    c["http_status"] = r.status_code
    if r.status_code != 200:
        c["health"] = "dead" if r.status_code in (404, 410) else "failing"
        return
    if c.get("feed_url"):
        entries, latest = _parse_feed(r.content)
        if not entries:
            c.update(reachable=True, health="inactive")
            return
        _from_entries(c, entries, latest)
        return
    # plain web page: upgrade to its feed if it advertises one
    fu = find_feed(str(r.url), r.text)
    if fu:
        fr, _ = polite_get(fu)
        if fr is not None and fr.status_code == 200:
            entries, latest = _parse_feed(fr.content)
            if entries:
                c["feed_url"] = fu
                c["name"] = f"{c['name'].split(':')[0]}: {_dom(fu)} (feed)"
                _from_entries(c, entries, latest)
                return
    title = BeautifulSoup(r.text, "html.parser").title
    c.update(reachable=True, health="ok",
             samples=[(title.get_text(strip=True) if title else "")[:120]])


def _recency(c):
    d = c.get("days")
    if d is None:
        return 0.3
    return 1.0 if d <= 7 else 0.8 if d <= 30 else 0.5 if d <= 90 else 0.2 if d <= 365 else 0.05


def _name_token(name):
    name = re.sub(r"\(.*?\)", "", name).strip()
    return re.sub(r"[^a-z0-9]", "", name.lower().split()[0]) if name else ""


def _label(url):
    return re.sub(r"[^a-z0-9]", "", _dom(url).split(".")[0])


def _live(url, name=None):
    """(home_url, html) if the URL answers 200 (and, for guessed domains, mentions the name)."""
    r, why = polite_get(url)
    if r is None or r.status_code != 200:
        return None, None
    if name and name.lower() not in r.text.lower():
        return None, None
    p = urlparse(str(r.url))
    return f"{p.scheme}://{p.netloc}/", r.text


def _verify_competitor(c):
    """Confirm the competitor has a live OWN website (domain must match its name).
    Order: planner-supplied site -> web search -> obvious domains (accepted only if the page
    mentions the name). Returns (home_url, html) or (None, None)."""
    name = re.sub(r"\(.*?\)", "", c.get("name", "")).strip()
    token = _name_token(name)
    tried = []
    site = (c.get("website") or "").strip()
    if site and token and token in _label(site) and not any(_dom(site).endswith(e) for e in SEARCH_ENGINES):
        tried.append(site)
        home, html = _live(site)
        if home:
            return home, html
    for res in _search(f"{name} official website", 6):
        lab = _label(res["url"])
        if len(token) >= 3 and token in lab and not any(_dom(res["url"]).endswith(b) for b in BLOCKED_DOMAINS):
            p = urlparse(res["url"])
            u = f"{p.scheme}://{p.netloc}/"
            tried.append(u)
            home, html = _live(u)
            if home:
                return home, html
            break
    slug = re.sub(r"[^a-z0-9]", "", name.lower())
    if len(slug) >= 4:
        for tld in (".com", ".in", ".co", ".io"):
            u = f"https://{slug}{tld}/"
            tried.append(u)
            home, html = _live(u, name=name)
            if home:
                return home, html
    print(f"   [verify] {name}: no matching live website (tried: {tried or 'nothing found'})")
    return None, None


def _score(cands, ctx, progress):
    for i in range(0, len(cands), 14):
        chunk = cands[i:i + 14]
        payload = [{"id": c["id"], "category": c["category"], "entity": c.get("entity", ""),
                    "name": c["name"], "url": c.get("feed_url") or c["url"],
                    "reachable": c.get("reachable"), "days_since_latest_item": c.get("days"),
                    "sample_titles": c.get("samples", []), "planner_note": c.get("planner_note", "")}
                   for c in chunk]
        progress(f"   scoring sources {i + 1}-{i + len(chunk)}")
        res = chat_json(SCORE_SYSTEM, f"COMPANY BRIEFING:\n{ctx[:3000]}\n\nCANDIDATES:\n"
                        f"{json.dumps(payload)}", temperature=0.2)
        by_id = {x.get("id"): x for x in res.get("scores", [])}
        for c in chunk:
            x = by_id.get(c["id"], {})
            c["specificity"] = float(x.get("specificity", 0.4))
            c["credibility"] = float(x.get("credibility", 0.4))
            c["reason"] = x.get("reason") or c.get("planner_note") or "No reason generated."


def _decide(c):
    """approved | discovered (needs human approval) | rejected (not crawlable)."""
    if c.get("internal"):
        return "approved"
    if c["health"] in ("blocked", "dead"):
        return "rejected"
    min_spec = 0.35 if c["category"] == "competitors" else 0.45   # competitor sites are inherently on-topic
    if (c["reachable"] and c["robots_ok"] and c["specificity"] >= min_spec
            and c["credibility"] >= 0.5 and _recency(c) >= 0.2):
        return "approved"
    return "discovered"


def _save(company_id, cands, auto_approve=True):
    stats = {"approved": 0, "discovered": 0, "rejected": 0, "duplicates": 0, "new_ids": []}
    with session() as s:
        existing = {_norm(x.feed_url or x.url) for x in
                    s.exec(select(Source).where(Source.company_id == company_id))}
        for c in cands:
            key = _norm(c.get("feed_url") or c["url"])
            if key in existing:
                stats["duplicates"] += 1
                continue
            existing.add(key)
            status = _decide(c)
            if not auto_approve and c.get("internal"):
                continue
            if not auto_approve and status == "approved":
                status = "discovered"      # audit / reassessment mode: recommend, human approves
            reason = c["reason"]
            if status == "rejected":
                why = "robots.txt disallows access" if c["health"] == "blocked" else "URL unreachable"
                reason = f"[Auto-rejected: {why}] {reason}"
            elif c.get("note"):
                reason = f"{reason} ({c['note']})"
            src = Source(company_id=company_id, category=c["category"], name=c["name"][:200],
                         url=c["url"], feed_url=c.get("feed_url", ""), entity=c.get("entity", "")[:120],
                         reason=reason, specificity=c["specificity"], recency=_recency(c),
                         credibility=c["credibility"], status=status, health=c["health"],
                         last_checked=utcnow(), last_http_status=c.get("http_status"),
                         robots_allowed=c["robots_ok"])
            s.add(src)
            s.flush()
            stats["new_ids"].append(src.id)
            stats[status] += 1
        s.commit()
    return stats


# ----------------------------------------------------------------------------- main entry point
def build_signal_stack(company_id, progress=print, rebuild=False, auto_approve=True,
                       profile_competitors=True):
    """auto_approve=False is used by the monthly audit and context reassessment: new candidates are
    saved as 'discovered' recommendations for the founder to approve."""
    ctx = _context(company_id)

    progress("1/7 Planning competitor discovery searches...")
    queries = (chat_json(Q_SYSTEM, ctx, temperature=0.3).get("queries") or [])[:3]

    progress("2/7 Searching the web for competitors and substitutes...")
    grounding = []
    for q in queries:
        grounding += _search(q, 5)
    ground_txt = "\n".join(f"- {r['title'][:90]} | {r['url']} | {r['snippet'][:150]}" for r in grounding)

    progress("3/7 Designing the Signal Stack (LLM)...")
    plan = chat_json(PLAN_SYSTEM, f"{ctx}\n\nWEB SEARCH RESULTS:\n{ground_txt}", temperature=0.3,
                     effort="medium")
    loc = {"hl": "en-US", "gl": "US", "ceid": "US:en", **(plan.get("news_locale") or {})}

    cands, comps = [], []
    progress("4/7 Verifying competitors on the live web and finding their sources (in parallel)...")

    def competitor(c):
        name = c.get("name", "").strip()
        if not name:
            return None, [], ""
        home, html = _verify_competitor(c)
        if not home:
            return None, [], f"   skipped (website could not be verified): {name}"
        note = c.get("why_relevant", "")
        feed = find_feed(home, html)
        news_page = "" if feed else find_news_page(home, html)
        out = [_cand("competitors", name, f"{name} - website/blog", news_page or home, feed, note=note)]
        g, b = _news_urls(f'"{name}"', loc)
        out.append(_cand("competitors", name, f"{name} - news mentions", g, g, b, note=note))
        tok = _name_token(name)
        for res in _search(f"{name} reviews complaints", 6):
            d = _dom(res["url"])
            mentions = tok in re.sub(r"[^a-z0-9]", "", (res["title"] + res["url"]).lower())
            if (d and mentions and tok not in _label(res["url"])      # third-party page about it
                    and not any(d.endswith(x) for x in BLOCKED_DOMAINS)
                    and robots_allowed(res["url"])):                  # skip sites that forbid crawling
                out.append(_cand("competitors", name, f"{name} - reviews/complaints", res["url"], note=note))
                break
        entry = {**c, "home": home, "text": (trafilatura.extract(html) or "")[:1500]}
        return entry, out, f"   verified: {name} ({home})"

    with ThreadPoolExecutor(max_workers=SEARCH_WORKERS) as ex:
        for entry, out, msg in ex.map(competitor, (plan.get("competitors") or [])[:10]):
            if msg:
                progress(msg)
            if entry:
                comps.append(entry)
                cands += out
    if len(comps) < 5:
        progress(f"   WARNING: only {len(comps)} competitors verified (target 5-10)")

    cust = plan.get("customer") or {}
    for ph in (cust.get("problem_phrases") or [])[:5]:
        g, b = _news_urls(ph, loc)
        cands.append(_cand("customers", ph, f"News & discussion: {ph}", g, g, b,
                           note="Customer problem phrase from the interview/profile"))
    comp_domains = {_dom(c["home"]) for c in comps}

    progress("   searching customer communities and official market sources (in parallel)...")
    community_qs = (cust.get("community_queries") or [])[:4]
    markets = (plan.get("market") or [])[:9]
    official_qs = [m.get("official_source_query") or "" for m in markets]
    with ThreadPoolExecutor(max_workers=SEARCH_WORKERS) as ex:
        community_res = list(ex.map(lambda q: _search(q, 5), community_qs))
        official_res = list(ex.map(lambda q: _search(q, 3)[:1] if q else [], official_qs))

    per_domain = {}
    for q, results in zip(community_qs, community_res):
        for res in results:
            d = _dom(res["url"])
            if (not d or any(d.endswith(b) for b in BLOCKED_DOMAINS) or d in comp_domains
                    or per_domain.get(d, 0) >= 2):
                continue
            per_domain[d] = per_domain.get(d, 0) + 1
            cands.append(_cand("customers", d, f"Community/reviews: {res['title'][:60]}", res["url"],
                               note=f"Found via search: {q}"))
    for sub in (cust.get("subreddits") or [])[:3]:
        sub = str(sub).replace("r/", "").strip("/ ")
        if sub:
            u = f"https://www.reddit.com/r/{sub}/.rss"
            cands.append(_cand("customers", f"r/{sub}", f"Reddit r/{sub}", u, u,
                               note="Subreddit suggested by the planner"))

    for m, results in zip(markets, official_res):
        topic, kind = m.get("topic", ""), m.get("kind", "market")
        if m.get("news_query"):
            g, b = _news_urls(m["news_query"], loc)
            cands.append(_cand("market", topic, f"{kind.title()} news: {topic}", g, g, b,
                               note=m.get("why", "")))
        for res in results:
            cands.append(_cand("market", topic, f"Official: {res['title'][:60]}", res["url"],
                               note=m.get("why", "")))

    for it in (plan.get("internal") or [])[:5]:
        slug = re.sub(r"[^a-z0-9]+", "-", it.get("name", "internal").lower()).strip("-")
        cands.append({**_cand("internal", "", it.get("name", "Internal source"), f"upload://{slug}",
                              note=f"{it.get('description', '')} Types: {it.get('file_types')}. {it.get('why', '')}"),
                      "internal": True, "reachable": True, "robots_ok": True, "health": "unknown",
                      "samples": [], "days": None, "http_status": None})

    uniq, seen = [], set()
    for c in cands:
        k = _norm(c.get("feed_url") or c["url"])
        if k not in seen:
            seen.add(k)
            uniq.append(c)
    for i, c in enumerate(uniq, 1):
        c["id"] = i

    progress(f"5/7 Probing {len(uniq)} candidate sources in parallel (robots.txt + per-site rate "
             f"limits respected)...")
    external = [c for c in uniq if not c.get("internal")]
    with ThreadPoolExecutor(max_workers=PROBE_WORKERS) as ex:
        for c in ex.map(lambda c: (probe(c), c)[1], external):
            progress(f"   [{c['health']:8}] {c['category']:11} {c['name'][:60]}")

    progress("6/7 Scoring sources and writing reasons for inclusion...")
    _score(uniq, company_briefing(company_id), progress)

    progress("7/7 Profiling competitors and saving the stack...")
    if comps and profile_competitors:
        payload = [{"name": c["name"], "type": c.get("type"), "why_relevant": c.get("why_relevant"),
                    "homepage": c["home"], "homepage_excerpt": c["text"]} for c in comps]
        prof = chat_json(PROFILE_SYSTEM, f"COMPANY BRIEFING:\n{company_briefing(company_id)}\n\nCOMPETITORS:\n"
                         f"{json.dumps(payload)}", temperature=0.2)
        by_name = {p.get("name", "").lower(): p for p in prof.get("profiles", [])}
        with session() as s:
            s.exec(delete(ProfileItem).where(ProfileItem.company_id == company_id,
                                             ProfileItem.section == "competitor_profile"))
            for c in comps:
                p = by_name.get(c["name"].lower(), {})
                thin = len(c["text"]) < 300
                if thin:
                    p = {k: "Insufficient evidence (homepage content could not be extracted)"
                         for k in ("offering", "positioning", "pricing_signals",
                                   "strengths_observed", "why_it_matters_to_company")}
                value = (f"Offering: {p.get('offering', 'n/a')} | Positioning: {p.get('positioning', 'n/a')} | "
                         f"Pricing: {p.get('pricing_signals', 'n/a')} | Strengths: {p.get('strengths_observed', 'n/a')} | "
                         f"[Interpretation] Why it matters: {p.get('why_it_matters_to_company', 'n/a')}")
                s.add(ProfileItem(company_id=company_id, section="competitor_profile",
                                  label=f"{c['name']} ({c.get('type', 'competitor')})", value=value,
                                  status="assumption" if thin else "verified", source_url=c["home"]))
            s.commit()

    if rebuild:
        with session() as s:
            s.exec(delete(Source).where(Source.company_id == company_id))
            s.commit()
    stats = _save(company_id, uniq, auto_approve=auto_approve)
    stats["candidates"] = len(uniq)
    stats["competitors_verified"] = [c["name"] for c in comps]
    progress("Done.")
    return stats