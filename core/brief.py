"""Monday Morning Intelligence Brief.

Design rule: every statement in the brief must trace back to a stored Signal -> Item (evidence link).
- Category sections are rendered deterministically from ranked signals (no LLM rewriting of facts).
- The LLM only synthesises (executive summary, opportunities, risks, actions, watch list) and MUST cite
  signal ids; any synthesis entry without a valid citation is dropped.
- Empty categories say so explicitly instead of filling space."""
import json
from datetime import timedelta

import re

import markdown as md
from rapidfuzz import fuzz
from sqlmodel import select

from core.analysis import ranked_signals, company_briefing
from core.db import session
from core.llm import chat_json
from db.models import Company, Brief, ActionItem, InternalDoc, utcnow

SYNTH_SYSTEM = """You are the chief of staff writing the Monday Morning Intelligence Brief for the founder
of the company described. You receive ranked, already-analysed signals. Each has an id like S12.
Hard rules:
- Use ONLY the given signals. Every entry MUST cite at least one signal id in "signal_ids".
- Do not invent facts, numbers, competitors or events. Keep facts as stated in the signals.
- Be specific to this company: name the customer segment, competitor, destination/market or decision
  affected. Generic advice ("monitor the market", "leverage AI") is forbidden.
- Separate fact from interpretation: "headline" states what happened; "so_what" is your interpretation.
- Preserve the certainty of the evidence exactly: a proposal, recommendation, draft, bid or rumour must
  NOT be written as if it were enacted/approved/launched. Say "proposed", "recommended", "reported".
- Opportunities: up to 5, only where evidence supports them. If fewer than 3 are supported, return fewer;
  do not stretch.
- Watch: 2-5 early or uncertain developments (unverified / single-source signals, proposals not yet
  enacted, competitor moves whose effect is unclear) that deserve continued monitoring.
- Actions: concrete things to do THIS WEEK with a suggested owner role (e.g. Founder, Head of Counselling,
  Marketing lead, Partnerships lead, Product lead, Sales lead).
Return JSON:
{"executive_summary": [up to 5 x {"headline": str, "so_what": str, "signal_ids": [str]}],
 "takeaways": {"customers": str, "competitors": str, "market": str},
 "opportunities": [{"title": str, "evidence": str, "impact": str, "next_step": str,
                    "priority": "high"|"medium"|"low", "signal_ids": [str]}],
 "risks": [{"title": str, "impact": str, "urgency": "high"|"medium"|"low", "signal_ids": [str]}],
 "actions": [{"action": str, "reason": str, "owner": str, "priority": "high"|"medium"|"low",
              "signal_ids": [str]}],
 "watch": [{"item": str, "why": str, "signal_ids": [str]}]}"""

CAT_TITLES = {"customers": "Customer Signals", "competitors": "Competitor Intelligence",
              "market": "Market Intelligence"}
PER_CAT = {"customers": 8, "competitors": 8, "market": 8}


def _sid(sig):
    return f"S{sig.id}"


def _valid(entries, known):
    out = []
    for e in entries or []:
        ids = [str(x).strip().upper() for x in (e.get("signal_ids") or [])]
        ids = [x if x.startswith("S") else f"S{x}" for x in ids]
        ids = [x for x in ids if x in known]
        if ids:
            e["signal_ids"] = ids
            out.append(e)
    return out


def _cite(ids):
    return " ".join(f"[{x}](#{x.lower()})" for x in ids)


VER_ICON = {"verified": "✅", "single_source": "🟡", "unverified": "⚪"}

HEDGE = re.compile(r"\b(propos\w*|recommend\w*|draft|plan(?:s|ned)?|consider\w*|seek\w*|bid|may|could|"
                   r"expected|reportedly|urg\w*|calls? for|asks?|asked)\b", re.I)


def _certainty_guard(text, ids, lookup):
    """If the cited evidence only describes a proposal/recommendation but the synthesis states it as
    fact, flag it deterministically (LLMs, especially small fallback models, sometimes drop hedges)."""
    hedged = [x for x in ids if x in lookup and HEDGE.search(lookup[x][0].what_happened or "")]
    if hedged and not HEDGE.search(text):
        return text + " *(evidence describes a proposal/recommendation, not an enacted change)*"
    return text


