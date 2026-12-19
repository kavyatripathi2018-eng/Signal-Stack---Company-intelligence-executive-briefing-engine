from zoneinfo import available_timezones

import streamlit as st

from app.common import current_company, page_header
from core.db import session
from core.pipeline import ensure_settings, company_data_counts, delete_company
from db.models import Company, Setting

comp = current_company()
page_header("Settings", "The scheduler re-reads these every 5 minutes; no restart needed.", "gear", "Operations")

st_ = ensure_settings(comp.id)
days = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
tzs = sorted(available_timezones())
with st.form("settings"):
    c1, c2, c3 = st.columns(3)
    day = c1.selectbox("Briefing day", days, index=days.index(st_.briefing_day or "mon"))
    time_ = c2.text_input("Briefing time (HH:MM)", st_.briefing_time)
    tz = c3.selectbox("Time zone", tzs, index=tzs.index(st_.timezone) if st_.timezone in tzs else tzs.index("UTC"))
    c4, c5, c6 = st.columns(3)
    mon = c4.number_input("Monitoring frequency (hours between crawls, 0 = only on brief day)", 0, 168,
                          st_.monitor_every_hours)
    ref = c5.number_input("Source refresh frequency (days between new-source discovery, 0 = off)", 0, 90,
                          st_.source_refresh_days)
    aud = c6.number_input("Monthly source-health audit: day of month", 1, 28, st_.monthly_audit_day)
    ok = st.form_submit_button("Save settings", type="primary")
if ok:
    try:
        hh, mm = time_.split(":")
        assert 0 <= int(hh) < 24 and 0 <= int(mm) < 60
    except Exception:
        st.error("Time must be HH:MM, e.g. 08:00")
        st.stop()
    with session() as s:
        row = s.get(Setting, st_.id)
        row.briefing_day, row.briefing_time, row.timezone = day, f"{int(hh):02d}:{int(mm):02d}", tz
        row.monitor_every_hours, row.source_refresh_days, row.monthly_audit_day = int(mon), int(ref), int(aud)
        s.add(row)
        s.commit()
    st.success("Saved.")

st.divider()
st.subheader("Company profile")
with st.form("company"):
    name = st.text_input("Company name", comp.name)
    url = st.text_input("Website", comp.website)
    if st.form_submit_button("Update company"):
        with session() as s:
            c = s.get(Company, comp.id)
            c.name, c.website = name.strip(), url.strip()
            s.add(c)
            s.commit()
        st.success("Updated. To change the business context (markets, segments, priorities), use "
                   "**Intelligence Profile → Change the business context** so the Signal Stack is "
                   "reassessed.")

st.divider()
with st.expander("Danger zone — delete this company", icon=":material/warning:"):
    counts = company_data_counts(comp.id)
    st.warning(f"This permanently deletes **{comp.name}** and all of its data. It cannot be undone: "
               + ", ".join(f"{v} {k}" for k, v in counts.items() if v) + ". "
               "Its scheduled jobs stop automatically within 5 minutes.")
    typed = st.text_input(f"Type the company name ({comp.name}) to confirm", key="del_confirm")
    if st.button("Delete company permanently", type="primary", disabled=typed.strip() != comp.name):
        try:
            delete_company(comp.id)
            st.session_state.pop("cid", None)
            st.success(f"{comp.name} deleted.")
            st.rerun()
        except Exception as e:
            st.error(str(e))
