"""Core data model.

The backbone is provenance. Nothing the platform asserts is free-floating:

  Evidence   a source (data, publication, report, testimony) with its metadata
  Fact       one statement about the community or problem, entered by a person,
             classed by how it is known and optionally tied to Evidence
  StageRun   the output of one pipeline stage, with the ids it was allowed to cite
  AuditEvent append-only trail from input to recommendation
"""
import datetime as dt

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

from .config import settings

# How a statement is known. "missing" is recorded explicitly so a gap is never mistaken for a fact.
PROVENANCE = {
    "verified": "Verified against a cited source or direct measurement",
    "historical": "Was true at a past date; may no longer hold",
    "estimated": "Estimate or projection",
    "community_reported": "Reported by community members or stakeholders",
    "missing": "Known to be unknown",
}

EVIDENCE_KINDS = {
    "primary_data": "Primary data (collected for this purpose)",
    "secondary_data": "Secondary data (routine or survey data)",
    "published_research": "Published research",
    "institutional_report": "Institutional or programme report",
    "policy_document": "Policy or official document",
    "news": "News report",
    "community_testimony": "Community testimony",
    "expert_opinion": "Expert opinion",
}
# Kinds that count as measurement when deciding whether a problem is supported by evidence.
MEASURED_KINDS = ("primary_data", "secondary_data", "published_research", "institutional_report")

GEO_SCOPES = ["community", "municipality", "district", "province", "national", "other_country", "global", "unknown"]
LOCAL_SCOPES = ("community", "municipality", "district")


def now():
    return dt.datetime.utcnow()


class Base(DeclarativeBase):
    pass


class Investigation(Base):
    __tablename__ = "investigations"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(300))
    country: Mapped[str] = mapped_column(String(100), default="Nepal")
    province: Mapped[str] = mapped_column(String(100), default="")
    district: Mapped[str] = mapped_column(String(100), default="")
    municipality: Mapped[str] = mapped_column(String(150), default="")
    community: Mapped[str] = mapped_column(String(200), default="")
    reported_concern: Mapped[str] = mapped_column(Text)
    reported_by: Mapped[str] = mapped_column(String(300), default="")
    target_population: Mapped[str] = mapped_column(String(300), default="")
    objectives: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)

    evidence = relationship("Evidence", back_populates="investigation", cascade="all, delete-orphan")
    facts = relationship("Fact", back_populates="investigation", cascade="all, delete-orphan")
    runs = relationship("StageRun", back_populates="investigation", cascade="all, delete-orphan")
    reviews = relationship("Review", back_populates="investigation", cascade="all, delete-orphan")

    @property
    def place(self):
        parts = [self.community, self.municipality, self.district, self.province, self.country]
        return ", ".join(p for p in parts if p)


class Evidence(Base):
    __tablename__ = "evidence"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    investigation_id: Mapped[int] = mapped_column(ForeignKey("investigations.id"), index=True)
    kind: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(600))
    author_org: Mapped[str] = mapped_column(String(600), default="")
    published: Mapped[str] = mapped_column(String(40), default="")      # date or year as given by the source
    url: Mapped[str] = mapped_column(String(600), default="")
    geo_scope: Mapped[str] = mapped_column(String(30), default="unknown")
    population: Mapped[str] = mapped_column(String(300), default="")
    methodology: Mapped[str] = mapped_column(String(300), default="")
    limitations: Mapped[str] = mapped_column(Text, default="")
    excerpt: Mapped[str] = mapped_column(Text, default="")
    origin: Mapped[str] = mapped_column(String(30), default="user")     # user | upload | reference_corpus
    reference_doc: Mapped[str] = mapped_column(String(120), default="") # corpus doc key when origin is reference_corpus
    verified: Mapped[bool] = mapped_column(Boolean, default=False)      # a person has checked it against the source
    last_verified: Mapped[str] = mapped_column(String(40), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)

    investigation = relationship("Investigation", back_populates="evidence")

    @property
    def ref(self):
        return "E%d" % self.id


class Fact(Base):
    """One human-entered statement. `section` and `key` place it in the pipeline (see pipeline/stages.py)."""
    __tablename__ = "facts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    investigation_id: Mapped[int] = mapped_column(ForeignKey("investigations.id"), index=True)
    section: Mapped[str] = mapped_column(String(40), index=True)
    key: Mapped[str] = mapped_column(String(60))
    statement: Mapped[str] = mapped_column(Text)
    provenance: Mapped[str] = mapped_column(String(30), default="community_reported")
    as_of: Mapped[str] = mapped_column(String(40), default="")
    evidence_id: Mapped[int] = mapped_column(ForeignKey("evidence.id"), nullable=True)
    details: Mapped[dict] = mapped_column(JSON, default=dict)           # structured extras (historical projects)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)

    investigation = relationship("Investigation", back_populates="facts")
    evidence = relationship("Evidence")

    @property
    def ref(self):
        return "F%d" % self.id


class StageRun(Base):
    __tablename__ = "stage_runs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    investigation_id: Mapped[int] = mapped_column(ForeignKey("investigations.id"), index=True)
    stage: Mapped[str] = mapped_column(String(40), index=True)
    status: Mapped[str] = mapped_column(String(20), default="running")  # running|complete|partial|unavailable|failed
    mode: Mapped[str] = mapped_column(String(40), default="")           # e.g. "anthropic:claude-opus-5-5" or "structured-only"
    output: Mapped[dict] = mapped_column(JSON, default=dict)
    inputs: Mapped[dict] = mapped_column(JSON, default=dict)            # refs available to this run, for the audit trail
    note: Mapped[str] = mapped_column(Text, default="")
    started_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    finished_at: Mapped[dt.datetime] = mapped_column(DateTime, nullable=True)

    investigation = relationship("Investigation", back_populates="runs")


class Review(Base):
    """Qualified human review. Intervention outputs stay marked unreviewed until one is recorded."""
    __tablename__ = "reviews"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    investigation_id: Mapped[int] = mapped_column(ForeignKey("investigations.id"), index=True)
    stage: Mapped[str] = mapped_column(String(40))
    run_id: Mapped[int] = mapped_column(Integer)
    reviewer: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(200), default="")
    decision: Mapped[str] = mapped_column(String(30))                   # accepted | accepted_with_changes | rejected
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)

    investigation = relationship("Investigation", back_populates="reviews")


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    investigation_id: Mapped[int] = mapped_column(Integer, index=True, nullable=True)
    at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    actor: Mapped[str] = mapped_column(String(100), default="user")
    action: Mapped[str] = mapped_column(String(80))
    detail: Mapped[dict] = mapped_column(JSON, default=dict)


_engine = None
_Session = None


def init_db(url=None):
    """Create the engine and tables. Called once at startup and by tests with a temp database."""
    global _engine, _Session
    url = url or settings.database_url
    args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    _engine = create_engine(url, connect_args=args)
    Base.metadata.create_all(_engine)
    _Session = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def session():
    if _Session is None:
        init_db()
    return _Session()


def audit(db, investigation_id, action, actor="user", **detail):
    db.add(AuditEvent(investigation_id=investigation_id, action=action, actor=actor, detail=detail))
