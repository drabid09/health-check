"""Check that the automation is healthy and say plainly what is wrong.

    python -m chi.selfcheck [--workflows FILE] [--report FILE]

Exit status 0 when nothing has failed (warnings are allowed), 1 when something needs a person. The weekly
workflow opens one issue with the report in that case, and closes it when everything passes again.

    python -m chi.selfcheck --token-only      # only test that Claude answers; used before adopting a new tool version
"""
import argparse
import json
import os
import sys
import urllib.request
from pathlib import Path

from . import batch, watchdog
from .config import ROOT, settings

OK, WARN, FAIL = "OK", "Warning", "FAILED"


def check_token():
    if not os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
        return WARN, "No CLAUDE_CODE_OAUTH_TOKEN secret is set, so answers and investigations are produced without generated analysis."
    from .llm.provider import ClaudeCodeProvider, ProviderError
    from .pipeline.schemas import ReferenceAnswer
    provider = ClaudeCodeProvider()
    if not provider.available():
        return FAIL, "A Claude token is set but the Claude tool is not installed in this environment."
    try:
        provider.generate("You are a connectivity check.", "There are no sources. Return an empty answer list and an empty not_answerable list.", ReferenceAnswer)
    except ProviderError as exc:
        return FAIL, "The Claude sign-in token no longer works: %s Create a new one with `python3 scripts/setup_claude_token.py`." % exc
    return OK, "The Claude sign-in token works."


def check_corpus(reference_dir=None):
    out = []
    root = Path(reference_dir or settings.reference_dir)
    countries = sorted(d for d in root.iterdir() if d.is_dir() and (d / "manifest.json").exists()) if root.exists() else []
    if not countries:
        return [(FAIL, "The reference corpus is empty.")]
    for d in countries:
        try:
            sources = json.loads((d / "manifest.json").read_text()).get("sources", {})
        except ValueError:
            out.append((FAIL, "%s: manifest.json is not valid JSON." % d.name))
            continue
        records = 0                                   # counted from the files themselves, not from what the manifest claims
        for path in d.rglob("*.jsonl"):
            with path.open("rb") as fh:
                records += sum(1 for _ in fh)
        unfinished = {k for k, v in sources.items() if v.get("complete") is False}
        for state in d.glob("literature_*/_state.json"):          # a harvest in progress has a state file but no manifest entry yet
            try:
                st = json.loads(state.read_text())
            except ValueError:
                continue
            done = st.get("done") if "sets" not in st else (bool(st["sets"]) and all(v.get("done") for v in st["sets"].values()))
            if not done:
                unfinished.add(state.parent.name.replace("literature_", ""))
        unfinished = sorted(unfinished)
        if not records and d.name == "WLD":
            # The Worldwide folder is created the first time a gap is searched, and stays empty until a search finds a review.
            out.append((OK, "WLD: no worldwide reviews added yet (filled automatically when a question needs them)."))
        elif not records:
            out.append((FAIL, "%s: no records." % d.name))
        elif unfinished:
            out.append((WARN, "%s: %s records on file; still being harvested: %s (the daily workflow continues these)." % (d.name, "{:,}".format(records), ", ".join(unfinished))))
        else:
            out.append((OK, "%s: %s records on file, every source complete." % (d.name, "{:,}".format(records))))
    return out


def check_investigations(root=None):
    root = Path(root or batch.INVESTIGATIONS)
    specs = sorted(root.glob("*/investigation.yaml"))
    out, n_ok = [], 0
    for spec in specs:
        run = spec.parent / "output" / "run.json"
        if not run.exists():
            out.append((WARN, "%s has not been run yet." % spec.parent.name))
            continue
        try:
            rec = json.loads(run.read_text())
        except ValueError:
            out.append((FAIL, "%s: output/run.json is not valid JSON." % spec.parent.name))
            continue
        if rec.get("error") and watchdog.owed_reason(rec):
            out.append((WARN, "%s: %s" % (spec.parent.name, rec["error"])))
        elif rec.get("error"):
            out.append((FAIL, "%s: %s" % (spec.parent.name, rec["error"])))
        elif any(st.get("status") == "failed" for st in rec.get("stages", {}).values()):
            out.append((FAIL, "%s: a pipeline stage failed." % spec.parent.name))
        else:
            n_ok += 1
    retrying = watchdog.owed_investigations(root)
    for slug, note in batch.model_failures(root).items():
        if slug in retrying:
            out.append((WARN, "%s: generated analysis failed in its last run and is being run again automatically. %s" % (slug, note[:160])))
        else:
            out.append((FAIL, "%s: generated analysis still fails after %d automatic attempts. %s" % (slug, watchdog.MAX_MODEL_RETRIES, note[:160])))
    out.append((OK, "%d of %d investigation(s) ran cleanly." % (n_ok, len(specs))))
    return out


