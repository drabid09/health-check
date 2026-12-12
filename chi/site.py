"""Build the static site that GitHub Pages serves, from the committed run files.

    python -m chi.site build --out _site

Pages are plain HTML with one stylesheet and no server: an index of investigations and, for each,
its pipeline status and the full 21-section report. Nothing is computed here that was not already
in investigations/<slug>/output/run.json, apart from drawing charts from the reference corpus.
"""
import argparse
import json
import os
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .config import ROOT
from .models import EVIDENCE_KINDS, PROVENANCE
from .pipeline import render
from .pipeline.stages import ORDER, STAGES, VERDICTS
from .reference import index as ref_index
from .web import charts

WEB = Path(__file__).parent / "web"
STATUS_LABELS = {None: "Locked", "running": "Running", "complete": "Complete", "partial": "Structured checks only",
                 "unavailable": "Marked unavailable", "failed": "Failed"}


def _env():
    env = Environment(loader=FileSystemLoader(str(WEB / "templates")), autoescape=select_autoescape(["html"]))
    env.globals.update(STAGES=STAGES, ORDER=ORDER, PROVENANCE=PROVENANCE, EVIDENCE_KINDS=EVIDENCE_KINDS, VERDICTS=VERDICTS,
                       STATUS_LABELS=STATUS_LABELS, fmt=charts.fmt, static=True)
    return env


def load_runs(root):
    runs = []
    for path in sorted(Path(root).glob("*/output/run.json")):
        try:
            runs.append(json.loads(path.read_text()))
        except ValueError:
            continue
    return runs


def _objects(record):
    inv = SimpleNamespace(id=0, **record["investigation"])
    stage_runs = {}
    for key in ORDER:
        st = record["stages"].get(key) or {}
        stage_runs[key] = SimpleNamespace(status=st.get("status"), output=st.get("output") or {}, note=st.get("note") or "",
                                          mode=st.get("mode") or "", blocked_by=st.get("blocked_by") or []) if st.get("status") else None
    evidence = [SimpleNamespace(**e) for e in record.get("evidence", [])]
    fact_map = {f["ref"]: SimpleNamespace(**f) for f in record.get("facts", [])}
    return inv, stage_runs, evidence, fact_map


def build(out="_site", root=None):
    out, root = Path(out), Path(root or ROOT / "investigations")
    if out.exists():
        shutil.rmtree(out)
    (out / "static").mkdir(parents=True)
    shutil.copy(WEB / "static" / "app.css", out / "static" / "app.css")
    (out / ".nojekyll").write_text("")
    env = _env()
    repo = os.environ.get("GITHUB_REPOSITORY", "drabid09/health-check")
    cards = []
    for record in load_runs(root):
        slug = record["slug"]
        page_dir = out / slug
        page_dir.mkdir()
        if record.get("error"):
            html = env.get_template("site_investigation.html").render(record=record, error=record["error"], repo=repo, base="../")
            cards.append({"slug": slug, "title": slug, "error": record["error"], "generated": record.get("generated")})
        else:
            inv, stage_runs, evidence, fact_map = _objects(record)
            sections = render.build_report(inv, stage_runs, evidence, [])
            for s in sections:
                charts.attach_charts(s["blocks"])
            val = record["stages"].get("problem_validation") or {}
            verdict = (val.get("output") or {}).get("verdict")
            statuses = [{"key": k, "title": STAGES[k].title, "status": (record["stages"].get(k) or {}).get("status"),
                         "note": (record["stages"].get(k) or {}).get("note") or "",
                         "blocked_by": (record["stages"].get(k) or {}).get("blocked_by") or []} for k in ORDER]
            html = env.get_template("site_investigation.html").render(
                record=record, inv=None, title=inv.title, place=inv.place, investigation=inv, sections=sections, statuses=statuses,
                fact_map=fact_map, verdict=verdict, repo=repo, base="../", error="")
            cards.append({"slug": slug, "title": inv.title, "place": inv.place, "concern": inv.reported_concern, "verdict": verdict,
                          "statuses": statuses, "generated": record.get("generated"), "example": record.get("example"),
                          "model_ready": record.get("model_ready"), "error": ""})
        (page_dir / "index.html").write_text(html, encoding="utf-8")
    try:
        corpus = ref_index.stats()
    except Exception:
        corpus = {"groups": [], "total": 0, "manifest": {}, "year_min": None, "year_max": None}
    index = env.get_template("site_index.html").render(cards=cards, corpus=corpus, repo=repo, base="")
    (out / "index.html").write_text(index, encoding="utf-8")
    return len(cards)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build the static site")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--out", default="_site")
    args = ap.parse_args(argv)
    n = build(args.out)
    print("built %s with %d investigation page(s)" % (args.out, n))
    return 0


if __name__ == "__main__":
    sys.exit(main())
