"""Crawler & monitoring engine.
- Visits only APPROVED, robots-allowed sources (polite_get enforces robots.txt + rate limits)
- RSS/Atom sources -> one Item per entry; web pages -> change detection (baseline, then diffs)
- Dedup: normalised URL, then fuzzy title match; duplicates are stored but flagged
- Every Item keeps its source link, publication date, discovery date and an evidence snippet
- Every run is logged in CrawlRun; failures update source health and are visible later"""
import hashlib, re
from datetime import datetime, timedelta
from urllib.parse import urlparse, parse_qs

import feedparser
import trafilatura
from bs4 import BeautifulSoup
from rapidfuzz import fuzz
from sqlmodel import select

from core import config
from core.db import session
from core.discovery import _norm
from core.http import polite_get, parallel_map
from db.models import Source, Item, CrawlRun, utcnow


class CrawlError(Exception):
    def __init__(self, msg, health="failing"):
        super().__init__(msg)
        self.health = health


def _sha(text):
    return hashlib.sha256(text.encode("utf-8", "ignore")).hexdigest()


def _clean(html):
    return BeautifulSoup(html or "", "html.parser").get_text(" ", strip=True)


def resolve_link(link):
    """Bing News RSS links are redirects; recover the real article URL."""
    p = urlparse(link)
    if p.netloc.endswith("bing.com"):
        q = parse_qs(p.query)
        if q.get("url"):
            return q["url"][0]
    return link


def _entry_date(e):
    t = e.get("published_parsed") or e.get("updated_parsed")
    if t:
        try:
            return datetime(*t[:6])
        except Exception:
            return None
    return None


def _added_text(old, new):
    split = lambda t: [x.strip() for x in re.split(r"(?<=[.!?])\s+|\n", t) if x.strip()]
    seen = set(split(old))
    return " ".join(x for x in split(new) if x not in seen)


def _load_state(s, company_id):
    cutoff = utcnow() - timedelta(days=90)
    rows = s.exec(select(Item).where(Item.company_id == company_id,
                                     Item.discovered_at >= cutoff)).all()
    feed_rows = [r for r in rows if not r.title.startswith(("[baseline]", "Page updated"))]
    return {"urls": {_norm(r.url): r.id for r in feed_rows},
            "titles": [(r.id, r.title) for r in feed_rows if r.duplicate_of is None],
            "fetched": 0}


def _add_feed_item(s, src, state, url, title, published, snippet, text):
    key = _norm(url)
    if key in state["urls"]:
        return "dup_url"
    dup_id = None
    if len(title) > 20:
        for iid, t in state["titles"]:
            if t and fuzz.token_sort_ratio(title, t) >= 90:
                dup_id = iid
                break
    item = Item(company_id=src.company_id, source_id=src.id, url=url, title=title[:300],
                published_at=published, content_hash=_sha(key), snippet=snippet[:600], text=text,
                category=src.category, duplicate_of=dup_id, analysed=bool(dup_id))
    s.add(item)
    s.flush()
    state["urls"][key] = item.id
    if not dup_id:
        state["titles"].append((item.id, title))
    return "dup_title" if dup_id else "new"


def _fetch_article(link):
    ar, _ = polite_get(link)
    if ar is not None and ar.status_code == 200:
        return (trafilatura.extract(ar.text) or "")[:config.MAX_PAGE_CHARS]
    return ""


def _crawl_feed(s, src, state, opts, stats, pre):
    r, why = pre
    if why == "robots":
        raise CrawlError("robots.txt disallows", "blocked")
    if r is None:
        raise CrawlError(f"request failed: {why[:100]}", "failing")
    src.last_http_status = r.status_code
    if r.status_code != 200:
        raise CrawlError(f"HTTP {r.status_code}", "dead" if r.status_code in (404, 410) else "failing")
    entries = feedparser.parse(r.content).entries
    if not entries:
        return "inactive"
    cutoff = utcnow() - timedelta(days=opts["max_age_days"])
    dated = []
    for e in entries:
        pub = _entry_date(e)
        if pub and pub < cutoff:
            stats["skipped_old"] += 1
            continue
        dated.append((pub, e))
    dated.sort(key=lambda x: x[0] or datetime.min, reverse=True)
    todo = []
    for pub, e in dated[:opts["max_items"]]:
        link, title = resolve_link(e.get("link", "")), _clean(e.get("title", ""))
        if not link or not title:
            continue
        if _norm(link) in state["urls"] or any(_norm(link) == _norm(t[0]) for t in todo):
            stats["dup_url"] += 1
            continue
        summary = _clean(e.get("summary") or e.get("description") or "")
        todo.append((link, title, pub, summary))
    # fetch article texts (stronger evidence) in parallel; different publishers at once,
    # same publisher still spaced by the per-host lock in polite_get
    budget = max(0, opts["max_fetch"] - state["fetched"])
    texts = parallel_map(_fetch_article, [t[0] for t in todo[:budget]])
    state["fetched"] += len(texts)
    texts += [""] * (len(todo) - len(texts))
    for (link, title, pub, summary), text in zip(todo, texts):
        snippet = summary if len(summary) > 60 else (text[:400] or summary)
        stats[_add_feed_item(s, src, state, link, title, pub, snippet, text)] += 1
    return "ok"


