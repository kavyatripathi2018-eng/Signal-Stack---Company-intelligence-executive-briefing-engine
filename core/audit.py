"""Source health management.

monthly_audit()        - Monthly Signal Stack Audit: dead URLs, duplicate/inactive sources, declining
                         relevance, newly discovered sources, add/remove recommendations, health report.
reassess_context()     - The founder changes the business context: re-score every active source
                         against the new context, retire sources that no longer fit, discover new ones,
                         update the stack and explain what changed.
apply_recommendations() - Applies an audit's recommendations (human-triggered)."""
import json
from collections import defaultdict
from datetime import timedelta

from sqlmodel import select

from core.analysis import _context
from core.db import session
from core.discovery import probe, build_signal_stack, _norm
from core.llm import chat_json
from db.models import AuditReport, Company, Item, ProfileItem, Signal, Source, utcnow


def _source_stats(s, company_id):
    now = utcnow()
    recent_cut = now - timedelta(days=30)
    st = defaultdict(lambda: {"items": 0, "recent_items": 0, "dups": 0, "last_item": None,
                              "rel_recent": [], "rel_old": [], "noise": 0, "signals": 0})
    for it in s.exec(select(Item).where(Item.company_id == company_id)):
        if it.title.startswith("[baseline]"):
            continue
        x = st[it.source_id]
        x["items"] += 1
        x["dups"] += it.duplicate_of is not None
        if it.discovered_at >= recent_cut:
            x["recent_items"] += 1
        if not x["last_item"] or it.discovered_at > x["last_item"]:
            x["last_item"] = it.discovered_at
    rows = s.exec(select(Signal, Item).join(Item, Item.id == Signal.item_id)
                  .where(Signal.company_id == company_id)).all()
    for sig, it in rows:
        x = st[it.source_id]
        x["signals"] += 1
        x["noise"] += not sig.significant
        (x["rel_recent"] if it.discovered_at >= recent_cut else x["rel_old"]).append(sig.relevance)
    return st


def _avg(v):
    return sum(v) / len(v) if v else None


