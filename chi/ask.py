"""Answer a question from what is stored in the repository: the reference corpus and the investigations.

    python -m chi.ask from-issue      # used by the "ask" workflow: ISSUE_NUMBER / ISSUE_TITLE / ISSUE_BODY
    python -m chi.ask retry           # answer ISSUE_NUMBER again if it is still owed a written answer
    python -m chi.ask reanswer        # answer ISSUE_NUMBER again after new data was added
    python -m chi.ask failed          # the note the page shows when a run broke

Retrieval picks the most relevant indicator series, papers and investigations. If a model is
available it writes a cited answer from those sources only, and the citations are verified. If not,
the answer is the retrieved sources and what the data series show, with no generated text.

The result is written to answers/<number>.json and, as a comment, back to the issue that asked.
"""
import base64
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from .config import ROOT, settings
from .llm import prompts
from .llm.provider import ProviderError, get_provider
from .pipeline.schemas import ReferenceAnswer
from .pipeline.stages import STAGES, VERDICTS
from .pipeline.verify import verify
from .reference import index as ref_index
from .reference import pubmed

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


def retrieve(question, indicators=6, literature=8, elsewhere=5):
    """Primary-country series and research, research on the same subject from comparison countries, and investigations."""
    from .config import settings
    hits = ref_index.search_indicators(question, limit=indicators) + ref_index.search_literature(question, limit=literature)
    if elsewhere:
        hits += ref_index.search_literature(question, limit=elsewhere, exclude_country=settings.country)
    return investigation_docs(question) + hits


def answer_from_sources(question, hits, task=None, schema=ReferenceAnswer, context=None):
    """Cited answer over retrieved documents. Returns (analysis, flags, meta); raises ProviderError."""
    names = ref_index.country_names()
    # Records without a stored abstract: read the abstract from PubMed now. It goes to the model only, never to disk.
    need = [d["meta"].get("pmid") for d in hits if d["kind"] == "literature" and d["meta"].get("pmid")
            and (d["meta"].get("abstract_withheld") or not d["body"] or d["body"].startswith(("MeSH:", "Topic:", "Keywords:")))]
    live = pubmed.abstracts(need)
    lines = [task or prompts.REFERENCE_QA, ""]
    if context:
        lines.append("Earlier in this conversation:")
        for turn in context[-3:]:
            lines.append("Asked: %s" % str(turn.get("q", ""))[:300])
            if turn.get("a"):
                lines.append("Answered: %s" % str(turn["a"])[:500])
        lines.append("")
    lines += ["Question: %s" % question, ""]
    if not hits:
        lines.append("(No document in the repository matched this question.)")
    evidence = {}
    for i, doc in enumerate(hits, 1):
        ref = "R%d" % i
        evidence[ref] = type("Doc", (), {"verified": False})()
        years = "%s-%s" % (doc["year_start"], doc["year_end"]) if doc.get("year_start") else "n/a"
        lines.append('<evidence ref="%s" kind="%s" source="%s" years="%s" country="%s">' % (
            ref, doc["kind"], doc["source_label"], years, names.get(doc.get("country"), doc.get("country") or "this repository")))
        lines.append("Title: %s" % doc["title"])
        fetched = live.get(str(doc["meta"].get("pmid"))) if doc["kind"] == "literature" else None
        if fetched:
            lines.append("Content (abstract read from PubMed for this answer): %s %s" % (fetched[:2500], doc["body"][:400]))
        else:
            lines.append("Content: %s" % (doc["body"][:2500] or "(abstract not stored; title and index terms only)"))
        lines.append("</evidence>")
    analysis, meta = get_provider().generate(prompts.SYSTEM, "\n".join(lines), schema)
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


