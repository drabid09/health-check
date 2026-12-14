"""Build the static site that GitHub Pages serves, from the committed run files.

    python -m chi.site build --out _site

Pages are plain HTML with one stylesheet and no server: an index of investigations and, for each,
its pipeline status and the full 21-section report. Nothing is computed here that was not already
in investigations/<slug>/output/run.json, apart from drawing charts from the reference corpus.
"""
import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

from jinja2 import Environment, FileSystemLoader, select_autoescape

from . import lenses
from .config import ROOT
from .models import EVIDENCE_KINDS, PROVENANCE
from .pipeline import render
from .pipeline.stages import ORDER, STAGES, VERDICTS
from .reference import index as ref_index
from .web import charts

WEB = Path(__file__).parent / "web"


def settings_country():
    from .config import settings
    return settings.country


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


def _lit_url(key, url):
    if key.startswith("PM:"):
        return ""                                   # the page derives PubMed and Europe PMC links from the key
    if key.startswith("MED:"):
        return ""
    return url


def export_data(out):
    """Write what the in-page assistant needs: a search index per country, one small file per indicator
    series, and a map of which series exist in several countries (for comparison charts)."""
    data = out / "data"
    (data / "series").mkdir(parents=True)
    (data / "search").mkdir()
    shards, lit_years, compare = {}, {}, {}
    con = ref_index.connect()
    try:
        cur = con.execute("SELECT * FROM docs ORDER BY id")
        n_series = 0
        for raw in cur:
            # A series file is named from the indicator's own key, so it never changes between builds: a browser
            # holding an older search index can never be pointed at a different series.
            sid = hashlib.sha1(raw["key"].encode("utf-8")).hexdigest()[:14]
            doc = ref_index._row(raw)
            meta, country = doc["meta"], doc["country"]
            if doc["kind"] == "indicator":
                ind = dict(meta, source=doc["source"], geo_level=doc["geo_level"])
                pts, note = ref_index.plain_series(ind)
                entry = {"k": doc["key"], "t": doc["title"], "s": doc["source"], "y": [doc["year_start"], doc["year_end"]], "g": doc["geo_level"],
                         "x": (meta.get("topic") or "")[:120], "id": sid}
                series = {"key": doc["key"], "title": doc["title"], "source": doc["source_label"], "source_org": meta.get("source_org") or "",
                          "definition": meta.get("definition") or "", "url": doc["url"], "licence": doc["licence"], "geo_level": doc["geo_level"],
                          "country": country, "retrieved": meta.get("retrieved") or "", "note": note if pts else "", "points": pts or [], "groups": []}
                if pts:
                    trend = ref_index.describe_trend(pts)
                    if trend:
                        entry["v"] = [trend["first_year"], trend["first_value"], trend["last_year"], trend["last_value"], trend["direction"]]
                    entry["n"] = len(pts)
                    if doc["source"] in ("worldbank", "who_gho", "who_immunization") and doc["geo_level"] == "national":
                        compare.setdefault("%s:%s" % (doc["source"], meta.get("code")), {})[country] = sid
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
                (data / "series" / ("%s.json" % sid)).write_text(json.dumps(series, ensure_ascii=False, separators=(",", ":")))
                n_series += 1
            else:
                stored = not (meta.get("abstract_withheld") or len(doc["body"]) < 200 or doc["body"].startswith(("MeSH:", "Topic:", "Keywords:")))
                entry = {"k": doc["key"], "t": doc["title"][:180], "s": "lit", "y": doc["year_start"], "j": (meta.get("journal") or "")[:40],
                         "x": _terms(doc["body"]).replace("MeSH: ", "").replace("Topic: ", "").replace("Keywords: ", "")[:70], "a": 1 if stored else 0}
                url = _lit_url(doc["key"], doc["url"])
                if url:
                    entry["u"] = url
                if doc["year_start"]:
                    lit_years.setdefault(country, {})
                    lit_years[country][doc["year_start"]] = lit_years[country].get(doc["year_start"], 0) + 1
            shards.setdefault(country, []).append(entry)
    finally:
        con.close()
    for country, docs in shards.items():
        (data / "search" / ("%s.json" % country)).write_text(json.dumps(docs, ensure_ascii=False, separators=(",", ":")))
    compare = {k: v for k, v in compare.items() if len(v) > 1}
    (data / "compare.json").write_text(json.dumps(compare, separators=(",", ":")))
    return {"documents": sum(len(d) for d in shards.values()), "series": n_series,
            "literature_by_year": {c: sorted(y.items()) for c, y in lit_years.items()}, "comparable": len(compare)}


def _terms(body):
    """Index terms only (MeSH, topic, keywords), never the abstract, to keep the in-page index small."""
    cuts = [i for i in (body.rfind("MeSH:"), body.rfind("Topic:"), body.rfind("Keywords:")) if i >= 0]
    return body[min(cuts):] if cuts else ""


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
        exported = {"documents": 0, "series": 0, "literature_by_year": {}, "comparable": 0, "error": str(exc)}
        (out / "data").mkdir(exist_ok=True)
    site = {
        "repo": repo, "built": engine_now(), "investigations": cards,
        "primary": settings_country(), "countries": corpus.get("countries", []), "comparable": exported.get("comparable", 0),
        "corpus": {"total": corpus.get("total", 0), "primary_total": corpus.get("primary_total", 0), "year_min": corpus.get("year_min"), "year_max": corpus.get("year_max"),
                   "country": (corpus.get("manifest") or {}).get("country_name", ""), "updated": (corpus.get("manifest") or {}).get("updated", ""),
                   "groups": [{"label": g["label"], "source": g["source"], "kind": g["kind"], "n": g["n"], "y0": g["y0"], "y1": g["y1"]}
                              for g in corpus.get("groups", [])]},
        "literature_by_year": exported["literature_by_year"], "series": exported["series"],
    }
    try:
        lens = lenses.build()
    except Exception as exc:              # a fault in one lens must not take the site down with it
        lens = {"schema": 1, "error": "The lenses could not be built: %s: %s" % (type(exc).__name__, str(exc)[:200]), "countries": {},
                "differences": {}, "trends": [], "policies": [], "indicators": {}}
    (out / "data" / "lenses.json").write_text(json.dumps(lens, ensure_ascii=False, separators=(",", ":")))
    site["lenses"] = {"policies": len(lens.get("policies") or []), "trends": len(lens.get("trends") or []), "error": lens.get("error", "")}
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
