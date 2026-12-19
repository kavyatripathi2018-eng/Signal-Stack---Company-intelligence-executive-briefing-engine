import sys; sys.path.insert(0, ".")
from sqlmodel import select
from core.db import init_db, session
from core.interview import next_question, submit_answer, TOTAL_QUESTIONS
from db.models import Company

init_db()
with session() as s:
    company = s.exec(select(Company).where(Company.name == (next((a for a in sys.argv[1:] if not a.startswith("--")), "MeetUniversity")))).first()
cid = company.id

while True:
    q = next_question(cid)
    if q is None:
        break
    tag = " (follow-up)" if q.is_followup else ""
    print(f"\nQ{q.idx}/{TOTAL_QUESTIONS}{tag} [{q.topic}]\n{q.question}\n  why: {q.why_asked}")
    ans = input("Answer (type 's' to skip): ").strip()
    submit_answer(q.id, ans, skipped=(ans.lower() == "s"))
print("\nInterview complete.")