# The same greetings the page answers by itself, for questions that arrive through the GitHub form instead.
SMALL_TALK = [
    (r"^(hi+|hello+|hey+|namaste|namaskar|good (morning|afternoon|evening|day))\b",
     "Namaste. I look things up in the public health data held in this repository and help you think a problem through. "
     "Ask about an indicator, a health problem, or a place."),
    (r"\b(how are you|how r u|what'?s up|sup\b|how('?s| is) it going|how do you do)",
     "All good here, and ready to work. Tell me a health problem or an indicator and I will show what the data says."),
    (r"\b(who are you|what are you|your name|what can you do|what do you do|how do you work|help me|^help)\b",
     "I am the assistant for this repository's public health data. I can chart an indicator, compare countries, summarise the research, "
     "analyse a problem from several perspectives, and look for data that is missing."),
    (r"\b(thank(s| you)|dhanyabad|appreciate)", "You are welcome. Anything else you want to look into?"),
    (r"^(bye|goodbye|see you|good night)\b", "Goodbye. Your questions and answers are kept under History."),
    (r"^(ok(ay)?|cool|nice|great|good|alright|got it|i see|hmm+)[.! ]*$", "Good. What shall we look at next?"),
    (r"^(yes|yeah|yep|no|nope|maybe)[.! ]*$", "Tell me a little more about what you want to look at, and I will take it from there."),
]


def small_talk(question):
    """The reply to a greeting or similar, or None. Short messages only, so a real question is never mistaken for one."""
    text = question.strip()
    if not text or len(text) > 60 or len(ref_index.tokenize(text)) > 3:
        return None
    for pattern, reply in SMALL_TALK:
        if re.search(pattern, text, re.I):
            return reply
    return None


def build_answer(question, number=0, asked_by="", mode="answer", context=None):
    """mode "answer": a short cited answer. mode "analysis": the multi-perspective analysis with options for action."""
    from .pipeline import engine
    from .pipeline.schemas import ProblemAnalysis
    question = question.strip()
    names = ref_index.country_names()
    context = [t for t in (context or []) if isinstance(t, dict) and t.get("q")][-3:]
    chat = small_talk(question) if mode == "answer" else None
    if chat:        # no search, no model call, and nothing "missing" for the gap workflow to chase
        return {"schema": 1, "id": int(number), "mode": mode, "kind": "conversation", "question": question, "asked_by": asked_by,
                "analysis": None, "context": context, "revision": 1, "gap_issue": None,
                "generated": engine.now().strftime("%Y-%m-%d %H:%M UTC"), "model_ready": False, "model": "",
                "answer": [], "not_answerable": [], "flags": [], "note": chat, "sources": [], "data": []}
    # A short follow-up ("and in Karnali?") is searched together with the question it follows.
    follow_up = bool(context) and (not ref_index.tokenize(question) or FOLLOW_UP.search(question))
    search_for = "%s %s" % (context[-1]["q"], question) if follow_up else question
    hits = retrieve(search_for, indicators=8, literature=12, elsewhere=10) if mode == "analysis" else retrieve(search_for)
    provider = get_provider()
    record = {
        "schema": 1, "id": int(number), "mode": mode, "question": question, "asked_by": asked_by, "analysis": None,
        "context": context, "revision": 1, "gap_issue": None,
        "generated": engine.now().strftime("%Y-%m-%d %H:%M UTC"), "model_ready": False, "model": "",
        "answer": [], "not_answerable": [], "flags": [], "note": "", "retry": False,
        "sources": [{"ref": "R%d" % i, "key": d["key"], "kind": d["kind"], "source": d["source_label"], "title": d["title"],
                     "country": names.get(d.get("country"), d.get("country") or ""),
                     "years": [d.get("year_start"), d.get("year_end")], "url": d.get("url", "")} for i, d in enumerate(hits, 1)],
        "data": data_points(hits),
    }
    if not hits and not provider.available():
        record["note"] = "Nothing in the repository matches this question."
    elif provider.available():
        try:
            if mode == "analysis" and hits:
                analysis, flags, meta = answer_from_sources(question, hits, prompts.ANALYSIS, ProblemAnalysis, context)
                record.update({"analysis": analysis, "flags": flags})
            else:
                analysis, flags, meta = answer_from_sources(question, hits, context=context)
                if not hits:
                    record["note"] = "Nothing in the repository matched, so this is general knowledge, not drawn from the data here."
                record.update({"answer": analysis["answer"], "not_answerable": analysis["not_answerable_from_sources"], "flags": flags})
            record.update({"model_ready": True, "model": "%s:%s" % (meta.get("provider"), meta.get("model"))})
        except ProviderError as exc:
            # Owed, not lost: the automation asks again until Claude answers, and the page updates itself.
            record["retry"] = True
            record["note"] = ("A written answer could not be generated just now (%s). It is being retried automatically and this answer "
                              "updates itself when it arrives. The sources below are what was retrieved." % str(exc).rstrip(". "))
    elif model_expected():
        record["retry"] = True
        record["note"] = ("Claude could not be started for this run, so this is retrieval only for now. It is being retried automatically "
                          "and this answer updates itself when the written answer arrives.")
    else:
        record["note"] = "No model is configured, so this is retrieval only: the most relevant sources and what the data series show."
    return record