def monthly_audit(company_id, discover_new=True, progress=print, trigger="manual"):
    now = utcnow()
    with session() as s:
        comp = s.get(Company, company_id)
        sources = s.exec(select(Source).where(Source.company_id == company_id,
                                              Source.status.in_(["approved", "discovered"]),
                                              Source.category != "internal")).all()
        stats = _source_stats(s, company_id)

    progress(f"Auditing {len(sources)} sources for {comp.name}...")
    remove, fix, watch, healthy = [], [], [], []
    seen_keys = {}
    for src in sorted(sources, key=lambda x: x.id):
        c = {"name": src.name, "url": src.url, "feed_url": src.feed_url, "alt_feed": ""}
        probe(c)
        with session() as s:
            row = s.get(Source, src.id)
            row.last_checked, row.last_http_status = now, c.get("http_status")
            if c["health"] in ("dead", "failing", "blocked"):
                row.fail_count += 1
            row.health = c["health"]
            if c["health"] == "blocked":
                row.robots_allowed = False
            s.add(row)
            s.commit()
        x = stats[src.id]
        age_days = (now - src.created_at).days
        entry = {"id": src.id, "name": src.name, "category": src.category, "status": src.status,
                 "health": c["health"], "items": x["items"], "recent_items": x["recent_items"]}
        progress(f"   [{c['health']:8}] {src.category:11} {src.name[:60]}")

        key = _norm(src.feed_url or src.url)
        if key in seen_keys:
            remove.append({**entry, "why": f"Duplicate of source #{seen_keys[key]} (same URL/feed)."})
            continue
        seen_keys[key] = src.id

        if c["health"] == "dead":
            remove.append({**entry, "why": f"Dead URL (HTTP {c.get('http_status') or 'no response'})."})
        elif c["health"] == "blocked":
            remove.append({**entry, "why": "robots.txt now disallows crawling; we must stop visiting it."})
        elif c["health"] == "failing":
            fix.append({**entry, "why": f"Failing (HTTP {c.get('http_status')}); check URL or replace."})
        elif c["health"] == "inactive" and c.get("days") is None:
            watch.append({**entry, "why": "Feed currently returns no entries."})
        elif c.get("days") is not None and c["days"] > 120:
            remove.append({**entry, "health": "inactive",
                           "why": f"Inactive: newest entry is {c['days']} days old."})
        elif src.status == "approved" and age_days >= 21 and x["items"] == 0:
            watch.append({**entry, "why": f"No new content collected in {age_days} days since added."})
        elif x["items"] >= 5 and x["dups"] / x["items"] >= 0.6:
            remove.append({**entry, "why": f"Mostly duplicates: {x['dups']} of {x['items']} items were "
                                           f"already reported by other sources."})
        elif x["signals"] >= 3 and x["noise"] / x["signals"] >= 0.6:
            remove.append({**entry, "why": f"Noisy: {x['noise']} of {x['signals']} analysed items were "
                                           f"not significant for {comp.name}."})
        elif (_avg(x["rel_recent"]) is not None and _avg(x["rel_old"]) is not None
              and _avg(x["rel_recent"]) < _avg(x["rel_old"]) - 0.2):
            watch.append({**entry, "why": f"Declining relevance: avg {_avg(x['rel_old']):.2f} -> "
                                          f"{_avg(x['rel_recent']):.2f} over the last 30 days."})
        elif _avg(x["rel_recent"]) is not None and _avg(x["rel_recent"]) < 0.35 and x["signals"] >= 3:
            watch.append({**entry, "why": f"Low relevance: avg {_avg(x['rel_recent']):.2f}."})
        else:
            healthy.append(entry)

    add, discovery_note = [], ""
    if discover_new:
        progress("Discovering new candidate sources (recommendations only, nothing auto-approved)...")
        try:
            res = build_signal_stack(company_id, progress=progress, auto_approve=False,
                                     profile_competitors=False)
            with session() as s:
                for sid in res.get("new_ids", []):
                    src = s.get(Source, sid)
                    if src.status == "discovered" and src.health == "ok":
                        add.append({"id": src.id, "name": src.name, "category": src.category,
                                    "why": src.reason, "specificity": src.specificity,
                                    "credibility": src.credibility})
            add.sort(key=lambda a: -(a["specificity"] + a["credibility"]))
        except Exception as e:
            discovery_note = f"New-source discovery could not complete this run: {str(e)[:200]}"
            progress(f"   source discovery failed: {e}")

    L = [f"# Monthly Signal Stack Audit — {comp.name}", f"*Run {now:%Y-%m-%d %H:%M} UTC · trigger: {trigger}*",
         "", f"- Sources checked: **{len(sources)}**", f"- Healthy: **{len(healthy)}**",
         f"- Recommended removals: **{len(remove)}**", f"- Need fixing: **{len(fix)}**",
         f"- Watch (low output / declining relevance): **{len(watch)}**",
         f"- Newly discovered sources recommended for approval: **{len(add)}**", ""]
    if discovery_note:
        L += [f"> ⚠️ {discovery_note}", ""]

    def table(title, rows, cols):
        L.append(f"## {title}")
        if not rows:
            L.append("None.\n")
            return
        L.append("| " + " | ".join(h for h, _ in cols) + " |")
        L.append("|" + "---|" * len(cols))
        for r in rows:
            L.append("| " + " | ".join(str(r.get(k, "")).replace("|", "/")[:200] for _, k in cols) + " |")
        L.append("")

    base = [("#", "id"), ("Source", "name"), ("Category", "category"), ("Health", "health"),
            ("Items (30d)", "recent_items")]
    table("Recommended removals", remove, base + [("Why", "why")])
    table("Needs fixing", fix, base + [("Why", "why")])
    table("Watch list", watch, base + [("Why", "why")])
    table("Recommended additions", add[:15], [("#", "id"), ("Source", "name"), ("Category", "category"),
                                              ("Why", "why")])
    table("Healthy sources", healthy, base + [("Items total", "items")])
    data = {"remove": remove, "fix": fix, "watch": watch, "add": add[:15], "healthy": len(healthy),
            "discovery_note": discovery_note}
    with session() as s:
        rep = AuditReport(company_id=company_id, kind="monthly_audit", markdown="\n".join(L),
                          data_json=json.dumps(data, default=str))
        s.add(rep)
        s.commit()
        s.refresh(rep)
    progress(f"Audit report #{rep.id} saved.")
    return rep.id


def apply_recommendations(audit_id, removals=True, additions=True):
    with session() as s:
        rep = s.get(AuditReport, audit_id)
        data = json.loads(rep.data_json or "{}")
        n_rm = n_add = 0
        if removals:
            for r in data.get("remove", []):
                src = s.get(Source, r["id"])
                if src and src.status != "removed":
                    src.status = "removed"
                    src.reason = f"[Removed by audit #{audit_id}: {r['why']}] {src.reason}"
                    s.add(src)
                    n_rm += 1
        if additions:
            for a in data.get("add", []):
                src = s.get(Source, a["id"])
                if src and src.status == "discovered":
                    src.status = "approved"
                    s.add(src)
                    n_add += 1
        s.commit()
    return n_rm, n_add