def _best_snippet(it, fallback):
    """Evidence snippet = the passage of the source text that best matches the headline."""
    cands = [it.snippet or ""] + [x.strip() for x in re.split(r"(?<=[.!?])\s+", it.text or "")[:80]]
    cands = [c for c in cands if len(c) > 40]
    if not cands:
        return fallback
    best = max(cands, key=lambda c: fuzz.token_set_ratio(it.title.lower(), c.lower()))
    if fuzz.token_set_ratio(it.title.lower(), best.lower()) < 35:
        return it.title
    return best


def _date(d):
    return d.strftime("%Y-%m-%d") if d else "n/a"


# Two items about the same entity are one story only if their titles pass BOTH similarity tests.
# Calibrated on real headlines: reworded reports of one launch pass; different announcements by the
# same company (e.g. two separate product launches) fail at least one.
SAME_STORY_SET, SAME_STORY_SORT = 60, 55


def _same_entity(a, b):
    a, b = (a or "").lower().strip(), (b or "").lower().strip()
    return bool(a and b) and (a == b or fuzz.partial_ratio(a, b) >= 90)


def _merge_stories(rows):
    """Collapse rows (highest score first) that report the same development about the same entity
    through different outlets. Returns [(rep_row, [also_rows])]. Clustering at analysis time catches
    most duplicates; this is a deterministic safety net for differently worded headlines."""
    groups = []
    for r in rows:
        for g in groups:
            rep = g[0]
            if (rep[1].category == r[1].category and _same_entity(rep[0].entity, r[0].entity)
                    and fuzz.token_set_ratio(rep[1].title.lower(), r[1].title.lower()) >= SAME_STORY_SET
                    and fuzz.token_sort_ratio(rep[1].title.lower(), r[1].title.lower()) >= SAME_STORY_SORT):
                g[1].append(r)
                break
        else:
            groups.append((r, []))
    return groups


def _also_line(also):
    if not also:
        return ""
    refs = ", ".join(f"{_dom(it.url)} [{_sid(sig)}](#{_sid(sig).lower()})" for sig, it, _ in also)
    return f"- *Also reported by:* {refs}"


def _dom(url):
    from urllib.parse import urlparse
    return urlparse(url).netloc.lower().removeprefix("www.")


def _signal_block(sig, it, src, also=()):
    ver = {"verified": "✅ Verified", "single_source": "🟡 Single source",
           "unverified": "⚪ Unverified"}.get(sig.verified, sig.verified)
    tag = {"opportunity": "🟢 Opportunity", "threat": "🔴 Threat"}.get(sig.impact_type, "⚪ Neutral")
    lines = [f"**{it.title}** — {tag} · urgency {sig.urgency}/5 · score {sig.final_score} · {ver} "
             f"· [{_sid(sig)}](#{_sid(sig).lower()})",
             f"- *Evidence:* {sig.what_happened} ([source]({it.url}), {sig.event_date or _date(it.published_at)})"]
    if sig.customer_quote:
        lines.append(f"- *Customer language:* “{sig.customer_quote}”")
    if sig.corroboration:
        lines.append(f"- *Corroboration:* reported by {sig.corroboration} other independent outlet(s)")
    if also:
        lines.append(_also_line(also))
    lines.append(f"- *Our interpretation — why it matters ({sig.business_area}):* {sig.why_it_matters}")
    if sig.recommended_action:
        lines.append(f"- *Potential implication / option:* {sig.recommended_action}")
    return "\n".join(lines)


