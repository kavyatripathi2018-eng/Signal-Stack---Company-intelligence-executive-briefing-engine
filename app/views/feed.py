import json
from datetime import date, datetime, timedelta

import streamlit as st

from app.common import current_company, progress_box, STATUS_ICON, page_header
from core.analysis import ranked_signals, analyse_company
from core.pipeline import run_monitor

comp = current_company()
page_header("Intelligence Feed", "Every development the system collected and analysed. *Evidence* = what the source says. "
           "*Interpretation* = the system's analysis. Verification comes from source type and "
           "independent corroboration, never from AI confidence.", "feed", "Intelligence")

c1, c2 = st.columns([1, 1])
if c1.button("Crawl sources & analyse now", icon=":material/sync:"):
    box, progress = progress_box("Monitoring run...")
    try:
        run_monitor(comp.id, trigger="manual", progress=progress)
        box.update(label="Monitoring run complete", state="complete")
    except Exception as e:
        box.update(label="Failed", state="error")
        st.exception(e)
if c2.button("Analyse un-analysed items only", icon=":material/psychology:"):
    box, progress = progress_box("Analysing...")
    analyse_company(comp.id, progress=progress)
    box.update(label="Done", state="complete")

rows = ranked_signals(comp.id, only_significant=False)
if not rows:
    st.info("No analysed developments yet. Build the Signal Stack, then crawl.")
    st.stop()

with st.sidebar:
    st.subheader("Filters")
    cats = st.multiselect("Category", ["customers", "competitors", "market", "internal"],
                          default=["customers", "competitors", "market", "internal"])
    entities = sorted({sig.entity for sig, it, src in rows if it.category == "competitors" and sig.entity})
    ent = st.multiselect("Competitor", entities)
    impact = st.multiselect("Impact", ["opportunity", "threat", "neutral"],
                            default=["opportunity", "threat", "neutral"])
    ver = st.multiselect("Verification", ["verified", "single_source", "unverified"],
                         default=["verified", "single_source", "unverified"])
    min_rel = st.slider("Min. relevance", 0.0, 1.0, 0.0, 0.05)
    min_score = st.slider("Min. score", 0, 100, 0, 5)
    mat = st.radio("Materiality", ["All significant", "Material only", "Include filtered noise"])
    dmin = min((it.published_at or it.discovered_at).date() for _, it, _ in rows)
    dr = st.date_input("Date range (published)", (dmin, date.today()))
    order = st.radio("Order", ["Newest first", "Highest score first"])

def keep(sig, it):
    d = (it.published_at or it.discovered_at).date()
    if it.category not in cats or sig.impact_type not in impact or sig.verified not in ver:
        return False
    if ent and sig.entity not in ent:
        return False
    if sig.relevance < min_rel or sig.final_score < min_score:
        return False
    if mat == "All significant" and not sig.significant:
        return False
    if mat == "Material only" and sig.materiality != "material":
        return False
    if isinstance(dr, tuple) and len(dr) == 2 and not (dr[0] <= d <= dr[1]):
        return False
    return True

sel = [r for r in rows if keep(r[0], r[1])]
if order == "Newest first":
    sel.sort(key=lambda r: r[1].published_at or r[1].discovered_at, reverse=True)
st.write(f"**{len(sel)}** developments shown of {len(rows)} analysed.")

for sig, it, src in sel[:200]:
    icon = {"opportunity": "🟢", "threat": "🔴"}.get(sig.impact_type, "⚪")
    with st.container(border=True):
        h1, h2 = st.columns([5, 1])
        h1.markdown(f"{icon} **[{it.title}]({it.url})**")
        h2.metric("Score", sig.final_score)
        pub = it.published_at.strftime("%Y-%m-%d") if it.published_at else "n/a"
        st.caption(f"{it.category} · {sig.entity} · published {pub} · discovered "
                   f"{it.discovered_at:%Y-%m-%d} · via {src.name} · "
                   f"{STATUS_ICON.get(sig.verified, '')} {sig.verified} · {sig.materiality}"
                   + ("" if sig.significant else " · ⚠️ filtered as not significant"))
        st.markdown(f"**Evidence:** {sig.what_happened}")
        if sig.customer_quote:
            st.markdown(f"> “{sig.customer_quote}”")
        st.markdown(f"**Interpretation — why it matters ({sig.business_area}):** {sig.why_it_matters}")
        if sig.recommended_action:
            st.markdown(f"**Consider:** {sig.recommended_action}")
        with st.expander("Why this score / evidence"):
            st.write(sig.score_explanation)
            st.write(f"Source reliability **{sig.source_reliability:.2f}** · Evidence strength "
                     f"**{sig.evidence_strength:.2f}** · Strategic relevance **{sig.strategic_relevance:.2f}** "
                     "(separate measures)")
            if it.snippet:
                st.caption(f"Snippet: {it.snippet[:500]}")
            more = json.loads(sig.corroborating_urls or "[]")
            if more:
                st.write("Also reported by:")
                for u in more:
                    st.write(f"- {u}")
