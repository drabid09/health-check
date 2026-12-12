"""The automation must not fail for reasons that pass by themselves: a busy branch, a source that is down,
Claude out of reach. These tests pin down what happens instead."""
import datetime as dt
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from chi import ask, batch, gaps, selfcheck, watchdog
from chi.llm import provider as provider_mod
from chi.llm.provider import ClaudeCodeProvider, ProviderError
from chi.pipeline.schemas import ReferenceAnswer
from chi.reference import harvest
from chi.reference import index as ref_index

from conftest import FakeProvider, build

ROOT = Path(__file__).parent.parent
NOW = dt.datetime(2026, 12, 12, 12, 0, 0)


def ago(**kw):
    return (NOW - dt.timedelta(**kw)).strftime("%Y-%m-%dT%H:%M:%SZ")


class Down(provider_mod.Provider):
    """A model that is set up but cannot be reached."""
    name = "fake"

    def available(self):
        return True

    def generate(self, system, user, schema):
        raise ProviderError("usage limit reached")


# --------------------------------------------------------------------------- pushing to a busy branch
def git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.org"] + list(args), cwd=str(cwd), capture_output=True, text=True, check=True)


@pytest.fixture
def remote(tmp_path):
    """A bare repository with two clones that both want to push."""
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    seed = tmp_path / "seed"
    subprocess.run(["git", "clone", "-q", str(origin), str(seed)], check=True, capture_output=True)
    git(seed, "checkout", "-q", "-b", "main")
    (seed / "data" / "reference" / "NPL" / "literature_pubmed").mkdir(parents=True)
    (seed / "data" / "reference" / "NPL" / "literature_pubmed" / "2020.jsonl").write_text('{"pmid": "1"}\n')
    (seed / "data" / "reference" / "NPL" / "manifest.json").write_text(json.dumps({"sources": {"a": 1}}, indent=2) + "\n")
    shutil.copy(str(ROOT / ".gitattributes"), str(seed / ".gitattributes"))
    git(seed, "add", "-A")
    git(seed, "commit", "-q", "-m", "seed")
    git(seed, "push", "-q", "origin", "main")
    clones = []
    for name in ("one", "two"):
        subprocess.run(["git", "clone", "-q", "-b", "main", str(origin), str(tmp_path / name)], check=True, capture_output=True)
        clones.append(tmp_path / name)
    return origin, clones


def push(cwd, message, *paths):
    out = cwd / "out.txt"
    env = dict(os.environ, GITHUB_OUTPUT=str(out), PUSH_WAIT="0")
    done = subprocess.run(["bash", str(ROOT / "scripts" / "ci" / "push.sh"), message] + list(paths), cwd=str(cwd), env=env, capture_output=True, text=True)
    return done.returncode, out.read_text() if out.exists() else ""


def test_two_runs_pushing_at_once_both_land_and_no_record_is_lost(remote, tmp_path):
    origin, (one, two) = remote
    for clone, pmid in ((one, "2"), (two, "3")):
        with (clone / "data/reference/NPL/literature_pubmed/2020.jsonl").open("a") as fh:
            fh.write('{"pmid": "%s"}\n' % pmid)
    (two / "answers").mkdir()
    (two / "answers" / "9.json").write_text("{}\n")
    assert push(one, "first", "data/reference") == (0, "changed=true\n")
    code, out = push(two, "second", "data/reference", "answers")          # main has moved on underneath it
    assert code == 0 and out == "changed=true\n"
    final = tmp_path / "final"
    subprocess.run(["git", "clone", "-q", "-b", "main", str(origin), str(final)], check=True, capture_output=True)
    lines = (final / "data/reference/NPL/literature_pubmed/2020.jsonl").read_text().splitlines()
    assert sorted(json.loads(l)["pmid"] for l in lines) == ["1", "2", "3"] and (final / "answers" / "9.json").exists()
    json.loads((final / "data/reference/NPL/manifest.json").read_text())


