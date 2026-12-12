"""Fill a gap without a person: look for the data an answer could not find, add it to the repository, re-answer.

    python -m chi.gaps resolve        # env: QUESTION_ISSUE (the question's issue number)

What it can do: search PubMed for the missing topic (for the primary country, and worldwide evidence
reviews), and look for matching indicators in the WHO Global Health Observatory for every country
in the corpus. What it cannot do is local measurement; those points are reported as needing people.

It writes gap-result.json for the workflow, which commits the new data and re-answers the question.
"""
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from .config import ROOT, settings
from .llm import prompts
from .llm.provider import ProviderError, get_provider
from .pipeline.schemas import GapPlan
from .reference import harvest, pubmed
from .reference import index as ref_index

WORLD = "WLD"
MAX_PER_QUERY = 120


def plan(question, missing):
    """Search plan from the model when there is one, otherwise from the question's own key terms."""
    provider = get_provider()
    if provider.available():
        try:
            text = "%s\n\nQuestion: %s\n\nMissing:\n%s" % (prompts.GAP_PLAN, question, "\n".join("- %s" % m for m in missing) or "- (nothing was found at all)")
            out, _meta = provider.generate(prompts.SYSTEM, text, GapPlan)
            out["pubmed_queries"] = [clean_query(q) for q in out["pubmed_queries"] if clean_query(q)][:3]
            out["indicator_terms"] = [t.strip() for t in out["indicator_terms"] if t.strip()][:3]
            if out["pubmed_queries"] or out["indicator_terms"]:
                return out
        except ProviderError:
            pass
    names = {n.lower() for n in ref_index.country_names().values()}
    terms = [t for t in ref_index.tokenize(question + " " + " ".join(missing), limit=12) if t not in names][:4]
    return {"pubmed_queries": [" AND ".join(terms)] if terms else [], "indicator_terms": [" ".join(terms[:3])] if terms else [], "needs_people": []}


def clean_query(q):
    """Keep a model-written query to plain keywords and boolean words: no field tags or punctuation that changes meaning."""
    q = re.sub(r"\[[^\]]*\]", " ", q or "")
    q = re.sub(r"[^A-Za-z0-9 ()\-\"']", " ", q)
    return " ".join(q.split())[:200]


