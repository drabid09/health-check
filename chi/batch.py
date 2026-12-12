"""Run investigations from files, with no server. This is what the GitHub automation uses.

    python -m chi.batch run                      # every investigation whose inputs changed
    python -m chi.batch run my-slug --force      # one investigation, even if unchanged
    python -m chi.batch from-issue               # create an investigation file from a GitHub issue form

An investigation is one YAML file, investigations/<slug>/investigation.yaml, edited by people.
The run writes investigations/<slug>/output/run.json next to it: every stage's checks and
analysis, the evidence library with its refs, and the audit trail. The published site is built
from those run files (chi/site.py).

A run is skipped when nothing it depends on has changed: the YAML, the pipeline version and the
analysis provider. That keeps model usage to what is needed.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

import yaml

from . import models, watchdog
from .config import ROOT, settings
from .llm.provider import get_provider
from .models import EVIDENCE_KINDS, GEO_SCOPES, PROVENANCE, AuditEvent, Evidence, Fact, Investigation
from .pipeline import engine
from .pipeline.stages import ORDER, PIPELINE_VERSION, SECTION_OF, STAGE_OF_SECTION, STAGES

INVESTIGATIONS = ROOT / "investigations"


class SpecError(Exception):
    pass


def slugify(text, limit=60):
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return slug[:limit].strip("-") or "investigation"


def _corpus_stamp():
    manifest = settings.reference_dir / settings.country / "manifest.json"
    try:
        return json.loads(manifest.read_text()).get("updated", "")
    except Exception:
        return ""


def input_hash(yaml_bytes, provider_name):
    h = hashlib.sha256()
    # The corpus is deliberately not part of this: it now grows daily, and re-running every investigation
    # each day would spend model usage for little change. Use --force (or the workflow's option) after a big data change.
    for part in (yaml_bytes, PIPELINE_VERSION.encode(), provider_name.encode()):
        h.update(part)
        h.update(b"\0")
    return h.hexdigest()[:16]


def _text(value):
    return str(value).strip() if value is not None else ""


def load_into_db(db, spec):
    """Create the investigation, its evidence and its facts from a parsed YAML spec. Returns the Investigation."""
    if not isinstance(spec, dict) or not _text(spec.get("reported_concern")):
        raise SpecError("`reported_concern` is required")
    place = spec.get("place") or {}
    inv = Investigation(
        title=_text(spec.get("title")) or _text(spec["reported_concern"])[:80],
        country=_text(place.get("country")) or "Nepal", province=_text(place.get("province")),
        district=_text(place.get("district")), municipality=_text(place.get("municipality")),
        community=_text(place.get("community")), reported_concern=_text(spec["reported_concern"]),
        reported_by=_text(spec.get("reported_by")), target_population=_text(spec.get("target_population")),
        objectives=_text(spec.get("objectives")))
    db.add(inv)
    db.flush()

    by_local_id = {}
    for item in spec.get("evidence") or []:
        if not isinstance(item, dict) or not _text(item.get("title")):
            raise SpecError("every evidence entry needs a `title`")
        kind = _text(item.get("kind")) or "institutional_report"
        scope = _text(item.get("geo_scope")) or "unknown"
        if kind not in EVIDENCE_KINDS:
            raise SpecError("evidence kind %r is not one of: %s" % (kind, ", ".join(EVIDENCE_KINDS)))
        if scope not in GEO_SCOPES:
            raise SpecError("evidence geo_scope %r is not one of: %s" % (scope, ", ".join(GEO_SCOPES)))
        url = _text(item.get("url"))
        ev = Evidence(
            investigation_id=inv.id, kind=kind, title=_text(item["title"])[:600], author_org=_text(item.get("author_org"))[:600],
            published=_text(item.get("published"))[:40], url=url if url.lower().startswith(("http://", "https://")) else "",
            geo_scope=scope, population=_text(item.get("population"))[:300], methodology=_text(item.get("methodology"))[:300],
            limitations=_text(item.get("limitations")), excerpt=_text(item.get("excerpt"))[:20000], origin="user",
            verified=bool(_text(item.get("checked_by"))), last_verified=_text(item.get("checked_by"))[:40])
        db.add(ev)
        db.flush()
        if _text(item.get("id")):
            by_local_id[_text(item["id"])] = ev.id

    for stage_key, slots in (spec.get("facts") or {}).items():
        if stage_key not in STAGES:
            raise SpecError("unknown stage %r under `facts`; use one of: %s" % (stage_key, ", ".join(ORDER)))
        labels = STAGES[stage_key].slot_labels
        for slot, entries in (slots or {}).items():
            if slot not in labels:
                raise SpecError("unknown entry %r under facts.%s; use one of: %s" % (slot, stage_key, ", ".join(labels)))
            for entry in entries or []:
                entry = {"statement": entry} if isinstance(entry, str) else (entry or {})
                if not _text(entry.get("statement")):
                    raise SpecError("an entry under facts.%s.%s has no `statement`" % (stage_key, slot))
                how = _text(entry.get("how_known")) or "community_reported"
                if how not in PROVENANCE:
                    raise SpecError("how_known %r is not one of: %s" % (how, ", ".join(PROVENANCE)))
                source = _text(entry.get("source"))
                if source and source not in by_local_id:
                    raise SpecError("facts.%s.%s cites source %r, which is not an evidence `id` in this file" % (stage_key, slot, source))
                details = {k: _text(entry[k]) for k in ("organisation", "period", "outcomes", "evaluation") if _text(entry.get(k))}
                db.add(Fact(investigation_id=inv.id, section=SECTION_OF[stage_key], key=slot, statement=_text(entry["statement"]),
                            provenance=how, as_of=_text(entry.get("as_of")), evidence_id=by_local_id.get(source), details=details))
    db.commit()
    return inv


def run_spec(spec, slug="", digest=""):
    """Run the whole pipeline for one parsed spec in a throwaway database. Returns the run record (a dict)."""
    settings.run_inline = True
    tmp = Path(tempfile.mkdtemp(prefix="chi-batch-")) / "run.sqlite"
    models.init_db("sqlite:///%s" % tmp)
    db = models.session()
    inv = load_into_db(db, spec)
    unavailable = spec.get("unavailable") or {}
    stages, stopped = {}, False
    for key in ORDER:
        if stopped:
            stages[key] = {"status": None, "mode": "", "note": "", "output": {}, "blocked_by": ["An earlier stage did not run."]}
            continue
        if _text(unavailable.get(key)):
            run = engine.mark_unavailable(db, inv, key, _text(unavailable[key]))
            reasons = []
        else:
            run, reasons = engine.start_run(db, inv, key)
            if run is not None:
                db.refresh(run)
        if run is None:
            stages[key] = {"status": None, "mode": "", "note": "", "output": {}, "blocked_by": reasons}
            stopped = True
        else:
            stages[key] = {"status": run.status, "mode": run.mode, "note": run.note, "output": run.output or {}, "blocked_by": []}
            stopped = run.status == "failed"
    provider = get_provider()
    record = {
        "schema": 1, "slug": slug, "input_hash": digest, "generated": engine.now().strftime("%Y-%m-%d %H:%M UTC"),
        "pipeline_version": PIPELINE_VERSION, "example": bool(spec.get("example")),
        "model_ready": provider.available(), "model": provider.describe(),
        "investigation": {"title": inv.title, "place": inv.place, "reported_concern": inv.reported_concern,
                          "reported_by": inv.reported_by, "target_population": inv.target_population, "objectives": inv.objectives},
        "evidence": [{"ref": e.ref, "kind": e.kind, "title": e.title, "author_org": e.author_org, "published": e.published,
                      "url": e.url, "geo_scope": e.geo_scope, "origin": e.origin, "verified": e.verified,
                      "limitations": e.limitations}
                     for e in db.query(Evidence).filter_by(investigation_id=inv.id).order_by(Evidence.id)],
        "facts": [{"ref": f.ref, "stage": STAGE_OF_SECTION[f.section], "key": f.key, "statement": f.statement,
                   "provenance": f.provenance, "as_of": f.as_of, "source": ("E%d" % f.evidence_id) if f.evidence_id else "",
                   "details": f.details or {}}
                  for f in engine.facts_for(db, inv.id)],
        "stages": stages,
        "audit": [{"actor": a.actor, "action": a.action, "detail": a.detail}
                  for a in db.query(AuditEvent).filter_by(investigation_id=inv.id).order_by(AuditEvent.id)],
    }
    db.close()
    return record


def run_folder(folder, force=False, log=print):
    """Run one investigations/<slug>/ folder. Returns 'ran', 'unchanged' or 'invalid'.

    An investigation whose inputs have not changed is skipped, unless its last run is still owed something:
    generated analysis that failed (Claude unreachable or over its limit), or a run that stopped unexpectedly.
    Those are run again, a bounded number of times."""
    spec_path = folder / "investigation.yaml"
    out_path = folder / "output" / "run.json"
    raw = spec_path.read_bytes()
    provider = get_provider()
    digest = input_hash(raw, provider.name)
    previous = {}
    if out_path.exists():
        try:
            previous = json.loads(out_path.read_text())
        except ValueError:
            previous = {}
    same = previous.get("input_hash") == digest
    owed = watchdog.owed_reason(previous) if same and provider.available() else ""
    if not force and same and not owed:
        log("unchanged  %s" % folder.name)
        return "unchanged"
    out_path.parent.mkdir(exist_ok=True)
    stamp = engine.now().strftime("%Y-%m-%d %H:%M UTC")
    try:
        spec = yaml.safe_load(raw)
        record = run_spec(spec, slug=folder.name, digest=digest)
    except (SpecError, yaml.YAMLError) as exc:
        record = {"schema": 1, "slug": folder.name, "input_hash": digest, "error": "This investigation file could not be read: %s" % exc,
                  "generated": stamp}
        out_path.write_text(json.dumps(record, indent=1, ensure_ascii=False) + "\n")
        log("invalid    %s: %s" % (folder.name, exc))
        return "invalid"
    except Exception as exc:
        # One investigation must not stop the others, or the site, from being published.
        if previous.get("stages") and not previous.get("error"):
            record = dict(previous, crashed=True, crash_retries=(previous.get("crash_retries") or 0) + 1,
                          crash_note="A later run stopped unexpectedly (%s: %s); this is the last complete result." % (type(exc).__name__, str(exc)[:200]))
        else:
            record = {"schema": 1, "slug": folder.name, "input_hash": digest, "generated": stamp, "crashed": True,
                      "crash_retries": (previous.get("crash_retries") or 0) + 1,
                      "error": "The pipeline stopped unexpectedly on this investigation (%s: %s). It is run again automatically." % (type(exc).__name__, str(exc)[:200])}
        out_path.write_text(json.dumps(record, indent=1, ensure_ascii=False, sort_keys=True) + "\n")
        log("stopped    %s: %s: %s" % (folder.name, type(exc).__name__, str(exc)[:200]))
        return "invalid"
    if owed and _model_failures(record):
        if _model_failures(previous) and _model_failures(previous) < _model_failures(record):
            record = dict(previous)                     # this attempt got less from Claude than the one on file: keep that
        record["model_retries"] = (previous.get("model_retries") or 0) + 1        # still owed; counted so it cannot loop for ever
    out_path.write_text(json.dumps(record, indent=1, ensure_ascii=False, sort_keys=True) + "\n")
    summary = ", ".join("%s=%s" % (k.split("_")[0], v["status"] or "locked") for k, v in record["stages"].items())
    log("%s %s (%s)" % ("ran again " if owed else "ran       ", folder.name, summary))
    return "ran"


def _model_failures(record):
    """How many stages wanted generated analysis and did not get it."""
    return sum(1 for st in (record.get("stages") or {}).values() if watchdog.MODEL_FAILED in (st.get("note") or ""))


def run_all(root=None, only=None, force=False, log=print):
    root = Path(root or INVESTIGATIONS)
    results = {}
    for folder in sorted(p.parent for p in root.glob("*/investigation.yaml")):
        if only and folder.name not in only:
            continue
        results[folder.name] = run_folder(folder, force=force, log=log)
    return results


def model_failures(root=None):
    """Investigations whose latest run wanted a model and did not get one. Returns {slug: first error note}."""
    out = {}
    for path in sorted(Path(root or INVESTIGATIONS).glob("*/output/run.json")):
        try:
            rec = json.loads(path.read_text())
        except ValueError:
            continue
        for stage in (rec.get("stages") or {}).values():
            if watchdog.MODEL_FAILED in (stage.get("note") or ""):
                out[rec.get("slug", path.parent.parent.name)] = stage["note"]
                break
    return out


# --------------------------------------------------------------------------- GitHub issue form intake
FORM_FIELDS = {
    "reported public health concern": "reported_concern", "who reported or identified it?": "reported_by",
    "target population": "target_population", "country": "country", "province / state": "province", "district": "district",
    "municipality": "municipality", "ward or community": "community", "research objectives": "objectives",
    "previous interventions tried here": "history", "if none are known, where did you look?": "history_none",
}


def parse_issue_form(body):
    """GitHub renders an issue form as '### Label' headings followed by the answer."""
    fields, current = {}, None
    for line in (body or "").replace("\r\n", "\n").split("\n"):
        heading = re.match(r"^###\s+(.*\S)\s*$", line)
        if heading:
            current = FORM_FIELDS.get(heading.group(1).strip().lower())
            if current:
                fields[current] = []
        elif current:
            fields[current].append(line)
    out = {}
    for key, lines in fields.items():
        value = "\n".join(lines).strip()
        out[key] = "" if value in ("_No response_", "None") else value
    return out


def spec_from_issue(title, body, number):
    f = parse_issue_form(body)
    if not f.get("reported_concern"):
        raise SpecError("The issue has no 'Reported public health concern' section. Use the investigation form.")
    title = re.sub(r"^\s*\[?investigation\]?\s*:?\s*", "", title or "", flags=re.I).strip() or f["reported_concern"][:80]
    spec = {
        "title": title, "source_issue": int(number),
        "place": {k: f.get(k, "") for k in ("country", "province", "district", "municipality", "community") if f.get(k)},
        "reported_concern": f["reported_concern"], "reported_by": f.get("reported_by", ""),
        "target_population": f.get("target_population", ""), "objectives": f.get("objectives", ""),
        "evidence": [], "facts": {},
    }
    history = [{"statement": line.strip("-* \t"), "how_known": "community_reported"}
               for line in f.get("history", "").split("\n") if line.strip("-* \t")]
    if f.get("history_none"):
        history.append({"statement": "No previous interventions identified. Searched: %s" % f["history_none"], "how_known": "missing"})
    if history:
        spec["facts"]["contextual_analysis"] = {"history": history}
    return spec


HEADER = """# Investigation file. Edit it on GitHub and commit: the pipeline re-runs and the site updates.
# This repository and its site are public. Do not enter names or anything that identifies a person.
#
# facts:   <stage>: <entry>: - statement: "..."   how_known: verified | historical | estimated | community_reported | missing
#          optional per fact: as_of, source (an evidence id below); for history: organisation, period, outcomes, evaluation
# evidence: - id, kind, title, geo_scope (community | municipality | district | province | national | ...), published,
#             author_org, url, excerpt, limitations, checked_by (set once a person has compared it with the original)
# Stages and entries are listed in docs/AUTOMATION.md.
"""


def write_from_issue(title, body, number, root=None):
    root = Path(root or INVESTIGATIONS)
    spec = spec_from_issue(title, body, number)
    existing = [p for p in root.glob("issue-%d-*/investigation.yaml" % int(number))]
    folder = existing[0].parent if existing else root / ("issue-%d-%s" % (int(number), slugify(spec["title"], 40)))
    if existing:        # the issue was edited: keep facts and evidence people have since added to the file
        current = yaml.safe_load(existing[0].read_text()) or {}
        for key in ("title", "place", "reported_concern", "reported_by", "target_population", "objectives"):
            current[key] = spec[key]
        spec = current
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "investigation.yaml").write_text(HEADER + yaml.safe_dump(spec, sort_keys=False, allow_unicode=True, width=100))
    return folder


def main(argv=None):
    ap = argparse.ArgumentParser(description="Run file-based investigations")
    sub = ap.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="run investigations whose inputs changed")
    run.add_argument("slugs", nargs="*")
    run.add_argument("--force", action="store_true")
    sub.add_parser("from-issue", help="create an investigation from ISSUE_TITLE / ISSUE_BODY / ISSUE_NUMBER")
    args = ap.parse_args(argv)
    if args.cmd == "run":
        provider = get_provider()
        print("analysis provider: %s" % (provider.describe() if provider.available() else "none (structured checks only)"))
        results = run_all(only=set(args.slugs) or None, force=args.force)
        if not results:
            print("no investigations found under %s" % INVESTIGATIONS)
        broken = model_failures()
        if broken:
            # Shown as a warning on the run in GitHub. The run still succeeds: structured checks are published.
            print("::warning::Generated analysis failed for %s. The Claude sign-in token may have expired; "
                  "run scripts/setup_claude_token.py again. First error: %s" % (", ".join(sorted(broken)), next(iter(broken.values()))[:200]))
        return 0
    try:
        folder = write_from_issue(os.environ.get("ISSUE_TITLE", ""), os.environ.get("ISSUE_BODY", ""), os.environ["ISSUE_NUMBER"])
    except SpecError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    print(folder.name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
