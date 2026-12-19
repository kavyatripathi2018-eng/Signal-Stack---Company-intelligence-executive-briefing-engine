"""Intelligence Analysis & Ranking engine.

Pipeline for every new (unanalysed) Item:
1. Event clustering  - items from different outlets reporting the SAME development are grouped;
                       one representative is analysed, the others become corroboration.
2. LLM analysis      - what happened (evidence only), why it matters (interpretation), business area,
                       opportunity/threat, urgency, relevance, impact, evidence strength, materiality.
3. Verification      - decided in CODE from source type + independent corroboration,
                       never from an LLM "confidence" number.
4. Ranking           - transparent weighted score over relevance, impact, urgency, source credibility,
                       recency and novelty, with a human-readable explanation.
Source reliability, evidence strength and strategic relevance are stored as separate measures."""
import json, re
from datetime import timedelta
from urllib.parse import urlparse

from rapidfuzz import fuzz
from sqlmodel import select

from core.db import session
from core.discovery import _context, company_briefing  # noqa: F401 (re-exported)
from core.llm import chat_json
from db.models import Company, Item, Signal, Source, utcnow

BATCH = 8
BUSINESS_AREAS = ["product", "pricing", "sales & marketing", "customer experience", "partnerships",
                  "operations", "regulatory & compliance", "strategy & market entry", "talent", "finance"]

# ranking weights (documented in docs/TECHNICAL.md)
WEIGHTS = {"relevance": 0.25, "impact": 0.20, "urgency": 0.15, "credibility": 0.15,
           "recency": 0.15, "novelty": 0.10}

OFFICIAL_RE = re.compile(r"(\.gov(\.[a-z]{2})?$|\.gov\.[a-z]{2}$|\.gc\.ca$|^canada\.ca$|\.europa\.eu$|"
                         r"\.nic\.in$|\.gouv\.[a-z]{2}$|\.govt\.[a-z]{2}$|\.int$|\.mil$)")
COMMUNITY_RE = re.compile(r"reddit|quora|forum|community|discuss|stackexchange|trustpilot|"
                          r"glassdoor|mouthshut|ambitionbox|g2\.com|capterra", re.I)
PUBLISHER_CRED = {"official": 0.95, "primary_company": 0.75, "established_press": 0.75,
                  "trade_press": 0.65, "aggregator": 0.6, "blog": 0.45, "forum": 0.4, "unknown": 0.45}

CLUSTER_SYSTEM = """You receive news/item titles with ids. Group items that report the SAME specific
development (same event, same announcement, same rule change). Different events on a similar theme are
NOT the same. Return JSON {"groups": [[id, id, ...], ...]} listing only groups with 2+ items."""

ANALYSE_SYSTEM = f"""You are a strategic intelligence analyst for the company described below. For each
collected item, judge what it means for THIS company. Rules:
- what_happened: 1-2 factual sentences using ONLY the item's title/snippet/text. No speculation, no
  outside knowledge. If the text is thin, say only what the headline states.
- significant=false when the item is not a real development for this company: evergreen guides,
  listicles, adverts, generic tips, off-topic news (e.g. sports), navigation pages, or a different
  country/market the company does not serve.
- materiality: "material" if it could change one of the founder's decisions; otherwise "general".
- event_date: YYYY-MM-DD if stated or given as published date, else "".
- why_it_matters: YOUR INTERPRETATION in 1-2 sentences, tied to the company's specific business,
  customers or founder priorities. Name the decision it affects. No generic statements.
- business_area: one of {BUSINESS_AREAS}
- impact_type: "opportunity" | "threat" | "neutral"
- urgency: 1-5 (5 = act this week, 1 = background)
- relevance 0-1: how directly it concerns this company's market/customers/competitors
- impact 0-1: size of business effect IF the development is true
- evidence_strength 0-1: concreteness of the evidence in the text (named facts, figures, dates, official
  statement = high; headline only, opinion, rumour = low)
- publisher_type: "official" | "primary_company" | "established_press" | "trade_press" | "aggregator" |
  "blog" | "forum" | "unknown"
- entity: main competitor / regulator / organisation / topic
- customer_quote: for customer items, a VERBATIM phrase (copied exactly) from the text that expresses a
  customer problem, need or sentiment; else ""
- recommended_action: one concrete action specific to this company, or "" when nothing to do
Return JSON {{"results": [{{"id": int, "significant": bool, "materiality": str, "what_happened": str,
"event_date": str, "why_it_matters": str, "business_area": str, "impact_type": str, "urgency": int,
"relevance": float, "impact": float, "evidence_strength": float, "publisher_type": str, "entity": str,
"customer_quote": str, "recommended_action": str}}]}}"""