def _append(folder, name, rows):
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / name).open("a", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def _ensure_world(root):
    d = root / WORLD
    d.mkdir(parents=True, exist_ok=True)
    m = d / "manifest.json"
    if not m.exists():
        m.write_text(json.dumps({"country": WORLD, "country_name": "Worldwide", "updated": dt.date.today().isoformat(), "sources": {},
                                 "note": "Evidence reviews without a single-country focus, added when a question could not be answered from country data."},
                                indent=2, sort_keys=True) + "\n")
    return d


def find_literature(queries, issue, root=None, log=print, unreachable=None):
    """New PubMed records for each query: about the primary country, and worldwide systematic reviews.
    If PubMed cannot be reached, what was fetched so far is kept and "PubMed" is added to `unreachable`."""
    root = Path(root or settings.reference_dir)
    today = dt.date.today().isoformat()
    name = ref_index.country_names().get(settings.country, settings.country)
    targets = [(settings.country, root / settings.country, '(%%s) AND ("%s"[Title/Abstract] OR "%s"[MeSH Terms])' % (name, name)),
               (WORLD, _ensure_world(root), "(%s) AND (systematic review[Publication Type] OR meta-analysis[Publication Type])")]
    added = {}
    for iso3, folder, template in targets:
        held = pubmed.distinct_pmids(folder / "literature_pubmed") if (folder / "literature_pubmed").exists() else set()
        rows = []
        try:
            for q in queries:
                wanted = [i for i in pubmed.ids(template % q + ' AND ("1990"[PDAT] : "3000"[PDAT])', MAX_PER_QUERY) if i not in held]
                for i in range(0, len(wanted), 200):
                    for rec, _abstract in pubmed.parse(pubmed.fetch(wanted[i:i + 200])):
                        if rec["title"] and rec["pmid"] not in held:
                            rec.update({"country": iso3, "retrieved": today, "added_for": "gap #%s" % issue})
                            rows.append(rec)
                            held.add(rec["pmid"])
        except Exception as exc:
            log("  literature %s: PubMed could not be reached (%s)" % (iso3, str(exc)[:160]))
            if unreachable is not None and "PubMed" not in unreachable:
                unreachable.append("PubMed")
        if rows:
            _append(folder / "literature_pubmed", "gap-%s.jsonl" % issue, rows)
        added[iso3] = len(rows)
        log("  literature %s: %d new record(s)" % (iso3, len(rows)))
    return added


def find_indicators(terms, root=None, log=print, limit=4, unreachable=None):
    """WHO indicators whose name matches a term and which the corpus does not hold yet, harvested for every country."""
    root = Path(root or settings.reference_dir)
    if not terms:
        return []
    try:
        catalogue = harvest.get_json("https://ghoapi.azureedge.net/api/Indicator").get("value", [])
    except Exception as exc:
        log("  WHO indicator catalogue unavailable: %s" % exc)
        if unreachable is not None:
            unreachable.append("WHO Global Health Observatory")
        return []
    have = set()
    primary_file = root / settings.country / "indicators" / "who_gho.jsonl"
    if primary_file.exists():
        have = {json.loads(line)["code"] for line in primary_file.read_text(encoding="utf-8").splitlines() if line.strip()}
    chosen = []
    for term in terms:
        words = [w for w in ref_index.tokenize(term) if len(w) > 2]
        if not words:
            continue
        scored = []
        for item in catalogue:
            name_l = (item.get("IndicatorName") or "").lower()
            hits = sum(1 for w in words if w in name_l)
            if hits == len(words) or (len(words) >= 3 and hits >= len(words) - 1):
                scored.append((len(name_l), item["IndicatorCode"], item["IndicatorName"]))
        for _len, code, name in sorted(scored)[:2]:
            if code not in have and code not in [c for c, _ in chosen]:
                chosen.append((code, name))
    chosen = chosen[:limit]
    if not chosen:
        log("  indicators: none in the WHO catalogue match")
        return []
    added = []
    today = dt.date.today().isoformat()
    for country_dir in ref_index.country_dirs(root):
        if country_dir.name == WORLD:
            continue
        try:
            rows, _missing = harvest.harvest_gho(country_dir.name, 1990, today, lambda m: None, [c for c, _ in chosen])
        except Exception as exc:
            log("  indicators %s: WHO could not be reached (%s)" % (country_dir.name, str(exc)[:160]))
            if unreachable is not None and "WHO Global Health Observatory" not in unreachable:
                unreachable.append("WHO Global Health Observatory")
            continue
        on_file = {r.get("code") for r in harvest.read_jsonl(country_dir / "indicators" / "who_gho.jsonl")}
        rows = [r for r in rows if r["code"] in {c for c, _ in chosen} and r["code"] not in on_file]
        if rows:
            _append(country_dir / "indicators", "who_gho.jsonl", rows)
            if country_dir.name == settings.country:
                added = [{"code": r["code"], "name": r["name"]} for r in rows]
    log("  indicators: %s" % (", ".join(a["name"] for a in added) or "none new"))
    return added


class NotRecordedYet(Exception):
    """The answer this search belongs to is not in the repository (yet)."""


def recorded_answer(question_issue, waits=6, pause=20, log=print):
    """The recorded answer, waiting for it to arrive on main if the search was started a moment too early."""
    path = ROOT / "answers" / ("%s.json" % question_issue)
    for attempt in range(waits + 1):
        if path.exists():
            try:
                return json.loads(path.read_text())
            except ValueError:
                pass
        if attempt < waits:
            log("answers/%s.json is not on main yet; waiting" % question_issue)
            time.sleep(pause)
            subprocess.run(["git", "pull", "-q", "--rebase", "origin", "main"], cwd=str(ROOT), capture_output=True, text=True, timeout=120)
    raise NotRecordedYet("answers/%s.json" % question_issue)


def resolve(question_issue, root=None, log=print, record=None):
    record = record or recorded_answer(question_issue, log=log)
    missing = record.get("not_answerable") or []
    p = plan(record["question"], missing)
    log("plan: %s" % json.dumps(p))
    unreachable = []
    literature = find_literature(p["pubmed_queries"], question_issue, root, log, unreachable) if p["pubmed_queries"] else {}
    indicators = find_indicators(p["indicator_terms"], root, log, unreachable=unreachable)
    result = {"question_issue": int(question_issue), "question": record["question"], "missing": missing, "plan": p,
              "literature_added": literature, "indicators_added": indicators, "unreachable": unreachable,
              "found_something": bool(sum(literature.values()) or indicators), "needs_people": p.get("needs_people") or []}
    return result


def summary_markdown(result):
    lit = result["literature_added"]
    names = dict(ref_index.country_names(), **{WORLD: "worldwide evidence reviews"})
    lines = ["**What the automation did**", ""]
    if result["plan"]["pubmed_queries"]:
        lines.append("- Searched PubMed for: %s" % "; ".join("`%s`" % q for q in result["plan"]["pubmed_queries"]))
    for iso3, n in lit.items():
        lines.append("- Added %d new research record(s) for %s" % (n, names.get(iso3, iso3)))
    for ind in result["indicators_added"]:
        lines.append("- Added the WHO indicator series “%s” for every country in the corpus" % ind["name"])
    if result.get("unreachable"):
        lines.append("- Could not reach: %s. The search is run again automatically; nothing here needs you yet." % ", ".join(result["unreachable"]))
    elif not result["found_something"]:
        lines.append("- Found nothing new at the sources it can reach (PubMed and the WHO Global Health Observatory).")
    if result["needs_people"]:
        lines += ["", "**What only people can supply**", ""] + ["- %s" % x for x in result["needs_people"]]
    return "\n".join(lines)


def main(argv=None):
    argv = argv or sys.argv[1:]
    if argv[:1] != ["resolve"]:
        print("usage: python -m chi.gaps resolve", file=sys.stderr)
        return 2
    try:
        result = resolve(os.environ["QUESTION_ISSUE"])
    except NotRecordedYet as exc:
        # Deferred, not failed: the task is labelled search-pending and the watchdog runs the search again.
        print("The answer is not in the repository yet (%s); this search is run again automatically." % exc)
        Path(os.environ.get("SUMMARY_FILE", "gap-summary.md")).write_text(
            "The search started before the answer was recorded, so it has been put back in the queue. It is run again automatically.")
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
                fh.write("found=false\nneeds_people=false\nunreachable=true\n")
        return 0
    Path("gap-result.json").write_text(json.dumps(result, indent=1, ensure_ascii=False))
    Path(os.environ.get("SUMMARY_FILE", "gap-summary.md")).write_text(summary_markdown(result))
    print("found_something=%s" % str(result["found_something"]).lower())
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
            fh.write("found=%s\n" % str(result["found_something"]).lower())
            fh.write("needs_people=%s\n" % str(bool(result["needs_people"])).lower())
            fh.write("unreachable=%s\n" % str(bool(result["unreachable"])).lower())
    return 0


if __name__ == "__main__":
    sys.exit(main())