def model_expected():
    """A model is set up for this repository, whether or not it could be reached in this run."""
    return bool(os.environ.get("CLAUDE_CODE_OAUTH_TOKEN") or os.environ.get("ANTHROPIC_API_KEY"))


def to_markdown(record, site_url=""):
    """The issue comment: readable on GitHub, with the full record embedded for the website to read."""
    lines = []
    if (record.get("revision") or 1) > 1:
        lines.append("_Updated answer: an automatic search added data to the repository%s._\n" % ((" (task #%s)" % record["gap_issue"]) if record.get("gap_issue") else ""))
    elif record.get("gap_issue"):
        lines.append("_Part of this could not be answered from the data. Task #%s was opened automatically to look for it; this answer is updated if something is found._\n" % record["gap_issue"])
    a = record.get("analysis")
    if a:
        lines.append("### %s" % a["headline"])
        lines.append("_Multi-perspective analysis. Open it on the website for the full view with charts: %s#/history_" % (site_url or ""))
        for title, key in (("Is it a problem?", "is_it_a_problem"), ("Who is affected", "who_is_affected")):
            if a[key]:
                lines.append("\n**%s**\n" % title + "\n".join("- %s" % f["statement"] for f in a[key]))
        if a["what_to_do"]:
            lines.append("\n**What could be done**\n" + "\n".join("%d. **%s** — %s" % (i, x["action"], x["why"]["statement"]) for i, x in enumerate(a["what_to_do"], 1)))
        if a["find_out_first"]:
            lines.append("\n**Find out first**\n" + "\n".join("- %s (%s)" % (g["gap"], g["suggested_method"]) for g in a["find_out_first"]))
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


FOLLOW_UP = re.compile(r"^(and|but|so|also|what about|how about|why|who|where|when|which|is it|does it|what should|what has)\b|"
                       r"\b(it|this|that|these|those|they|them|there)\b", re.I)
CONTEXT = re.compile(r"<!--\s*chi-context:([A-Za-z0-9+/=]+)\s*-->")


def context_from_issue(body):
    """Earlier turns of the conversation, sent by the page with a follow-up question."""
    m = CONTEXT.search(body or "")
    if not m:
        return []
    try:
        turns = json.loads(base64.b64decode(m.group(1)).decode("utf-8"))
        return [{"q": str(t.get("q", ""))[:300], "a": str(t.get("a", ""))[:500]} for t in turns if isinstance(t, dict)][-3:]
    except Exception:
        return []


def open_gap(record, repo):
    """Open a task for what could not be answered, and have the search for it started. Returns the task number or None."""
    if not (record.get("model_ready") and record.get("mode") == "answer" and record.get("not_answerable")):
        return None
    body = ("Opened automatically for question #%d.\n\n**Question**\n\n> %s\n\n**Missing from the data**\n\n%s\n\n"
            "The `resolve gap` workflow is searching the sources for this now. It closes this task when it has added data and "
            "updated the answer, or labels it `needs-human` if the sources it can reach have nothing." % (
                record["id"], record["question"].replace("\n", " "), "\n".join("- %s" % m for m in record["not_answerable"])))
    try:
        made = subprocess.run(["gh", "issue", "create", "--repo", repo, "--title", "Find data: %s" % record["question"][:70].replace("\n", " "),
                               "--label", "data-gap", "--body", body], capture_output=True, text=True, timeout=60)
        number = int(made.stdout.strip().rsplit("/", 1)[-1])
        # The search reads answers/<n>.json from main, so it must not start before that file is committed.
        # In the workflow, a later step starts it (it reads `gap=` below). Elsewhere it is started here.
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
                fh.write("gap=%d\n" % number)
        else:
            subprocess.run(["gh", "workflow", "run", "resolve-gap.yml", "--repo", repo, "-f", "question_issue=%d" % record["id"],
                            "-f", "gap_issue=%d" % number], capture_output=True, text=True, timeout=60)
        return number
    except Exception as exc:
        print("could not open a gap task: %s" % exc, file=sys.stderr)
        return None


