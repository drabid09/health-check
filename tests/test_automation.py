import json
import re
from pathlib import Path

import yaml

from chi import ask, batch, selfcheck
from chi.reference import harvest

ROOT = Path(__file__).parent.parent
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))


def test_every_workflow_is_valid_and_never_interpolates_untrusted_text_into_a_shell():
    assert {w.name for w in WORKFLOWS} == {"ask.yml", "ci.yml", "harvest-literature.yml", "investigations.yml", "refresh-reference-data.yml",
                                           "resolve-gap.yml", "selfcheck.yml", "watchdog.yml"}
    for w in WORKFLOWS:
        doc = yaml.safe_load(w.read_text())
        assert doc["jobs"], w.name
        for job in doc["jobs"].values():
            assert "timeout-minutes" in job, "%s: a job has no timeout" % w.name
            for step in job.get("steps", []):
                run = step.get("run") or ""
                # issue titles and bodies are attacker-controlled text: they must reach scripts through env, never inline
                assert not re.search(r"\$\{\{\s*github\.event\.issue\.(title|body)", run), "%s: %s" % (w.name, step.get("name"))
                assert not re.search(r"\$\{\{\s*inputs\.", run), "%s: %s" % (w.name, step.get("name"))


def test_every_command_in_every_workflow_is_complete_shell():
    """Regression: an unquoted `#` in a one-line `run:` is a YAML comment, which cut a command in half."""
    import subprocess
    files = WORKFLOWS + [ROOT / ".github" / "actions" / "setup" / "action.yml"]
    for w in files:
        doc = yaml.safe_load(w.read_text())
        jobs = doc["jobs"].values() if "jobs" in doc else [doc["runs"]]
        for job in jobs:
            for step in job.get("steps", []):
                if step.get("run"):
                    script = re.sub(r"\$\{\{.*?\}\}", "X", step["run"])
                    done = subprocess.run(["bash", "-n"], input=script, capture_output=True, text=True)
                    assert done.returncode == 0, "%s, step %r: %s" % (w.name, step.get("name"), done.stderr)


def test_no_run_is_cancelled_for_waiting_its_turn():
    """GitHub cancels a waiting run when another joins its group unless the group says `queue: max`."""
    for w in WORKFLOWS:
        doc = yaml.safe_load(w.read_text())
        groups = [doc.get("concurrency")] + [j.get("concurrency") for j in doc["jobs"].values()]
        for c in [g for g in groups if g]:
            assert c["cancel-in-progress"] is False, w.name
            assert c.get("queue") == "max" or w.name == "watchdog.yml", "%s: a waiting run could be cancelled" % w.name
    inv = yaml.safe_load((ROOT / ".github" / "workflows" / "investigations.yml").read_text())
    assert inv["concurrency"]["group"] == "investigations"          # one at a time, so two runs never write the same results


def test_workflows_install_pinned_versions_through_the_shared_setup():
    action = yaml.safe_load((ROOT / ".github" / "actions" / "setup" / "action.yml").read_text())
    text = json.dumps(action)
    assert "-c constraints.txt" in text and ".github/claude-code-version" in text and "retry" in text
    assert re.fullmatch(r"\d+\.\d+\.\d+", (ROOT / ".github" / "claude-code-version").read_text().strip())
    pins = [l for l in (ROOT / "constraints.txt").read_text().splitlines() if l and not l.startswith("#")]
    assert all("==" in l for l in pins) and {"pydantic", "fastapi", "sqlalchemy", "pyyaml", "pytest"} <= {l.split("==")[0] for l in pins}
    for w in WORKFLOWS:
        raw = w.read_text()
        assert "npm install -g @anthropic-ai/claude-code\n" not in raw and "pip install ." not in raw, "%s installs an unpinned version" % w.name
        assert "git push" not in raw, "%s pushes without the shared script" % w.name


def test_issue_triggered_workflows_only_act_for_people_with_repository_access():
    for name in ("ask.yml", "investigations.yml"):
        doc = yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text())
        job = next(iter(doc["jobs"].values()))
        assert "author_association" in job["if"] and "COLLABORATOR" in job["if"], name


