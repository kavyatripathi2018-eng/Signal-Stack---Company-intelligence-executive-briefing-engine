import pandas as pd
import streamlit as st
from sqlmodel import select, func

from app.common import current_company, STATUS_ICON, grid, col_config, full_text_picker, page_header
from core.db import session
from core.discovery import probe, _norm, CATEGORIES
from db.models import Source, Item, CrawlRun, utcnow

comp = current_company()
page_header("Source Manager", "Approve, reject and monitor the health of every source in the stack.", "folder", "Signal Stack")

with session() as s:
    srcs = s.exec(select(Source).where(Source.company_id == comp.id).order_by(Source.id)).all()
    counts = dict(s.exec(select(Item.source_id, func.count()).where(
        Item.company_id == comp.id, Item.title.not_like("[baseline]%")).group_by(Item.source_id)).all())
    dups = dict(s.exec(select(Item.source_id, func.count()).where(
        Item.company_id == comp.id, Item.duplicate_of != None).group_by(Item.source_id)).all())  # noqa: E711
    lastitem = dict(s.exec(select(Item.source_id, func.max(Item.discovered_at)).where(
        Item.company_id == comp.id).group_by(Item.source_id)).all())

f1, f2, f3 = st.columns(3)
status_f = f1.multiselect("Status", ["approved", "discovered", "rejected", "removed"],
                          default=["approved", "discovered"])
cat_f = f2.multiselect("Category", CATEGORIES, default=CATEGORIES)
health_f = f3.multiselect("Health", sorted({x.health for x in srcs}), default=sorted({x.health for x in srcs}))
rows = [x for x in srcs if x.status in status_f and x.category in cat_f and x.health in health_f]

table = pd.DataFrame([{"select": False, "id": x.id, "status": x.status, "category": x.category,
                       "health": f"{STATUS_ICON.get(x.health, '')} {x.health}", "name": x.name,
                       "url": x.feed_url or x.url, "items": counts.get(x.id, 0),
                       "duplicates": dups.get(x.id, 0), "fails": x.fail_count,
                       "last_checked": x.last_checked, "last_new_item": lastitem.get(x.id),
                       "spec": round(x.specificity, 2), "cred": round(x.credibility, 2),
                       "reason": x.reason} for x in rows])
st.caption(f"{len(rows)} sources shown. Tick rows, then choose an action. 'discovered' = proposed "
           "by the system and awaiting your approval.")
if table.empty:
    st.info("No sources match the filters.")
else:
    # tick box and name stay pinned on the left while the wide columns scroll sideways
    edited = st.data_editor(table, hide_index=True, width="stretch", height=420,
                            disabled=[c for c in table.columns if c != "select"],
                            column_config=col_config(table, long=("reason",), links=("url",), extra={
                                "select": st.column_config.CheckboxColumn("select", pinned=True),
                                "name": st.column_config.TextColumn("name", width=300, pinned=True)}))
    full_text_picker(table, "src_full", "name", long=("reason", "url"),
                     title="Read a source's full name, URL and reason")
    picked = edited[edited["select"]]["id"].tolist()
    a1, a2, a3, a4, a5 = st.columns(5)
    action = None
    if a1.button("Approve", icon=":material/check_circle:", disabled=not picked):
        action = "approved"
    if a2.button("Reject", icon=":material/block:", disabled=not picked):
        action = "rejected"
    if a3.button("Remove", icon=":material/delete:", disabled=not picked):
        action = "removed"
    if a4.button("Restore to discovered", icon=":material/undo:", disabled=not picked):
        action = "discovered"
    if a5.button("Re-check health", icon=":material/monitor_heart:", disabled=not picked):
        action = "probe"
    if action:
        with session() as s:
            for sid in picked:
                src = s.get(Source, int(sid))
                if action == "probe":
                    c = {"name": src.name, "url": src.url, "feed_url": src.feed_url, "alt_feed": ""}
                    if not src.url.startswith("upload://"):
                        probe(c)
                        src.health, src.last_http_status = c["health"], c.get("http_status")
                        src.last_checked = utcnow()
                else:
                    src.status = action
                s.add(src)
            s.commit()
        st.rerun()