def test_nothing_to_commit_is_not_a_failure(remote):
    _origin, (one, _two) = remote
    assert push(one, "nothing", "data/reference", "a-folder-that-does-not-exist") == (0, "changed=false\n")


# --------------------------------------------------------------------------- Claude out of reach
def test_a_passing_failure_is_tried_again_and_a_lasting_one_is_not(monkeypatch):
    monkeypatch.setenv("CHI_LLM_RETRY_WAIT", "0")
    calls = []

    class Flaky(ClaudeCodeProvider):
        def _generate_once(self, system, user, schema):
            calls.append(1)
            if len(calls) < 3:
                raise ProviderError("overloaded", transient=True)
            return {"ok": True}, {}

    assert Flaky().generate("s", "u", ReferenceAnswer)[0] == {"ok": True} and len(calls) == 3

    class Limited(ClaudeCodeProvider):
        def _generate_once(self, system, user, schema):
            calls.append(1)
            raise ProviderError("usage limit reached")

    calls.clear()
    with pytest.raises(ProviderError):
        Limited().generate("s", "u", ReferenceAnswer)
    assert len(calls) == 1                                        # waiting twenty seconds does not lift a usage limit


def test_claude_tool_errors_are_sorted_into_passing_and_lasting(monkeypatch, tmp_path):
    def reply(payload):
        return lambda *a, **k: type("P", (), {"stdout": json.dumps(payload), "stderr": ""})()
    p = ClaudeCodeProvider(binary="claude")
    monkeypatch.setattr(provider_mod.subprocess, "run", reply({"is_error": True, "result": "API Error: 529 Overloaded"}))
    with pytest.raises(ProviderError) as e:
        p._generate_once("s", "u", ReferenceAnswer)
    assert e.value.transient
    monkeypatch.setattr(provider_mod.subprocess, "run", reply({"is_error": True, "result": "Claude usage limit reached. Resets at 5pm."}))
    with pytest.raises(ProviderError) as e:
        p._generate_once("s", "u", ReferenceAnswer)
    assert not e.value.transient


def test_an_answer_claude_could_not_write_is_marked_as_owed(monkeypatch):
    provider_mod.set_provider(Down())
    rec = ask.build_answer("How has antenatal care attendance changed?", 11)
    assert rec["retry"] and not rec["model_ready"] and rec["sources"] and "retried automatically" in rec["note"]
    provider_mod.set_provider(provider_mod.Provider())
    assert ask.build_answer("How has antenatal care attendance changed?", 11)["retry"] is False     # no model set up: nothing is owed
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "set-but-the-tool-did-not-install")
    assert ask.build_answer("How has antenatal care attendance changed?", 11)["retry"] is True
    assert ask.failure_record(3, "Q?", "answer")["retry"] is True


def test_answering_again_never_replaces_a_written_answer_with_a_lesser_one(monkeypatch, tmp_path):
    monkeypatch.setattr(ask, "ANSWERS", tmp_path)
    monkeypatch.chdir(tmp_path)
    provider_mod.set_provider(FakeProvider(refs=("R1",)))
    first = ask.build_answer("antenatal care attendance", 12)
    ask._save(12, first)
    assert ask.again(12, "retry", log=lambda m: None)[1:] == (False, False)          # it has its answer: nothing to do, no model call
    provider_mod.set_provider(Down())
    kept, post, pending = ask.again(12, "reanswer", log=lambda m: None)             # new data arrived but Claude is out of reach
    assert (post, pending) == (False, True) and kept["answer"] == first["answer"] and kept["retry"]
    assert json.loads((tmp_path / "12.json").read_text())["model_ready"] is True
    provider_mod.set_provider(FakeProvider(refs=("R1",)))
    record, post, pending = ask.again(12, "retry", log=lambda m: None)              # Claude is back
    assert (post, pending) == (True, False) and record["revision"] == 2 and record["model_ready"] and not record["retry"]


