"""FastAPI application: the dashboard (HTML) and the JSON API (/api, documented at /docs)."""
import base64
from contextlib import asynccontextmanager
import hmac
import os
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup
from pydantic import BaseModel

from ..config import settings
from ..llm import prompts
from ..llm.provider import ProviderError, get_provider
from ..models import (EVIDENCE_KINDS, GEO_SCOPES, PROVENANCE, AuditEvent, Evidence, Fact, Investigation, Review,
                      StageRun, audit, init_db, session)
from ..pipeline import engine, render
from ..pipeline.schemas import ReferenceAnswer
from ..pipeline.stages import ORDER, SECTION_OF, STAGES, VERDICTS
from ..pipeline.verify import verify
from ..reference import index as ref_index
from . import charts

HERE = Path(__file__).parent


@asynccontextmanager
async def lifespan(_app):
    init_db()
    # A run still marked "running" belongs to a process that has gone; say so rather than leave it spinning.
    db = session()
    for run in db.query(StageRun).filter_by(status="running"):
        run.status, run.note, run.finished_at = "failed", "Interrupted: the server stopped while this stage was running. Run it again.", engine.now()
    db.commit()
    db.close()
    yield


app = FastAPI(lifespan=lifespan, title="Community Health Intelligence", version="0.1.0",
              description="Community-centred public health decision support. Population-level analysis only; not clinical advice.")
app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")
templates = Jinja2Templates(directory=str(HERE / "templates"))
templates.env.globals.update(STAGES=STAGES, ORDER=ORDER, PROVENANCE=PROVENANCE, EVIDENCE_KINDS=EVIDENCE_KINDS,
                             GEO_SCOPES=GEO_SCOPES, VERDICTS=VERDICTS, fmt=charts.fmt)

STATUS_LABELS = {None: "Not started", "running": "Running", "complete": "Complete", "partial": "Structured checks only",
                 "unavailable": "Marked unavailable", "failed": "Failed"}
templates.env.globals["STATUS_LABELS"] = STATUS_LABELS




@app.middleware("http")
async def access_guard(request: Request, call_next):
    """Optional shared-secret gate (HTTP Basic, any username). Set CHI_ACCESS_TOKEN to enable."""
    token = os.environ.get("CHI_ACCESS_TOKEN")
    if token and request.url.path != "/api/health":
        supplied = ""
        header = request.headers.get("authorization", "")
        if header.lower().startswith("basic "):
            try:
                supplied = base64.b64decode(header[6:]).decode().partition(":")[2]
            except Exception:
                supplied = ""
        if not hmac.compare_digest(supplied.encode(), token.encode()):
            return Response("Authentication required", status_code=401, headers={"WWW-Authenticate": 'Basic realm="CHI"'})
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response


def page(request, name, **ctx):
    provider = get_provider()
    ctx.update(request=request, model_ready=provider.available(), model_label=provider.describe())
    return templates.TemplateResponse(request, name, ctx)


def safe_url(value):
    """Only http(s) links are stored; anything else (javascript:, data:, file:) is dropped."""
    value = (value or "").strip()[:600]
    return value if value.lower().startswith(("http://", "https://")) else ""


def get_inv(db, inv_id):
    inv = db.get(Investigation, inv_id)
    if inv is None:
        raise HTTPException(404, "Investigation not found")
    return inv


def back(request, fallback):
    return RedirectResponse(request.headers.get("referer") or fallback, status_code=303)


def corpus_stats():
    try:
        return ref_index.stats()
    except Exception as exc:
        return {"groups": [], "total": 0, "error": str(exc), "manifest": {}, "year_min": None, "year_max": None}


# =========================================================================== dashboard
@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request):
    db = session()
    rows = []
    for inv in db.query(Investigation).order_by(Investigation.id.desc()):
        runs = engine.latest_runs(db, inv.id)
        val = runs["problem_validation"]
        rows.append({"inv": inv, "runs": runs, "verdict": (val.output or {}).get("verdict") if val else None,
                     "evidence": db.query(Evidence).filter_by(investigation_id=inv.id).count()})
    out = page(request, "dashboard.html", rows=rows, corpus=corpus_stats())
    db.close()
    return out


@app.get("/investigations/new", response_class=HTMLResponse)
def new_investigation(request: Request):
    return page(request, "new.html")