def _dom(url):
    return urlparse(url).netloc.lower().removeprefix("www.")


def _f(x, default=0.0):
    try:
        return max(0.0, min(1.0, float(x)))
    except (TypeError, ValueError):
        return default


def _cluster(items):
    """Return {rep_item_id: [member items]} grouping items about the same event."""
    by_id = {i.id: i for i in items}
    groups = []
    if len(items) > 1:
        lines = "\n".join(f"{i.id}: {i.title[:140]}" for i in items)
        try:
            res = chat_json(CLUSTER_SYSTEM, lines[:12000], temperature=0)
            used = set()
            for g in res.get("groups", []):
                ids = [int(x) for x in g if int(x) in by_id and int(x) not in used]
                # sanity check: the LLM grouping must share real vocabulary
                if len(ids) > 1 and all(fuzz.token_set_ratio(by_id[ids[0]].title, by_id[x].title) >= 45
                                        for x in ids[1:]):
                    used.update(ids)
                    groups.append(ids)
        except Exception as e:
            print(f"[analysis] clustering skipped: {e}")
    grouped = {x for g in groups for x in g}
    groups += [[i.id] for i in items if i.id not in grouped]
    out = {}
    for g in groups:
        members = [by_id[x] for x in g]
        rep = max(members, key=lambda i: (len(i.text or ""), len(i.snippet or "")))
        out[rep.id] = members
    return out


def _recency(dt):
    if not dt:
        return 0.4
    d = (utcnow() - dt).days
    return 1.0 if d <= 7 else 0.8 if d <= 14 else 0.6 if d <= 30 else 0.3 if d <= 90 else 0.1


def _novelty(s, item):
    """1.0 = first time we see this development; low if an earlier crawl already had it."""
    if item.title.startswith("Page updated"):
        return 0.8
    earlier = s.exec(select(Item.title).where(
        Item.company_id == item.company_id, Item.id != item.id, Item.analysed == True,  # noqa: E712
        Item.discovered_at < item.discovered_at - timedelta(hours=12))).all()
    best = max((fuzz.token_set_ratio(item.title, t) for t in earlier if t and not t.startswith("[baseline]")),
               default=0)
    return 1.0 if best < 55 else 0.5 if best < 75 else 0.15


def _credibility(item, src, publisher_type, competitor_domains):
    d = _dom(item.url)
    if item.url.startswith("upload://"):
        return 0.8, "internal company data"
    if OFFICIAL_RE.search(d):
        return 0.95, f"official/government source ({d})"
    if d in competitor_domains:
        return 0.75, f"company's own statement ({d})"
    if COMMUNITY_RE.search(d) or src.name.lower().startswith("community"):
        return 0.4, f"community/forum post ({d}) - customer voice, not fact-checked"
    pt = publisher_type if publisher_type in PUBLISHER_CRED else "unknown"
    return PUBLISHER_CRED[pt], f"{pt.replace('_', ' ')} ({d})"


def _verification(cred, cred_why, corroboration):
    if cred >= 0.9:
        return "verified", "official source"
    if corroboration >= 2 or (corroboration >= 1 and cred >= 0.6):
        return "verified", f"reported independently by {corroboration + 1} outlets"
    if cred >= 0.6:
        return "single_source", "one credible source; not yet independently confirmed"
    return "unverified", "low-credibility or opinion source; treat as an indicator only"


