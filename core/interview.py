"""Adaptive founder interview: one question at a time, 10 total, remembers answers."""
from rapidfuzz import fuzz
from sqlmodel import select
from core.db import session
from core.llm import chat_json
from db.models import Company, ProfileItem, InterviewQA, utcnow

TOTAL_QUESTIONS = 10

COVERAGE = [
    "business lines & revenue streams",
    "highest-value customer segments",
    "current customer problems & unmet needs",
    "why customers choose this company over alternatives",
    "important competitors or substitutes",
    "major industry/market/regulatory changes",
    "developments that could materially affect the business",
    "growth priorities for the next 6-12 months",
    "internal business information that should influence decisions",
    "decisions the intelligence system should help the founder make",
]

SYSTEM = f"""You are a sharp business-intelligence consultant interviewing a founder to configure a
company-specific monitoring system. Ask exactly ONE question at a time.
Rules:
- Tailor every question to THIS company's business, industry and research profile; never generic.
- Use the profile's open_questions and unverified assumptions to decide what to ask; do not ask
  about things already marked verified or already answered.
- Never repeat or rephrase an earlier question. Respect skipped questions: do not re-ask them.
- If the previous answer was vague, thin, or revealed something important, you MAY ask one
  follow-up (is_followup=true) instead of moving to a new topic. Never two follow-ups in a row.
- Over the interview, cover these areas (not necessarily in order): {COVERAGE}
- Prefer questions whose answers will change WHICH sources we monitor (communities, competitors,
  regulators, internal data) or how we rank signals.
- Keep the question under 40 words, concrete, answerable in a few sentences.
Return JSON: {{"topic": str, "covers": one exact string from the coverage list above,
"question": str, "why_asked": str (one line: how the answer improves monitoring),
"is_followup": bool}}"""


def _profile_text(s, company_id):
    c = s.get(Company, company_id)
    items = s.exec(select(ProfileItem).where(ProfileItem.company_id == company_id)).all()
    lines = [f"Company: {c.name} ({c.website})", f"Summary: {c.summary}"]
    for p in items:
        if p.status == "founder":
            continue
        lines.append(f"- [{p.section}|{p.status}] {p.label}: {p.value}")
    return "\n".join(lines)


def _history(s, company_id):
    return s.exec(select(InterviewQA).where(InterviewQA.company_id == company_id)
                  .order_by(InterviewQA.idx)).all()


def _fmt_history(qas):
    if not qas:
        return "(none yet)"
    out = []
    for q in qas:
        a = "SKIPPED by founder" if q.skipped else (q.answer or "(unanswered)")
        out.append(f"Q{q.idx} [{q.topic}]: {q.question}\nA{q.idx}: {a}")
    return "\n".join(out)


def pending_question(company_id):
    """The currently open (unanswered, unskipped) question, if any."""
    with session() as s:
        for q in _history(s, company_id):
            if not q.answer and not q.skipped:
                return q
    return None


def next_question(company_id):
    """Return the open question, or generate the next one. None when the interview is complete."""
    open_q = pending_question(company_id)
    if open_q:
        return open_q
    with session() as s:
        qas = _history(s, company_id)
        if len(qas) >= TOTAL_QUESTIONS:
            return None
        idx = len(qas) + 1
        prev_followup = bool(qas and qas[-1].is_followup)
        covered = {q.covers for q in qas if q.covers}
        remaining_q = TOTAL_QUESTIONS - len(qas)
        uncovered = [c for c in COVERAGE if c not in covered]
        must = (f" Areas NOT yet covered: {uncovered}. "
                + ("You have as many questions left as uncovered areas, so you MUST pick one of them now."
                   if len(uncovered) >= remaining_q else "Prefer an uncovered area."))
        user = (f"{_profile_text(s, company_id)}\n\nInterview so far:\n{_fmt_history(qas)}\n\n"
                f"This will be question {idx} of {TOTAL_QUESTIONS}.{must}"
                + (" The previous question was a follow-up, so do NOT ask another follow-up." if prev_followup else "")
                + (" This is the final question: it must ask which decisions the founder wants this system to help with." if idx == TOTAL_QUESTIONS else ""))
        asked = [q.question for q in qas]
        result = chat_json(SYSTEM, user, temperature=0.5, use_cache=False)
        # repeat guard: one retry if too similar to an earlier question
        if any(fuzz.token_set_ratio(result["question"], a) > 80 for a in asked):
            result = chat_json(SYSTEM, user + "\nYour last attempt repeated an earlier question. "
                               "Ask about a DIFFERENT area.", temperature=0.8, use_cache=False)
        qa = InterviewQA(company_id=company_id, idx=idx, topic=result.get("topic", ""),
                         question=result["question"], why_asked=result.get("why_asked", ""),
                         is_followup=bool(result.get("is_followup")) and not prev_followup,
                         covers=result.get("covers", ""))
        s.add(qa)
        s.commit()
        s.refresh(qa)
        return qa


def _upsert_profile(s, qa: InterviewQA):
    label = f"Q{qa.idx}: {qa.question}"
    existing = s.exec(select(ProfileItem).where(ProfileItem.company_id == qa.company_id,
                                                ProfileItem.status == "founder",
                                                ProfileItem.label == label)).first()
    if qa.skipped or not qa.answer.strip():
        if existing:
            s.delete(existing)
        return
    if existing:
        existing.value, existing.updated_at = qa.answer, utcnow()
    else:
        s.add(ProfileItem(company_id=qa.company_id, section=f"founder:{qa.topic}", label=label,
                          value=qa.answer, status="founder"))


def submit_answer(qa_id: int, answer: str = "", skipped: bool = False):
    """Save an answer (or skip) and sync it into the company profile. Also used for later edits."""
    with session() as s:
        qa = s.get(InterviewQA, qa_id)
        qa.skipped = skipped
        qa.answer = "" if skipped else answer.strip()
        qa.answered_at = utcnow()
        s.add(qa)
        _upsert_profile(s, qa)
        s.commit()


def reset_interview(company_id):
    with session() as s:
        for q in _history(s, company_id):
            s.delete(q)
        for p in s.exec(select(ProfileItem).where(ProfileItem.company_id == company_id,
                                                  ProfileItem.status == "founder")):
            s.delete(p)
        s.commit()