REASSESS_SYSTEM = """The founder has changed the company's business context. Re-evaluate each currently
active monitoring source against the NEW context. For each source return keep=true/false and a one-line
reason that refers to the specific change. Remove a source only when the new context makes it clearly
irrelevant (e.g. a market, segment or product line was dropped). Also summarise what changed.
Return JSON {"change_summary": str, "new_focus_areas": [str],
"sources": [{"id": int, "keep": bool, "new_relevance": float 0-1, "reason": str}]}"""


def reassess_context(company_id, change_text, progress=print):
    """Record a business-context change, then update the Signal Stack and explain what changed."""
    now = utcnow()
    with session() as s:
        s.add(ProfileItem(company_id=company_id, section="founder:context_update",
                          label=f"Context update {now:%Y-%m-%d %H:%M}", value=change_text, status="founder"))
        s.commit()
        active = s.exec(select(Source).where(Source.company_id == company_id,
                                             Source.status == "approved")).all()
    ctx = _context(company_id)
    progress(f"Re-scoring {len(active)} active sources against the new context...")
    keep, drop, summary, focus = [], [], "", []
    for i in range(0, len(active), 20):
        chunk = active[i:i + 20]
        payload = [{"id": x.id, "category": x.category, "name": x.name, "entity": x.entity,
                    "current_reason": x.reason[:200]} for x in chunk]
        res = chat_json(REASSESS_SYSTEM, f"CONTEXT CHANGE (most important):\n{change_text}\n\nFULL CONTEXT:\n"
                        f"{ctx[:6000]}\n\nSOURCES:\n{json.dumps(payload, ensure_ascii=False)}",
                        temperature=0.1, use_cache=False)
        summary = summary or res.get("change_summary", "")
        focus = focus or res.get("new_focus_areas", [])
        by_id = {int(r["id"]): r for r in res.get("sources", []) if str(r.get("id", "")).isdigit()}
        with session() as s:
            for x in chunk:
                r = by_id.get(x.id)
                if r is None:
                    keep.append({"id": x.id, "name": x.name, "category": x.category, "why": "not re-scored; kept"})
                    continue
                src = s.get(Source, x.id)
                rel = r.get("new_relevance")
                if rel is not None:
                    try:
                        src.specificity = max(0.0, min(1.0, float(rel)))
                    except (TypeError, ValueError):
                        pass
                if r.get("keep", True) or src.category == "internal":
                    keep.append({"id": x.id, "name": x.name, "category": x.category, "why": r.get("reason", "")})
                else:
                    src.status = "removed"
                    src.reason = f"[Removed after context change {now:%Y-%m-%d}: {r.get('reason', '')}] {src.reason}"
                    drop.append({"id": x.id, "name": x.name, "category": x.category, "why": r.get("reason", "")})
                s.add(src)
            s.commit()

    progress("Discovering sources for the new context...")
    added, pending = [], []
    try:
        res = build_signal_stack(company_id, progress=progress, auto_approve=True)
        with session() as s:
            for sid in res.get("new_ids", []):
                src = s.get(Source, sid)
                row = {"id": src.id, "name": src.name, "category": src.category, "why": src.reason}
                if src.status == "approved":
                    added.append(row)
                elif src.status == "discovered":
                    pending.append(row)
    except Exception as e:
        progress(f"   discovery failed: {e}")

    L = [f"# Signal Stack update after business-context change", f"*{now:%Y-%m-%d %H:%M} UTC*", "",
         "## What the founder changed", f"> {change_text}", "",
         "## How the system interpreted it", summary or "(no summary)", ""]
    if focus:
        L.append("**New focus areas:** " + ", ".join(focus))
        L.append("")
    for title, rows in (("Sources retired (no longer useful)", drop),
                        ("New sources added and approved", added),
                        ("New sources recommended (awaiting approval)", pending)):
        L.append(f"## {title} ({len(rows)})")
        if not rows:
            L.append("None.")
        for r in rows:
            L.append(f"- **#{r['id']} {r['name']}** ({r['category']}) — {r['why']}")
        L.append("")
    L.append(f"## Sources kept ({len(keep)})")
    for r in keep:
        L.append(f"- #{r['id']} {r['name']} — {r['why']}")
    with session() as s:
        rep = AuditReport(company_id=company_id, kind="context_change", markdown="\n".join(L),
                          data_json=json.dumps({"removed": drop, "added": added, "pending": pending,
                                                "kept": len(keep), "change": change_text}))
        s.add(rep)
        s.commit()
        s.refresh(rep)
    progress(f"Context-change report #{rep.id} saved: {len(drop)} retired, {len(added)} added, "
             f"{len(pending)} pending approval.")
    return rep.id