def test_an_owed_answer_is_posted_once_claude_returns(monkeypatch, tmp_path):
    monkeypatch.setattr(ask, "ANSWERS", tmp_path)
    monkeypatch.chdir(tmp_path)
    provider_mod.set_provider(Down())
    ask._save(13, ask.build_answer("antenatal care attendance", 13))
    record, post, pending = ask.again(13, "retry", log=lambda m: None)
    assert (post, pending) == (False, True) and record["retries"] == 1               # still owed: nothing new to post, no comment spam
    provider_mod.set_provider(FakeProvider(refs=("R1",)))
    record, post, pending = ask.again(13, "retry", log=lambda m: None)
    assert (post, pending) == (True, False) and record["revision"] == 2 and record["answer"]


def test_a_question_whose_first_run_saved_nothing_is_read_from_the_issue(monkeypatch, tmp_path):
    monkeypatch.setattr(ask, "ANSWERS", tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ask, "_issue", lambda number, repo: {"title": "antenatal care attendance", "body": "antenatal care attendance",
                                                             "author": {"login": "someone"}, "labels": [{"name": "question"}]})
    provider_mod.set_provider(FakeProvider(refs=("R1",)))
    record, post, pending = ask.again(14, "retry", "o/r", log=lambda m: None)
    assert post and not pending and record["revision"] == 2 and record["asked_by"] == "someone"     # newer than the failure note
    monkeypatch.setattr(ask, "_issue", lambda number, repo: None)
    assert ask.again(15, "retry", "o/r", log=lambda m: None) == (None, False, True)


def test_an_issue_with_no_question_is_answered_not_failed(monkeypatch, tmp_path):
    out = tmp_path / "out.txt"
    monkeypatch.setenv("ISSUE_NUMBER", "16")
    monkeypatch.setenv("ISSUE_TITLE", "")
    monkeypatch.setenv("ISSUE_BODY", "")
    monkeypatch.setenv("COMMENT_FILE", str(tmp_path / "c.md"))
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    assert ask.main(["from-issue"]) == 0 and "no question" in (tmp_path / "c.md").read_text()
    assert out.read_text() == "post=true\npending=false\n"


# --------------------------------------------------------------------------- sources out of reach
def test_a_gap_search_that_cannot_reach_pubmed_is_deferred_not_failed(monkeypatch, tmp_path):
    def down(*a, **k):
        raise RuntimeError("PubMed request failed: timed out")
    monkeypatch.setattr(gaps.pubmed, "ids", down)
    monkeypatch.setattr(gaps.harvest, "get_json", down)
    unreachable = []
    assert gaps.find_literature(["stunting"], 5, tmp_path, lambda m: None, unreachable) == {"TST": 0, "WLD": 0}
    assert gaps.find_indicators(["stunting"], tmp_path, lambda m: None, unreachable=unreachable) == []
    assert unreachable == ["PubMed", "WHO Global Health Observatory"]
    text = gaps.summary_markdown({"plan": {"pubmed_queries": ["stunting"]}, "literature_added": {}, "indicators_added": [],
                                  "found_something": False, "needs_people": [], "unreachable": unreachable})
    assert "Could not reach: PubMed" in text and "run again automatically" in text and "Found nothing new" not in text


def test_a_refresh_keeps_series_the_gap_search_added(tmp_path):
    path = tmp_path / "who_gho.jsonl"
    path.write_text("".join(json.dumps({"code": c, "retrieved": "2026-01-01"}) + "\n" for c in ("A", "EXTRA", "EXTRA")))
    rows, _missing = harvest.keep_previous(path, [{"code": "A", "retrieved": "2026-06-01"}], [], ["A", "B"])
    assert [r["code"] for r in rows] == ["A", "EXTRA"]                # kept, once, after the standard list


