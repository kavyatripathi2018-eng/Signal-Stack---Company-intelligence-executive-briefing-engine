import pandas as pd
import streamlit as st
from sqlmodel import select

from app.common import current_company, progress_box, STATUS_ICON, col_config, full_text_picker, page_header
from core.audit import reassess_context
from core.db import session
from db.models import Company, ProfileItem, utcnow

comp = current_company()
page_header("Company Intelligence Profile", "✅ verified = supported by a page we fetched (link shown) · ❔ assumption = inferred, "
           "not verified · 👤 founder = given or edited by the founder. Edit any value below.", "id", "Setup")

with session() as s:
    c = s.get(Company, comp.id)
new_summary = st.text_area("Company summary", c.summary, height=100)
if new_summary != c.summary and st.button("Save summary"):
    with session() as s:
        c = s.get(Company, comp.id)
        c.summary = new_summary
        s.add(c)
        s.commit()
    st.success("Saved.")

with session() as s:
    items = s.exec(select(ProfileItem).where(ProfileItem.company_id == comp.id)
                   .order_by(ProfileItem.section, ProfileItem.id)).all()

groups = {"Research profile": [p for p in items if not p.section.startswith(("founder", "competitor_profile"))],
          "Founder interview answers": [p for p in items if p.section.startswith("founder:")
                                        and p.section != "founder:context_update"],
          "Competitor profiles": [p for p in items if p.section == "competitor_profile"],
          "Business-context updates": [p for p in items if p.section == "founder:context_update"]}

for title, rows in groups.items():
    st.subheader(f"{title} ({len(rows)})")
    if not rows:
        st.caption("None yet.")
        continue
    data = pd.DataFrame([{"id": p.id, "status": f"{STATUS_ICON.get(p.status, '')} {p.status}",
                          "section": p.section.replace("founder:", ""), "label": p.label,
                          "value": p.value, "source": p.source_url} for p in rows])
    edited = st.data_editor(data, key=f"ed_{title}", hide_index=True, width="stretch",
                            disabled=["id", "status", "section", "source"],
                            column_config=col_config(data, long=("value",), links=("source",), extra={
                                "label": st.column_config.TextColumn("label", width=220, pinned=True)}))
    full_text_picker(data, f"full_{title}", "label", long=("value", "source"),
                     title="Read a value in full")
    changed = edited[(edited["value"] != data["value"]) | (edited["label"] != data["label"])]
    if len(changed) and st.button(f"Save {len(changed)} change(s)", key=f"save_{title}"):
        with session() as s:
            for _, r in changed.iterrows():
                p = s.get(ProfileItem, int(r["id"]))
                p.value, p.label, p.updated_at = r["value"], r["label"], utcnow()
                if p.status != "founder" and p.section != "competitor_profile":
                    p.status = "founder"        # founder-confirmed / corrected
                s.add(p)
            s.commit()
        st.success("Saved. Edited research items are now marked as founder input.")
        st.rerun()

st.divider()
st.subheader("Change the business context")
st.caption("E.g. a new market, a dropped product line, a new customer segment. The system will "
           "re-score every active source, retire ones that no longer fit, discover new ones and "
           "explain what changed (see Automation & Health → Context changes).")
change = st.text_area("What changed?", placeholder="We are pausing US admissions counselling and "
                      "launching a Germany & Ireland focused programme for working professionals.")
if st.button("Update Signal Stack for this change", type="primary", disabled=not change.strip()):
    box, progress = progress_box("Reassessing the Signal Stack...")
    try:
        rid = reassess_context(comp.id, change.strip(), progress=progress)
        box.update(label=f"Done — report #{rid}", state="complete")
        from db.models import AuditReport
        with session() as s:
            st.markdown(s.get(AuditReport, rid).markdown)
    except Exception as e:
        box.update(label="Failed", state="error")
        st.exception(e)