def _crawl_page(s, src, state, opts, stats, pre):
    r, why = pre
    if why == "robots":
        raise CrawlError("robots.txt disallows", "blocked")
    if r is None:
        raise CrawlError(f"request failed: {why[:100]}", "failing")
    src.last_http_status = r.status_code
    if r.status_code != 200:
        raise CrawlError(f"HTTP {r.status_code}", "dead" if r.status_code in (404, 410) else "failing")
    text = (trafilatura.extract(r.text) or "")[:config.MAX_PAGE_CHARS]
    if len(text) < 200:
        return "inactive"        # nothing extractable (e.g. JavaScript-only page)
    title_tag = BeautifulSoup(r.text, "html.parser").title
    title = (title_tag.get_text(strip=True) if title_tag else src.name)[:200]
    h = _sha(text)
    last = s.exec(select(Item).where(Item.source_id == src.id, Item.url == src.url)
                  .order_by(Item.discovered_at.desc())).first()
    if last is None:       # first visit: store a baseline, which is not a "development"
        s.add(Item(company_id=src.company_id, source_id=src.id, url=src.url,
                   title=f"[baseline] {title}", content_hash=h, text=text, category=src.category,
                   snippet="Baseline snapshot used to detect future changes.", analysed=True))
        stats["baselines"] += 1
    elif last.content_hash != h:
        added = _added_text(last.text, text)
        if len(added) >= opts["min_change_chars"]:
            s.add(Item(company_id=src.company_id, source_id=src.id, url=src.url,
                       title=f"Page updated: {title}", content_hash=h, text=text,
                       category=src.category, snippet=added[:500]))
            stats["new"] += 1
    return "ok"


def crawl_company(company_id, kind="manual", progress=print, max_items=15, max_age_days=90,
                  max_fetch=40, min_change_chars=120):
    opts = dict(max_items=max_items, max_age_days=max_age_days, max_fetch=max_fetch,
                min_change_chars=min_change_chars)
    stats = {"new": 0, "dup_url": 0, "dup_title": 0, "skipped_old": 0, "baselines": 0}
    with session() as s:
        run = CrawlRun(company_id=company_id, kind=kind)
        s.add(run)
        s.commit()
        s.refresh(run)
        run_id = run.id
        src_ids = [x.id for x in s.exec(select(Source).where(
            Source.company_id == company_id, Source.status == "approved",
            Source.category != "internal", Source.robots_allowed == True))]  # noqa: E712
        state = _load_state(s, company_id)
    failures, checked = [], 0
    with session() as s:
        targets = [(sid, (x.feed_url or x.url)) for sid in src_ids for x in [s.get(Source, sid)]]
    progress(f"   fetching {len(targets)} sources in parallel (per-site politeness kept)...")
    fetched = dict(zip(src_ids, parallel_map(lambda t: polite_get(t[1]), targets)))
    try:
        for sid in src_ids:
            with session() as s:
                src = s.get(Source, sid)
                before = stats["new"]
                try:
                    health = (_crawl_feed if src.feed_url else _crawl_page)(s, src, state, opts, stats,
                                                                           fetched[sid])
                    src.health, src.fail_count = health, 0
                    progress(f"   [{health:8}] +{stats['new'] - before:<3} {src.category:11} {src.name[:60]}")
                except CrawlError as e:
                    src.fail_count += 1
                    src.health = "dead" if src.fail_count >= 3 else e.health
                    failures.append(f"{src.name[:40]}: {e}")
                    progress(f"   [{src.health:8}] FAILED {src.name[:60]} ({e})")
                except Exception as e:      # never let one source stop the run
                    src.fail_count += 1
                    src.health = "dead" if src.fail_count >= 3 else "failing"
                    failures.append(f"{src.name[:40]}: {str(e)[:80]}")
                    progress(f"   [failing ] ERROR  {src.name[:60]} ({str(e)[:80]})")
                src.last_checked = utcnow()
                s.add(src)
                s.commit()
                checked += 1
        status = "success" if not failures else ("failed" if len(failures) == checked else "partial")
        error = "; ".join(failures)[:900]
    except Exception as e:
        status, error = "failed", f"crawl aborted: {str(e)[:300]}"
    with session() as s:
        run = s.get(CrawlRun, run_id)
        run.finished_at, run.status, run.error = utcnow(), status, error
        run.sources_checked, run.new_items = checked, stats["new"] + stats["dup_title"]
        s.add(run)
        s.commit()
    stats.update(run_id=run_id, status=status, sources_checked=checked, failures=len(failures))
    return stats