def _score(rel, impact, urgency, cred, rec, nov, significant, materiality):
    u = (urgency - 1) / 4
    raw = (WEIGHTS["relevance"] * rel + WEIGHTS["impact"] * impact + WEIGHTS["urgency"] * u +
           WEIGHTS["credibility"] * cred + WEIGHTS["recency"] * rec + WEIGHTS["novelty"] * nov)
    mult = 1.0 if materiality == "material" else 0.6
    if not significant:
        mult = 0.25
    return round(100 * raw * mult, 1)


def _explain(r, sig, cred_why, ver_why, rec, nov, item):
    parts = []
    parts.append(f"relevance {sig.relevance:.2f}")
    parts.append(f"impact {sig.impact:.2f} ({sig.impact_type})")
    parts.append(f"urgency {sig.urgency}/5")
    parts.append(f"source credibility {sig.source_credibility:.2f} - {cred_why}")
    age = f"{(utcnow() - item.published_at).days}d old" if item.published_at else "no publish date"
    parts.append(f"recency {rec:.2f} ({age})")
    parts.append(f"novelty {nov:.2f}" + (" (first seen)" if nov >= 1 else " (seen before)"))
    head = ("MATERIAL - could change a founder decision" if sig.materiality == "material"
            else "General background" if sig.significant else "Not significant for this company")
    return (f"{head}. Score {sig.final_score} = " + "; ".join(parts) +
            f". Verification: {sig.verified} ({ver_why}). Evidence strength {sig.evidence_strength:.2f}.")