def test_an_outage_does_not_shrink_the_indicator_data(tmp_path):
    path = tmp_path / "worldbank.jsonl"
    path.write_text(json.dumps({"code": "A", "retrieved": "2026-01-01"}) + "\n" + json.dumps({"code": "B", "retrieved": "2026-01-01"}) + "\n"
                    + json.dumps({"code": "C", "retrieved": "2026-01-01"}) + "\n")
    rows, missing = harvest.keep_previous(path, [{"code": "B", "retrieved": "2026-06-01"}],
                                          [{"code": "A", "reason": "HTTP Error 502: Bad Gateway"}, {"code": "C", "reason": "no data returned"}], ["A", "B", "C"])
    assert [r["code"] for r in rows] == ["A", "B"]                      # A kept from before; C really has no data, so it goes
    assert rows[1]["retrieved"] == "2026-06-01" and "kept the copy retrieved 2026-01-01" in missing[0]["reason"]


def test_a_failed_answer_still_reports_back_to_the_page():
    rec = ask.failure_record(5, "Why?", "answer", "https://example.org/run/1")
    assert rec["failed"] and "https://example.org/run/1" in rec["note"]
    assert ask.MARK in ask.to_markdown(rec) and "automation failed" in ask.to_markdown(rec)


def test_self_check_reports_failures_warnings_and_passes(tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    assert selfcheck.check_token()[0] == selfcheck.WARN
    good = tmp_path / "investigations" / "fine"
    good.mkdir(parents=True)
    (good / "investigation.yaml").write_text("reported_concern: Fever cluster\n")
    batch.run_folder(good, log=lambda m: None)
    bad = tmp_path / "investigations" / "broken"
    bad.mkdir()
    (bad / "investigation.yaml").write_text("title: no concern\n")
    batch.run_folder(bad, log=lambda m: None)
    results = selfcheck.check_investigations(tmp_path / "investigations")
    assert any(s == selfcheck.FAIL and "broken" in m for s, m in results) and any("1 of 2" in m for s, m in results)
    assert [s for s, _ in selfcheck.check_corpus()] == [selfcheck.OK]
    wf = tmp_path / "wf.txt"
    wf.write_text("tests.yml success 2026-12-12T00:00:00Z https://x/1\nask.yml failure 2026-12-12T00:00:00Z https://x/2\nharvest-literature.yml never-run\n")
    assert [s for s, _ in selfcheck.check_workflows(wf)] == [selfcheck.OK, selfcheck.FAIL, selfcheck.WARN]
    text, failed = selfcheck.render(results + selfcheck.check_workflows(wf))
    assert failed == 2 and text.index("FAILED") < text.index("Warning") < text.index("| **OK**")
    assert selfcheck.check_site(None)[0][0] == selfcheck.WARN


def test_follow_up_questions_carry_their_conversation(monkeypatch):
    import base64
    from chi.llm import provider as provider_mod
    from conftest import FakeProvider
    turns = [{"q": "How has antenatal care attendance changed?", "a": "It rose."}]
    body = "and why?\n\n<!-- chi-context:%s -->" % base64.b64encode(json.dumps(turns).encode()).decode()
    assert ask.question_from_issue("and why?", body) == "and why?" and ask.context_from_issue(body) == turns
    assert ask.context_from_issue("no context here") == [] and ask.context_from_issue("<!-- chi-context:!!! -->") == []
    provider_mod.set_provider(FakeProvider(refs=("R1",)))
    rec = ask.build_answer("and why?", 4, context=turns)
    assert rec["sources"], "a short follow-up is searched together with the question it follows"
    prompt = provider_mod.get_provider().calls[0]["user"]
    assert "Earlier in this conversation:" in prompt and "Asked: How has antenatal care attendance changed?" in prompt


def test_a_question_nothing_matches_still_gets_a_labelled_general_answer():
    from chi.llm import provider as provider_mod
    from conftest import FakeProvider
    provider_mod.set_provider(FakeProvider(refs=()))
    rec = ask.build_answer("zzzz qqqq", 6)
    assert rec["sources"] == [] and rec["model_ready"] and "general knowledge" in rec["note"]
    assert all(f["basis"] == "ai_hypothesis" for f in rec["answer"])            # nothing to cite, so nothing is presented as sourced
    assert "No document in the repository matched" in provider_mod.get_provider().calls[0]["user"]


def test_gap_tasks_open_only_for_real_unanswered_parts(monkeypatch):
    calls = []
    monkeypatch.setattr(ask.subprocess, "run", lambda cmd, **kw: calls.append(cmd) or type("R", (), {"stdout": "https://github.com/o/r/issues/41\n"})())
    base = {"id": 7, "question": "Q?", "mode": "answer", "model_ready": True, "not_answerable": ["district data"]}
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    assert ask.open_gap(dict(base), "o/r") == 41
    assert calls[0][:3] == ["gh", "issue", "create"] and "data-gap" in calls[0] and calls[1][:3] == ["gh", "workflow", "run"]
    assert "question_issue=7" in calls[1] and "gap_issue=41" in calls[1]
    calls.clear()
    assert ask.open_gap(dict(base, not_answerable=[]), "o/r") is None             # fully answered
    assert ask.open_gap(dict(base, model_ready=False), "o/r") is None             # no model judged it
    assert ask.open_gap(dict(base, mode="analysis"), "o/r") is None and calls == []


def test_gap_search_plan_and_query_cleaning(monkeypatch):
    from chi import gaps
    assert gaps.clean_query('stunting[MeSH Terms] AND "Karnali"; DROP') == 'stunting AND "Karnali" DROP'
    p = gaps.plan("Why is childhood stunting high in Humla district?", ["district-level stunting prevalence"])
    assert p["pubmed_queries"] and "testland" not in p["pubmed_queries"][0].lower() and p["needs_people"] == []
    result = {"plan": p, "literature_added": {"TST": 3, "WLD": 2}, "indicators_added": [{"code": "X", "name": "Stunting prevalence"}],
              "found_something": True, "needs_people": ["Measure children in Humla"]}
    text = gaps.summary_markdown(result)
    assert "Added 3 new research record(s) for Testland" in text and "worldwide evidence reviews" in text and "Measure children in Humla" in text


def test_self_check_accepts_an_empty_worldwide_folder_but_not_an_empty_country(tmp_path):
    for name, country in (("WLD", "Worldwide"), ("XXX", "Nowhere")):
        (tmp_path / name).mkdir()
        (tmp_path / name / "manifest.json").write_text(json.dumps({"country": name, "country_name": country, "sources": {}}))
    results = dict((m.split(":")[0], s) for s, m in selfcheck.check_corpus(tmp_path))
    assert results == {"WLD": selfcheck.OK, "XXX": selfcheck.FAIL}


def test_no_matching_indicator_adds_nothing(monkeypatch, tmp_path):
    """Regression: an empty choice once fell back to re-harvesting every default series and reporting them as added."""
    from chi import gaps
    called = []
    monkeypatch.setattr(gaps.harvest, "get_json", lambda url, *a, **k: {"value": [{"IndicatorCode": "X1", "IndicatorName": "Something unrelated"}]})
    monkeypatch.setattr(gaps.harvest, "harvest_gho", lambda *a, **k: called.append(a) or ([], []))
    assert gaps.find_indicators(["snakebite incidence rate"], tmp_path, log=lambda m: None) == [] and called == []
    assert gaps.find_indicators([], tmp_path, log=lambda m: None) == []
    assert "WHO_GHO if codes is None else codes" in (ROOT / "chi" / "reference" / "harvest.py").read_text()


def test_a_gap_task_stays_open_when_people_are_still_needed():
    text = (ROOT / ".github" / "workflows" / "resolve-gap.yml").read_text()
    assert '[ "$FOUND" = "true" ] && [ "$NEEDS_PEOPLE" != "true" ]' in text and "--add-label needs-human" in text
    assert "--add-label search-pending" in text                    # a source that was down is searched again, not handed to a person
