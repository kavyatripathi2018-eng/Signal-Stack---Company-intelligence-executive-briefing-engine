import sys; sys.path.insert(0, ".")
from sqlmodel import select
from core.db import init_db, session
from core.research import research_company
from db.models import ProfileItem

init_db()
cid = research_company("MeetUniversity", "https://www.meetuniversity.com")
with session() as s:
    for p in s.exec(select(ProfileItem).where(ProfileItem.company_id == cid)):
        tag = "✔" if p.status == "verified" else "?"
        print(f"[{tag}] {p.section:28} {p.label}: {p.value[:90]}  {p.source_url}")
