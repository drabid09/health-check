"""Keep the automation moving without a person. Standard library only, so it runs on a bare runner.

    python3 -m chi.watchdog            # env: GITHUB_REPOSITORY, GH_TOKEN, optional SITE_URL

Looks at the recent workflow runs, the issues waiting on something, and the investigation results, decides
what to move on (`plan`, a pure function), and does it through the `gh` tool. Every step tolerates failure:
whatever cannot be done now is tried again on the next round, half an hour later.

What it does:
  rerun            a run that failed or was cancelled in the last day gets one more attempt
  answer again     questions labelled "answer-pending" (Claude was unreachable or over its limit)
  search again     gap tasks labelled "search-pending" (a source was down), and gap tasks whose search never ran
  investigations   re-run when generated analysis failed in the last run, and rebuild the site if it fell behind
  hand over        after three days of trying, label the issue "needs-human" and stop
  self-check       start the weekly check early when answers have been owed for hours (it tests the Claude token)
"""
import datetime as dt
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PER_ITEM = {"ask", "resolve gap"}                    # one run per question: a later success elsewhere does not cover a failure
NEVER_RERUN = {"watchdog", "self-check"}
BAD = {"failure", "timed_out", "cancelled", "startup_failure"}
FILE_OF = {"ask": "ask.yml", "resolve gap": "resolve-gap.yml", "investigations": "investigations.yml", "self-check": "selfcheck.yml"}
GIVE_UP_AFTER = dt.timedelta(days=3)
MODEL_FAILED = "Model analysis was not generated"
MAX_MODEL_RETRIES = 6
MAX_CRASH_RETRIES = 3
LABELS = {"answer-pending": ("FBCA04", "A written answer is still owed; the watchdog asks again"),
          "search-pending": ("FBCA04", "A source was unreachable; the watchdog searches again"),
          "needs-human": ("D93F0B", "Only a person can supply this"),
          "data-gap": ("0E8A16", "Data an answer could not find")}