def question_from_issue(title, body):
    body = CONTEXT.sub("", body or "")
    body = (body or "").replace("\r\n", "\n")
    m = re.search(r"^###\s+Question\s*\n(.*?)(?=\n###\s|\Z)", body, re.S | re.M | re.I)
    text = (m.group(1) if m else body).strip()
    if not text or text == "_No response_":
        text = re.sub(r"^\s*question\s*:\s*", "", title or "", flags=re.I).strip()
    return text[:2000]


def failure_record(number, question, mode, run_url=""):
    """What the page shows when the automation broke: an explicit note instead of an endless wait."""
    from .pipeline import engine
    return {"schema": 1, "id": int(number), "mode": mode, "question": question, "asked_by": "", "analysis": None,
            "generated": engine.now().strftime("%Y-%m-%d %H:%M UTC"), "model_ready": False, "model": "", "answer": [], "not_answerable": [],
            "flags": [], "sources": [], "data": [], "failed": True, "retry": True,
            "note": "The automation failed before it could answer this. Nothing was generated. It is being retried automatically and "
                    "this page updates when the answer arrives%s" % ((". Run log: " + run_url) if run_url else ".")}


def _issue(number, repo):
    """The issue as GitHub holds it, for a question whose first run never got as far as saving anything."""
    try:
        out = subprocess.run(["gh", "issue", "view", str(number), "--repo", repo, "--json", "title,body,author,labels"],
                             capture_output=True, text=True, timeout=60)
        return json.loads(out.stdout) if out.returncode == 0 else None
    except Exception:
        return None


def _save(number, record):
    ANSWERS.mkdir(exist_ok=True)
    (ANSWERS / ("%d.json" % number)).write_text(json.dumps(record, indent=1, ensure_ascii=False) + "\n")


def again(number, why, repo="", log=print):
    """Answer a question a second time. `why` is "reanswer" (new data was added) or "retry" (a written answer is owed).

    Returns (record, post, pending): the record to keep, whether it is new and should be posted on the issue,
    and whether a written answer is still owed. An answer Claude wrote is never replaced by one it did not.
    """
    path = ANSWERS / ("%d.json" % number)
    old = None
    if path.exists():
        try:
            old = json.loads(path.read_text())
        except ValueError:
            old = None
    if old is not None:
        question, asked_by, mode, context = old["question"], old.get("asked_by", ""), old.get("mode", "answer"), old.get("context")
    else:
        issue = _issue(number, repo) if repo else None
        if not issue:
            log("question #%d: nothing saved and the issue could not be read; left for the next round" % number)
            return None, False, True
        labels = [l.get("name", "").lower() for l in issue.get("labels") or []]
        question = question_from_issue(issue.get("title", ""), issue.get("body", ""))
        asked_by, mode = (issue.get("author") or {}).get("login", ""), "analysis" if "analysis" in labels else "answer"
        context = context_from_issue(issue.get("body", ""))
        if not question:
            return None, False, False
    owed = old is None or old.get("retry") or old.get("failed") or (not old.get("model_ready") and model_expected() and old.get("kind") != "conversation")
    if why == "retry" and not owed:
        log("question #%d already has its answer; nothing to do" % number)
        return old, False, False
    if mode == "analysis":
        settings.llm_effort = "high"
    record = build_answer(question, number, asked_by, mode, context)
    tries = ((old or {}).get("retries") or 0) + (1 if why == "retry" else 0)
    record.update({"revision": ((old or {}).get("revision") or 1) + 1, "gap_issue": (old or {}).get("gap_issue"), "retries": tries})
    if old is not None and old.get("gap_result") and "gap_result" not in record:
        record["gap_result"] = old["gap_result"]
    if Path("gap-result.json").exists():
        result = json.loads(Path("gap-result.json").read_text())
        record["gap_result"] = {k: result.get(k) for k in ("literature_added", "indicators_added", "needs_people", "found_something")}
    if old is not None and not record["model_ready"] and record.get("retry"):
        if old.get("model_ready"):
            # The answer on file was written by Claude and this attempt could not reach it: keep the written one.
            old.update({"retry": True, "retries": tries})
            _save(number, old)
            log("question #%d: Claude could not be reached; kept the written answer on file and will try again" % number)
            return old, False, True
        if why == "retry" and not old.get("failed"):
            old.update({"retry": True, "retries": tries})          # still owed; nothing new to show
            _save(number, old)
            log("question #%d: still no written answer (attempt %d); will try again" % (number, tries))
            return old, False, True
    if os.environ.get("CHI_OPEN_GAPS") == "1" and repo and not record.get("gap_issue"):
        record["gap_issue"] = open_gap(record, repo)
    _save(number, record)
    log("answered #%d again (revision %d) with %d source(s); model=%s" % (number, record["revision"], len(record["sources"]), record["model"] or "none"))
    return record, True, bool(record.get("retry"))