def _internal_section(company_id, since):
    with session() as s:
        docs = s.exec(select(InternalDoc).where(InternalDoc.company_id == company_id)
                      .order_by(InternalDoc.uploaded_at.desc())).all()
    if not docs:
        return ("No internal data has been uploaded yet, so there are no objections, lost-deal reasons or "
                "product requests to report. Upload CRM exports, call transcripts or feedback files "
                "(CSV, Excel, PDF, text) in **Internal Data** to populate this section."), []
    recent = [d for d in docs if d.uploaded_at >= since] or docs[:3]
    labels = {"objections": "Recurring objections", "lost_deal_reasons": "Lost-deal reasons",
              "product_requests": "Product requests", "sales_patterns": "Sales patterns",
              "operational_issues": "Operational issues", "emerging_risks": "Emerging risks"}
    out, used = [], []
    for d in recent:
        try:
            ins = json.loads(d.insights_json or "{}")
        except json.JSONDecodeError:
            ins = {}
        out.append(f"**From `{d.filename}`** (uploaded {_date(d.uploaded_at)})")
        any_point = False
        for key, label in labels.items():
            pts = ins.get(key) or []
            if not pts:
                continue
            any_point = True
            out.append(f"- *{label}:*")
            for p in pts[:4]:
                q = f" — “{p['evidence_quote']}”" if p.get("evidence_quote") else ""
                flag = "" if p.get("quote_verified", True) else " (quote not found verbatim in file)"
                freq = f" [{p['frequency']}]" if p.get("frequency") else ""
                out.append(f"    - {p.get('point', '')}{freq}{q}{flag}")
        if not any_point:
            out.append("- No decision-relevant patterns found in this file.")
        used.append(d)
    return "\n".join(out), used