def when(text):
    try:
        return dt.datetime.strptime((text or "")[:19], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return None


def owed_investigations(root=None):
    """Investigations whose last run is still owed something a re-run can supply. Returns {slug: reason}."""
    out = {}
    for path in sorted(Path(root or ROOT / "investigations").glob("*/output/run.json")):
        try:
            rec = json.loads(path.read_text())
        except ValueError:
            continue
        slug = path.parent.parent.name
        reason = owed_reason(rec)
        if reason:
            out[slug] = reason
    return out


def owed_reason(rec):
    if rec.get("crashed") and (rec.get("crash_retries") or 0) < MAX_CRASH_RETRIES:
        return "the pipeline stopped unexpectedly"
    if (rec.get("model_retries") or 0) < MAX_MODEL_RETRIES:
        for stage in (rec.get("stages") or {}).values():
            if MODEL_FAILED in (stage.get("note") or ""):
                return "generated analysis failed"
    return ""


def plan(runs, issues, owed, now, last_data_commit=None):
    """Decide what to do. Pure: no network, no clock. Returns a list of (action, target, detail) tuples.

    runs    newest first: {databaseId, workflowName, status, conclusion, createdAt, attempt, event}
    issues  {number, state, labels: [names], createdAt, body}
    owed    {slug: reason} from owed_investigations()
    """
    actions = []
    runs = [dict(r, at=when(r.get("createdAt"))) for r in runs if when(r.get("createdAt"))]
    day_ago = now - dt.timedelta(hours=24)
    active = {r["workflowName"] for r in runs if r.get("status") != "completed"}

    # 1. One more attempt for anything that failed or was cancelled.
    for r in runs:
        name = r.get("workflowName")
        if r.get("status") != "completed" or r.get("conclusion") not in BAD or name in NEVER_RERUN:
            continue
        if r["at"] < day_ago or (r.get("attempt") or 1) > 1:
            continue
        if name in PER_ITEM and r.get("event") == "workflow_dispatch":
            continue                                    # itself a retry: the pending labels bring it round again
        if name not in PER_ITEM:
            newer = [x for x in runs if x["workflowName"] == name and x["at"] > r["at"]]
            if name in active or any(x.get("conclusion") == "success" for x in newer):
                continue                                # something newer already did, or is doing, the same work
            if any(x.get("conclusion") in BAD and x is not r for x in newer):
                continue                                # only the newest failure of a workflow is worth running again
        actions.append(("rerun", r["databaseId"], "%s ended with %s" % (name, r.get("conclusion"))))

    # 2. Questions still owed a written answer.
    for i in issues:
        labels = set(i.get("labels") or [])
        age = now - (when(i.get("createdAt")) or now)
        if "answer-pending" in labels:
            if age > GIVE_UP_AFTER:
                actions.append(("hand-over", i["number"], "answer-pending"))
            else:
                actions.append(("answer", i["number"], "a written answer is owed"))

    # 3. Gap searches that could not reach a source, or never ran.
    for i in issues:
        labels = set(i.get("labels") or [])
        if "data-gap" not in labels or i.get("state", "").lower() != "open" or "needs-human" in labels:
            continue
        age = now - (when(i.get("createdAt")) or now)
        m = re.search(r"question #(\d+)", i.get("body") or "")
        if not m:
            continue
        if age > GIVE_UP_AFTER:
            actions.append(("hand-over", i["number"], "search-pending"))
        elif "search-pending" in labels or (age > dt.timedelta(minutes=45) and "resolve gap" not in active):
            actions.append(("search", i["number"], m.group(1)))

    # 4. Investigations owed a re-run, and a site that has fallen behind the data.
    inv = [r for r in runs if r["workflowName"] == "investigations" and r.get("conclusion") != "skipped"]
    if "investigations" not in active:
        last_ok = max((r["at"] for r in inv if r.get("conclusion") == "success"), default=None)
        if owed:
            recent = last_ok and now - last_ok < dt.timedelta(minutes=50)       # give Claude time to come back between tries
            if not recent:
                actions.append(("investigations", None, "; ".join("%s: %s" % kv for kv in sorted(owed.items()))[:300]))
        elif last_data_commit and (last_ok is None or last_ok < last_data_commit - dt.timedelta(minutes=2)) \
                and now - last_data_commit > dt.timedelta(minutes=20):
            actions.append(("investigations", None, "the site is older than the data in the repository"))

    # 5. Answers owed for hours usually mean the Claude token: have the self-check look now rather than on Monday.
    stuck = [i for i in issues if "answer-pending" in (i.get("labels") or [])
             and dt.timedelta(hours=3) < now - (when(i.get("createdAt")) or now) <= GIVE_UP_AFTER]
    checked = [r for r in runs if r["workflowName"] == "self-check" and now - r["at"] < dt.timedelta(hours=12)]
    if stuck and not checked:
        actions.append(("self-check", None, "answers have been owed for more than three hours"))
    return actions


# --------------------------------------------------------------------------- doing it
def gh(*args, parse=False):
    """Run the gh tool. Never raises: returns its output (parsed when asked) or None."""
    try:
        out = subprocess.run(["gh"] + list(args), capture_output=True, text=True, timeout=90)
    except Exception as exc:
        print("  gh %s: %s" % (args[0], exc))
        return None
    if out.returncode != 0:
        print("  gh %s failed: %s" % (" ".join(args[:3]), (out.stderr or "").strip()[:200]))
        return None
    if not parse:
        return out.stdout
    try:
        return json.loads(out.stdout or "null")
    except ValueError:
        return None


def last_data_commit():
    try:
        out = subprocess.run(["git", "log", "-1", "--format=%ct", "--", "data/reference", "investigations/*/investigation.yaml"],
                             capture_output=True, text=True, timeout=30, cwd=str(ROOT))
        return dt.datetime.fromtimestamp(int(out.stdout.strip()), dt.timezone.utc).replace(tzinfo=None) if out.stdout.strip() else None
    except Exception:
        return None


def carry_out(actions, repo, issues):
    by_number = {i["number"]: i for i in issues}
    done = []
    for action, target, detail in actions:
        ok = None
        if action == "rerun":
            ok = gh("run", "rerun", str(target), "--repo", repo, "--failed")
            if ok is None:                                  # a cancelled run has no failed jobs: run all of it again
                ok = gh("run", "rerun", str(target), "--repo", repo)
        elif action == "answer":
            ok = gh("workflow", "run", "ask.yml", "--repo", repo, "-f", "issue=%s" % target)
        elif action == "search":
            ok = gh("workflow", "run", "resolve-gap.yml", "--repo", repo, "-f", "question_issue=%s" % detail, "-f", "gap_issue=%s" % target)
        elif action == "investigations":
            ok = gh("workflow", "run", "investigations.yml", "--repo", repo)
        elif action == "self-check":
            ok = gh("workflow", "run", "selfcheck.yml", "--repo", repo)
        elif action == "hand-over":
            note = ("The automation tried for three days and could not finish this by itself, so it has stopped trying. "
                    "The weekly self-check issue, if one is open, says what is wrong (most often the Claude sign-in token).")
            gh("issue", "comment", str(target), "--repo", repo, "--body", note)
            ok = gh("issue", "edit", str(target), "--repo", repo, "--remove-label", detail, "--add-label", "needs-human")
            if ok is None and detail not in (by_number.get(target, {}).get("labels") or []):
                ok = gh("issue", "edit", str(target), "--repo", repo, "--add-label", "needs-human")
        done.append((action, target, detail, ok is not None))
    return done


def main():
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if not repo:
        print("GITHUB_REPOSITORY is not set; nothing to watch.")
        return 0
    have = {l.get("name") for l in gh("label", "list", "--repo", repo, "--limit", "200", "--json", "name", parse=True) or []}
    for name, (colour, description) in LABELS.items():          # the labels the automation relies on always exist
        if have and name not in have:
            gh("label", "create", name, "--repo", repo, "--color", colour, "--description", description)
    runs = gh("run", "list", "--repo", repo, "--limit", "100", "--json", "databaseId,workflowName,status,conclusion,createdAt,attempt,event", parse=True) or []
    raw = gh("issue", "list", "--repo", repo, "--state", "all", "--limit", "200", "--search", "label:answer-pending,search-pending,data-gap",
             "--json", "number,state,labels,createdAt,body", parse=True) or []
    issues = [dict(i, labels=[l["name"] for l in i.get("labels") or []]) for i in raw]
    now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    actions = plan(runs, issues, owed_investigations(), now, last_data_commit())
    print("## Watchdog\n")
    if not actions:
        print("Nothing is stuck: %d recent runs and %d waiting issue(s) looked at." % (len(runs), len(issues)))
        return 0
    for action, target, detail, ok in carry_out(actions, repo, issues):
        print("- %s%s: %s%s" % (action, (" #%s" % target) if target else "", detail, "" if ok else " (could not be started; tried again next round)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