def _outputs(post, pending):
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
            fh.write("post=%s\npending=%s\n" % (str(bool(post)).lower(), str(bool(pending)).lower()))


def main(argv=None):
    argv = argv or sys.argv[1:]
    comment = Path(os.environ.get("COMMENT_FILE", "answer.md"))
    site, repo = os.environ.get("SITE_URL", ""), os.environ.get("GITHUB_REPOSITORY", "")
    if argv[:1] == ["failed"]:
        question = question_from_issue(os.environ.get("ISSUE_TITLE", ""), os.environ.get("ISSUE_BODY", ""))
        record = failure_record(os.environ["ISSUE_NUMBER"], question, "answer", os.environ.get("RUN_URL", ""))
        Path(os.environ.get("COMMENT_FILE", "failed.md")).write_text(to_markdown(record))
        return 0
    if argv[:1] in (["reanswer"], ["retry"]):
        record, post, pending = again(int(os.environ["ISSUE_NUMBER"]), argv[0], repo)
        if post:
            comment.write_text(to_markdown(record, site))
        _outputs(post, pending)
        return 0
    if argv[:1] != ["from-issue"]:
        print("usage: python -m chi.ask from-issue | retry | reanswer | failed", file=sys.stderr)
        return 2
    number = int(os.environ["ISSUE_NUMBER"])
    question = question_from_issue(os.environ.get("ISSUE_TITLE", ""), os.environ.get("ISSUE_BODY", ""))
    if not question:
        # Not a broken run: say so on the issue and stop.
        comment.write_text("This issue contains no question, so there is nothing to answer. Ask it again from the website, "
                           "or with the \"Ask a question\" form.")
        _outputs(True, False)
        print("issue #%d contains no question" % number)
        return 0
    mode = "analysis" if "analysis" in os.environ.get("ISSUE_LABELS", "").lower().split(",") else "answer"
    record = build_answer(question, number, os.environ.get("ISSUE_AUTHOR", ""), mode, context_from_issue(os.environ.get("ISSUE_BODY", "")))
    if os.environ.get("GITHUB_RUN_ATTEMPT", "1") != "1":
        record["revision"] = 2          # a second attempt at the same run: newer than the failure note the first one left
    if os.environ.get("CHI_OPEN_GAPS") == "1" and repo:
        record["gap_issue"] = open_gap(record, repo)
    _save(number, record)
    comment.write_text(to_markdown(record, site))
    _outputs(True, record.get("retry"))
    print("answered #%d with %d source(s); model=%s" % (number, len(record["sources"]), record["model"] or "none"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
