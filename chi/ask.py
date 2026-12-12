"""Answer a question from what is stored in the repository: the reference corpus and the investigations.

    python -m chi.ask from-issue      # used by the "ask" workflow: ISSUE_NUMBER / ISSUE_TITLE / ISSUE_BODY

Retrieval picks the most relevant indicator series, papers and investigations. If a model is
available it writes a cited answer from those sources only, and the citations are verified. If not,
the answer is the retrieved sources and what the data series show, with no generated text.

The result is written to answers/<number>.json and, as a comment, back to the issue that asked.
"""
import base64
import json
import os
import re
import sys
from pathlib import Path

from .config import ROOT
from .llm import prompts
from .llm.provider import ProviderError, get_provider
from .pipeline.schemas import ReferenceAnswer
from .pipeline.stages import STAGES, VERDICTS
from .pipeline.verify import verify
from .reference import index as ref_index

ANSWERS = ROOT / "answers"
MARK = "chi-answer:"


def investigation_docs(query, root=None, limit=3):
    """Investigations in the repository that share terms with the question, as retrievable documents."""
    terms = set(ref_index.expand(ref_index.tokenize(query)))
    out = []
    for path in sorted(Path(root or ROOT / "investigations").glob("*/output/run.json")):
        try:
            rec = json.loads(path.read_text())
        except ValueError:
            continue
        if rec.get("error") or not rec.get("investigation"):
            continue
        inv = rec["investigation"]
        parts = [inv["title"], inv["place"], "Reported concern: " + inv["reported_concern"]]
        verdict = ((rec["stages"].get("problem_validation") or {}).get("output") or {}).get("verdict")
        parts.append("Validation verdict: %s." % VERDICTS.get(verdict, "not assessed"))
        for key, stage in rec["stages"].items():
            out_ = stage.get("output") or {}
            if (out_.get("analysis") or {}).get("summary"):
                parts.append("%s: %s" % (STAGES[key].title, out_["analysis"]["summary"]))
            for flag in (out_.get("checks") or {}).get("flags", [])[:3]:
                parts.append("%s check: %s" % (STAGES[key].title, flag))
        for fact in rec.get("facts", [])[:30]:
            parts.append("Recorded (%s): %s" % (fact["provenance"], fact["statement"]))
        body = " ".join(parts)
        score = len(terms & set(ref_index.tokenize(body, limit=4000)))
        if score:
            out.append((score, {"key": "investigation:" + rec["slug"], "kind": "investigation", "source": "investigation",
                                "source_label": "Investigation in this repository" + (" (worked example)" if rec.get("example") else ""),
                                "title": inv["title"], "body": body[:3500], "year_start": None, "year_end": None,
                                "url": "%s/" % rec["slug"], "geo_level": "local", "meta": {}}))
    out.sort(key=lambda x: -x[0])
    return [d for _, d in out[:limit]]


def retrieve(question, indicators=6, literature=8):
    hits = ref_index.search_indicators(question, limit=indicators) + ref_index.search_literature(question, limit=literature)
    return investigation_docs(question) + hits


def answer_from_sources(question, hits):
    """Cited answer over retrieved documents. Returns (analysis, flags, meta); raises ProviderError."""
    lines = [prompts.REFERENCE_QA, "", "Question: %s" % question, ""]
    evidence = {}
    for i, doc in enumerate(hits, 1):
        ref = "R%d" % i
        evidence[ref] = type("Doc", (), {"verified": False})()
        years = "%s-%s" % (doc["year_start"], doc["year_end"]) if doc.get("year_start") else "n/a"
        lines.append('<evidence ref="%s" kind="%s" source="%s" years="%s">' % (ref, doc["kind"], doc["source_label"], years))
        lines.append("Title: %s" % doc["title"])
        lines.append("Content: %s" % (doc["body"][:2500] or "(abstract not stored; title and index terms only)"))
        lines.append("</evidence>")
    analysis, meta = get_provider().generate(prompts.SYSTEM, "\n".join(lines), ReferenceAnswer)
    analysis, flags = verify(analysis, evidence, set())
    return analysis, flags, meta


def data_points(hits):
    """What each retrieved indicator series shows, computed from the series itself (no model)."""
    out = []
    for i, doc in enumerate(hits, 1):
        if doc["kind"] != "indicator":
            continue
        pts, note = ref_index.plain_series(dict(doc["meta"], source=doc["source"], geo_level=doc["geo_level"]))
        trend = ref_index.describe_trend(pts) if pts and len(pts) >= 2 else None
        if trend:
            out.append({"ref": "R%d" % i, "key": doc["key"], "title": doc["title"], "source": doc["source_label"], "note": note,
                        "trend": trend, "points": pts})
    return out