@app.post("/investigations")
async def create_investigation(request: Request):
    form = await request.form()
    concern = (form.get("reported_concern") or "").strip()
    if not concern:
        raise HTTPException(400, "A reported concern is required")
    db = session()
    inv = Investigation(
        title=(form.get("title") or concern[:80]).strip(), country=(form.get("country") or "Nepal").strip(),
        province=(form.get("province") or "").strip(), district=(form.get("district") or "").strip(),
        municipality=(form.get("municipality") or "").strip(), community=(form.get("community") or "").strip(),
        reported_concern=concern, reported_by=(form.get("reported_by") or "").strip(),
        target_population=(form.get("target_population") or "").strip(), objectives=(form.get("objectives") or "").strip())
    db.add(inv)
    db.flush()
    audit(db, inv.id, "investigation_created", title=inv.title)
    db.commit()
    inv_id = inv.id
    db.close()
    return RedirectResponse("/investigations/%d" % inv_id, status_code=303)


def inv_context(db, inv):
    runs = engine.latest_runs(db, inv.id)
    return {"inv": inv, "runs": runs, "gates": {k: engine.gate(db, inv, k) for k in ORDER},
            "fact_counts": {k: db.query(Fact).filter_by(investigation_id=inv.id, section=SECTION_OF[k]).count() for k in ORDER},
            "evidence_count": db.query(Evidence).filter_by(investigation_id=inv.id).count()}


@app.get("/investigations/{inv_id}", response_class=HTMLResponse)
def investigation(request: Request, inv_id: int):
    db = session()
    inv = get_inv(db, inv_id)
    ctx = inv_context(db, inv)
    nxt = next((k for k in ORDER if ctx["runs"][k] is None or ctx["runs"][k].status in ("failed", "running")), None)
    out = page(request, "investigation.html", next_stage=nxt, active="overview", **ctx)
    db.close()
    return out


@app.get("/investigations/{inv_id}/stage/{stage_key}", response_class=HTMLResponse)
def stage_page(request: Request, inv_id: int, stage_key: str):
    if stage_key not in STAGES:
        raise HTTPException(404, "Unknown stage")
    db = session()
    inv = get_inv(db, inv_id)
    ctx = inv_context(db, inv)
    run = ctx["runs"][stage_key]
    facts = engine.facts_for(db, inv.id, SECTION_OF[stage_key])
    evidence = db.query(Evidence).filter_by(investigation_id=inv.id).order_by(Evidence.id).all()
    blocks = render.stage_blocks(stage_key, run.output) if run is not None and run.status in ("complete", "partial") else []
    for b in blocks:
        if b["type"] == "national_context":
            for item in b["items"]:
                doc = ref_index.get(item["key"])
                pts, _ = ref_index.plain_series(dict(doc["meta"], source=doc["source"], geo_level=doc["geo_level"])) if doc else (None, "")
                item["svg"] = Markup(charts.line_chart(pts, item["title"], height=200)) if pts else ""
    reviews = db.query(Review).filter_by(investigation_id=inv.id, stage=stage_key).order_by(Review.id).all()
    out = page(request, "stage.html", stage=STAGES[stage_key], run=run, facts=facts, evidence=evidence, blocks=blocks,
               tally=render.finding_tally(run.output) if run is not None else {}, reviews=reviews, active=stage_key,
               fact_map={f.ref: f for f in engine.facts_for(db, inv.id)}, **ctx)
    db.close()
    return out


@app.post("/investigations/{inv_id}/facts")
async def add_fact(request: Request, inv_id: int):
    form = await request.form()
    statement = (form.get("statement") or "").strip()
    db = session()
    inv = get_inv(db, inv_id)
    section, key = form.get("section"), form.get("key")
    stage_key = next((k for k, s in SECTION_OF.items() if s == section), None)
    if not statement or stage_key is None or key not in STAGES[stage_key].slot_labels:
        db.close()
        raise HTTPException(400, "A statement and a valid section are required")
    provenance = form.get("provenance") if form.get("provenance") in PROVENANCE else "community_reported"
    ev_id = int(form.get("evidence_id")) if (form.get("evidence_id") or "").isdigit() else None
    if ev_id and db.query(Evidence).filter_by(id=ev_id, investigation_id=inv.id).first() is None:
        ev_id = None
    details = {k: (form.get(k) or "").strip() for k in ("organisation", "period", "outcomes", "evaluation") if (form.get(k) or "").strip()}
    fact = Fact(investigation_id=inv.id, section=section, key=key, statement=statement, provenance=provenance,
                as_of=(form.get("as_of") or "").strip(), evidence_id=ev_id, details=details)
    db.add(fact)
    db.flush()
    audit(db, inv.id, "fact_recorded", ref=fact.ref, section=section, key=key, provenance=provenance)
    db.commit()
    db.close()
    return RedirectResponse("/investigations/%d/stage/%s#slot-%s" % (inv_id, stage_key, key), status_code=303)


