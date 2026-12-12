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


def engine_now():
    from .pipeline import engine
    return engine.now().strftime("%Y-%m-%d %H:%M UTC")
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


def export_data(out):
    """Write what the in-page assistant needs: a compact search index and one small file per indicator series."""
    data = out / "data"
    (data / "series").mkdir(parents=True)
    docs, lit_years = [], {}
    con = ref_index.connect()
    try:
        rows = [ref_index._row(r) for r in con.execute("SELECT * FROM docs ORDER BY id")]
    finally:
        con.close()
    n_series = 0
    for doc in rows:
        meta = doc["meta"]
        if doc["kind"] == "indicator":
            ind = dict(meta, source=doc["source"], geo_level=doc["geo_level"])
            pts, note = ref_index.plain_series(ind)
            entry = {"k": doc["key"], "t": doc["title"], "s": doc["source"], "y": [doc["year_start"], doc["year_end"]], "g": doc["geo_level"],
                     "x": (meta.get("topic") or "")[:120], "id": n_series}
            series = {"key": doc["key"], "title": doc["title"], "source": doc["source_label"], "source_org": meta.get("source_org") or "",
                      "definition": meta.get("definition") or "", "url": doc["url"], "licence": doc["licence"], "geo_level": doc["geo_level"],
                      "retrieved": meta.get("retrieved") or "", "note": note if pts else "", "points": pts or [], "groups": []}
            if pts:
                trend = ref_index.describe_trend(pts)
                if trend:
                    entry["v"] = [trend["first_year"], trend["first_value"], trend["last_year"], trend["last_value"], trend["direction"]]
                entry["n"] = len(pts)
            else:
                groups = {}
                for o in meta.get("observations") or []:
                    if not isinstance(o.get("value"), (int, float)):
                        continue
                    label = o.get("label") or ", ".join((o.get("dims") or {}).values()) or o.get("by") or "Value"
                    groups.setdefault(label, {})[o["year"]] = o["value"]
                ranked = sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0]))
                series["groups"] = [{"label": label, "points": sorted(vals.items())} for label, vals in ranked[:8]]
                series["groups_omitted"] = max(0, len(ranked) - 8)
                entry["n"] = max((len(g["points"]) for g in series["groups"]), default=0)
            (data / "series" / ("%d.json" % n_series)).write_text(json.dumps(series, ensure_ascii=False, separators=(",", ":")))
            n_series += 1
        else:
            entry = {"k": doc["key"], "t": doc["title"], "s": "lit", "y": [doc["year_start"], doc["year_end"]],
                     "j": (meta.get("journal") or "")[:80], "x": doc["body"][-260:] if doc["body"].startswith("MeSH") else _terms(doc["body"]),
                     "u": doc["url"], "a": 0 if meta.get("abstract_withheld") or len(doc["body"]) < 200 or doc["body"].startswith("MeSH:") else 1}
            if doc["year_start"]:
                lit_years[doc["year_start"]] = lit_years.get(doc["year_start"], 0) + 1
        docs.append(entry)
    (data / "search.json").write_text(json.dumps(docs, ensure_ascii=False, separators=(",", ":")))
    return {"documents": len(docs), "series": n_series, "literature_by_year": sorted(lit_years.items())}


def _terms(body):
    """Index terms only (MeSH and keywords), not the abstract, to keep the in-page index small."""
    i = body.rfind("MeSH:")
    j = body.rfind("Keywords:")
    cut = min(x for x in (i, j) if x >= 0) if (i >= 0 or j >= 0) else -1
    return body[cut:][:260] if cut >= 0 else ""


def build(out="_site", root=None):
    out, root = Path(out), Path(root or ROOT / "investigations")
    if out.exists():
        shutil.rmtree(out)
    (out / "static").mkdir(parents=True)
    for name in ("app.css", "site.js"):
        shutil.copy(WEB / "static" / name, out / "static" / name)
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
        exported = export_data(out)
    except Exception as exc:
        corpus = {"groups": [], "total": 0, "manifest": {}, "year_min": None, "year_max": None}
        exported = {"documents": 0, "series": 0, "literature_by_year": [], "error": str(exc)}
        (out / "data").mkdir(exist_ok=True)
        (out / "data" / "search.json").write_text("[]")
    site = {
        "repo": repo, "built": engine_now(), "investigations": cards,
        "corpus": {"total": corpus.get("total", 0), "year_min": corpus.get("year_min"), "year_max": corpus.get("year_max"),
                   "country": (corpus.get("manifest") or {}).get("country_name", ""), "updated": (corpus.get("manifest") or {}).get("updated", ""),
                   "groups": [{"label": g["label"], "source": g["source"], "kind": g["kind"], "n": g["n"], "y0": g["y0"], "y1": g["y1"]}
                              for g in corpus.get("groups", [])]},
        "literature_by_year": exported["literature_by_year"], "series": exported["series"],
    }
    (out / "data" / "site.json").write_text(json.dumps(site, ensure_ascii=False))
    index = env.get_template("site_app.html").render(repo=repo, base="", site=site)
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
