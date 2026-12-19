"""Internal intelligence: CRM exports, feedback, call/meeting transcripts, support logs, reports.
Supports CSV, Excel, PDF and text. Extracts objections, lost-deal reasons, product requests, sales
patterns, operational issues and emerging risks - each backed by a verbatim quote that is checked
against the file text."""
import io, json

import pandas as pd
from pypdf import PdfReader
from rapidfuzz import fuzz

from core.db import session
from core.llm import chat_json
from db.models import InternalDoc

MAX_CHARS = 14000
KEYS = ["objections", "lost_deal_reasons", "product_requests", "sales_patterns", "operational_issues",
        "emerging_risks"]

SYSTEM = """You analyse a company's internal business data (CRM export, feedback, sales/meeting
transcript, support log or report). Extract only what the data shows. For each category return up to 6
points; each point: {"point": str, "frequency": str (e.g. "7 of 40 rows", "mentioned 3 times", or ""),
"evidence_quote": a short VERBATIM quote copied exactly from the data}. Use [] when a category has no
evidence. Never invent numbers.
Return JSON {"doc_kind": str, "summary": str, "objections": [...], "lost_deal_reasons": [...],
"product_requests": [...], "sales_patterns": [...], "operational_issues": [...], "emerging_risks": [...]}"""


def extract_text(filename: str, data: bytes) -> tuple[str, str]:
    """Returns (kind, text)."""
    name = filename.lower()
    if name.endswith(".csv"):
        df = pd.read_csv(io.BytesIO(data), on_bad_lines="skip")
        return "csv", _df_text(df)
    if name.endswith((".xlsx", ".xls")):
        sheets = pd.read_excel(io.BytesIO(data), sheet_name=None)
        return "excel", "\n\n".join(f"## Sheet: {k}\n{_df_text(v)}" for k, v in sheets.items())
    if name.endswith(".pdf"):
        reader = PdfReader(io.BytesIO(data))
        return "pdf", "\n".join((p.extract_text() or "") for p in reader.pages)
    if name.endswith((".txt", ".md", ".vtt", ".srt", ".json")):
        return "text", data.decode("utf-8", errors="ignore")
    raise ValueError("Unsupported file type. Use CSV, Excel, PDF or text.")


def _df_text(df: pd.DataFrame) -> str:
    df = df.dropna(how="all")
    head = f"{len(df)} rows; columns: {list(df.columns)}\n"
    counts = []
    for c in df.columns:          # value counts of categorical columns reveal patterns cheaply
        if (df[c].dtype == object or pd.api.types.is_string_dtype(df[c])) and 1 < df[c].nunique() <= 25:
            vc = df[c].value_counts().head(10)
            counts.append(f"{c}: " + ", ".join(f"{k}={v}" for k, v in vc.items()))
    body = df.head(150).to_csv(index=False)
    return head + ("Value counts:\n" + "\n".join(counts) + "\n\n" if counts else "") + body


def analyse_upload(company_id: int, filename: str, data: bytes) -> int:
    kind, text = extract_text(filename, data)
    if not text.strip():
        raise ValueError("No text could be extracted from this file.")
    res = chat_json(SYSTEM, f"FILE: {filename} ({kind})\n\n{text[:MAX_CHARS]}", temperature=0.1)
    low = text.lower()
    for k in KEYS:
        pts = []
        for p in res.get(k) or []:
            if not isinstance(p, dict) or not p.get("point"):
                continue
            q = (p.get("evidence_quote") or "").strip()
            p["quote_verified"] = bool(q) and fuzz.partial_ratio(q.lower(), low) >= 90
            pts.append(p)
        res[k] = pts
    res["truncated"] = len(text) > MAX_CHARS
    with session() as s:
        d = InternalDoc(company_id=company_id, filename=filename, kind=res.get("doc_kind") or kind,
                        text=text[:200000], insights_json=json.dumps(res, ensure_ascii=False))
        s.add(d)
        s.commit()
        s.refresh(d)
        return d.id