def test_a_source_that_is_down_is_skipped_and_what_is_on_file_stays(monkeypatch, tmp_path):
    held = tmp_path / "TST" / "indicators" / "worldbank.jsonl"
    held.parent.mkdir(parents=True)
    held.write_text('{"code": "A"}\n')
    def down(*a, **k):
        raise RuntimeError("502 Bad Gateway")
    monkeypatch.setattr(harvest, "harvest_worldbank", down)
    assert harvest.main(["--iso3", "TST", "--dhs", "TS", "--name", "Testland", "--only", "worldbank", "--out", str(tmp_path)]) == 0
    assert held.read_text() == '{"code": "A"}\n'
    old = tmp_path / "dhs.jsonl"
    old.write_text("".join('{"code": "%d"}\n' % i for i in range(10)))
    assert harvest.not_smaller(old, [{"code": "0"}], "dhs", lambda m: None)[1] is True           # a partial reply does not replace the file
    assert harvest.not_smaller(old, [{"code": str(i)} for i in range(9)], "dhs", lambda m: None)[1] is False


def test_a_line_cut_short_does_not_stop_the_index(tmp_path):
    f = tmp_path / "x.jsonl"
    f.write_text('{"a": 1}\n{"a": 2, "b": "cut sho\n\n[1, 2]\n{"a": 3}\n')
    assert [r["a"] for r in ref_index._lines(f)] == [1, 3]


# --------------------------------------------------------------------------- investigations owed a re-run
SPEC = "title: T\nreported_concern: Few women attend antenatal care\nplace: {country: Testland}\n"


def test_an_investigation_whose_analysis_failed_is_run_again_a_bounded_number_of_times(tmp_path):
    folder = tmp_path / "one"
    folder.mkdir()
    (folder / "investigation.yaml").write_text(SPEC)
    run = folder / "output" / "run.json"
    provider_mod.set_provider(Down())
    assert batch.run_folder(folder, log=lambda m: None) == "ran"
    assert watchdog.owed_investigations(tmp_path) == {"one": "generated analysis failed"}
    assert batch.run_folder(folder, log=lambda m: None) == "ran" and json.loads(run.read_text())["model_retries"] == 1
    rec = json.loads(run.read_text())
    rec["model_retries"] = watchdog.MAX_MODEL_RETRIES
    run.write_text(json.dumps(rec))
    assert batch.run_folder(folder, log=lambda m: None) == "unchanged" and watchdog.owed_investigations(tmp_path) == {}
    assert any(s == selfcheck.FAIL and "still fails" in m for s, m in selfcheck.check_investigations(tmp_path))


def test_claude_returning_completes_an_owed_investigation(tmp_path):
    folder = tmp_path / "two"
    folder.mkdir()
    (folder / "investigation.yaml").write_text(SPEC)
    down = Down()
    provider_mod.set_provider(down)
    batch.run_folder(folder, log=lambda m: None)
    provider_mod.set_provider(FakeProvider())          # same provider name, so only the owed analysis makes it run again
    assert batch.run_folder(folder, log=lambda m: None) == "ran"
    assert watchdog.owed_investigations(tmp_path) == {} and batch.run_folder(folder, log=lambda m: None) == "unchanged"


def test_one_investigation_that_stops_unexpectedly_does_not_stop_the_rest(monkeypatch, tmp_path):
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "investigation.yaml").write_text(SPEC)
    real = batch.run_spec

    def sometimes(spec, slug="", digest=""):
        if slug == "a":
            raise KeyError("boom")
        return real(spec, slug=slug, digest=digest)
    monkeypatch.setattr(batch, "run_spec", sometimes)
    assert batch.run_all(tmp_path, log=lambda m: None) == {"a": "invalid", "b": "ran"}
    rec = json.loads((tmp_path / "a" / "output" / "run.json").read_text())
    assert rec["crashed"] and "run again automatically" in rec["error"] and watchdog.owed_reason(rec)
    assert any(s == selfcheck.WARN for s, m in selfcheck.check_investigations(tmp_path) if m.startswith("a:"))


# --------------------------------------------------------------------------- the watchdog's decisions
def run(id, name, conclusion, **kw):
    return dict({"databaseId": id, "workflowName": name, "status": "completed", "conclusion": conclusion, "createdAt": ago(hours=1), "attempt": 1}, **kw)


