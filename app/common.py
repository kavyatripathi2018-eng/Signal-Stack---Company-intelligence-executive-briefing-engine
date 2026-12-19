"""Shared dashboard helpers."""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402
from sqlmodel import select, func  # noqa: E402

from core.db import init_db, session  # noqa: E402
from db.models import (Company, InterviewQA, Source, Item, Signal, Brief, CrawlRun, JobRun)  # noqa: E402


@st.cache_resource
def _init():
    init_db()
    from core.pipeline import mark_stale_runs
    mark_stale_runs()
    return True


def companies():
    with session() as s:
        return s.exec(select(Company).order_by(Company.id)).all()


def current_company(required=True):
    """Sidebar company picker; returns Company or None."""
    _init()
    comps = companies()
    if not comps:
        if required:
            st.info("No company configured yet. Start in **Company Setup**.")
            st.stop()
        return None
    ids = [c.id for c in comps]
    if st.session_state.get("cid") not in ids:
        st.session_state["cid"] = ids[0]
    cid = st.sidebar.selectbox("Company", ids, index=ids.index(st.session_state["cid"]),
                               format_func=lambda i: next(c.name for c in comps if c.id == i))
    st.session_state["cid"] = cid
    return next(c for c in comps if c.id == cid)


def count(model, *where):
    with session() as s:
        return s.exec(select(func.count()).select_from(model).where(*where)).one()


def progress_box(label):
    """Context manager-ish: returns (status, progress_fn) streaming backend progress into the UI."""
    box = st.status(label, expanded=True)

    def progress(msg):
        box.write(str(msg))
    return box, progress


def pipeline_status(cid):
    """Checklist of the end-to-end workflow for the current company."""
    answered = count(InterviewQA, InterviewQA.company_id == cid,
                     (InterviewQA.answer != "") | (InterviewQA.skipped == True))  # noqa: E712
    approved = count(Source, Source.company_id == cid, Source.status == "approved", Source.category != "internal")
    items = count(Item, Item.company_id == cid, Item.title.not_like("[baseline]%"))
    signals = count(Signal, Signal.company_id == cid, Signal.significant == True)  # noqa: E712
    briefs = count(Brief, Brief.company_id == cid)
    return [("Research & profile", True, ""),
            ("Founder interview", answered >= 10, f"{answered}/10 answered or skipped"),
            ("Signal Stack built", approved > 0, f"{approved} approved external sources"),
            ("Sources crawled", items > 0, f"{items} collected records"),
            ("Developments analysed & ranked", signals > 0, f"{signals} significant signals"),
            ("Monday Brief generated", briefs > 0, f"{briefs} brief(s)")]


def df(rows, cols=None):
    d = pd.DataFrame(rows)
    return d[cols] if cols and not d.empty else d


STATUS_ICON = {"verified": "✅", "single_source": "🟡", "unverified": "⚪", "assumption": "❔",
               "founder": "👤", "ok": "🟢", "failing": "🟠", "dead": "🔴", "blocked": "⛔",
               "inactive": "💤", "unknown": "⚪", "duplicate": "♊"}


# ----------------------------------------------------------------------------- readable grids
LONG = 420     # px width for long-text columns, so the grid scrolls sideways instead of hiding text


def col_config(df, long=(), links=(), extra=None):
    """Column config: long-text columns get a wide fixed width; link columns become clickable."""
    cfg = {}
    for c in df.columns:
        if c in links:
            cfg[c] = st.column_config.LinkColumn(c, width=320)
        elif c in long:
            cfg[c] = st.column_config.TextColumn(c, width=LONG)
    cfg.update(extra or {})
    return cfg


def _full_row(row, long=()):
    with st.container(border=True):
        for k, v in row.items():
            if k == "select" or v is None or (isinstance(v, float) and pd.isna(v)) or str(v) == "":
                continue
            if k in long or len(str(v)) > 80:
                st.markdown(f"**{k}**")
                st.text(str(v))          # st.text keeps line breaks and never truncates
            else:
                st.markdown(f"**{k}:** {v}")