@app.post("/investigations/{inv_id}/facts/{fact_id}/delete")
def delete_fact(request: Request, inv_id: int, fact_id: int):
    db = session()
    fact = db.query(Fact).filter_by(id=fact_id, investigation_id=inv_id).first()
    if fact:
        audit(db, inv_id, "fact_deleted", ref=fact.ref, statement=fact.statement[:200])
        db.delete(fact)
        db.commit()
    db.close()
    return back(request, "/investigations/%d" % inv_id)


@app.post("/investigations/{inv_id}/stage/{stage_key}/run")
def run_stage(inv_id: int, stage_key: str):
    if stage_key not in STAGES:
        raise HTTPException(404, "Unknown stage")
    db = session()
    inv = get_inv(db, inv_id)
    engine.start_run(db, inv, stage_key)
    db.close()
    return RedirectResponse("/investigations/%d/stage/%s#output" % (inv_id, stage_key), status_code=303)


@app.post("/investigations/{inv_id}/stage/{stage_key}/unavailable")
async def unavailable(request: Request, inv_id: int, stage_key: str):
    form = await request.form()
    reason = (form.get("reason") or "").strip()
    if stage_key not in STAGES or not reason:
        raise HTTPException(400, "A reason is required to mark a stage unavailable")
    db = session()
    engine.mark_unavailable(db, get_inv(db, inv_id), stage_key, reason)
    db.close()
    return RedirectResponse("/investigations/%d/stage/%s" % (inv_id, stage_key), status_code=303)


@app.post("/investigations/{inv_id}/stage/{stage_key}/review")
async def review(request: Request, inv_id: int, stage_key: str):
    form = await request.form()
    reviewer = (form.get("reviewer") or "").strip()
    decision = form.get("decision")
    db = session()
    inv = get_inv(db, inv_id)
    run = engine.latest_runs(db, inv.id).get(stage_key)
    if not reviewer or decision not in ("accepted", "accepted_with_changes", "rejected") or run is None:
        db.close()
        raise HTTPException(400, "Reviewer name, a decision and a completed run are required")
    db.add(Review(investigation_id=inv.id, stage=stage_key, run_id=run.id, reviewer=reviewer,
                  role=(form.get("role") or "").strip(), decision=decision, notes=(form.get("notes") or "").strip()))
    audit(db, inv.id, "human_review_recorded", actor=reviewer, stage=stage_key, run_id=run.id, decision=decision)
    db.commit()
    db.close()
    return RedirectResponse("/investigations/%d/stage/%s#review" % (inv_id, stage_key), status_code=303)


# =========================================================================== evidence
@app.get("/investigations/{inv_id}/evidence", response_class=HTMLResponse)
def evidence_page(request: Request, inv_id: int):
    db = session()
    inv = get_inv(db, inv_id)
    items = db.query(Evidence).filter_by(investigation_id=inv.id).order_by(Evidence.id).all()
    out = page(request, "evidence.html", items=items, active="evidence", **inv_context(db, inv))
    db.close()
    return out