def check_site(site_url, root=None):
    if not site_url:
        return [(WARN, "No site address given; the site was not checked.")]
    try:
        req = urllib.request.Request(site_url.rstrip("/") + "/data/site.json", headers={"User-Agent": "community-health-intelligence-selfcheck"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            site = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        return [(FAIL, "The website did not respond correctly at %s: %s" % (site_url, exc))]
    out = [(OK, "The website is being served (built %s, %s documents)." % (site.get("built"), "{:,}".format((site.get("corpus") or {}).get("total", 0))))]
    published = {c["slug"] for c in site.get("investigations", [])}
    local = {p.parent.parent.name for p in Path(root or batch.INVESTIGATIONS).glob("*/output/run.json")}
    if local - published:
        out.append((WARN, "Not yet on the website: %s. The next investigations run publishes them." % ", ".join(sorted(local - published))))
    here = {d.name for d in settings.reference_dir.iterdir() if (d / "manifest.json").exists()} if settings.reference_dir.exists() else set()
    there = {c["iso3"] for c in site.get("countries", []) if c.get("total")}
    if here - there:
        out.append((WARN, "Countries in the repository but not yet on the website: %s." % ", ".join(sorted(here - there))))
    return out


def check_workflows(path):
    out = []
    if not path or not Path(path).exists():
        return out
    for line in Path(path).read_text().splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        name, conclusion = parts[0], parts[1]
        if conclusion == "success":
            out.append((OK, "Workflow %s: last run passed (%s)." % (name, parts[2][:10] if len(parts) > 2 else "")))
        elif conclusion in ("never-run", "null"):
            out.append((WARN, "Workflow %s has not completed a run yet." % name))
        else:
            out.append((FAIL, "Workflow %s: last run ended with %s. %s" % (name, conclusion, parts[3] if len(parts) > 3 else "")))
    return out


def run_checks(site_url=None, workflows=None, with_token=True):
    results = []
    if with_token:
        results.append(check_token())
    results += check_workflows(workflows)
    results += check_investigations()
    results += check_corpus()
    results += check_site(site_url)
    return results


def render(results):
    order = {FAIL: 0, WARN: 1, OK: 2}
    lines = ["## Automation self-check", "", "| Result | Detail |", "|---|---|"]
    for status, message in sorted(results, key=lambda r: order[r[0]]):
        lines.append("| **%s** | %s |" % (status, message.replace("|", "/").replace("\n", " ")))
    failed = sum(1 for s, _ in results if s == FAIL)
    lines += ["", "%d failed, %d warning(s), %d passed." % (failed, sum(1 for s, _ in results if s == WARN), sum(1 for s, _ in results if s == OK))]
    return "\n".join(lines), failed


def main(argv=None):
    ap = argparse.ArgumentParser(description="Check the automation")
    ap.add_argument("--workflows")
    ap.add_argument("--report")
    ap.add_argument("--no-token", action="store_true", help="skip the live Claude check")
    ap.add_argument("--token-only", action="store_true", help="only the live Claude check; exit 0 if Claude answers")
    args = ap.parse_args(argv)
    if args.token_only:
        status, message = check_token()
        print("%s: %s" % (status, message))
        return 0 if status == OK else 1
    text, failed = render(run_checks(os.environ.get("SITE_URL"), args.workflows, not args.no_token))
    print(text)
    if args.report:
        Path(args.report).write_text(text + "\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