def analyse_company(company_id, progress=print, limit=None):
    """Analyse every new item for a company. Returns stats dict."""
    with session() as s:
        items = s.exec(select(Item).where(Item.company_id == company_id, Item.analysed == False,  # noqa: E712
                                          Item.duplicate_of == None)  # noqa: E711
                       .order_by(Item.discovered_at.desc())).all()
        sources = {x.id: x for x in s.exec(select(Source).where(Source.company_id == company_id))}
    items = [i for i in items if not i.title.startswith("[baseline]")]
    if limit:
        items = items[:limit]
    stats = {"items": len(items), "events": 0, "signals": 0, "material": 0, "not_significant": 0}
    if not items:
        progress("No new items to analyse.")
        return stats

    competitor_domains = {_dom(x.url) for x in sources.values()
                          if x.category == "competitors" and "website" in x.name.lower()}
    progress(f"Analysing {len(items)} new items...")
    briefing = company_briefing(company_id)
    clusters = _cluster(items)
    stats["events"] = len(clusters)
    progress(f"   grouped into {len(clusters)} distinct developments (duplicates across outlets merged)")

    reps = [m for rid, ms in clusters.items() for m in ms if m.id == rid]
    for i in range(0, len(reps), BATCH):
        chunk = reps[i:i + BATCH]
        payload = []
        for it in chunk:
            src = sources.get(it.source_id)
            payload.append({"id": it.id, "category": it.category,
                            "source": src.name if src else "", "watching": src.entity if src else "",
                            "publisher_domain": _dom(it.url),
                            "published": it.published_at.strftime("%Y-%m-%d") if it.published_at else "",
                            "title": it.title[:200], "snippet": (it.snippet or "")[:300],
                            "text_excerpt": (it.text or "")[:500]})
        progress(f"   analysing developments {i + 1}-{i + len(chunk)} of {len(reps)}")
        try:
            res = chat_json(ANALYSE_SYSTEM, f"COMPANY BRIEFING:\n{briefing}\n\nITEMS:\n"
                            f"{json.dumps(payload, ensure_ascii=False)}", temperature=0.1)
        except Exception as e:
            progress(f"   analysis failed for this batch, will retry next run: {str(e)[:120]}")
            continue
        by_id = {}
        for r in res.get("results", []):
            try:
                by_id[int(r.get("id"))] = r
            except (TypeError, ValueError):
                pass
        with session() as s:
            for it in chunk:
                r = by_id.get(it.id)
                if not r:
                    continue
                it = s.get(Item, it.id)
                src = sources.get(it.source_id)
                members = clusters[it.id]
                others = [m for m in members if m.id != it.id]
                other_domains = {_dom(m.url) for m in others} - {_dom(it.url)}
                corroboration = len(other_domains)
                cred, cred_why = _credibility(it, src, r.get("publisher_type", "unknown"), competitor_domains)
                verified, ver_why = _verification(cred, cred_why, corroboration)
                rec = _recency(it.published_at or it.discovered_at)
                nov = _novelty(s, it)
                significant = bool(r.get("significant", True))
                materiality = r.get("materiality", "general") if significant else "general"
                try:
                    urgency = max(1, min(5, int(r.get("urgency", 1))))
                except (TypeError, ValueError):
                    urgency = 1
                quote = (r.get("customer_quote") or "").strip()
                if quote and fuzz.partial_ratio(quote.lower(), f"{it.title} {it.snippet} {it.text}".lower()) < 90:
                    quote = ""        # drop "quotes" that are not actually in the evidence
                sig = Signal(company_id=company_id, item_id=it.id,
                             what_happened=r.get("what_happened", "")[:600],
                             event_date=r.get("event_date", "") or
                             (it.published_at.strftime("%Y-%m-%d") if it.published_at else ""),
                             verified=verified, why_it_matters=r.get("why_it_matters", "")[:800],
                             business_area=r.get("business_area", ""),
                             impact_type=r.get("impact_type", "neutral")
                             if r.get("impact_type") in ("opportunity", "threat", "neutral") else "neutral",
                             urgency=urgency, recommended_action=r.get("recommended_action", "")[:500],
                             source_reliability=cred, source_credibility=cred,
                             evidence_strength=_f(r.get("evidence_strength"), 0.3),
                             strategic_relevance=_f(r.get("relevance"), 0.3),
                             relevance=_f(r.get("relevance"), 0.3), impact=_f(r.get("impact"), 0.3),
                             recency=rec, novelty=nov, entity=(r.get("entity") or (src.entity if src else ""))[:120],
                             significant=significant, materiality=materiality, customer_quote=quote[:400],
                             corroboration=corroboration,
                             corroborating_urls=json.dumps([m.url for m in others]))
                sig.final_score = _score(sig.relevance, sig.impact, urgency, cred, rec, nov,
                                         significant, materiality)
                sig.score_explanation = _explain(r, sig, cred_why, ver_why, rec, nov, it)
                s.add(sig)
                it.analysed = True
                s.add(it)
                for m in others:          # same event from another outlet: keep as linked evidence
                    m = s.get(Item, m.id)
                    m.duplicate_of, m.analysed = it.id, True
                    s.add(m)
                stats["signals"] += 1
                stats["material"] += materiality == "material"
                stats["not_significant"] += not significant
            s.commit()
    progress(f"Done: {stats['signals']} signals ({stats['material']} material, "
             f"{stats['not_significant']} filtered as not significant).")
    return stats


def ranked_signals(company_id, since=None, category=None, only_significant=True, limit=None):
    """Signals joined with their evidence Item and Source, highest score first."""
    with session() as s:
        q = (select(Signal, Item, Source).join(Item, Item.id == Signal.item_id)
             .join(Source, Source.id == Item.source_id).where(Signal.company_id == company_id))
        if since:
            q = q.where(Item.discovered_at >= since)
        if category:
            q = q.where(Item.category == category)
        if only_significant:
            q = q.where(Signal.significant == True)  # noqa: E712
        rows = s.exec(q.order_by(Signal.final_score.desc())).all()
    return rows[:limit] if limit else rows