@app.post("/investigations/{inv_id}/evidence")
async def add_evidence(request: Request, inv_id: int):
    form = await request.form()
    title = (form.get("title") or "").strip()
    excerpt = (form.get("excerpt") or "").strip()
    origin = "user"
    upload = form.get("file")
    if upload is not None and getattr(upload, "filename", ""):
        name = upload.filename.lower()
        if not name.endswith((".txt", ".md", ".csv", ".tsv")):
            raise HTTPException(400, "Only plain-text files (.txt, .md, .csv, .tsv) are accepted in this version")
        raw = await upload.read(settings.max_upload_bytes + 1)
        if len(raw) > settings.max_upload_bytes:
            raise HTTPException(400, "File is larger than the %d byte limit" % settings.max_upload_bytes)
        excerpt = (excerpt + "\n\n" if excerpt else "") + raw.decode("utf-8", errors="replace")[:20000]
        origin = "upload"
        title = title or upload.filename
    if not title:
        raise HTTPException(400, "A title is required")
    db = session()
    inv = get_inv(db, inv_id)
    ev = Evidence(
        investigation_id=inv.id, kind=form.get("kind") if form.get("kind") in EVIDENCE_KINDS else "institutional_report",
        title=title[:600], author_org=(form.get("author_org") or "").strip()[:600], published=(form.get("published") or "").strip()[:40],
        url=safe_url(form.get("url")), geo_scope=form.get("geo_scope") if form.get("geo_scope") in GEO_SCOPES else "unknown",
        population=(form.get("population") or "").strip()[:300], methodology=(form.get("methodology") or "").strip()[:300],
        limitations=(form.get("limitations") or "").strip(), excerpt=excerpt, origin=origin)
    db.add(ev)
    db.flush()
    audit(db, inv.id, "evidence_added", ref=ev.ref, kind=ev.kind, origin=origin, geo_scope=ev.geo_scope)
    db.commit()
    db.close()
    return RedirectResponse("/investigations/%d/evidence#E%d" % (inv_id, ev.id), status_code=303)


@app.post("/investigations/{inv_id}/evidence/{ev_id}/update")
async def update_evidence(request: Request, inv_id: int, ev_id: int):
    form = await request.form()
    db = session()
    ev = db.query(Evidence).filter_by(id=ev_id, investigation_id=inv_id).first()
    if ev is None:
        db.close()
        raise HTTPException(404, "Evidence not found")
    if form.get("action") == "delete":
        used = db.query(Fact).filter_by(evidence_id=ev.id).count()
        if used:
            db.close()
            raise HTTPException(400, "This evidence is the source for %d recorded fact(s); remove those links first" % used)
        audit(db, inv_id, "evidence_deleted", ref=ev.ref, title=ev.title[:200])
        db.delete(ev)
    else:
        if form.get("geo_scope") in GEO_SCOPES:
            ev.geo_scope = form.get("geo_scope")
        ev.verified = form.get("verified") == "on"
        ev.last_verified = engine.now().date().isoformat() if ev.verified else ""
        audit(db, inv_id, "evidence_checked", ref=ev.ref, verified=ev.verified, geo_scope=ev.geo_scope,
              actor=(form.get("checked_by") or "user").strip() or "user")
    db.commit()
    db.close()
    return RedirectResponse("/investigations/%d/evidence#E%d" % (inv_id, ev_id), status_code=303)


# =========================================================================== report and audit
def _report(db, inv):
    runs = engine.latest_runs(db, inv.id)
    evidence = db.query(Evidence).filter_by(investigation_id=inv.id).order_by(Evidence.id).all()
    reviews = db.query(Review).filter_by(investigation_id=inv.id).order_by(Review.id).all()
    return render.build_report(inv, runs, evidence, reviews), evidence


@app.get("/investigations/{inv_id}/report", response_class=HTMLResponse)
def report(request: Request, inv_id: int):
    db = session()
    inv = get_inv(db, inv_id)
    sections, _ = _report(db, inv)
    out = page(request, "report.html", sections=sections, active="report", generated=engine.now(),
               fact_map={f.ref: f for f in engine.facts_for(db, inv.id)}, **inv_context(db, inv))
    db.close()
    return out


@app.get("/investigations/{inv_id}/audit", response_class=HTMLResponse)
def audit_page(request: Request, inv_id: int):
    db = session()
    inv = get_inv(db, inv_id)
    events = db.query(AuditEvent).filter_by(investigation_id=inv.id).order_by(AuditEvent.id.desc()).all()
    out = page(request, "audit.html", events=events, active="audit", **inv_context(db, inv))
    db.close()
    return out


# =========================================================================== reference library
def answer_from_corpus(question, hits):
    """Retrieval-augmented answer over corpus hits. Returns (answer_dict, flags) or raises ProviderError."""
    lines = [prompts.REFERENCE_QA, "", "Question: %s" % question, ""]
    evidence = {}
    for i, doc in enumerate(hits, 1):
        ref = "R%d" % i
        evidence[ref] = type("Doc", (), {"verified": False})()
        lines.append('<evidence ref="%s" kind="%s" source="%s" years="%s-%s">' % (ref, doc["kind"], doc["source_label"], doc["year_start"], doc["year_end"]))
        lines.append("Title: %s" % doc["title"])
        lines.append("Content: %s" % (doc["body"][:2500] or "(abstract not stored; title and index terms only)"))
        lines.append("</evidence>")
    analysis, _meta = get_provider().generate(prompts.SYSTEM, "\n".join(lines), ReferenceAnswer)
    return verify(analysis, evidence, set())