st.divider()
with st.expander("Add a source manually", icon=":material/add:", expanded=False):
    with st.form("add_src"):
        c1, c2 = st.columns(2)
        cat = c1.selectbox("Category", CATEGORIES[:3])
        name = c2.text_input("Name", placeholder="Competitor X blog")
        url = st.text_input("Page URL", placeholder="https://...")
        feed = st.text_input("RSS/Atom feed URL (optional — auto-detected if the page advertises one)")
        entity = st.text_input("Entity being watched (competitor, regulator, community)", "")
        reason = st.text_area("Why should this be monitored?")
        ok = st.form_submit_button("Check & add", type="primary")
    if ok:
        if not url.startswith("http") or not reason.strip():
            st.error("A valid URL and a reason are required — every source must be justified.")
        else:
            existing = {_norm(x.feed_url or x.url) for x in srcs}
            if _norm(feed or url) in existing:
                st.warning("This source is already in the stack (duplicate).")
            else:
                c = {"name": name or url, "url": url, "feed_url": feed, "alt_feed": ""}
                with st.spinner("Checking robots.txt and reachability..."):
                    probe(c)
                status = "approved" if c["health"] in ("ok", "inactive") and c["robots_ok"] else "rejected"
                with session() as s:
                    s.add(Source(company_id=comp.id, category=cat, name=c["name"][:200], url=url,
                                 feed_url=c.get("feed_url", ""), entity=entity, reason=reason.strip(),
                                 specificity=0.7, credibility=0.6, recency=0.5, status=status,
                                 health=c["health"], last_checked=utcnow(),
                                 last_http_status=c.get("http_status"), robots_allowed=c["robots_ok"]))
                    s.commit()
                (st.success if status == "approved" else st.error)(
                    f"Added as **{status}** (health: {c['health']}"
                    + (", robots.txt disallows crawling" if not c["robots_ok"] else "") + ").")

st.divider()
st.subheader("Source history")
choice = st.selectbox("Source", [x.id for x in srcs], format_func=lambda i: next(
    f"#{x.id} {x.name}" for x in srcs if x.id == i)) if srcs else None
if choice:
    with session() as s:
        src = s.get(Source, choice)
        its = s.exec(select(Item).where(Item.source_id == choice).order_by(Item.discovered_at.desc())
                     .limit(50)).all()
    st.write(f"**{src.name}** — status `{src.status}`, health `{src.health}`, HTTP {src.last_http_status}, "
             f"failures {src.fail_count}, robots allowed: {src.robots_allowed}")
    st.write(f"Reason: {src.reason}")
    if its:
        grid(pd.DataFrame([{"discovered": i.discovered_at, "published": i.published_at,
                            "title": i.title, "duplicate_of": i.duplicate_of, "url": i.url,
                            "snippet": i.snippet} for i in its]),
             key=f"hist_{choice}", long=("title", "snippet"), links=("url",))
    else:
        st.caption("No items collected from this source yet.")

st.subheader("Duplicates removed")
with session() as s:
    dup_items = s.exec(select(Item).where(Item.company_id == comp.id, Item.duplicate_of != None)  # noqa: E711
                       .order_by(Item.discovered_at.desc()).limit(100)).all()
    originals = {i.id: i for i in s.exec(select(Item).where(Item.id.in_([d.duplicate_of for d in dup_items])))}
st.caption("Items reporting a development we already had (same URL, near-identical headline, or the "
           "same event from another outlet — kept as corroborating evidence, not double-counted).")
if dup_items:
    grid(pd.DataFrame([{"duplicate": d.title, "same as": originals.get(d.duplicate_of).title
                        if originals.get(d.duplicate_of) else d.duplicate_of, "duplicate_url": d.url}
                       for d in dup_items]),
         key="dups_grid", long=("duplicate", "same as"), links=("duplicate_url",))
else:
    st.caption("None yet.")