def build_answer(question, number=0, asked_by=""):
    from .pipeline import engine
    question = question.strip()
    hits = retrieve(question)
    provider = get_provider()
    record = {
        "schema": 1, "id": int(number), "question": question, "asked_by": asked_by,
        "generated": engine.now().strftime("%Y-%m-%d %H:%M UTC"), "model_ready": False, "model": "",
        "answer": [], "not_answerable": [], "flags": [], "note": "",
        "sources": [{"ref": "R%d" % i, "key": d["key"], "kind": d["kind"], "source": d["source_label"], "title": d["title"],
                     "years": [d.get("year_start"), d.get("year_end")], "url": d.get("url", "")} for i, d in enumerate(hits, 1)],
        "data": data_points(hits),
    }
    if not hits:
        record["note"] = "Nothing in the repository matches this question."
    elif provider.available():
        try:
            analysis, flags, meta = answer_from_sources(question, hits)
            record.update({"answer": analysis["answer"], "not_answerable": analysis["not_answerable_from_sources"], "flags": flags,
                           "model_ready": True, "model": "%s:%s" % (meta.get("provider"), meta.get("model"))})
        except ProviderError as exc:
            record["note"] = "A written answer could not be generated: %s The sources below are what was retrieved." % exc
    else:
        record["note"] = "No model is configured, so this is retrieval only: the most relevant sources and what the data series show."
    return record


def to_markdown(record, site_url=""):
    """The issue comment: readable on GitHub, with the full record embedded for the website to read."""
    lines = []
    if record["answer"]:
        labels = {"evidence": "Evidence-backed", "recorded_input": "From the record", "ai_hypothesis": "Hypothesis, not validated"}
        for f in record["answer"]:
            refs = " ".join("`%s`" % r for r in f["refs"])
            lines.append("- %s\n  _%s%s · confidence %s_%s" % (f["statement"], labels.get(f["basis"], f["basis"]), (" · " + refs) if refs else "",
                                                           f["confidence"], ("\n  %s" % f["caveat"]) if f["caveat"] else ""))
    if record["note"]:
        lines.append("> %s" % record["note"])
    if record["not_answerable"]:
        lines.append("\n**Not answerable from these sources**\n" + "\n".join("- %s" % x for x in record["not_answerable"]))
    if record["data"]:
        lines.append("\n**What the data series show** (national unless stated; a description, not a tested trend)")
        for d in record["data"]:
            t = d["trend"]
            lines.append("- `%s` %s: %s (%s) to %s (%s), %s. %s" % (d["ref"], d["title"], _num(t["first_value"]), t["first_year"],
                                                                 _num(t["last_value"]), t["last_year"], t["direction"], d["source"]))
    if record["sources"]:
        lines.append("\n**Sources retrieved**")
        for s in record["sources"]:
            url = s["url"] if s["url"].startswith("http") else (site_url + s["url"] if site_url else "")
            title = "[%s](%s)" % (s["title"].replace("[", "(").replace("]", ")"), url) if url else s["title"]
            lines.append("- `%s` %s · %s" % (s["ref"], title, s["source"]))
    if record["flags"]:
        lines.append("\n**Evidence verification**\n" + "\n".join("- %s" % x for x in record["flags"]))
    lines.append("\n_%s · %s · Population-level decision support, not medical advice._" % (
        record["model"] if record["model_ready"] else "retrieval only", record["generated"]))
    payload = base64.b64encode(json.dumps(record, ensure_ascii=False).encode("utf-8")).decode("ascii")
    lines.append("\n<!-- %s%s -->" % (MARK, payload))
    return "\n".join(lines)


def _num(v):
    return ("%.2f" % v).rstrip("0").rstrip(".") if isinstance(v, float) and abs(v) < 1000 else "{:,.0f}".format(v) if isinstance(v, (int, float)) else str(v)


def question_from_issue(title, body):
    body = (body or "").replace("\r\n", "\n")
    m = re.search(r"^###\s+Question\s*\n(.*?)(?=\n###\s|\Z)", body, re.S | re.M | re.I)
    text = (m.group(1) if m else body).strip()
    if not text or text == "_No response_":
        text = re.sub(r"^\s*question\s*:\s*", "", title or "", flags=re.I).strip()
    return text[:2000]


def main(argv=None):
    argv = argv or sys.argv[1:]
    if argv[:1] != ["from-issue"]:
        print("usage: python -m chi.ask from-issue", file=sys.stderr)
        return 2
    number = int(os.environ["ISSUE_NUMBER"])
    question = question_from_issue(os.environ.get("ISSUE_TITLE", ""), os.environ.get("ISSUE_BODY", ""))
    if not question:
        print("error: the issue contains no question", file=sys.stderr)
        return 2
    record = build_answer(question, number, os.environ.get("ISSUE_AUTHOR", ""))
    ANSWERS.mkdir(exist_ok=True)
    (ANSWERS / ("%d.json" % number)).write_text(json.dumps(record, indent=1, ensure_ascii=False) + "\n")
    Path(os.environ.get("COMMENT_FILE", "answer.md")).write_text(to_markdown(record, os.environ.get("SITE_URL", "")))
    print("answered #%d with %d source(s); model=%s" % (number, len(record["sources"]), record["model"] or "none"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