def test_watchdog_gives_a_failed_run_one_more_attempt():
    runs = [run(1, "ask", "failure"), run(2, "resolve gap", "cancelled"), run(3, "ask", "failure", attempt=2),
            run(4, "ask", "failure", createdAt=ago(hours=30)), run(5, "watchdog", "failure"), run(6, "ask", "success")]
    assert [a[:2] for a in watchdog.plan(runs, [], {}, NOW)] == [("rerun", 1), ("rerun", 2)]
    retry_of_a_retry = [run(7, "ask", "failure", event="workflow_dispatch")]          # the pending label covers it
    assert watchdog.plan(retry_of_a_retry, [], {}, NOW) == []


def test_watchdog_does_not_rerun_what_a_newer_run_already_covered():
    covered = [run(2, "refresh reference data", "success", createdAt=ago(minutes=10)), run(1, "refresh reference data", "failure")]
    assert watchdog.plan(covered, [], {}, NOW) == []
    newest_failed = [run(2, "tests", "failure", createdAt=ago(minutes=10)), run(1, "tests", "failure")]
    assert [a[:2] for a in watchdog.plan(newest_failed, [], {}, NOW)] == [("rerun", 2)]
    busy = [run(2, "harvest literature", None, status="in_progress", createdAt=ago(minutes=5)), run(1, "harvest literature", "failure")]
    assert watchdog.plan(busy, [], {}, NOW) == []


def test_watchdog_answers_and_searches_again_then_hands_over_after_three_days():
    issues = [{"number": 7, "state": "CLOSED", "labels": ["question", "answer-pending"], "createdAt": ago(hours=1), "body": "Q"},
              {"number": 8, "state": "OPEN", "labels": ["data-gap", "search-pending"], "createdAt": ago(hours=2), "body": "Opened automatically for question #7."},
              {"number": 9, "state": "OPEN", "labels": ["data-gap"], "createdAt": ago(hours=2), "body": "Opened automatically for question #6."},
              {"number": 10, "state": "OPEN", "labels": ["data-gap"], "createdAt": ago(minutes=5), "body": "Opened automatically for question #5."},
              {"number": 11, "state": "OPEN", "labels": ["data-gap", "needs-human"], "createdAt": ago(hours=9), "body": "for question #4."},
              {"number": 12, "state": "CLOSED", "labels": ["question", "answer-pending"], "createdAt": ago(days=4), "body": "Q"}]
    actions = watchdog.plan([run(1, "self-check", "success")], issues, {}, NOW)
    assert ("answer", 7, "a written answer is owed") in actions
    assert ("search", 8, "7") in actions and ("search", 9, "6") in actions          # one was deferred, one never started
    assert not [a for a in actions if a[1] in (10, 11)]                                # one is new, one is a person's now
    assert ("hand-over", 12, "answer-pending") in actions


def test_watchdog_reruns_owed_investigations_and_a_site_that_fell_behind():
    owed = {"one": "generated analysis failed"}
    assert [a[0] for a in watchdog.plan([run(1, "investigations", "success", createdAt=ago(hours=2))], [], owed, NOW)] == ["investigations"]
    assert watchdog.plan([run(1, "investigations", "success", createdAt=ago(minutes=10))], [], owed, NOW) == []       # just tried
    assert watchdog.plan([run(1, "investigations", None, status="queued")], [], owed, NOW) == []                      # already on its way
    behind = watchdog.plan([run(1, "investigations", "success", createdAt=ago(hours=5))], [], {}, NOW, NOW - dt.timedelta(hours=1))
    assert [a[0] for a in behind] == ["investigations"]
    assert watchdog.plan([run(1, "investigations", "success", createdAt=ago(minutes=30))], [], {}, NOW, NOW - dt.timedelta(hours=1)) == []


def test_watchdog_starts_the_self_check_early_when_answers_stay_owed():
    issue = [{"number": 7, "state": "CLOSED", "labels": ["answer-pending"], "createdAt": ago(hours=5), "body": ""}]
    assert ("self-check", None, "answers have been owed for more than three hours") in watchdog.plan([], issue, {}, NOW)
    assert not [a for a in watchdog.plan([run(1, "self-check", "success")], issue, {}, NOW) if a[0] == "self-check"]


