"""Initial company research: fetch site pages + web search, then have the LLM build a profile
where every item is tagged verified (with a source URL we actually fetched) or assumption."""
import re
from urllib.parse import urljoin, urlparse
from bs4 import BeautifulSoup  # installed as a trafilatura dependency path? see requirements note
import trafilatura
from ddgs import DDGS
from sqlmodel import select, delete
from core import config
from core.db import session
from core.http import polite_get
from core.llm import chat_json
from db.models import Company, ProfileItem

KEY_PATHS = re.compile(r"about|product|service|solution|pricing|customer|student|universit|"
                       r"institution|how-it-works|blog|news|case-stud|faq|partner", re.I)


def _page_text(url: str):
    r, why = polite_get(url)
    if not r or r.status_code != 200:
        return None, None
    text = trafilatura.extract(r.text, include_links=False) or ""
    return r.text, text[: config.MAX_PAGE_CHARS // 2]


def fetch_site(website: str, max_pages: int = 6):
    """Fetch homepage + the most relevant internal pages. Returns {url: text}."""
    pages = {}
    html, text = _page_text(website)
    if not html:
        return pages
    pages[website] = text
    soup = BeautifulSoup(html, "html.parser")
    host = urlparse(website).netloc
    links = []
    for a in soup.find_all("a", href=True):
        u = urljoin(website, a["href"]).split("#")[0]
        if urlparse(u).netloc == host and KEY_PATHS.search(u) and u not in pages and u not in links:
            links.append(u)
    for u in links[: max_pages - 1]:
        _, t = _page_text(u)
        if t:
            pages[u] = t
    return pages


def web_context(name: str, website: str, n: int = 6):
    out = []
    host = urlparse(website).netloc
    queries = [f"{name} company what they do", f"{name} reviews students OR customers",
               f"{name} competitors alternatives", f"{host} news"]
    try:
        with DDGS() as d:
            for q in queries:
                for r in d.text(q, max_results=n // 2 + 1) or []:
                    out.append({"title": r.get("title", ""), "url": r.get("href", ""),
                                "snippet": r.get("body", "")})
    except Exception:
        pass
    return out


SYSTEM = """You are a business research analyst. Build a company intelligence profile ONLY from the
provided material. Rules:
- status "verified" ONLY if directly supported by a provided page or search snippet; then source_url MUST be that exact URL.
- Otherwise status "assumption" with source_url "".
- Never invent facts, numbers, customers or competitors.
Return JSON: {"summary": str, "items": [{"section": one of
["business_model","products_services","customer_segments","positioning","geography",
 "revenue_streams","known_competitors_or_substitutes","industry_context","open_questions"],
 "label": str, "value": str, "status": "verified"|"assumption", "source_url": str}]}
"open_questions" are things you could not determine and should ask the founder."""


def research_company(name: str, website: str) -> int:
    pages = fetch_site(website)
    ctx = web_context(name, website)
    material = "\n\n".join(f"[PAGE {u}]\n{t}" for u, t in pages.items())
    material += "\n\n" + "\n".join(f"[SEARCH {c['url']}] {c['title']} - {c['snippet']}" for c in ctx)
    result = chat_json(SYSTEM, f"Company: {name}\nWebsite: {website}\n\n{material[:30000]}")

    allowed_urls = set(pages) | {c["url"] for c in ctx}
    with session() as s:
        comp = s.exec(select(Company).where(Company.website == website)).first()
        if not comp:
            comp = Company(name=name, website=website)
            s.add(comp)
            s.commit()
            s.refresh(comp)
        comp.summary = result.get("summary", "")
        s.exec(delete(ProfileItem).where(ProfileItem.company_id == comp.id,
                                         ProfileItem.status != "founder"))
        for it in result.get("items", []):
            status, src = it.get("status", "assumption"), it.get("source_url", "")
            if status == "verified" and src not in allowed_urls:   # guard against hallucinated sources
                status, src = "assumption", ""
            s.add(ProfileItem(company_id=comp.id, section=it.get("section", "other"),
                              label=it.get("label", ""), value=it.get("value", ""),
                              status=status, source_url=src))
        s.commit()
        return comp.id
