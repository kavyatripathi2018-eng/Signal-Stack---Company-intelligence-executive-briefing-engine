import json

import streamlit as st
from sqlmodel import select

from app.common import current_company, page_header
from core.db import session
from core.internal import analyse_upload, KEYS
from db.models import InternalDoc, Source

comp = current_company()
page_header("Internal Data", "Upload CRM exports, customer feedback, sales-call or meeting transcripts, support "
           "conversations, internal reports or product feedback (CSV, Excel, PDF, text). The system "
           "extracts objections, lost-deal reasons, product requests, sales patterns and risks, each "
           "with a verbatim quote checked against the file. Results feed the Monday Brief.", "upload", "Signal Stack")

with session() as s:
    slots = s.exec(select(Source).where(Source.company_id == comp.id, Source.category == "internal",
                                        Source.status == "approved")).all()
if slots:
    st.write("**Internal sources recommended for this company:**")
    for x in slots:
        st.write(f"- **{x.name}** — {x.reason}")

files = st.file_uploader("Upload files", type=["csv", "xlsx", "xls", "pdf", "txt", "md", "vtt", "srt"],
                         accept_multiple_files=True)
if files and st.button("Analyse uploads", type="primary"):
    for f in files:
        with st.spinner(f"Analysing {f.name}..."):
            try:
                analyse_upload(comp.id, f.name, f.getvalue())
                st.success(f"{f.name} analysed.")
            except Exception as e:
                st.error(f"{f.name}: {e}")

with session() as s:
    docs = s.exec(select(InternalDoc).where(InternalDoc.company_id == comp.id)
                  .order_by(InternalDoc.uploaded_at.desc())).all()
st.divider()
st.subheader(f"Uploaded documents ({len(docs)})")
if not docs:
    st.caption("Nothing uploaded yet. Until you upload data, the brief's Internal Business "
               "Intelligence section will state that no internal data is available.")
for d in docs:
    ins = json.loads(d.insights_json or "{}")
    with st.expander(f"{d.filename} · {d.kind} · {d.uploaded_at:%Y-%m-%d %H:%M}"):
        st.write(ins.get("summary", ""))
        if ins.get("truncated"):
            st.caption("Large file: only the first part was analysed.")
        for k in KEYS:
            pts = ins.get(k) or []
            if pts:
                st.markdown(f"**{k.replace('_', ' ').title()}**")
                for p in pts:
                    flag = "✅" if p.get("quote_verified") else "⚠️ quote not found verbatim"
                    st.write(f"- {p.get('point')} {('[' + p['frequency'] + ']') if p.get('frequency') else ''}")
                    if p.get("evidence_quote"):
                        st.caption(f"“{p['evidence_quote']}” {flag}")
        if st.button("Delete", key=f"del{d.id}"):
            with session() as s:
                s.delete(s.get(InternalDoc, d.id))
                s.commit()
            st.rerun()