def test_watchdog_never_raises_when_github_cannot_be_reached(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setattr(watchdog, "owed_investigations", lambda root=None: {})

    def missing(*a, **k):
        raise OSError("gh is not installed")
    monkeypatch.setattr(watchdog.subprocess, "run", missing)
    assert watchdog.main() == 0
    monkeypatch.setattr(watchdog.subprocess, "run", lambda *a, **k: type("P", (), {"returncode": 1, "stdout": "", "stderr": "HTTP 502"})())
    assert watchdog.main() == 0 and "Nothing is stuck" in capsys.readouterr().out


def test_watchdog_reports_what_it_could_not_start(monkeypatch):
    calls = []

    def fake(cmd, **k):
        calls.append(cmd)
        return type("P", (), {"returncode": 0 if "rerun" not in cmd or "--failed" not in cmd else 1, "stdout": "", "stderr": "no failed jobs"})()
    monkeypatch.setattr(watchdog.subprocess, "run", fake)
    done = watchdog.carry_out([("rerun", 5, "ask ended with cancelled"), ("answer", 7, ""), ("search", 8, "7")], "o/r", [])
    assert all(ok for *_rest, ok in done)
    assert ["gh", "run", "rerun", "5", "--repo", "o/r"] in calls                          # a cancelled run has no failed jobs: all of it runs again
    assert ["gh", "workflow", "run", "ask.yml", "--repo", "o/r", "-f", "issue=7"] in calls
    assert ["gh", "workflow", "run", "resolve-gap.yml", "--repo", "o/r", "-f", "question_issue=7", "-f", "gap_issue=8"] in calls


# --------------------------------------------------------------------------- the search never outruns the answer
def test_in_a_workflow_the_search_is_started_only_after_the_answer_is_committed(monkeypatch, tmp_path):
    """Regression: the search was started while the answer was still being written, checked out main before the
    answer's commit landed, and stopped on a missing file."""
    import yaml
    calls = []
    out = tmp_path / "out.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setattr(ask.subprocess, "run", lambda cmd, **kw: calls.append(cmd) or type("R", (), {"stdout": "https://github.com/o/r/issues/41\n"})())
    record = {"id": 7, "question": "Q?", "mode": "answer", "model_ready": True, "not_answerable": ["district data"]}
    assert ask.open_gap(record, "o/r") == 41
    assert [c[:3] for c in calls] == [["gh", "issue", "create"]] and out.read_text() == "gap=41\n"       # opened, not yet started
    steps = yaml.safe_load((ROOT / ".github" / "workflows" / "ask.yml").read_text())["jobs"]["answer"]["steps"]
    names = [s.get("name") for s in steps]
    assert names.index("Start the search for what was missing") > names.index("Keep the answer in the repository")


def test_a_search_that_arrives_before_its_answer_waits_then_defers(monkeypatch, tmp_path):
    monkeypatch.setattr(gaps, "ROOT", tmp_path)
    monkeypatch.setattr(gaps.time, "sleep", lambda s: None)
    pulls = []

    def pull(cmd, **kw):
        pulls.append(cmd)
        if len(pulls) == 2:                                   # the answer's commit lands on the second pull
            (tmp_path / "answers").mkdir()
            (tmp_path / "answers" / "9.json").write_text(json.dumps({"question": "Q?", "not_answerable": []}))
        return type("P", (), {"returncode": 0, "stdout": "", "stderr": ""})()
    monkeypatch.setattr(gaps.subprocess, "run", pull)
    assert gaps.recorded_answer(9, log=lambda m: None)["question"] == "Q?" and len(pulls) == 2
    out, summary = tmp_path / "out.txt", tmp_path / "s.md"
    monkeypatch.setenv("QUESTION_ISSUE", "10")                # this one never arrives
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("SUMMARY_FILE", str(summary))
    monkeypatch.chdir(tmp_path)
    assert gaps.main(["resolve"]) == 0                        # deferred, not failed
    assert "unreachable=true" in out.read_text() and "run again automatically" in summary.read_text()