def grid(df, key, long=(), links=(), height=None, extra=None):
    """Read-only table: wide long-text columns + click a row to read every field in full."""
    if df.empty:
        st.caption("Nothing to show yet.")
        return
    kw = {"height": height} if height else {}
    ev = st.dataframe(df, key=key, hide_index=True, width="stretch",
                      column_config=col_config(df, long, links, extra),
                      on_select="rerun", selection_mode="single-row", **kw)
    rows = ev.selection.rows if ev and ev.selection else []
    if rows:
        _full_row(df.iloc[rows[0]].to_dict(), long)
    else:
        st.caption("Tip: scroll the table sideways, or click a row to read it in full.")


def full_text_picker(df, key, label_col, long=(), title="Read a row in full"):
    """For editable grids (no row selection): pick a row and read every field untruncated."""
    if df.empty:
        return
    with st.expander(title, icon=":material/search:"):
        i = st.selectbox("Row", range(len(df)), key=key,
                         format_func=lambda j: str(df.iloc[j][label_col])[:120])
        _full_row(df.iloc[i].to_dict(), long)


# --------------------------------------------------------------------------- icons (inline SVG, stroke)
_ICON = {
    "building": '<path d="M4 21V5a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v16M16 9h2a2 2 0 0 1 2 2v10M3 21h18"/>'
                '<path d="M8 7h4M8 11h4M8 15h4"/>',
    "id": '<rect x="3" y="5" width="18" height="14" rx="2"/><circle cx="9" cy="11" r="2"/>'
          '<path d="M6 16c.6-1.5 1.7-2 3-2s2.4.5 3 2M14 10h4M14 14h3"/>',
    "folder": '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Z"/>',
    "upload": '<path d="M12 16V4M7 9l5-5 5 5"/><path d="M4 16v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"/>',
    "feed": '<path d="M4 4h16v16H4z"/><path d="M8 8h8M8 12h8M8 16h5"/>',
    "gear": '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M4.2 4.2l2.1 2.1M17.7 17.7l2.1 2.1'
            'M2 12h3M19 12h3M4.2 19.8l2.1-2.1M17.7 6.3l2.1-2.1"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
    "chat": '<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12Z"/>',
    "layers": '<path d="m12 3 9 5-9 5-9-5 9-5Z"/><path d="m3 13 9 5 9-5"/>',
    "radar": '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><path d="M12 12 18 6"/>',
    "doc": '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8l-5-5Z"/>'
           '<path d="M14 3v5h5M9 13h6M9 17h6"/>',
    "shield": '<path d="M12 3 4 6v6c0 5 3.5 8 8 9 4.5-1 8-4 8-9V6l-8-3Z"/><path d="m9 12 2 2 4-4"/>',
    "scale": '<path d="M12 4v16M5 20h14M7 8l-3 6h6L7 8Zm10 0-3 6h6l-3-6ZM7 8h10"/>',
    "rank": '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
    "pulse": '<path d="M3 12h4l3-7 4 14 3-7h4"/>',
    "leaf": '<path d="M5 19c0-9 6-14 15-14 0 9-5 15-14 15"/><path d="M5 19 13 11"/>',
    "robot": '<rect x="4" y="8" width="16" height="12" rx="3"/><path d="M12 4v4M9 14h.01M15 14h.01"/>',
    "link": '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/>'
            '<path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
    "arrow": '<path d="M5 12h14M13 6l6 6-6 6"/>',
}


def icon(name, size=20):
    return (f'<svg width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
            f'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">{_ICON[name]}</svg>')


def page_header(title, subtitle="", icon_name="doc", section=""):
    """Consistent page header used on every page (matches the Welcome page style)."""
    sub = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", subtitle or "")
    sub = re.sub(r"\*(.+?)\*", r"<i>\1</i>", sub)
    sub = re.sub(r"`(.+?)`", r"<code>\1</code>", sub)
    subtitle = sub
    st.markdown(f"""<div class="ph"><div class="ph-ic">{icon(icon_name, 22)}</div><div>
<div class="ph-k">{section}</div><h1>{title}</h1>{f'<p>{subtitle}</p>' if subtitle else ''}</div></div>""",
                unsafe_allow_html=True)