def generate_brief(company_id, trigger="manual", since=None, progress=print):
    now = utcnow()
    with session() as s:
        comp = s.get(Company, company_id)
        last = s.exec(select(Brief).where(Brief.company_id == company_id)
                      .order_by(Brief.created_at.desc())).first()
    if since is None:
        since = last.period_end if last and last.period_end else now - timedelta(days=7)
    progress(f"Building brief for {comp.name} (developments discovered since {_date(since)})...")

    by_cat, all_rows, story_reps = {}, [], []
    for cat in CAT_TITLES:
        rows = ranked_signals(company_id, since=since, category=cat)
        stories = _merge_stories(rows)
        by_cat[cat] = stories[:PER_CAT[cat]]
        story_reps += [rep for rep, _ in stories]
        all_rows += rows
    all_rows.sort(key=lambda r: r[0].final_score, reverse=True)
    story_reps.sort(key=lambda r: r[0].final_score, reverse=True)
    top = story_reps[:24]
    known = {_sid(r[0]) for r in all_rows}
    filtered = len(ranked_signals(company_id, since=since, only_significant=False)) - len(all_rows)

    internal_md, internal_docs = _internal_section(company_id, since)
    synth = {}
    if top:
        payload = [{"id": _sid(sig), "cat": it.category, "entity": sig.entity,
                    "what": sig.what_happened[:260], "date": sig.event_date,
                    "why": sig.why_it_matters[:260], "type": sig.impact_type,
                    "urg": sig.urgency, "score": sig.final_score, "ver": sig.verified,
                    "mat": sig.materiality, "action": sig.recommended_action[:160]}
                   for sig, it, src in top]
        internal_txt = internal_md[:2500] if internal_docs else "No internal data uploaded."
        progress("   synthesising executive summary, opportunities, risks and actions...")
        user = (f"COMPANY:\n{company_briefing(company_id)}\n\nINTERNAL DATA (not citable by id; mention "
                f"only if relevant):\n{internal_txt}\n\nSIGNALS:\n{json.dumps(payload, ensure_ascii=False)}")
        synth = chat_json(SYNTH_SYSTEM, user, temperature=0.2, use_cache=False, effort="medium")
        for k in ("executive_summary", "opportunities", "risks", "actions", "watch"):
            synth[k] = _valid(synth.get(k), known)
        threats = any(sig.impact_type == "threat" for sig, _, _ in top)
        missing = [k for k in ("executive_summary", "actions") if not synth[k]]
        if threats and not synth["risks"]:
            missing.append("risks")
        if missing:      # one retry: models occasionally omit a section or forget the citations
            progress(f"   synthesis omitted {missing}; retrying once")
            retry = chat_json(SYNTH_SYSTEM, user + f"\n\nYour previous answer omitted or failed to cite "
                              f"{missing}. Return the FULL JSON, and every entry must cite signal ids "
                              f"such as \"S12\".", temperature=0.3, use_cache=False)
            for k in missing:
                synth[k] = _valid(retry.get(k), known)
    for k in ("executive_summary", "opportunities", "risks", "actions", "watch"):
        synth[k] = _valid(synth.get(k), known)

    lookup = {_sid(r[0]): r for r in all_rows}
    cited = set()
    L = [f"# Monday Morning Intelligence Brief — {comp.name}",
         f"*Week of {now.strftime('%d %B %Y')} · covers developments discovered {_date(since)} → "
         f"{_date(now)} · trigger: {trigger}*", "",
         "> **How to read this brief:** *Evidence* lines state only what the linked source says. "
         "*Interpretation* lines are the system's own strategic analysis. Verification status comes from "
         "source type and independent corroboration — not from AI confidence. "
         f"Significant developments analysed: {len(all_rows)}. Items filtered out as noise or not "
         f"relevant: {max(filtered, 0)}.", ""]

    L.append("## 1. Executive Summary")
    if synth["executive_summary"]:
        for i, e in enumerate(synth["executive_summary"][:5], 1):
            vers = " ".join(VER_ICON.get(lookup[x][0].verified, "") for x in e["signal_ids"] if x in lookup)
            head = _certainty_guard(e.get("headline", ""), e["signal_ids"], lookup)
            L.append(f"{i}. **{head}** — {e.get('so_what', '')} {_cite(e['signal_ids'])} {vers}")
            cited.update(e["signal_ids"])
    else:
        L.append("No meaningful developments were detected in this period. Nothing is reported rather "
                 "than padding the brief.")
    L.append("")

    for n, cat in zip((2, 3, 4), CAT_TITLES):
        L.append(f"## {n}. {CAT_TITLES[cat]}")
        rows = by_cat[cat]
        if not rows:
            L.append(f"No meaningful {cat} developments were found in this period.")
        else:
            tk = (synth.get("takeaways") or {}).get(cat)
            if tk:
                L.append(f"*Interpretation — the pattern this week:* {tk}\n")
            for (sig, it, src), also in rows:
                L.append(_signal_block(sig, it, src, also))
                L.append("")
                cited.add(_sid(sig))
                cited.update(_sid(a[0]) for a in also)
        L.append("")

    L.append("## 5. Internal Business Intelligence")
    L.append(internal_md)
    L.append("")

    L.append("## 6. Opportunities Identified")
    ops = synth["opportunities"]
    if not ops:
        L.append("No evidence-backed opportunities this period.")
    for o in ops:
        L.append(f"- **{o.get('title', '')}** · priority: **{o.get('priority', 'medium')}** "
                 f"{_cite(o['signal_ids'])}\n    - *Evidence:* {_certainty_guard(o.get('evidence', ''), o['signal_ids'], lookup)}\n"
                 f"    - *Impact:* {o.get('impact', '')}\n    - *Next step:* {o.get('next_step', '')}")
        cited.update(o["signal_ids"])
    if 0 < len(ops) < 3:
        L.append(f"\n*Only {len(ops)} opportunit{'y is' if len(ops) == 1 else 'ies are'} supported by "
                 "this period's evidence; no others are listed to avoid speculation.*")
    L.append("")

    L.append("## 7. Risks & Threats")
    if not synth["risks"]:
        L.append("No significant negative developments detected this period.")
    for r in synth["risks"]:
        L.append(f"- **{r.get('title', '')}** · urgency: **{r.get('urgency', 'medium')}** "
                 f"{_cite(r['signal_ids'])}\n    - *Possible impact:* {r.get('impact', '')}")
        cited.update(r["signal_ids"])
    L.append("")

    L.append("## 8. Recommended Actions for This Week")
    if not synth["actions"]:
        L.append("No actions recommended: nothing this week requires a decision.")
    else:
        L.append("| # | Action | Why | Suggested owner | Priority | Evidence |")
        L.append("|---|---|---|---|---|---|")
        for i, a in enumerate(synth["actions"], 1):
            L.append(f"| {i} | {a.get('action', '')} | {a.get('reason', '')} | {a.get('owner', '')} | "
                     f"{a.get('priority', 'medium')} | {_cite(a['signal_ids'])} |")
            cited.update(a["signal_ids"])
    L.append("")

    L.append("## 9. What We Should Watch")
    if not synth["watch"]:
        L.append("No early-stage developments flagged for follow-up.")
    for w in synth["watch"]:
        L.append(f"- **{w.get('item', '')}** — {w.get('why', '')} {_cite(w['signal_ids'])}")
        cited.update(w["signal_ids"])
    L.append("")

    L.append("## 10. Source Appendix")
    L.append("Each row is the original evidence. *Source reliability*, *evidence strength* and *strategic "
             "relevance* are separate measures and none of them is proof that an event is true.\n")
    L.append("| Ref | Source | Link | Published | Discovered | Evidence snippet | Verification | "
             "Reliability / Evidence / Relevance |")
    L.append("|---|---|---|---|---|---|---|---|")
    for sid in sorted(cited, key=lambda x: -lookup[x][0].final_score if x in lookup else 0):
        if sid not in lookup:
            continue
        sig, it, src = lookup[sid]
        snip = _best_snippet(it, sig.what_happened).replace("|", "/").replace("\n", " ")[:220]
        extra = ""
        try:
            more = json.loads(sig.corroborating_urls or "[]")
            if more:
                extra = " + " + ", ".join(f"[{i + 1}]({u})" for i, u in enumerate(more[:3]))
        except json.JSONDecodeError:
            pass
        L.append(f"| <a id='{sid.lower()}'></a>{sid} | {src.name.replace('|', '/')} | "
                 f"[link]({it.url}){extra} | {_date(it.published_at)} | {_date(it.discovered_at)} | {snip} | "
                 f"{sig.verified} | {sig.source_reliability:.2f} / {sig.evidence_strength:.2f} / "
                 f"{sig.strategic_relevance:.2f} |")
    if internal_docs:
        for d in internal_docs:
            L.append(f"| internal | Uploaded file | `{d.filename}` | n/a | {_date(d.uploaded_at)} | "
                     f"internal company data | internal | n/a |")
    markdown_text = "\n".join(L)

    stats = {"signals": len(all_rows), "filtered": max(filtered, 0), "cited": len(cited),
             "opportunities": len(ops), "risks": len(synth["risks"]), "actions": len(synth["actions"]),
             "by_category": {c: len(by_cat[c]) for c in by_cat}}
    with session() as s:
        b = Brief(company_id=company_id, period_start=since, period_end=now, markdown=markdown_text,
                  trigger=trigger, stats_json=json.dumps(stats))
        s.add(b)
        s.commit()
        s.refresh(b)
        for a in synth["actions"]:
            s.add(ActionItem(company_id=company_id, brief_id=b.id, action=a.get("action", "")[:500],
                             reason=a.get("reason", "")[:500], owner=a.get("owner", "")[:80],
                             priority=a.get("priority", "medium")))
        s.commit()
        bid = b.id
    progress(f"Brief #{bid} saved ({stats}).")
    return bid


EMAIL_CSS = """body{font-family:-apple-system,Segoe UI,Arial,sans-serif;max-width:900px;margin:24px auto;
color:#1d2330;line-height:1.5;padding:0 16px}h1{font-size:24px;border-bottom:2px solid #2f5d9c;
padding-bottom:8px}h2{font-size:18px;color:#2f5d9c;margin-top:28px}table{border-collapse:collapse;
width:100%;font-size:12px;display:block;overflow-x:auto}td,th{min-width:90px}td,th{border:1px solid #d5dbe5;padding:6px;vertical-align:top;text-align:left}
th{background:#eef2f8}blockquote{background:#f6f8fb;border-left:4px solid #2f5d9c;margin:0;
padding:8px 14px}a{color:#2f5d9c}"""


def brief_html(markdown_text, title="Monday Morning Intelligence Brief"):
    body = md.markdown(markdown_text, extensions=["tables"])
    return (f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{title}</title>"
            f"<style>{EMAIL_CSS}</style></head><body>{body}</body></html>")
