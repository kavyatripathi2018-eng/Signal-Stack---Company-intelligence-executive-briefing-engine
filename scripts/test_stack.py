import sys; sys.path.insert(0, ".")
from sqlmodel import select
from core.db import init_db, session
from core.discovery import build_signal_stack, CATEGORIES
from db.models import Company, Source, ProfileItem

init_db()
with session() as s:
    cid = s.exec(select(Company).where(Company.name == (next((a for a in sys.argv[1:] if not a.startswith("--")), "MeetUniversity")))).first().id

stats = build_signal_stack(cid, rebuild=True)
print("\n=== SUMMARY ===")
for k, v in stats.items():
    print(f"{k}: {v}")

with session() as s:
    for cat in CATEGORIES:
        rows = s.exec(select(Source).where(Source.company_id == cid, Source.category == cat)).all()
        print(f"\n=== {cat.upper()} ({len(rows)}) ===")
        for r in rows:
            print(f"[{r.status:10}|{r.health:8}] spec={r.specificity:.2f} cred={r.credibility:.2f} "
                  f"rec={r.recency:.2f}  {r.name}\n    {r.feed_url or r.url}\n    why: {r.reason}")
    print("\n=== COMPETITOR PROFILES ===")
    for p in s.exec(select(ProfileItem).where(ProfileItem.company_id == cid,
                                              ProfileItem.section == "competitor_profile")):
        print(f"- {p.label}: {p.value[:300]}\n    {p.source_url}")