@app.get("/reference", response_class=HTMLResponse)
def reference(request: Request, q: str = "", kind: str = "", ask: int = 0):
    stats = corpus_stats()
    hits, answer, flags, error = [], None, [], ""
    if q:
        if kind == "indicator":
            hits = ref_index.search_indicators(q, limit=14)
        elif kind == "literature":
            hits = ref_index.search(q, kind="literature", limit=14)
        else:
            hits = ref_index.search_indicators(q, limit=6) + ref_index.search(q, kind="literature", limit=8)
        if ask and hits and get_provider().available():
            try:
                answer, flags = answer_from_corpus(q, hits[:10])
            except ProviderError as exc:
                error = str(exc)
    return page(request, "reference.html", stats=stats, q=q, kind=kind, hits=hits, answer=answer, flags=flags, error=error, ask=ask)


@app.get("/reference/doc/{key:path}", response_class=HTMLResponse)
def reference_doc(request: Request, key: str):
    doc = ref_index.get(key)
    if doc is None:
        raise HTTPException(404, "No such reference document")
    svg, note, trend, pts = "", "", None, None
    if doc["kind"] == "indicator":
        pts, note = ref_index.plain_series(dict(doc["meta"], source=doc["source"], geo_level=doc["geo_level"]))
        if pts:
            svg = Markup(charts.line_chart(pts, doc["title"]))
            trend = ref_index.describe_trend(pts)
    return page(request, "reference_doc.html", doc=doc, svg=svg, note=note, trend=trend, points=pts)


# =========================================================================== JSON API
class InvestigationIn(BaseModel):
    title: Optional[str] = None
    country: str = "Nepal"
    province: str = ""
    district: str = ""
    municipality: str = ""
    community: str = ""
    reported_concern: str
    reported_by: str = ""
    target_population: str = ""
    objectives: str = ""


class FactIn(BaseModel):
    stage: str
    key: str
    statement: str
    provenance: str = "community_reported"
    as_of: str = ""
    evidence_id: Optional[int] = None
    details: dict = {}


class EvidenceIn(BaseModel):
    kind: str
    title: str
    author_org: str = ""
    published: str = ""
    url: str = ""
    geo_scope: str = "unknown"
    population: str = ""
    methodology: str = ""
    limitations: str = ""
    excerpt: str = ""


def _run_json(run):
    if run is None:
        return None
    return {"id": run.id, "stage": run.stage, "status": run.status, "mode": run.mode, "note": run.note,
            "started_at": run.started_at.isoformat() if run.started_at else None,
            "finished_at": run.finished_at.isoformat() if run.finished_at else None, "output": run.output}


def _inv_json(db, inv):
    runs = engine.latest_runs(db, inv.id)
    return {"id": inv.id, "title": inv.title, "place": inv.place, "reported_concern": inv.reported_concern,
            "reported_by": inv.reported_by, "target_population": inv.target_population, "objectives": inv.objectives,
            "stages": {k: (runs[k].status if runs[k] is not None else None) for k in ORDER}}


@app.get("/api/health", tags=["system"])
def api_health():
    provider = get_provider()
    stats = corpus_stats()
    return {"status": "ok", "model_configured": provider.available(), "model": provider.describe(),
            "reference_documents": stats.get("total", 0), "reference_years": [stats.get("year_min"), stats.get("year_max")]}


@app.get("/api/investigations", tags=["investigations"])
def api_list():
    db = session()
    out = [_inv_json(db, inv) for inv in db.query(Investigation).order_by(Investigation.id)]
    db.close()
    return out


@app.post("/api/investigations", status_code=201, tags=["investigations"])
def api_create(body: InvestigationIn):
    db = session()
    data = body.model_dump()
    data["title"] = data["title"] or body.reported_concern[:80]
    inv = Investigation(**data)
    db.add(inv)
    db.flush()
    audit(db, inv.id, "investigation_created", actor="api", title=inv.title)
    db.commit()
    out = _inv_json(db, inv)
    db.close()
    return out


