"""Usage:  python scripts/test_crawl.py            -> crawl approved sources
          python scripts/test_crawl.py --approve  -> first approve reachable 'discovered' sources"""
import sys; sys.path.insert(0, ".")
from sqlmodel import select, func
from core.db import init_db, session
from core.crawler import crawl_company
from db.models import Company, Source, Item, CrawlRun

init_db()
with session() as s:
    cid = s.exec(select(Company).where(Company.name == (next((a for a in sys.argv[1:] if not a.startswith("--")), "MeetUniversity")))).first().id
    if "--approve" in sys.argv:
        n = 0
        for src in s.exec(select(Source).where(Source.company_id == cid, Source.status == "discovered")):
            if src.health == "ok" and src.specificity >= 0.45:
                src.status = "approved"; s.add(src); n += 1
        s.commit()
        print(f"Approved {n} additional reachable sources.")
    approved = s.exec(select(func.count()).select_from(Source).where(
        Source.company_id == cid, Source.status == "approved")).one()
    print(f"Approved sources (incl. internal upload slots): {approved}")

stats = crawl_company(cid)
print("\n=== CRAWL SUMMARY ===")
for k, v in stats.items():
    print(f"{k}: {v}")

with session() as s:
    total = s.exec(select(func.count()).select_from(Item).where(
        Item.company_id == cid, Item.title.not_like("[baseline]%"))).one()
    print(f"\nTotal collected records (excl. baselines): {total}   (assignment target: 30+ across companies)")
    items = s.exec(select(Item).where(Item.company_id == cid, Item.title.not_like("[baseline]%"))
                   .order_by(Item.discovered_at.desc()).limit(25)).all()
    for it in items:
        dup = f" (duplicate of #{it.duplicate_of})" if it.duplicate_of else ""
        print(f"\n#{it.id} [{it.category}] {it.published_at or 'no date'}{dup}\n  {it.title}\n  {it.url}\n  {it.snippet[:160]}")