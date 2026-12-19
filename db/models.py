"""Database schema (SQLModel -> SQLite). Tables are created by core.db.init_db()."""
from datetime import datetime, timezone
from pydantic import NaiveDatetime
from typing import Optional
from sqlmodel import SQLModel, Field

def utcnow() -> NaiveDatetime:
    """Naive UTC timestamps everywhere (SQLite stores no timezone)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)

class Company(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    website: str
    summary: str = ""
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class ProfileItem(SQLModel, table=True):
    """One fact/assumption/answer in the company intelligence profile."""
    id: Optional[int] = Field(default=None, primary_key=True)
    company_id: int = Field(index=True)
    section: str            # products, segments, positioning, competitors_hint, ...
    label: str
    value: str
    status: str = "assumption"   # verified | assumption | founder
    source_url: str = ""
    updated_at: NaiveDatetime = Field(default_factory=utcnow)


class InterviewQA(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    company_id: int = Field(index=True)
    idx: int
    topic: str = ""
    question: str
    why_asked: str = ""
    is_followup: bool = False
    covers: str = ""
    answer: str = ""
    skipped: bool = False
    answered_at: Optional[NaiveDatetime] = None


class Source(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    company_id: int = Field(index=True)
    category: str           # customers | competitors | market | internal
    name: str
    url: str
    feed_url: str = ""
    entity: str = ""        # competitor name, subreddit, regulator...
    reason: str = ""
    specificity: float = 0
    recency: float = 0
    credibility: float = 0
    status: str = "discovered"   # discovered | approved | rejected | removed
    health: str = "unknown"      # ok | failing | dead | inactive | duplicate | unknown
    last_checked: Optional[NaiveDatetime] = None
    last_http_status: Optional[int] = None
    fail_count: int = 0
    robots_allowed: bool = True
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class CrawlRun(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    company_id: int = Field(index=True)
    kind: str = "weekly"    # weekly | monthly_audit | manual
    started_at: NaiveDatetime = Field(default_factory=utcnow)
    finished_at: Optional[NaiveDatetime] = None
    status: str = "running"  # running | success | partial | failed
    sources_checked: int = 0
    new_items: int = 0
    error: str = ""


class Item(SQLModel, table=True):
    """A collected record (raw evidence)."""
    id: Optional[int] = Field(default=None, primary_key=True)
    company_id: int = Field(index=True)
    source_id: int = Field(index=True)
    url: str
    title: str = ""
    published_at: Optional[NaiveDatetime] = None
    discovered_at: NaiveDatetime = Field(default_factory=utcnow)
    content_hash: str = Field(index=True)
    snippet: str = ""
    text: str = ""
    category: str = ""
    duplicate_of: Optional[int] = None
    analysed: bool = False


class Signal(SQLModel, table=True):
    """LLM analysis of an Item. Evidence (Item) and interpretation are kept apart."""
    id: Optional[int] = Field(default=None, primary_key=True)
    company_id: int = Field(index=True)
    item_id: int = Field(index=True)
    what_happened: str = ""          # evidence-based
    event_date: str = ""
    verified: str = "unverified"     # verified | single_source | unverified
    why_it_matters: str = ""         # interpretation
    business_area: str = ""
    impact_type: str = "neutral"     # opportunity | threat | neutral
    urgency: int = 1                 # 1-5
    recommended_action: str = ""
    # three separate measures (never merged into "confidence")
    source_reliability: float = 0
    evidence_strength: float = 0
    strategic_relevance: float = 0
    # ranking components 0-1
    relevance: float = 0
    impact: float = 0
    recency: float = 0
    novelty: float = 0
    final_score: float = 0
    score_explanation: str = ""
    entity: str = ""
    significant: bool = True
    materiality: str = "general"     # material | general
    customer_quote: str = ""         # verbatim customer language from the evidence
    source_credibility: float = 0
    corroboration: int = 0           # independent other domains reporting the same development
    corroborating_urls: str = ""     # JSON list of other links reporting the same event
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class Brief(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    company_id: int = Field(index=True)
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    period_start: Optional[NaiveDatetime] = None
    period_end: Optional[NaiveDatetime] = None
    markdown: str = ""
    trigger: str = "manual"
    stats_json: str = ""


class ActionItem(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    company_id: int = Field(index=True)
    brief_id: Optional[int] = None
    action: str
    reason: str = ""
    owner: str = ""
    priority: str = "medium"
    status: str = "open"     # open | in_progress | done


class InternalDoc(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    company_id: int = Field(index=True)
    filename: str
    kind: str = ""
    text: str = ""
    insights_json: str = ""
    uploaded_at: NaiveDatetime = Field(default_factory=utcnow)


class Setting(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    company_id: int = Field(index=True)
    briefing_day: str = "mon"
    briefing_time: str = "08:00"
    timezone: str = "Asia/Kolkata"
    monitor_every_hours: int = 24
    source_refresh_days: int = 7
    monthly_audit_day: int = 1


class LLMCache(SQLModel, table=True):
    key: str = Field(primary_key=True)
    response: str
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class JobRun(SQLModel, table=True):
    """Log of every automated or manual job, so failures are visible in the dashboard."""
    id: Optional[int] = Field(default=None, primary_key=True)
    company_id: Optional[int] = Field(default=None, index=True)
    job: str                 # weekly_brief | monitor | monthly_audit | context_reassess
    trigger: str = "manual"  # manual | scheduled
    started_at: NaiveDatetime = Field(default_factory=utcnow)
    finished_at: Optional[NaiveDatetime] = None
    status: str = "running"  # running | success | partial | failed | missed
    detail: str = ""
    error: str = ""


class AuditReport(SQLModel, table=True):
    """Monthly source-health audits and context-change reassessments."""
    id: Optional[int] = Field(default=None, primary_key=True)
    company_id: int = Field(index=True)
    kind: str = "monthly_audit"   # monthly_audit | context_change
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    markdown: str = ""
    data_json: str = ""