@app.get("/api/investigations/{inv_id}", tags=["investigations"])
def api_get(inv_id: int):
    db = session()
    out = _inv_json(db, get_inv(db, inv_id))
    db.close()
    return out


@app.post("/api/investigations/{inv_id}/facts", status_code=201, tags=["investigations"])
def api_add_fact(inv_id: int, body: FactIn):
    if body.stage not in STAGES or body.key not in STAGES[body.stage].slot_labels or body.provenance not in PROVENANCE:
        raise HTTPException(400, "Unknown stage, key or provenance class")
    db = session()
    inv = get_inv(db, inv_id)
    if body.evidence_id and db.query(Evidence).filter_by(id=body.evidence_id, investigation_id=inv.id).first() is None:
        db.close()
        raise HTTPException(400, "evidence_id does not belong to this investigation")
    fact = Fact(investigation_id=inv.id, section=SECTION_OF[body.stage], key=body.key, statement=body.statement,
                provenance=body.provenance, as_of=body.as_of, evidence_id=body.evidence_id, details=body.details)
    db.add(fact)
    db.flush()
    audit(db, inv.id, "fact_recorded", actor="api", ref=fact.ref, section=fact.section, key=fact.key, provenance=fact.provenance)
    db.commit()
    out = {"id": fact.id, "ref": fact.ref}
    db.close()
    return out


@app.post("/api/investigations/{inv_id}/evidence", status_code=201, tags=["investigations"])
def api_add_evidence(inv_id: int, body: EvidenceIn):
    if body.kind not in EVIDENCE_KINDS or body.geo_scope not in GEO_SCOPES:
        raise HTTPException(400, "Unknown evidence kind or geographic scope")
    db = session()
    inv = get_inv(db, inv_id)
    data = body.model_dump()
    data["url"] = safe_url(data["url"])
    ev = Evidence(investigation_id=inv.id, origin="user", **data)
    db.add(ev)
    db.flush()
    audit(db, inv.id, "evidence_added", actor="api", ref=ev.ref, kind=ev.kind, geo_scope=ev.geo_scope)
    db.commit()
    out = {"id": ev.id, "ref": ev.ref}
    db.close()
    return out


@app.post("/api/investigations/{inv_id}/stages/{stage_key}/run", tags=["pipeline"])
def api_run(inv_id: int, stage_key: str):
    if stage_key not in STAGES:
        raise HTTPException(404, "Unknown stage")
    db = session()
    run, reasons = engine.start_run(db, get_inv(db, inv_id), stage_key)
    if reasons:
        db.close()
        raise HTTPException(409, {"blocked": reasons})
    out = _run_json(run)
    db.close()
    return out


@app.get("/api/investigations/{inv_id}/stages/{stage_key}", tags=["pipeline"])
def api_stage(inv_id: int, stage_key: str):
    if stage_key not in STAGES:
        raise HTTPException(404, "Unknown stage")
    db = session()
    inv = get_inv(db, inv_id)
    out = {"run": _run_json(engine.latest_runs(db, inv.id)[stage_key]), "blocked_by": engine.gate(db, inv, stage_key)}
    db.close()
    return out


@app.get("/api/investigations/{inv_id}/report", tags=["pipeline"])
def api_report(inv_id: int):
    db = session()
    inv = get_inv(db, inv_id)
    sections, evidence = _report(db, inv)
    for s in sections:
        for b in s["blocks"]:
            if b["type"] == "references":
                b["items"] = [{"ref": e.ref, "title": e.title, "kind": e.kind, "published": e.published, "url": e.url,
                               "geo_scope": e.geo_scope, "checked_by_person": e.verified} for e in evidence]
    db.close()
    return {"investigation": inv_id, "sections": sections}


@app.get("/api/reference/search", tags=["reference"])
def api_reference_search(q: str, kind: Optional[str] = None, limit: int = 10):
    limit = max(1, min(limit, 50))
    hits = ref_index.search_indicators(q, limit=limit) if kind == "indicator" else ref_index.search(q, kind=kind, limit=limit)
    return [{"key": h["key"], "kind": h["kind"], "source": h["source_label"], "title": h["title"], "years": [h["year_start"], h["year_end"]],
             "url": h["url"], "licence": h["licence"], "snippet": h["snippet"], "score": h["score"]} for h in hits]


@app.get("/api/reference/stats", tags=["reference"])
def api_reference_stats():
    return corpus_stats()
